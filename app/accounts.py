"""Страницы Instagram (их может быть несколько)"""
import re
from . import content, db, settings

FIELDS = ["name", "ig_user_id", "token", "topic", "keywords", "hashtags", "caption_style",
          "window_start", "window_end", "interval_min", "enabled",
          "booking_enabled", "calendar_id", "services", "work_start", "work_end", "work_days", "address", "manager_tg"]


def services(a: dict) -> list[dict]:
    """Строки вида «Химия — 120 — 1 500 000 сум» → [{name, minutes, price}]"""
    out = []
    for line in (a.get("services") or "").splitlines():
        parts = [p.strip() for p in re.split(r"\s+[—–-]\s+", line) if p.strip()]
        if not parts:
            continue
        minutes = next((int(re.sub(r"\D", "", p)) for p in parts[1:2] if re.sub(r"\D", "", p)), 60)
        out.append({"name": parts[0], "minutes": minutes, "price": parts[2] if len(parts) > 2 else ""})
    return out or [{"name": "Услуга", "minutes": 60, "price": ""}]


def migrate_from_settings() -> None:
    """Если страниц ещё нет, а в настройках есть старый одиночный аккаунт — переносим его"""
    if db.rows("SELECT 1 FROM accounts LIMIT 1"):
        return
    if settings.get("IG_USER_ID") and settings.get("IG_ACCESS_TOKEN"):
        cfg = content.load()
        db.execute("INSERT INTO accounts(name, ig_user_id, token, topic, keywords, hashtags, caption_style) "
                   "VALUES(?,?,?,?,?,?,?)",
                   ("perm.men", settings.get("IG_USER_ID"), settings.get("IG_ACCESS_TOKEN"),
                    "Мужская химзавивка, кудри, до/после", ", ".join(cfg.get("keywords", [])),
                    " ".join(cfg.get("hashtags", [])), cfg.get("caption_style", "")))


def all_(only_enabled: bool = False) -> list[dict]:
    q = "SELECT * FROM accounts" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY id"
    return db.rows(q)


def get(acc_id) -> dict | None:
    return db.one("SELECT * FROM accounts WHERE id=?", (acc_id,)) if acc_id else None


def by_ig(ig_user_id: str) -> dict | None:
    return db.one("SELECT * FROM accounts WHERE ig_user_id=?", (str(ig_user_id),))


def default() -> dict | None:
    return db.one("SELECT * FROM accounts WHERE enabled=1 ORDER BY id LIMIT 1")


def find(name: str) -> dict | None:
    name = name.lower().lstrip("@").strip()
    for a in all_():
        if a["name"].lower().lstrip("@") == name:
            return a
    for a in all_():
        if name and name in a["name"].lower():
            return a
    return None


def save(data: dict) -> int:
    vals = {k: data.get(k) for k in FIELDS if k in data}
    if vals.get("token") and "•••" in str(vals["token"]):
        vals.pop("token")  # не затираем токен звёздочками
    if data.get("id"):
        sets = ", ".join(f"{k}=?" for k in vals)
        db.execute(f"UPDATE accounts SET {sets} WHERE id=?", (*vals.values(), data["id"]))
        return int(data["id"])
    cols = ", ".join(vals)
    return db.execute(f"INSERT INTO accounts({cols}) VALUES({', '.join('?' * len(vals))})", tuple(vals.values()))


def delete(acc_id: int) -> None:
    db.execute("DELETE FROM accounts WHERE id=?", (acc_id,))


def public(a: dict) -> dict:
    t = a.get("token") or ""
    return {**a, "token": (t[:4] + "•••" + t[-3:]) if len(t) > 10 else ("•••" if t else "")}


def content_cfg(a: dict | None) -> dict:
    """Ключевые слова/хэштеги/стиль страницы (или общие, если у страницы пусто)"""
    base = content.load()
    if not a:
        return base
    return {**base,
            "keywords": [k.strip() for k in (a.get("keywords") or "").split(",") if k.strip()] or base.get("keywords", []),
            "hashtags": (a.get("hashtags") or "").split() or base.get("hashtags", []),
            "caption_style": a.get("caption_style") or base.get("caption_style", ""),
            "topic": a.get("topic", "")}
