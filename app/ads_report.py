"""Отчёт по рекламе: какие объявления привели клиентов (данные из Ads Manager и входящих Meta).
Загружается в панель через /api/ads/report, смотрится в Telegram-боте (/ads) и в панели."""
from collections import defaultdict
from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS ad_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period TEXT, page TEXT, ad TEXT, campaign TEXT, goal TEXT,
    conversations INTEGER DEFAULT 0, spend REAL DEFAULT 0, impressions INTEGER DEFAULT 0, reach INTEGER DEFAULT 0,
    status TEXT DEFAULT '', views INTEGER DEFAULT 0, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ad_clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page TEXT, name TEXT, username TEXT, date TEXT, ad TEXT, ad_text TEXT, ad_id TEXT,
    phone TEXT DEFAULT '', booked INTEGER DEFAULT 0, last TEXT DEFAULT '', updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)


def save(data: dict) -> dict:
    """{"period": "...", "ads": [...], "clients": [...], "replace_pages": [...]} — заменяет данные этих страниц"""
    init()
    pages = set(data.get("replace_pages") or [])
    pages |= {a.get("page", "") for a in data.get("ads", [])} | {c.get("page", "") for c in data.get("clients", [])}
    for p in pages:  # полная замена: в файле все периоды сразу
        if data.get("ads") is not None:
            db.execute("DELETE FROM ad_stats WHERE page=?", (p,))
        if data.get("clients") is not None:
            db.execute("DELETE FROM ad_clients WHERE page=?", (p,))
    for a in data.get("ads") or []:
        db.execute("INSERT INTO ad_stats(period, page, ad, campaign, goal, conversations, spend, impressions, reach, "
                   "status, views) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (a.get("period") or data.get("period", ""), a.get("page", ""), a.get("ad", ""), a.get("campaign", ""),
                    a.get("goal", ""), int(a.get("conversations") or 0), float(a.get("spend") or 0),
                    int(a.get("impressions") or 0), int(a.get("reach") or 0), a.get("status", ""),
                    int(a.get("views") or 0)))
    for c in data.get("clients") or []:
        db.execute("INSERT INTO ad_clients(page, name, username, date, ad, ad_text, ad_id, phone, booked, last) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (c.get("page", ""), c.get("name", ""), c.get("user", "") or c.get("username", ""),
                    c.get("date", ""), c.get("ad", ""), c.get("adText", "") or c.get("ad_text", ""),
                    c.get("adId", "") or c.get("ad_id", ""), c.get("phone", ""), int(bool(c.get("booked"))),
                    (c.get("last", "") or "")[:200]))
    return {"ads": len(data.get("ads") or []), "clients": len(data.get("clients") or [])}


def get(page: str | None = None) -> dict:
    init()
    w, args = ("WHERE page=?", (page,)) if page else ("", ())
    ads = db.rows(f"SELECT * FROM ad_stats {w} ORDER BY page, conversations DESC", args)
    clients = db.rows(f"SELECT * FROM ad_clients {w} ORDER BY page, ad, id", args)
    return {"ads": ads, "clients": clients, "pages": sorted({a["page"] for a in ads} | {c["page"] for c in clients})}


def _money(x: float) -> str:
    return f"{x:,.2f} $".replace(",", " ")


MONTH_NUM = {"Январь": "01", "Февраль": "02", "Март": "03", "Апрель": "04", "Май": "05", "Июнь": "06", "Июль": "07",
             "Август": "08", "Сентябрь": "09", "Октябрь": "10", "Ноябрь": "11", "Декабрь": "12"}


def _latest(d: dict) -> dict:
    """Оставляет последний период (месяц) — для краткого отчёта в боте"""
    periods = [a["period"] for a in d["ads"] if a["period"]]
    if not periods:
        return d
    per = periods[-1] if len(set(periods)) == 1 else sorted(set(periods), key=lambda p: (p.split()[-1], MONTH_NUM.get(p.split()[0], "")))[-1]
    mm = MONTH_NUM.get(per.split()[0])
    return {"ads": [a for a in d["ads"] if a["period"] == per],
            "clients": [c for c in d["clients"] if not mm or (c["date"] or "")[5:7] == mm],
            "pages": d["pages"]}


