"""Telegram-бот: сюда кидают готовые видео и референсы, сюда приходят отчёты"""
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from . import analytics, content, db, media_tools, publisher, references, settings, voice

log = logging.getLogger("telegram")
MAX_BOT_FILE = 20 * 1024 * 1024  # Telegram отдаёт ботам файлы до 20 МБ
URL_RE = re.compile(r"https?://\S+")

HELP = """👋 Я автопилот Instagram PERM MEN.

🎬 Пришлите готовое видео (или фото) — напишу подпись с ключевыми словами и поставлю в план на лучшее время. Можно добавить подпись к видео — это будет идея для текста.

🔎 Референс: пришлите чужое видео с подписью «реф» (или ссылку + описание) — разберу, почему оно зашло, и дам идеи для нас.

Команды:
/plan — что запланировано
/report — отчёт за день
/week — отчёт за неделю
/ideas — что снимать дальше
/keywords слово, слово — задать ключевые слова"""


def _api(method: str, **kw):
    token = settings.get("TELEGRAM_BOT_TOKEN")
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", timeout=70, **kw)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description", r.text[:200]))
    return data["result"]


def send(chat_id: int, text: str, buttons: list | None = None) -> None:
    payload = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    try:
        _api("sendMessage", json=payload)
    except Exception as e:
        log.error("Не отправил в Telegram: %s", e)


def notify_admins(text: str) -> None:
    if settings.get("TELEGRAM_BOT_TOKEN"):
        for cid in settings.admin_ids():
            send(cid, text)


def _download(file_id: str, size: int, suffix: str) -> Path:
    if size and size > MAX_BOT_FILE:
        raise ValueError("Файл больше 20 МБ — Telegram не даёт ботам скачивать такие. "
                         "Сожмите видео или загрузите его через панель.")
    info = _api("getFile", json={"file_id": file_id})
    url = f"https://api.telegram.org/file/bot{settings.get('TELEGRAM_BOT_TOKEN')}/{info['file_path']}"
    name = f"{uuid.uuid4().hex}{suffix}"
    path = settings.MEDIA_DIR / name
    path.write_bytes(httpx.get(url, timeout=300).content)
    return path


def _fmt_time(iso: str) -> str:
    from datetime import datetime
    return datetime.fromisoformat(iso).astimezone(ZoneInfo(settings.get("TIMEZONE"))).strftime("%d.%m %H:%M")


# ---------- Обработка ----------
def handle_media(chat_id: int, file_id: str, size: int, kind: str, note: str) -> None:
    is_ref = note.lower().startswith(("реф", "ref", "референс"))
    try:
        suffix = ".mp4" if kind == "video" else ".jpg"
        path = _download(file_id, size, suffix)
        if is_ref:
            send(chat_id, "🔎 Разбираю референс, это займёт около минуты…")
            note = re.sub(r"^(референс|реф|ref)[:\s]*", "", note, flags=re.I)
            analysis = references.analyze_video(path, note) if kind == "video" else "Пришлите референс видео."
            path.unlink(missing_ok=True)
            send(chat_id, "🔎 Разбор референса:\n\n" + analysis)
            return

        send(chat_id, "✍️ Пишу подпись и подбираю время…")
        transcript = ""
        if kind == "video" and voice.can_transcribe():
            audio = media_tools.extract_audio(path)
            if audio:
                try:
                    transcript = voice.transcribe(audio)
                except Exception:
                    pass
        caption = content.make_caption(note, transcript)
        when = content.next_free_slot()
        mtype = content.load().get("default_media_type", "REELS") if kind == "video" else "IMAGE"
        pid = db.execute("INSERT INTO posts(media_file, media_type, caption, publish_at, source) "
                         "VALUES(?,?,?,?, 'telegram')", (path.name, mtype, caption, when.isoformat()))
        send(chat_id, f"✅ В плане на {when.strftime('%d.%m в %H:%M')}\n\n{caption}",
             [[{"text": "🚀 Опубликовать сейчас", "callback_data": f"pub:{pid}"},
               {"text": "🗑 Удалить", "callback_data": f"del:{pid}"}]])
    except Exception as e:
        send(chat_id, f"⚠️ {e}")


