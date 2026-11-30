"""Telegram-бот: сюда кидают готовые видео и референсы, сюда приходят отчёты"""
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from . import ai, analytics, content, db, media_tools, publisher, references, settings, voice

log = logging.getLogger("telegram")
MAX_BOT_FILE = 20 * 1024 * 1024  # Telegram отдаёт ботам файлы до 20 МБ
URL_RE = re.compile(r"https?://\S+")

HELP = """👋 Я автопилот Instagram PERM MEN.

🎬 Пришлите готовое видео (или фото) — сюда или в чат, куда меня добавили. Я разберу его, напишу подпись с ключевыми словами, подберу время и спрошу у хозяина в личке: выкладывать или нет. Без одобрения ничего не публикую.

👥 Добавьте меня в чат с видео. Чтобы я видел все сообщения, в @BotFather: /setprivacy → выберите меня → Disable.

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
WAITING_CAPTION: dict[int, int] = {}  # user_id -> post_id, ждём новую подпись


def _approval_buttons(pid: int) -> list:
    return [[{"text": "✅ Выложить по плану", "callback_data": f"ok:{pid}"},
             {"text": "🚀 Сейчас", "callback_data": f"pub:{pid}"}],
            [{"text": "✏️ Подпись", "callback_data": f"edit:{pid}"},
             {"text": "❌ Не выкладывать", "callback_data": f"del:{pid}"}]]


def _review(path: Path, kind: str, note: str) -> tuple[str, str]:
    """Возвращает (текст разбора, подпись)"""
    cfg = content.load()
    transcript = ""
    if kind == "video" and voice.can_transcribe():
        audio = media_tools.extract_audio(path)
        if audio:
            try:
                transcript = voice.transcribe(audio)
            except Exception:
                pass
    if ai.available():
        try:
            frames = media_tools.frames(path) if kind == "video" else [path]
            r = ai.review_video(cfg, frames, transcript, note, media_tools.duration(path) if kind == "video" else 0)
            tips = "\n".join(f"• {t}" for t in r.get("tips", [])[:3])
            text = (f"⭐️ Оценка: {r.get('score', '?')}/10 — {r.get('verdict', '')}\n"
                    f"🎣 Начало: {r.get('hook', '')}\n{tips}").strip()
            return text, r.get("caption") or content.make_caption(note, transcript)
        except Exception as e:
            log.error("Разбор не удался: %s", e)
    return "", content.make_caption(note, transcript)


def handle_media(chat_id: int, file_id: str, size: int, kind: str, note: str, author: str = "") -> None:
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

        send(chat_id, "👀 Смотрю видео, разбираю и пишу подпись…")
        review, caption = _review(path, kind, note)
        when = content.next_free_slot()
        mtype = content.load().get("default_media_type", "REELS") if kind == "video" else "IMAGE"
        pid = db.execute("INSERT INTO posts(media_file, media_type, caption, publish_at, status, source) "
                         "VALUES(?,?,?,?, 'pending', 'telegram')", (path.name, mtype, caption, when.isoformat()))
        if chat_id not in settings.admin_ids():
            send(chat_id, "✅ Видео разобрано и отправлено на одобрение.")
        ask_approval(pid, review, author)
    except Exception as e:
        send(chat_id, f"⚠️ {e}")


def ask_approval(pid: int, review: str = "", author: str = "") -> None:
    p = db.rows("SELECT * FROM posts WHERE id=?", (pid,))[0]
    head = f"🎬 Новое видео{(' от ' + author) if author else ''}\n\n"
    body = (review + "\n\n" if review else "") + f"📝 Подпись:\n{p['caption']}\n\n⏰ Предлагаю: {_fmt_time(p['publish_at'])}\nВыкладываем?"
    for cid in settings.admin_ids():
        send(cid, head + body, _approval_buttons(pid))


def handle_text(chat_id: int, text: str) -> None:
    cmd = text.split()[0].lower() if text else ""
    if cmd in ("/start", "/help"):
        send(chat_id, HELP)
    elif cmd == "/plan":
        posts = db.rows("SELECT * FROM posts WHERE status IN ('scheduled','publishing','pending') ORDER BY publish_at")
        send(chat_id, "🗓 План:\n" + "\n".join(f"• {_fmt_time(p['publish_at'])} {'⏳' if p['status'] == 'pending' else '✅'} {p['caption'][:50]}"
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
    p = posts[0]
    if p["status"] == "published":
        return send(chat_id, "Этот пост уже опубликован")
    if action == "ok":
        from datetime import datetime, timezone
        when = datetime.fromisoformat(p["publish_at"])
        if when <= datetime.now(timezone.utc):
            when = content.next_free_slot(exclude_post=p["id"])
        db.execute("UPDATE posts SET status='scheduled', publish_at=? WHERE id=?", (when.isoformat(), p["id"]))
        send(chat_id, f"✅ Одобрено. Выйдет {_fmt_time(when.isoformat())}")
    elif action == "pub":
        send(chat_id, "🚀 Публикую…")
        threading.Thread(target=publisher.publish_post, args=[p]).start()
    elif action == "edit":
        WAITING_CAPTION[cb["from"]["id"]] = p["id"]
        send(chat_id, "✏️ Пришлите новую подпись одним сообщением.")
    elif action == "del":
        (settings.MEDIA_DIR / p["media_file"]).unlink(missing_ok=True)
        db.execute("DELETE FROM posts WHERE id=?", (p["id"],))
        send(chat_id, "❌ Не выкладываем, удалено")


def handle_update(u: dict) -> None:
    if "callback_query" in u:
        if u["callback_query"]["from"]["id"] in settings.admin_ids():
            handle_callback(u["callback_query"])
        return
    if "my_chat_member" in u:  # бота добавили в чат
        ev = u["my_chat_member"]
        if ev["new_chat_member"]["status"] in ("member", "administrator") and ev["from"]["id"] in settings.admin_ids():
            settings.add_chat_id(ev["chat"]["id"])
            send(ev["chat"]["id"], "👋 Я буду смотреть видео в этом чате, разбирать их и спрашивать хозяина, "
                                   "выкладывать ли. Видео с подписью «реф» разберу как референс.")
        return
    m = u.get("message") or {}
    if not m or "from" not in m:
        return
    chat_id, user_id = m["chat"]["id"], m["from"]["id"]
    is_group = m["chat"].get("type") in ("group", "supergroup")
    text = m.get("text") or m.get("caption") or ""
    admins = settings.admin_ids()

    if is_group:
        if text.startswith("/start") and user_id in admins:
            settings.add_chat_id(chat_id)
            return send(chat_id, "👋 Подключился к этому чату. Кидайте видео — разберу и спрошу хозяина.")
        if chat_id not in settings.chat_ids():
            return  # чужой чат — молчим
    else:
        if not admins and text.startswith("/start"):  # первый, кто написал /start, становится хозяином
            settings.set_many({"TELEGRAM_ADMIN_IDS": str(user_id)})
            admins = [user_id]
        if user_id not in admins:
            return send(chat_id, f"Нет доступа. Ваш ID: {user_id} — добавьте его в настройках панели.")
        if user_id in WAITING_CAPTION and m.get("text") and not text.startswith("/"):
            pid = WAITING_CAPTION.pop(user_id)
            db.execute("UPDATE posts SET caption=? WHERE id=?", (text, pid))
            return ask_approval(pid, "✏️ Подпись обновлена.")

    author = m["from"].get("first_name", "") if is_group else ""
    media = None
    if m.get("video"):
        media = (m["video"], "video")
    elif m.get("document", {}).get("mime_type", "").startswith("video"):
        media = (m["document"], "video")
    elif m.get("photo") and not is_group:
        media = (m["photo"][-1], "photo")
    if media:
        f, kind = media
        threading.Thread(target=handle_media,
                         args=(chat_id, f["file_id"], f.get("file_size", 0), kind, text, author)).start()
    elif is_group:
        if URL_RE.search(text) and text.lower().startswith(("реф", "ref")):
            handle_text(chat_id, text)
        elif text.startswith("/"):
            handle_text(chat_id, text.split("@")[0] + text[len(text.split()[0]):] if text else text)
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
            for u in _api("getUpdates", json={"offset": offset, "timeout": 50,
                                                "allowed_updates": ["message", "callback_query", "my_chat_member"]}):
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