def summary_text() -> str:
    d = _latest(get())
    if not d["ads"] and not d["clients"]:
        return "📣 Отчёта по рекламе пока нет. Попросите Claude собрать его из рекламного кабинета."
    by = defaultdict(lambda: {"conv": 0, "spend": 0.0, "conv_spend": 0.0, "status": set()})
    for a in d["ads"]:
        p = by[a["page"]]
        p["conv"] += a["conversations"]
        p["spend"] += a["spend"]
        if a["goal"] == "Переписки":
            p["conv_spend"] += a["spend"]
        p["status"].add(a["status"].split(";")[0])
    cl = defaultdict(lambda: [0, 0, 0])
    for c in d["clients"]:
        cl[c["page"]][0] += 1
        cl[c["page"]][1] += 1 if c["phone"] else 0
        cl[c["page"]][2] += c["booked"]
    period = d["ads"][0]["period"] if d["ads"] else ""
    lines = [f"📣 Реклама {period}".strip()]
    tot_c = sum(p["conv"] for p in by.values())
    tot_s = sum(p["spend"] for p in by.values())
    lines.append(f"Всего: {tot_c} написали в директ, потрачено {_money(tot_s)}\n")
    for page in d["pages"]:
        p = by.get(page)
        if p:
            price = _money(p["conv_spend"] / p["conv"]) if p["conv"] else "—"
            stopped = any("Останов" in s or "оплат" in s for s in p["status"])
            lines.append(f"• {page}: {p['conv']} переписок, {_money(p['spend'])}, одна — {price}"
                         + (" ⛔️ реклама стоит (оплата)" if stopped else ""))
        if page in cl:
            n, ph, bk = cl[page]
            lines.append(f"   из входящих: {n} клиентов из рекламы, оставили телефон {ph}, записаны {bk}")
    lines.append("\nНажмите страницу, чтобы увидеть объявления и клиентов.")
    return "\n".join(lines)


def page_text(page: str) -> str:
    d = _latest(get(page))
    lines = [f"📣 {page}"]
    for a in d["ads"]:
        if a["goal"] == "Переписки":
            price = _money(a["spend"] / a["conversations"]) if a["conversations"] else "—"
            lines.append(f"• {a['ad']} ({a['campaign']}): {a['conversations']} переписок, {_money(a['spend'])}, "
                         f"одна — {price}. {a['status']}")
        else:
            lines.append(f"• {a['ad']} ({a['campaign']}, {a['goal'].lower()}): {_money(a['spend'])}. {a['status']}")
    if d["clients"]:
        groups = defaultdict(list)
        for c in d["clients"]:
            groups[c["ad"] or "без пометки объявления"].append(c)
        lines.append("\n👥 Клиенты из рекламы:")
        for ad, cs in groups.items():
            bk = sum(c["booked"] for c in cs)
            ph = sum(1 for c in cs if c["phone"])
            lines.append(f"\n🔹 Объявление {ad} — {len(cs)} чел., телефон {ph}, записаны {bk}")
            for c in cs[:40]:
                mark = "✅" if c["booked"] else ("📞" if c["phone"] else "💬")
                who = c["name"] + (f" (@{c['username']})" if c["username"] and c["username"] != c["name"] else "")
                lines.append(f"{mark} {who} — {'.'.join(reversed((c['date'] or '').split('-')[1:]))}" + (f", {c['phone']}" if c["phone"] else ""))
            if len(cs) > 40:
                lines.append(f"…и ещё {len(cs) - 40}")
    lines.append("\n✅ записан  📞 оставил телефон  💬 только спросил")
    return "\n".join(lines)
