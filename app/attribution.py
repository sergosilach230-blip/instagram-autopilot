"""Откуда пришёл человек: ответ на сторис, репост поста/рилс, реклама, комментарий, ссылка ig.me"""
from . import db

KIND_RU = {"story": "Сторис", "post": "Пост", "reel": "Reels", "ad": "Реклама", "comment": "Комментарий",
           "link": "Ссылка", "direct": "Директ (источник не известен)"}


def detect(event: dict) -> dict | None:
    """Достаёт источник из события директа. None — если источника в сообщении нет"""
    msg = event.get("message") or {}
    ref = msg.get("referral") or event.get("referral") or {}
    if ref.get("source") == "ADS" or ref.get("ad_id"):
        ctx = ref.get("ads_context_data") or {}
        return {"kind": "ad", "ad_id": str(ref.get("ad_id", "")), "title": ctx.get("ad_title", "") or ref.get("ref", ""),
                "url": ctx.get("video_url") or ctx.get("photo_url") or "", "media_id": ""}
    if ref.get("ref"):  # ссылка ig.me/m/страница?ref=... (например, из стикера в сторис или шапки профиля)
        return {"kind": "link", "title": ref["ref"], "media_id": "", "url": "", "ad_id": ""}
    story = (msg.get("reply_to") or {}).get("story")
    if story:
        return {"kind": "story", "media_id": str(story.get("id", "")), "url": story.get("url", ""), "title": "", "ad_id": ""}
    for att in msg.get("attachments") or []:
        t = att.get("type", "")
        if t in ("ig_post", "share"):
            return {"kind": "post", "url": (att.get("payload") or {}).get("url", ""), "media_id": "", "title": "", "ad_id": ""}
        if t in ("ig_reel", "reel"):
            p = att.get("payload") or {}
            return {"kind": "reel", "url": p.get("url", ""), "media_id": str(p.get("reel_video_id", "")),
                    "title": p.get("title", ""), "ad_id": ""}
        if t in ("story", "ig_story", "story_mention"):
            return {"kind": "story", "url": (att.get("payload") or {}).get("url", ""), "media_id": "", "title": "", "ad_id": ""}
    return None


def remember(account_id: int, sender_id: str, src: dict, username: str = "") -> None:
    db.execute("INSERT INTO sources(account_id, sender_id, username, kind, media_id, url, ad_id, title) "
               "VALUES(?,?,?,?,?,?,?,?)",
               (account_id, sender_id, username, src["kind"], src.get("media_id", ""), src.get("url", ""),
                src.get("ad_id", ""), src.get("title", "")))


def last_source(account_id: int, sender_id: str) -> dict:
    """Последний известный источник человека (модель «последнего касания»)"""
    row = db.one("SELECT * FROM sources WHERE account_id=? AND sender_id=? ORDER BY id DESC LIMIT 1",
                 (account_id, sender_id))
    return row or {"kind": "direct", "media_id": "", "url": "", "ad_id": "", "title": ""}


def media_info(media_id: str) -> dict:
    """Подпись и ссылка публикации из собранной статистики"""
    if not media_id:
        return {}
    return db.one("SELECT caption, permalink FROM media_stats WHERE media_id=?", (media_id,)) or {}


def label(b: dict) -> str:
    """Короткое человеческое название источника записи"""
    kind = KIND_RU.get(b.get("source_kind") or "direct", b.get("source_kind"))
    title = b.get("source_title") or ""
    if not title and b.get("source_media_id"):
        title = (media_info(b["source_media_id"]).get("caption") or "")[:50]
    return f"{kind}: {title}" if title else kind
