"""Бесплатная запись по сценарию (без ИИ): услуга → день → время → имя и телефон.
В директе показываются кнопки быстрых ответов."""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from . import accounts, booking, db, settings

INTENT = re.compile(r"запис|окошк|окно|свободн|когда можно|можно на|хочу на|хочу запис|время есть|на завтра|на сегодня", re.I)
CANCEL = re.compile(r"\bотмен|\bстоп\b|не надо", re.I)
DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS = {"понедельник": 1, "вторник": 2, "сред": 3, "четверг": 4, "пятниц": 5, "суббот": 6, "воскресен": 7}


def _tz():
    return ZoneInfo(settings.get("TIMEZONE"))


def _state(acc_id: int, sender: str) -> dict | None:
    row = db.one("SELECT data FROM dm_history WHERE account_id=? AND sender_id=? AND role='flow' "
                 "AND created_at >= datetime('now','-3 hours') ORDER BY id DESC LIMIT 1", (acc_id, sender))
    if not row:
        return None
    st = json.loads(row["data"] or "{}")
    return st if st.get("step") else None


def _save(acc_id: int, sender: str, st: dict) -> None:
    db.execute("INSERT INTO dm_history(account_id, sender_id, role, content, data) VALUES(?,?,?,?,?)",
               (acc_id, sender, "flow", st.get("step", ""), json.dumps(st, ensure_ascii=False)))


def active(acc: dict, sender: str) -> bool:
    return _state(acc["id"], sender) is not None


def wants(text: str, payload: str = "") -> bool:
    return bool(payload.startswith("BF:") or INTENT.search(text or ""))


def _qr(items: list[tuple[str, str]]) -> list[dict]:
    return [{"content_type": "text", "title": t[:20], "payload": p} for t, p in items[:13]]


def _days(acc: dict, n: int = 6) -> list[tuple[str, str]]:
    work = (acc.get("work_days") or "1,2,3,4,5,6").replace(" ", "").split(",")
    today = datetime.now(_tz()).date()
    out = []
    for i in range(0, 14):
        d = today + timedelta(days=i)
        if str(d.isoweekday()) in work:
            label = "Сегодня" if i == 0 else "Завтра" if i == 1 else f"{DAYS_RU[d.weekday()]} {d.strftime('%d.%m')}"
            out.append((label, f"BF:day:{d.isoformat()}"))
        if len(out) >= n:
            break
    return out


def _parse_day(text: str, payload: str) -> str | None:
    if payload.startswith("BF:day:"):
        return payload[7:]
    t = (text or "").lower()
    today = datetime.now(_tz()).date()
    if "послезавтра" in t:
        return (today + timedelta(days=2)).isoformat()
    if "завтра" in t:
        return (today + timedelta(days=1)).isoformat()
    if "сегодня" in t:
        return today.isoformat()
    m = re.search(r"(\d{1,2})[./](\d{1,2})", t)
    if m:
        d = datetime(today.year, int(m.group(2)), int(m.group(1))).date()
        if d < today:
            d = d.replace(year=today.year + 1)
        return d.isoformat()
    for word, wd in WEEKDAYS.items():
        if word in t:
            delta = (wd - today.isoweekday()) % 7 or 7
            return (today + timedelta(days=delta)).isoformat()
    return None


def _parse_time(text: str, payload: str, slots: list[str]) -> str | None:
    if payload.startswith("BF:time:"):
        return payload[8:]
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", text or "") or re.search(r"\bв\s*(\d{1,2})\b", text or "")
    if m:
        hm = f"{int(m.group(1)):02d}:{(m.group(2) if m.lastindex and m.lastindex >= 2 else '00')}"
        return hm if hm in slots else None
    return None