def handle_text(chat_id: int, text: str) -> None:
    cmd = text.split()[0].lower() if text else ""
    if cmd in ("/start", "/help"):
        send(chat_id, HELP)
    elif cmd == "/plan":
        posts = db.rows("SELECT * FROM posts WHERE status IN ('scheduled','publishing') ORDER BY publish_at")
        send(chat_id, "🗓 План:\n" + "\n".join(f"• {_fmt_time(p['publish_at'])} — {p['caption'][:50]}"
                                               for p in posts) if posts else "План пуст. Пришлите видео 🎬")
    elif cmd == "/report":
        threading.Thread(target=lambda: (analytics.sync(), send(chat_id, analytics.report_text(1)))).start()
    elif cmd == "/week":
        threading.Thread(target=lambda: (analytics.sync(), send(chat_id, analytics.report_text(7)))).start()
    elif cmd == "/ideas":
        send(chat_id, "💡 Думаю над идеями…")
        threading.Thread(target=lambda: send(chat_id, "💡 Что снимать дальше:\n\n" + analytics.advice())).start()
    elif cmd == "/keywords":
        words = [w.strip() for w in text[len("/keywords"):].split(",") if w.strip()]
        cfg = content.load()
        if words:
            cfg["keywords"] = words
            content.save(cfg)
            send(chat_id, "🔑 Ключевые слова сохранены: " + ", ".join(words))
        else:
            send(chat_id, "🔑 Сейчас: " + ", ".join(cfg.get("keywords", [])) +
                 "\nЧтобы поменять: /keywords слово, слово")
    elif URL_RE.search(text):
        url = URL_RE.search(text).group(0)
        note = URL_RE.sub("", text).strip()
        send(chat_id, "🔎 Разбираю референс по ссылке… Видео по ссылке я скачать не могу, "
                      "поэтому для точного разбора лучше пришлите сам файл с подписью «реф».")
        threading.Thread(target=lambda: send(chat_id, references.analyze_link(url, note))).start()
    else:
        send(chat_id, "Пришлите видео для публикации или референс. /help — подсказка.")


def handle_callback(cb: dict) -> None:
    chat_id = cb["message"]["chat"]["id"]
    action, _, pid = cb.get("data", "").partition(":")
    try:
        _api("answerCallbackQuery", json={"callback_query_id": cb["id"]})
    except Exception:
        pass
    posts = db.rows("SELECT * FROM posts WHERE id=?", (int(pid),)) if pid.isdigit() else []
    if not posts:
        return send(chat_id, "Пост не найден")
    if action == "pub":
        send(chat_id, "🚀 Публикую…")
        threading.Thread(target=publisher.publish_post, args=[posts[0]]).start()
    elif action == "del" and posts[0]["status"] != "published":
        (settings.MEDIA_DIR / posts[0]["media_file"]).unlink(missing_ok=True)
        db.execute("DELETE FROM posts WHERE id=?", (posts[0]["id"],))
        send(chat_id, "🗑 Удалено из плана")


def handle_update(u: dict) -> None:
    if "callback_query" in u:
        if u["callback_query"]["from"]["id"] in settings.admin_ids():
            handle_callback(u["callback_query"])
        return
    m = u.get("message") or {}
    if not m:
        return
    chat_id, user_id = m["chat"]["id"], m["from"]["id"]
    text = m.get("text") or m.get("caption") or ""
    admins = settings.admin_ids()
    if not admins and text.startswith("/start"):  # первый, кто написал /start, становится хозяином
        settings.set_many({"TELEGRAM_ADMIN_IDS": str(user_id)})
        admins = [user_id]
    if user_id not in admins:
        return send(chat_id, f"Нет доступа. Ваш ID: {user_id} — добавьте его в настройках панели.")

    if m.get("video"):
        v = m["video"]
        threading.Thread(target=handle_media, args=(chat_id, v["file_id"], v.get("file_size", 0), "video", text)).start()
    elif m.get("document", {}).get("mime_type", "").startswith("video"):
        d = m["document"]
        threading.Thread(target=handle_media, args=(chat_id, d["file_id"], d.get("file_size", 0), "video", text)).start()
    elif m.get("photo"):
        p = m["photo"][-1]
        threading.Thread(target=handle_media, args=(chat_id, p["file_id"], p.get("file_size", 0), "photo", text)).start()
    else:
        handle_text(chat_id, text)


def _on_publish(post: dict, ok: bool, err: str) -> None:
    notify_admins(f"✅ Опубликовано: {post['caption'][:60]}" if ok else f"⚠️ Не удалось опубликовать: {err}")


def run_forever() -> None:
    publisher.on_result = _on_publish
    offset = 0
    while True:
        if not settings.get("TELEGRAM_BOT_TOKEN"):
            time.sleep(15)
            continue
        try:
            for u in _api("getUpdates", json={"offset": offset, "timeout": 50}):
                offset = u["update_id"] + 1
                try:
                    handle_update(u)
                except Exception as e:
                    log.error("Ошибка обработки: %s", e)
        except Exception as e:
            log.warning("Telegram недоступен: %s", e)
            time.sleep(10)


def start() -> None:
    threading.Thread(target=run_forever, daemon=True, name="telegram").start()
