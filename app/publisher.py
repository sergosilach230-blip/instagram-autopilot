"""Публикация постов, у которых подошло время"""
import logging
from datetime import datetime, timezone
from . import accounts, db, instagram, settings

log = logging.getLogger("publisher")
on_result = None  # сюда Telegram-бот подставляет функцию уведомления
on_manual = None  # сторис со ссылкой: бот присылает видео и ссылку человеку


def publish_post(post: dict) -> None:
    db.execute("UPDATE posts SET status='publishing', error='' WHERE id=?", (post["id"],))
    acc = accounts.get(post.get("account_id")) or accounts.default()
    if post["media_type"] == "STORY_LINK":  # стикер-ссылку Instagram ставить через API не даёт — выкладывает человек
        if on_manual:
            on_manual(post, acc)
        db.execute("UPDATE posts SET status='published', ig_media_id='manual' WHERE id=?", (post["id"],))
        return
    try:
        if not instagram.connected(acc):
            raise RuntimeError("Страница не подключена: добавьте ID и токен в настройках")
        url = f"{settings.get('PUBLIC_BASE_URL')}/media/{post['media_file']}"
        container = instagram.create_container(acc, post["media_type"], url, post["caption"])
        instagram.wait_until_ready(acc, container)
        media_id = instagram.publish(acc, container)
        db.execute("UPDATE posts SET status='published', ig_media_id=?, account_id=? WHERE id=?",
                   (media_id, acc["id"], post["id"]))
        log.info("Опубликован пост %s на %s", post["id"], acc["name"])
        if on_result:
            on_result(post, acc, True, "")
    except Exception as e:
        db.execute("UPDATE posts SET status='error', error=? WHERE id=?", (str(e), post["id"]))
        log.error("Ошибка поста %s: %s", post["id"], e)
        if on_result:
            on_result(post, acc, False, str(e))


def publish_due() -> None:
    now = datetime.now(timezone.utc)
    for post in db.rows("SELECT * FROM posts WHERE status='scheduled' ORDER BY publish_at"):
        if datetime.fromisoformat(post["publish_at"]) <= now:
            publish_post(post)