def _parse_service(acc: dict, text: str, payload: str) -> str | None:
    items = accounts.services(acc)
    if payload.startswith("BF:svc:"):
        i = int(payload[7:])
        return items[i]["name"] if i < len(items) else None
    t = (text or "").lower().strip()
    if t.isdigit() and 1 <= int(t) <= len(items):
        return items[int(t) - 1]["name"]
    for s in items:
        n = s["name"].lower()
        stem = n.split()[0][:4] if n.split() else n
        if n in t or (len(t) > 3 and t in n) or (len(stem) == 4 and stem in t):
            return s["name"]
    return None


def handle(acc: dict, sender: str, text: str, payload: str = "", via_voice: bool = False) -> tuple[str, list]:
    """Возвращает (текст ответа, кнопки быстрых ответов)"""
    st = _state(acc["id"], sender) or {"step": "service"}
    if CANCEL.search(text or ""):
        _save(acc["id"], sender, {"step": ""})
        return "Хорошо, отменил. Если захотите записаться — просто напишите «запись» 🙌", []
    items = accounts.services(acc)

    if st["step"] == "service":
        svc = _parse_service(acc, text, payload) or (items[0]["name"] if len(items) == 1 else None)
        if not svc:
            _save(acc["id"], sender, st)
            return ("С удовольствием! 😊 На какую услугу вас записать?",
                    _qr([(s["name"], f"BF:svc:{i}") for i, s in enumerate(items)]))
        st.update(step="day", service=svc)
        text, payload = (text if _parse_day(text, payload) else ""), payload if payload.startswith("BF:day") else ""

    if st["step"] == "day":
        day = _parse_day(text, payload)
        if not day:
            _save(acc["id"], sender, st)
            return f"{st['service']} — отлично! На какой день?", _qr(_days(acc))
        slots = booking.free_slots(acc, day, st["service"], limit=12)
        if not slots:
            _save(acc["id"], sender, st)
            return "На этот день всё занято 😔 Выберите другой:", _qr(_days(acc))
        st.update(step="time", day=day)
        _save(acc["id"], sender, st)
        d = datetime.fromisoformat(day)
        return (f"На {d.strftime('%d.%m')} свободно. Какое время удобно?",
                _qr([(s, f"BF:time:{s}") for s in slots]))

    if st["step"] == "time":
        slots = booking.free_slots(acc, st["day"], st["service"], limit=12)
        hm = _parse_time(text, payload, slots)
        new_day = _parse_day(text, payload)
        if not hm and new_day and new_day != st["day"]:
            st.update(step="day")
            _save(acc["id"], sender, st)
            return handle(acc, sender, text, f"BF:day:{new_day}", via_voice)
        if not hm:
            _save(acc["id"], sender, st)
            return "Выберите, пожалуйста, время из свободных:", _qr([(s, f"BF:time:{s}") for s in slots])
        st.update(step="contact", time=hm)
        _save(acc["id"], sender, st)
        return "Почти готово! Напишите, пожалуйста, ваше имя и номер телефона.", []

    if st["step"] == "contact":
        phone = re.search(r"\+?\d[\d\s\-()]{7,}\d", text or "")
        if not phone:
            _save(acc["id"], sender, st)
            return "Пожалуйста, напишите имя и номер телефона, например: Азиз +998 90 123 45 67", []
        name = re.sub(r"[,;]", " ", (text or "").replace(phone.group(0), "")).strip() or "Клиент"
        res = booking.book(acc, sender, name[:60], re.sub(r"[^\d+]", "", phone.group(0)), st["service"],
                           f"{st['day']}T{st['time']}", via_voice)
        if not res["ok"]:
            st.update(step="day")
            _save(acc["id"], sender, st)
            return "Ой, это время только что заняли. Выберите другой день:", _qr(_days(acc))
        _save(acc["id"], sender, {"step": ""})
        addr = f"\nАдрес: {acc['address']}" if acc.get("address") else ""
        return f"Готово ✅ Записали вас: {st['service']}, {res['start']}.{addr}\nЖдём вас! 🤍", []

    _save(acc["id"], sender, {"step": "service"})
    return handle(acc, sender, text, payload, via_voice)
