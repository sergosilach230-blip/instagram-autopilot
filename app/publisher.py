"""Публикация постов, у которых подошло время"""
import logging
from datetime import datetime, timezone
from . import db, instagram, settings

log = logging.getLogger("publisher")


def publish_post(post: dict) -> None:
    db.execute("UPDATE posts SET status='publishing', error='' WHERE id=?", (post["id"],))
    try:
        url = f"{settings.PUBLIC_BASE_URL}/media/{post['media_file']}"
        container = instagram.create_container(post["media_type"], url, post["caption"])
        instagram.wait_until_ready(container)
        media_id = instagram.publish(container)
        db.execute("UPDATE posts SET status='published', ig_media_id=? WHERE id=?",
                   (media_id, post["id"]))
        log.info("Опубликован пост %s", post["id"])
    except Exception as e:
        db.execute("UPDATE posts SET status='error', error=? WHERE id=?", (str(e), post["id"]))
        log.error("Ошибка поста %s: %s", post["id"], e)


def publish_due() -> None:
    now = datetime.now(timezone.utc)
    for post in db.rows("SELECT * FROM posts WHERE status='scheduled' ORDER BY publish_at"):
        if datetime.fromisoformat(post["publish_at"]) <= now:
            publish_post(post)
