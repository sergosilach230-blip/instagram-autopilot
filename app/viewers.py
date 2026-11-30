"""Наблюдатели: вход в панель только для просмотра + коннектор для их Claude"""
import secrets
from . import accounts, db, settings


def all_() -> list[dict]:
    return db.rows("SELECT * FROM viewers ORDER BY id")


def create(name: str, pages: list[int]) -> dict:
    pw = secrets.token_urlsafe(8)
    token = secrets.token_urlsafe(24)
    vid = db.execute("INSERT INTO viewers(name, password, token, pages) VALUES(?,?,?,?)",
                     (name, pw, token, ",".join(str(int(p)) for p in pages)))
    return public(db.one("SELECT * FROM viewers WHERE id=?", (vid,)))


def update_pages(vid: int, pages: list[int]) -> None:
    db.execute("UPDATE viewers SET pages=? WHERE id=?", (",".join(str(int(p)) for p in pages), vid))


def delete(vid: int) -> None:
    db.execute("DELETE FROM viewers WHERE id=?", (vid,))


def by_password(pw: str) -> dict | None:
    return db.one("SELECT * FROM viewers WHERE password=?", (pw,)) if pw else None


def by_token(token: str) -> dict | None:
    return db.one("SELECT * FROM viewers WHERE token=?", (token,)) if token else None


def page_ids(v: dict | None) -> list[int] | None:
    """None — все страницы (хозяин или наблюдатель без ограничений)"""
    if not v or not v.get("pages"):
        return None
    return [int(x) for x in v["pages"].split(",") if x.strip().isdigit()]


def allowed_accounts(v: dict | None) -> list[dict]:
    ids = page_ids(v)
    return [a for a in accounts.all_() if ids is None or a["id"] in ids]


def public(v: dict) -> dict:
    return {**v, "mcp_url": f"{settings.get('PUBLIC_BASE_URL')}/mcp/{v['token']}",
            "pages_names": [a["name"] for a in allowed_accounts(v)]}
