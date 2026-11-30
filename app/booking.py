"""Запись клиентов через директ: ИИ-администратор, свободные окна, календарь, отчёты по источникам"""
import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from . import accounts, attribution, calendar_api, db, settings

log = logging.getLogger("booking")
on_booked = None  # Telegram-бот подставляет функцию уведомления


def _tz():
    return ZoneInfo(settings.get("TIMEZONE"))


def _hm(s: str) -> tuple[int, int]:
    h, _, m = (s or "10:00").partition(":")
    return int(h), int(m or 0)


def _service(acc: dict, name: str) -> dict:
    items = accounts.services(acc)
    name = (name or "").lower()
    for s in items:
        if s["name"].lower() == name or (name and (name in s["name"].lower() or s["name"].lower() in name)):
            return s
    return items[0]


def _busy(acc: dict, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    out = []
    for b in db.rows("SELECT start_at, end_at FROM bookings WHERE account_id=? AND status='booked'", (acc["id"],)):
        s, e = datetime.fromisoformat(b["start_at"]), datetime.fromisoformat(b["end_at"])
        if e > start and s < end:
            out.append((s, e))
    if acc.get("calendar_id") and calendar_api.configured():
        out += calendar_api.busy(acc["calendar_id"], start, end)
    return out


def free_slots(acc: dict, date_str: str, service: str = "", limit: int = 10) -> list[str]:
    tz = _tz()
    try:
        day = datetime.fromisoformat(date_str).date()
    except Exception:
        day = datetime.now(tz).date()
    if str(day.isoweekday()) not in (acc.get("work_days") or "1,2,3,4,5,6").replace(" ", "").split(","):
        return []
    dur = timedelta(minutes=_service(acc, service)["minutes"])
    sh, sm = _hm(acc.get("work_start"))
    eh, em = _hm(acc.get("work_end"))
    t = datetime(day.year, day.month, day.day, sh, sm, tzinfo=tz)
    stop = datetime(day.year, day.month, day.day, eh, em, tzinfo=tz)
    busy = _busy(acc, t, stop)
    now = datetime.now(tz) + timedelta(minutes=60)
    out = []
    while t + dur <= stop and len(out) < limit:
        if t >= now and not any(s < t + dur and e > t for s, e in busy):
            out.append(t.strftime("%H:%M"))
        t += timedelta(minutes=30)
    return out


def book(acc: dict, sender_id: str, name: str, phone: str, service: str, start_iso: str,
         via_voice: bool = False, created_by: str = "bot", source: dict | None = None) -> dict:
    tz = _tz()
    start = datetime.fromisoformat(start_iso)
    if start.tzinfo is None:
        start = start.replace(tzinfo=tz)
    svc = _service(acc, service)
    end = start + timedelta(minutes=svc["minutes"])
    if any(s < end and e > start for s, e in _busy(acc, start, end)):
        return {"ok": False, "error": "Это время уже занято"}
    src = source or attribution.last_source(acc["id"], sender_id)
    if src.get("media_id") and not src.get("title"):
        src = {**src, "title": (attribution.media_info(src["media_id"]).get("caption") or "")[:80]}
    event_id = ""
    if acc.get("calendar_id") and calendar_api.configured():
        try:
            event_id = calendar_api.create_event(
                acc["calendar_id"], f"{svc['name']} — {name}",
                f"Телефон: {phone}\nСтраница: {acc['name']}\nИсточник: {attribution.KIND_RU.get(src['kind'], src['kind'])} "
                f"{src.get('title') or ''} {src.get('url') or ''}\nЗаписал бот из директа", start, end)
        except Exception as e:
            log.error("Календарь: %s", e)
    bid = db.execute("""INSERT INTO bookings(account_id, sender_id, client_name, phone, service, start_at, end_at,
                        source_kind, source_media_id, source_url, source_title, ad_id, via_voice, created_by,
                        calendar_event_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (acc["id"], sender_id, name, phone, svc["name"], start.isoformat(), end.isoformat(),
                      src.get("kind", "direct"), src.get("media_id", ""), src.get("url", ""), src.get("title", ""),
                      src.get("ad_id", ""), int(via_voice), created_by, event_id))
    b = db.one("SELECT * FROM bookings WHERE id=?", (bid,))
    try:
        calendar_api.append_sheet_row([b["created_at"], acc["name"], name, phone, svc["name"],
                                       start.strftime("%d.%m.%Y %H:%M"), attribution.label(b),
                                       b["source_url"], "голосом" if via_voice else "текстом"])
    except Exception as e:
        log.error("Таблица: %s", e)
    if on_booked:
        try:
            on_booked(acc, b)
        except Exception:
            pass
    return {"ok": True, "booking_id": bid, "start": start.strftime("%d.%m %H:%M"), "service": svc["name"]}


# ---------- ИИ-администратор ----------
TOOLS = [
    {"name": "find_free_slots", "description": "Свободное время для записи на дату",
     "input_schema": {"type": "object", "properties": {
         "date": {"type": "string", "description": "Дата YYYY-MM-DD"},
         "service": {"type": "string", "description": "Название услуги"}}, "required": ["date"]}},
    {"name": "book", "description": "Записать клиента. Вызывай только когда клиент согласился на конкретное время "
                                    "и ты знаешь имя и телефон.",
     "input_schema": {"type": "object", "properties": {
         "name": {"type": "string"}, "phone": {"type": "string"}, "service": {"type": "string"},
         "start": {"type": "string", "description": "Дата и время YYYY-MM-DDTHH:MM"}},
         "required": ["name", "phone", "service", "start"]}},
]


def _history(acc_id: int, sender: str) -> list[dict]:
    rows = db.rows("SELECT role, content FROM dm_history WHERE account_id=? AND sender_id=? "
                   "AND created_at >= datetime('now','-3 days') ORDER BY id DESC LIMIT 16", (acc_id, sender))
    msgs = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def agent_reply(acc: dict, sender: str, text: str, instructions: str, via_voice: bool = False) -> str:
    """Отвечает клиенту как администратор и при необходимости записывает его"""
    import anthropic
    tz = _tz()
    now = datetime.now(tz)
    svcs = "\n".join(f"- {s['name']}: {s['minutes']} мин{(', ' + s['price']) if s['price'] else ''}"
                     for s in accounts.services(acc))
    system = (f"Ты администратор салона, отвечаешь в директе Instagram страницы «{acc['name']}». "
              f"{instructions}\nСегодня {now.strftime('%A %d.%m.%Y %H:%M')} ({settings.get('TIMEZONE')}).\n"
              f"Услуги:\n{svcs}\nГрафик: {acc.get('work_start')}–{acc.get('work_end')}, дни недели "
              f"{acc.get('work_days')} (1=пн).\nАдрес: {acc.get('address') or 'уточнить у менеджера'}.\n"
              f"Менеджер в Telegram: {acc.get('manager_tg') or '—'}.\n"
              "Задача — вежливо и коротко довести до записи: узнай услугу и удобный день, предложи 2–3 свободных "
              "времени (через find_free_slots), спроси имя и телефон, запиши (book) и подтверди. "
              "Не выдумывай цены и время — только из данных и инструментов. Отвечай на языке клиента, 1–3 предложения.")
    if via_voice:
        system += " Ответ будет озвучен: без эмодзи, ссылок и списков."
    history = _history(acc["id"], sender) + [{"role": "user", "content": text}]
    client = anthropic.Anthropic(api_key=settings.get("ANTHROPIC_API_KEY"))
    msgs = list(history)
    for _ in range(5):
        resp = client.messages.create(model=settings.get("CLAUDE_MODEL"), max_tokens=500, system=system,
                                      tools=TOOLS, messages=msgs)
        if resp.stop_reason != "tool_use":
            reply = "".join(b.text for b in resp.content if b.type == "text").strip()
            break
        msgs.append({"role": "assistant", "content": [b.model_dump() for b in resp.content]})
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                if b.name == "find_free_slots":
                    out = {"date": b.input.get("date"), "free": free_slots(acc, b.input.get("date"), b.input.get("service", ""))}
                else:
                    out = book(acc, sender, b.input["name"], b.input["phone"], b.input.get("service", ""),
                               b.input["start"], via_voice)
            except Exception as e:
                out = {"error": str(e)}
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, ensure_ascii=False)})
        msgs.append({"role": "user", "content": results})
    else:
        reply = "Передам ваш вопрос менеджеру, он скоро ответит."
    db.execute("INSERT INTO dm_history(account_id, sender_id, role, content) VALUES(?,?,?,?)", (acc["id"], sender, "user", text))
    db.execute("INSERT INTO dm_history(account_id, sender_id, role, content) VALUES(?,?,?,?)", (acc["id"], sender, "assistant", reply))
    return reply


# ---------- Отчёты ----------
def automation_start() -> str:
    row = db.one("SELECT MIN(created_at) AS d FROM bookings WHERE created_by='bot'")
    return (row or {}).get("d") or ""


def report(account_id: int | None = None, days: int = 3650, limit: int = 50) -> dict:
    since = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    q = "SELECT * FROM bookings WHERE status='booked' AND created_at >= ?"
    args = [since]
    if isinstance(account_id, (list, tuple)):
        ids = list(account_id) or [-1]
        q += f" AND account_id IN ({','.join('?' * len(ids))})"
        args += ids
    elif account_id:
        q += " AND account_id=?"
        args.append(account_id)
    rows = db.rows(q + " ORDER BY created_at DESC", tuple(args))
    by_pub = defaultdict(lambda: {"count": 0, "voice": 0})
    for b in rows:
        acc = accounts.get(b["account_id"]) or {"name": "?"}
        key = (acc["name"], b["source_kind"], b["source_media_id"] or b["ad_id"] or b["source_title"] or b["source_url"])
        item = by_pub[key]
        item.update(account=acc["name"], kind=attribution.KIND_RU.get(b["source_kind"], b["source_kind"]),
                    label=attribution.label(b),
                    url=attribution.media_info(b["source_media_id"]).get("permalink") or b["source_url"])
        item["count"] += 1
        item["voice"] += b["via_voice"]
    pubs = sorted(by_pub.values(), key=lambda x: x["count"], reverse=True)
    start = automation_start()
    return {"total": len(rows), "by_bot": sum(b["created_by"] == "bot" for b in rows),
            "via_voice": sum(b["via_voice"] for b in rows), "automation_start": start,
            "by_publication": pubs,
            "recent": [{**b, "account": (accounts.get(b["account_id"]) or {}).get("name", ""),
                        "source": attribution.label(b)} for b in rows[:limit]]}


def report_text(account_id: int | None = None) -> str:
    r = report(account_id)
    acc = accounts.get(account_id) if account_id else None
    head = f"📅 Записи{' — ' + acc['name'] if acc else ''}"
    if not r["total"]:
        return head + "\nПока записей нет."
    lines = [head, f"Всего: {r['total']} (бот записал: {r['by_bot']}, через голосовые: {r['via_voice']})"]
    if r["automation_start"]:
        lines.append(f"Автоматизация работает с {r['automation_start'][:10]}")
    lines.append("\n🏆 По публикациям и рекламе:")
    for p in r["by_publication"][:10]:
        lines.append(f"• {p['account']} — {p['label']}: {p['count']} зап." + (f"\n  {p['url']}" if p["url"] else ""))
    return "\n".join(lines)
