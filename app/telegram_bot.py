"""Telegram-бот.
- Чат «Готовые видео»: каждое видео разбирается, сравнивается с референсами, подбираются страницы,
  хозяину в личку приходит вопрос с кнопками. Без одобрения ничего не публикуется.
- Чат «Референсы»: всё, что туда кидают, разбирается как чужой удачный пример.
- Просьбы текстом: «сторис на perm.men с 18 до 20», «окно для perm.men с 9 до 22 каждый час»."""
import json
import logging
import re
import threading
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from . import (accounts, ads_report, ai, analytics, attribution, booking, content, story_maker, db, media_tools, publisher, references, settings, voice)

log = logging.getLogger("telegram")
MAX_BOT_FILE = 20 * 1024 * 1024  # Telegram отдаёт ботам файлы до 20 МБ
URL_RE = re.compile(r"https?://\S+")
CHATS_FILE = settings.DATA_DIR / "chats.json"
WAITING_CAPTION: dict[int, int] = {}  # user_id -> draft_id
PENDING_CLIP: dict[int, Path] = {}     # user_id -> записанное голосовое, ждёт выбора ответа

HELP = """👋 Я автопилот Instagram.

🎬 Чат «Готовые видео»: каждое видео разберу, сравню с референсами, подберу страницы и подпись — и спрошу хозяина в личке. Без одобрения ничего не публикую.

🔎 Чат «Референсы»: всё, что туда кидают, разберу — почему зашло и что взять себе.

💬 Просьбы текстом (ответом на видео или на моё сообщение):
• «сторис на perm.men с 18 до 20»
• «выложи на все завтра с 12 до 15»
• «окно для perm.men с 9 до 22 каждый час» — постоянное расписание
• «не выкладывай»

Команды: /ads /bookings /pages /plan /queue /groups /report /week /ideas
📣 «какая реклама привела клиентов» или /ads — объявления, клиенты и кто записался.\n📅 Спросите: «сколько записей с hair couture» — покажу, с каких публикаций пришли клиенты.
🎤 Ваш голос в директе: запишите мне голосовое (например, про цены) — я спрошу, на какой вопрос им отвечать. Бесплатно.
✂️ Сторис из исходников: пришлите видео с подписью «сторис», или ответьте «нарежь сторис» на видео, или «сделай сторис из всех видео». Можно сделать отдельный чат «📦 Исходники».

📤 Старые видео из группы (до моего подключения) Telegram мне не показывает — перешлите их мне в личку.

Чтобы я видел видео в группе: @BotFather → /setprivacy → выбрать меня → Disable."""


# ---------- Telegram API ----------
def _api(method: str, **kw):
    token = settings.get("TELEGRAM_BOT_TOKEN")
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", timeout=70, **kw)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description", r.text[:200]))
    return data["result"]


def send(chat_id: int, text: str, buttons: list | None = None, reply_to: int | None = None) -> int | None:
    payload = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        return (_api("sendMessage", json=payload) or {}).get("message_id")
    except Exception as e:
        log.error("Не отправил в Telegram: %s", e)
        return None


def send_long(chat_id: int, text: str, buttons: list | None = None) -> None:
    """Длинный текст — несколькими сообщениями по 4000 знаков (по строкам)"""
    part = ""
    for line in text.split("\n"):
        if len(part) + len(line) + 1 > 3900:
            send(chat_id, part)
            part = ""
        part += line + "\n"
    send(chat_id, part, buttons)


def ads_menu(chat_id: int) -> None:
    pages = ads_report.get()["pages"]
    send(chat_id, ads_report.summary_text(),
         [[{"text": f"📣 {p}", "callback_data": f"ads:{i}"}] for i, p in enumerate(pages)] or None)


def send_video(chat_id: int, path: Path, caption: str = "", buttons: list | None = None) -> int | None:
    data = {"chat_id": str(chat_id), "caption": caption[:1000], "supports_streaming": "true"}
    if buttons:
        data["reply_markup"] = json.dumps({"inline_keyboard": buttons}, ensure_ascii=False)
    try:
        with open(path, "rb") as fh:
            return (_api("sendVideo", data=data, files={"video": (path.name, fh, "video/mp4")}) or {}).get("message_id")
    except Exception as e:
        log.error("Не отправил видео: %s", e)
        return send(chat_id, caption, buttons)


def edit_buttons(chat_id: int, message_id: int, buttons: list) -> None:
    try:
        _api("editMessageReplyMarkup", json={"chat_id": chat_id, "message_id": message_id,
                                             "reply_markup": {"inline_keyboard": buttons}})
    except Exception:
        pass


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
    path = settings.MEDIA_DIR / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(httpx.get(url, timeout=300).content)
    return path


def _tz():
    return ZoneInfo(settings.get("TIMEZONE"))


def _fmt(iso_or_dt) -> str:
    dt = datetime.fromisoformat(iso_or_dt) if isinstance(iso_or_dt, str) else iso_or_dt
    return dt.astimezone(_tz()).strftime("%d.%m %H:%M")


# ---------- Роли чатов ----------
def _chats_raw() -> dict:
    try:
        data = json.loads(CHATS_FILE.read_text())
    except Exception:
        data = {}
    for cid in settings.chat_ids():  # старая настройка — считаем чатами с видео
        data.setdefault(str(cid), "videos")
    # формат: {chat_id: {"role": ..., "title": ...}} (старый — просто строка роли)
    return {k: (v if isinstance(v, dict) else {"role": v, "title": ""}) for k, v in data.items()}


def chats() -> dict:
    return {k: v["role"] for k, v in _chats_raw().items()}


def set_chat_role(chat_id: int, role: str, title: str = "") -> None:
    data = _chats_raw()
    data[str(chat_id)] = {"role": role, "title": title or data.get(str(chat_id), {}).get("title", "")}
    CHATS_FILE.write_text(json.dumps(data, ensure_ascii=False))


def chats_text() -> str:
    data = _chats_raw()
    if not data:
        return ("Я пока не подключён ни к одной группе. Добавьте меня в группу — я спрошу, "
                "это «Готовые видео» или «Референсы».")
    names = {"videos": "🎬 Готовые видео", "refs": "🔎 Референсы", "sources": "📦 Исходники для сторис"}
    return "👥 Мои группы:\n" + "\n".join(f"• {v['title'] or k} — {names.get(v['role'], v['role'])}"
                                         for k, v in data.items())


def queue_text() -> str:
    drafts = db.rows("SELECT * FROM drafts WHERE status='pending' ORDER BY id")
    head = ("⏳ Ждут вашего решения:\n" + "\n".join(
        f"• #{d['id']} {(d['note'] or 'без подписи')[:40]}" + (f" (от {d['author']})" if d["author"] else "")
        for d in drafts) + "\n\nНажмите кнопки под нужным видео или ответьте на него текстом.") if drafts \
        else "⏳ Сейчас нет видео, которые ждут решения."
    return (head + "\n\nℹ️ Старые видео из группы, которые были там до моего подключения, Telegram мне "
                   "не показывает. Перешлите их мне сюда (выделите нужные → «Переслать» → я), и я их разберу.")


def ask_chat_role(chat_id: int) -> None:
    send(chat_id, "👋 Что это за чат?", [[{"text": "🎬 Готовые видео", "callback_data": "role:videos"},
                                         {"text": "🔎 Референсы", "callback_data": "role:refs"}],
                                        [{"text": "📦 Исходники для сторис", "callback_data": "role:sources"}]])


# ---------- Черновики (видео на одобрении) ----------
def _draft(did) -> dict | None:
    d = db.one("SELECT * FROM drafts WHERE id=?", (did,)) if did else None
    if d:
        d["review"] = json.loads(d["review"] or "{}")
        d["sel"] = [int(x) for x in (d["selected"] or "").split(",") if x.isdigit()]
    return d


def _remember_msg(chat_id: int, message_id: int | None, did: int) -> None:
    if message_id:
        db.execute("INSERT OR REPLACE INTO draft_msgs(chat_id, message_id, draft_id) VALUES(?,?,?)",
                   (chat_id, message_id, did))


def _fit(d: dict, acc_id: int) -> dict:
    for p in d["review"].get("pages", []):
        if str(p.get("id")) == str(acc_id):
            return p
    return {}


def _caption_for(d: dict, acc: dict) -> str:
    if d["review"].get("caption_override"):
        return d["review"]["caption_override"]
    return _fit(d, acc["id"]).get("caption") or content.make_caption(d["note"], cfg=accounts.content_cfg(acc))


def _buttons(d: dict) -> list:
    if d["review"].get("story"):
        rows = []
        for a in accounts.all_(True):
            mark = "☑️" if a["id"] in d["sel"] else "⬜️"
            rows.append([{"text": f"{mark} {a['name']}", "callback_data": f"tg:{d['id']}:{a['id']}"}])
        rows.append([{"text": "📱 Выложить сторис", "callback_data": f"story:{d['id']}"}])
        rows.append([{"text": "🔗 Со ссылкой (выложу сам)", "callback_data": f"slink:{d['id']}"}])
        rows.append([{"text": "❌ Не нужно", "callback_data": f"rej:{d['id']}"}])
        return rows
    rows = []
    for a in accounts.all_(True):
        f = _fit(d, a["id"]).get("fit")
        mark = "☑️" if a["id"] in d["sel"] else "⬜️"
        rows.append([{"text": f"{mark} {a['name']}" + (f" · {f}/10" if f is not None else ""),
                      "callback_data": f"tg:{d['id']}:{a['id']}"}])
    rows.append([{"text": "✅ В ленту", "callback_data": f"feed:{d['id']}"},
                 {"text": "📱 В сторис", "callback_data": f"story:{d['id']}"}])
    rows.append([{"text": "🚀 Сейчас в ленту", "callback_data": f"now:{d['id']}"},
                 {"text": "✏️ Подпись", "callback_data": f"edit:{d['id']}"}])
    rows.append([{"text": "❌ Не выкладывать", "callback_data": f"rej:{d['id']}"}])
    return rows


def _approval_text(d: dict, extra: str = "") -> str:
    r = d["review"]
    lines = [f"🎬 Видео на одобрение #{d['id']}" + (f" от {d['author']}" if d["author"] else "")]
    if extra:
        lines.append(extra)
    if r.get("score"):
        lines.append(f"\n⭐️ {r['score']}/10 — {r.get('verdict', '')}")
    if r.get("hook"):
        lines.append(f"🎣 Начало: {r['hook']}")
    if r.get("compare"):
        lines.append(f"🆚 С референсами: {r['compare']}")
    for t in (r.get("tips") or [])[:3]:
        lines.append(f"• {t}")
    pages = [p for p in r.get("pages", []) if p.get("why")]
    if pages:
        lines.append("\n📄 Страницы:")
        for p in pages:
            a = accounts.get(p.get("id"))
            if a:
                lines.append(f"• {a['name']} — {p.get('fit', '?')}/10: {p['why']}")
    sel = [a for a in (accounts.get(i) for i in d["sel"]) if a]
    if sel:
        lines.append(f"\n📝 Подпись ({sel[0]['name']}):\n{_caption_for(d, sel[0])}")
    lines.append("\nОтметьте страницы и выберите, куда выложить. Или ответьте текстом: «сторис на … с 18 до 20».")
    return "\n".join(lines)


def ask_approval(did: int, extra: str = "") -> None:
    d = _draft(did)
    if d["review"].get("story"):
        cap = (f"📱 Сторис #{d['id']}" + (f" ({extra})" if extra else "") +
               f"\nТекст: {d['review'].get('story_text') or '—'}\nВыбрать страницы и время — кнопками "
               "или ответом: «на perm.men с 18 до 20».")
        for cid in settings.admin_ids():
            _remember_msg(cid, send_video(cid, settings.MEDIA_DIR / d["media_file"], cap, _buttons(d)), did)
        return
    for cid in settings.admin_ids():
        _remember_msg(cid, send(cid, _approval_text(d, extra), _buttons(d)), did)


def _review(path: Path, kind: str, note: str) -> dict:
    pages = accounts.all_(True)
    transcript = ""
    if kind == "video" and voice.can_transcribe():
        audio = media_tools.extract_audio(path)
        if audio:
            try:
                transcript = voice.transcribe(audio)
            except Exception:
                pass
    if ai.available() and pages:
        try:
            frames = media_tools.frames(path) if kind == "video" else [path]
            dur = media_tools.duration(path) if kind == "video" else 0
            return ai.review_for_pages(pages, frames, transcript, note, dur, references.recent())
        except Exception as e:
            log.error("Разбор не удался: %s", e)
    return {"transcript": transcript}


def new_draft(chat_id: int, msg_id: int, f: dict, kind: str, note: str, author: str) -> None:
    try:
        path = _download(f["file_id"], f.get("file_size", 0), ".mp4" if kind == "video" else ".jpg")
        status_id = send(chat_id, "👀 Смотрю видео: разбираю, сравниваю с референсами, подбираю страницы…",
                         reply_to=msg_id)
        review = _review(path, kind, note)
        pages = accounts.all_(True)
        fits = sorted(((p.get("fit") or 0, p.get("id")) for p in review.get("pages", [])), reverse=True)
        sel = [i for fit, i in fits if fit >= 6] or [i for _, i in fits[:1]] or [p["id"] for p in pages[:1]]
        did = db.execute("INSERT INTO drafts(media_file, kind, note, author, review, selected) VALUES(?,?,?,?,?,?)",
                         (path.name, kind, note, author, json.dumps(review, ensure_ascii=False),
                          ",".join(str(i) for i in sel)))
        _remember_msg(chat_id, msg_id, did)
        _remember_msg(chat_id, status_id, did)
        if chat_id not in settings.admin_ids():
            score = f" Оценка {review['score']}/10." if review.get("score") else ""
            send(chat_id, f"✅ Разобрано (#{did}).{score} Отправил хозяину на одобрение.", reply_to=msg_id)
        ask_approval(did)
    except Exception as e:
        send(chat_id, f"⚠️ {e}", reply_to=msg_id)


def make_stories(chat_id: int, src: Path, note: str = "", msg_id: int | None = None, count: int = 3) -> None:
    send(chat_id, f"✂️ Нарезаю сторис из исходника (до {count} шт.)…", reply_to=msg_id)
    try:
        stories = story_maker.make(src, note, count)
    except Exception as e:
        send(chat_id, f"⚠️ Не получилось нарезать: {e}", reply_to=msg_id)
        return
    if not stories:
        send(chat_id, "⚠️ Не нашёл подходящих моментов для сторис.", reply_to=msg_id)
        return
    for st in stories:
        review = {"story": True, "story_text": st["text"], "pages": [{"id": i, "fit": 8} for i in st["page_ids"]]}
        did = db.execute("INSERT INTO drafts(media_file, kind, note, review, selected) VALUES(?,?,?,?,?)",
                         (st["file"], "video", st["text"] or note, json.dumps(review, ensure_ascii=False),
                          ",".join(map(str, st["page_ids"]))))
        ask_approval(did)
    if chat_id not in settings.admin_ids():
        send(chat_id, f"✅ Нарезал {len(stories)} сторис, отправил хозяину.", reply_to=msg_id)


def stories_from_drafts(chat_id: int, ids: list[int]) -> None:
    for did in ids:
        d = _draft(did)
        if d and d["kind"] == "video" and not d["review"].get("story"):
            make_stories(chat_id, settings.MEDIA_DIR / d["media_file"], d["note"])


def stories_from_file(chat_id: int, msg_id: int, f: dict, note: str) -> None:
    try:
        path = _download(f["file_id"], f.get("file_size", 0), ".mp4")
        make_stories(chat_id, path, note, msg_id)
    except Exception as e:
        send(chat_id, f"⚠️ {e}", reply_to=msg_id)


def schedule_draft(d: dict, media_type: str, page_ids: list[int] | None = None, start=None, end=None,
                   step=None, day=None, now: bool = False) -> str:
    """Создаёт посты для выбранных страниц. Возвращает текст-отчёт."""
    ids = page_ids or d["sel"]
    if not ids:
        return "Не выбрана ни одна страница — отметьте галочками."
    if not media_type.startswith("STOR") and d["kind"] != "video":
        media_type = "IMAGE"
    lines = []
    for acc_id in ids:
        acc = accounts.get(acc_id)
        if not acc:
            continue
        when = datetime.now(timezone.utc) if now else content.next_free_slot(acc, media_type, start, end, step, day)
        caption = "" if media_type.startswith("STOR") else _caption_for(d, acc)
        pid = db.execute("INSERT INTO posts(account_id, draft_id, media_file, media_type, caption, publish_at, "
                         "status, source) VALUES(?,?,?,?,?,?, 'scheduled', 'telegram')",
                         (acc["id"], d["id"], d["media_file"], media_type, caption, when.isoformat()))
        if now:
            post = db.one("SELECT * FROM posts WHERE id=?", (pid,))
            threading.Thread(target=publisher.publish_post, args=[post]).start()
        lines.append(f"• {acc['name']} — {'сейчас' if now else _fmt(when)}")
    db.execute("UPDATE drafts SET status='approved' WHERE id=?", (d["id"],))
    kind = {"STORIES": "📱 Сторис", "STORY_LINK": "🔗 Сторис со ссылкой"}.get(media_type, "✅ Лента")
    return f"{kind} (#{d['id']}):\n" + "\n".join(lines)


# ---------- Разбор просьб текстом ----------
def parse_request(text: str) -> dict:
    t = text.lower()
    req = {"action": "other", "pages": [], "from": None, "to": None, "every_min": None, "day": None}
    if re.search(r"окно|расписан|по умолчанию|всегда", t):
        req["action"] = "window"
    elif re.search(r"не выкладыв|отмен|не надо|удали", t):
        req["action"] = "reject"
    elif re.search(r"сторис|stories|истори", t):
        req["action"] = "story"
    elif re.search(r"выкла|выло|в ленту|\bпост|рилс|reels|опублик|запост", t):
        req["action"] = "feed"
    m = re.search(r"(?:с|from)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:до|по|-|–)\s*(\d{1,2})(?:[:.](\d{2}))?", t) or \
        re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*[-–]\s*(\d{1,2})(?:[:.](\d{2}))?", t)
    if m:
        req["from"] = f"{int(m.group(1)):02d}:{m.group(2) or '00'}"
        req["to"] = f"{int(m.group(3)):02d}:{m.group(4) or '00'}"
    if re.search(r"каждый час|ежечасно", t):
        req["every_min"] = 60
    m = re.search(r"кажд\w*\s+(\d+)\s*мин", t)
    if m:
        req["every_min"] = int(m.group(1))
    m = re.search(r"кажд\w*\s+(\d+)\s*час", t)
    if m:
        req["every_min"] = int(m.group(1)) * 60
    if "послезавтра" in t:
        req["day"] = "after"
    elif "завтра" in t:
        req["day"] = "tomorrow"
    if re.search(r"\bна\s+все\b|всех стран|все страниц|везде", t):
        req["pages"] = ["all"]
    else:
        words = set(re.findall(r"[\w.]+", t))
        for a in accounts.all_(True):
            n = a["name"].lower().lstrip("@")
            if n in t or n.replace(".", "") in t.replace(".", "").replace(" ", "") or n.split(".")[0] in words:
                req["pages"].append(a["name"])
    if req["action"] == "other" and ai.available():
        try:
            got = ai.parse_request(text, [a["name"] for a in accounts.all_(True)])
            req.update({k: v for k, v in got.items() if v})
        except Exception:
            pass
    return req


def _page_ids(req: dict, d: dict | None) -> list[int]:
    if "all" in req["pages"]:
        return [a["id"] for a in accounts.all_(True)]
    ids = [a["id"] for a in (accounts.find(n) for n in req["pages"]) if a]
    return ids or (d["sel"] if d else [])


def _day(v):
    today = datetime.now(_tz()).date()
    if v == "tomorrow":
        return today + timedelta(days=1)
    if v == "after":
        return today + timedelta(days=2)
    try:
        return datetime.fromisoformat(v).date() if v and v != "today" else None
    except Exception:
        return None


def handle_request(chat_id: int, text: str, did: int | None, msg_id: int | None = None) -> bool:
    """True — если это была просьба и мы её обработали"""
    t = text.lower()
    if re.search(r"нарежь|сдела\w*\s+(\d+\s+|несколько\s+)?(стор|истор)|из исходник", t):
        if re.search(r"из всех|все видео|весь материал|всего материала|всех видео", t):
            ids = [d["id"] for d in db.rows("SELECT id FROM drafts WHERE status IN ('pending','approved') AND "
                                            "review NOT LIKE '%\"story\": true%' ORDER BY id DESC LIMIT 20")]
            if not ids:
                send(chat_id, "Нет видео, из которых нарезать. Пришлите исходники мне или в чат «📦 Исходники».",
                     reply_to=msg_id)
                return True
            send(chat_id, f"✂️ Беру {len(ids)} видео, нарежу сторис из каждого…", reply_to=msg_id)
            threading.Thread(target=stories_from_drafts, args=(chat_id, ids)).start()
            return True
        if not did:
            last = db.one("SELECT id FROM drafts WHERE review NOT LIKE '%\"story\": true%' ORDER BY id DESC LIMIT 1")
            did = last["id"] if last else None
        if not did:
            send(chat_id, "Пришлите исходное видео с подписью «сторис» или ответьте «нарежь сторис» на видео.",
                 reply_to=msg_id)
            return True
        threading.Thread(target=stories_from_drafts, args=(chat_id, [did])).start()
        return True
    req = parse_request(text)
    if req["action"] not in ("story", "feed", "window", "reject"):
        return False
    if req["action"] == "window":
        ids = _page_ids(req, None)
        if not ids or not req["from"]:
            send(chat_id, "Напишите так: «окно для perm.men с 9 до 22 каждый час»", reply_to=msg_id)
            return True
        for i in ids:
            vals = {"id": i, "window_start": req["from"], "window_end": req["to"]}
            if req["every_min"]:
                vals["interval_min"] = req["every_min"]
            accounts.save(vals)
        names = ", ".join(accounts.get(i)["name"] for i in ids)
        step = f", каждые {req['every_min']} мин" if req["every_min"] else ""
        send(chat_id, f"⏰ Окно для {names}: с {req['from']} до {req['to']}{step}", reply_to=msg_id)
        return True
    if not did:
        last = db.one("SELECT id FROM drafts WHERE status='pending' ORDER BY id DESC LIMIT 1")
        did = last["id"] if last else None
    d = _draft(did)
    if not d:
        send(chat_id, "Не понял, к какому видео это. Ответьте на сообщение с видео.", reply_to=msg_id)
        return True
    if req["action"] == "reject":
        db.execute("UPDATE drafts SET status='rejected' WHERE id=?", (d["id"],))
        send(chat_id, f"❌ #{d['id']} не выкладываем", reply_to=msg_id)
        return True
    mtype = "STORIES" if req["action"] == "story" else content.load().get("default_media_type", "REELS")
    send(chat_id, schedule_draft(d, mtype, _page_ids(req, d), req["from"], req["to"], req["every_min"],
                                 _day(req["day"])), reply_to=msg_id)
    return True


# ---------- Кнопки ----------
def handle_callback(cb: dict) -> None:
    chat_id, msg_id = cb["message"]["chat"]["id"], cb["message"]["message_id"]
    data = cb.get("data", "")
    try:
        _api("answerCallbackQuery", json={"callback_query_id": cb["id"]})
    except Exception:
        pass
    if data.startswith("ads:"):
        pages = ads_report.get()["pages"]
        i = int(data[4:]) if data[4:].isdigit() else -1
        send_long(chat_id, ads_report.page_text(pages[i]) if 0 <= i < len(pages) else "Страница не найдена")
        return
    if data.startswith("vclip:"):
        src = PENDING_CLIP.pop(cb["from"]["id"], None)
        if not src:
            send(chat_id, "Пришлите голосовое ещё раз.")
            return
        key = data[6:]
        voice.set_clip(key, src)
        send(chat_id, f"🎤 Сохранил! Теперь на «{_clip_title(key)}» бот будет отвечать вашим голосом "
                      "(если клиент прислал голосовое или включено «Всегда голосом»).")
        return
    if data.startswith("role:"):
        role = data.split(":")[1]
        set_chat_role(chat_id, role, cb["message"]["chat"].get("title", ""))
        send(chat_id, {"videos": "✅ Это чат с готовыми видео: каждое видео разберу и отправлю хозяину на одобрение.",
                       "refs": "✅ Это чат референсов: всё, что сюда кидают, разберу и запомню.",
                       "sources": "✅ Это чат исходников: из каждого видео нарежу несколько сторис и пришлю хозяину."}[role])
        return
    parts = data.split(":")
    d = _draft(int(parts[1])) if len(parts) > 1 and parts[1].isdigit() else None
    if not d:
        send(chat_id, "Видео не найдено")
        return
    action = parts[0]
    if d["status"] != "pending" and action != "tg":
        send(chat_id, f"#{d['id']} уже обработано")
        return
    if action == "tg":
        aid = int(parts[2])
        sel = [i for i in d["sel"] if i != aid] if aid in d["sel"] else d["sel"] + [aid]
        db.execute("UPDATE drafts SET selected=? WHERE id=?", (",".join(map(str, sel)), d["id"]))
        edit_buttons(chat_id, msg_id, _buttons(_draft(d["id"])))
    elif action in ("feed", "story", "now"):
        mtype = "STORIES" if action == "story" else content.load().get("default_media_type", "REELS")
        send(chat_id, schedule_draft(d, mtype, now=(action == "now")))
    elif action == "slink":
        send(chat_id, schedule_draft(d, "STORY_LINK") + "\n\nВ это время пришлю вам видео и ссылку — выложите сторис "
                      "со стикером «Ссылка» из приложения Instagram.")
    elif action == "edit":
        WAITING_CAPTION[cb["from"]["id"]] = d["id"]
        send(chat_id, "✏️ Пришлите новую подпись одним сообщением.")
    elif action == "rej":
        db.execute("UPDATE drafts SET status='rejected' WHERE id=?", (d["id"],))
        send(chat_id, f"❌ #{d['id']} не выкладываем")


# ---------- Команды ----------
def handle_command(chat_id: int, text: str) -> None:
    cmd = text.split()[0].split("@")[0].lower()
    if cmd in ("/start", "/help"):
        send(chat_id, HELP)
    elif cmd in ("/ads", "/реклама"):
        ads_menu(chat_id)
    elif cmd == "/bookings":
        send(chat_id, booking.report_text())
    elif cmd == "/groups":
        send(chat_id, chats_text())
    elif cmd == "/queue":
        send(chat_id, queue_text())
    elif cmd == "/pages":
        pages = accounts.all_()
        send(chat_id, ("📄 Страницы:\n" + "\n".join(
            f"• {a['name']} {'✅' if a['token'] else '⚪️ не подключена'} — окно {a['window_start']}–"
            f"{a['window_end']}, шаг {a['interval_min']} мин" for a in pages))
             if pages else "Страниц пока нет — добавьте в панели (⚙︎).")
    elif cmd == "/plan":
        posts = db.rows("SELECT p.*, a.name FROM posts p LEFT JOIN accounts a ON a.id=p.account_id "
                        "WHERE p.status IN ('scheduled','publishing') ORDER BY p.publish_at LIMIT 40")
        send(chat_id, ("🗓 План:\n" + "\n".join(
            f"• {_fmt(p['publish_at'])} {p['name'] or ''} {'📱' if p['media_type'] == 'STORIES' else '🎬'} "
            f"{(p['caption'] or '')[:40]}" for p in posts)) if posts else "План пуст 🎬")
    elif cmd == "/report":
        threading.Thread(target=lambda: (analytics.sync(), send(chat_id, analytics.report_text(1)))).start()
    elif cmd == "/week":
        threading.Thread(target=lambda: (analytics.sync(), send(chat_id, analytics.report_text(7)))).start()
    elif cmd == "/ideas":
        send(chat_id, "💡 Думаю над идеями…")
        threading.Thread(target=lambda: send(chat_id, "💡 Что снимать дальше:\n\n" + analytics.advice())).start()


def _clip_title(key: str) -> str:
    from . import dm
    if key.startswith("rule:"):
        rules = dm.load_rules().get("rules", [])
        i = int(key[5:])
        return (", ".join(rules[i].get("keywords", [])[:2]) if i < len(rules) else key)
    return {"default": "Общий ответ", "booked": "Подтверждение записи"}.get(key, key)


def ask_clip_target(chat_id: int, user_id: int, f: dict) -> None:
    from . import dm
    try:
        info = _api("getFile", json={"file_id": f["file_id"]})
        url = f"https://api.telegram.org/file/bot{settings.get('TELEGRAM_BOT_TOKEN')}/{info['file_path']}"
        path = Path(tempfile.mkdtemp()) / "clip.ogg"
        path.write_bytes(httpx.get(url, timeout=120).content)
    except Exception as e:
        send(chat_id, f"⚠️ {e}")
        return
    PENDING_CLIP[user_id] = path
    rules = dm.load_rules().get("rules", [])
    rows = [[{"text": f"🗣 {_clip_title(f'rule:{i}')}", "callback_data": f"vclip:rule:{i}"}] for i in range(len(rules))]
    rows += [[{"text": "🗣 Общий ответ", "callback_data": "vclip:default"}],
             [{"text": "🗣 Подтверждение записи", "callback_data": "vclip:booked"}]]
    send(chat_id, "🎤 На какой вопрос клиентов отвечать этим голосовым?", rows)


def handle_ref(chat_id: int, msg_id: int, f: dict | None, text: str) -> None:
    try:
        if f:
            path = _download(f["file_id"], f.get("file_size", 0), ".mp4")
            send(chat_id, "🔎 Разбираю референс…", reply_to=msg_id)
            note = re.sub(r"^(референс|реф|ref)[:\s]*", "", text, flags=re.I)
            analysis = references.analyze_video(path, note)
            path.unlink(missing_ok=True)
        else:
            url = URL_RE.search(text).group(0)
            send(chat_id, "🔎 Разбираю по ссылке. Видео по ссылке скачать нельзя — "
                          "для точного разбора лучше пришлите сам файл.", reply_to=msg_id)
            analysis = references.analyze_link(url, URL_RE.sub("", text).strip())
        send(chat_id, "🔎 Разбор:\n\n" + analysis, reply_to=msg_id)
    except Exception as e:
        send(chat_id, f"⚠️ {e}", reply_to=msg_id)


# ---------- Входящие ----------
def _video_of(m: dict) -> tuple[dict | None, str]:
    if m.get("video"):
        return m["video"], "video"
    if (m.get("document") or {}).get("mime_type", "").startswith("video"):
        return m["document"], "video"
    if m.get("photo"):
        return m["photo"][-1], "photo"
    return None, ""


def handle_update(u: dict) -> None:
    admins = settings.admin_ids()
    if "callback_query" in u:
        cb = u["callback_query"]
        if cb["from"]["id"] in admins:
            handle_callback(cb)
        return
    if "my_chat_member" in u:  # бота добавили в чат
        ev = u["my_chat_member"]
        if ev["new_chat_member"]["status"] in ("member", "administrator") and ev["from"]["id"] in admins:
            ask_chat_role(ev["chat"]["id"])
        return
    m = u.get("message") or {}
    if not m or "from" not in m:
        return
    chat_id, user_id, msg_id = m["chat"]["id"], m["from"]["id"], m.get("message_id")
    is_group = m["chat"].get("type") in ("group", "supergroup")
    text = m.get("text") or m.get("caption") or ""
    is_admin = user_id in admins
    f, kind = _video_of(m)
    reply_did = None
    if m.get("reply_to_message"):
        row = db.one("SELECT draft_id FROM draft_msgs WHERE chat_id=? AND message_id=?",
                     (chat_id, m["reply_to_message"]["message_id"]))
        reply_did = row["draft_id"] if row else None

    if is_group:
        role = chats().get(str(chat_id))
        if text.startswith("/start") and is_admin:
            ask_chat_role(chat_id)
            return
        if not role:
            return
        if text.startswith("/"):
            handle_command(chat_id, text)
            return
        if role == "sources":
            if f and kind == "video":
                threading.Thread(target=stories_from_file, args=(chat_id, msg_id, f, text)).start()
            return
        if role == "refs":
            if (f and kind == "video") or URL_RE.search(text):
                threading.Thread(target=handle_ref,
                                 args=(chat_id, msg_id, f if kind == "video" else None, text)).start()
            return
        if f:  # чат с готовыми видео
            if text.lower().startswith(("реф", "ref")) and kind == "video":
                threading.Thread(target=handle_ref, args=(chat_id, msg_id, f, text)).start()
            else:
                author = m["from"].get("first_name", "")
                threading.Thread(target=new_draft, args=(chat_id, msg_id, f, kind, text, author)).start()
        elif is_admin and text:
            handle_request(chat_id, text, reply_did, msg_id)
        return

    # личка
    if not admins and text.startswith("/start"):  # первый, кто написал /start, становится хозяином
        settings.set_many({"TELEGRAM_ADMIN_IDS": str(user_id)})
        is_admin = True
    if not is_admin:
        send(chat_id, f"Нет доступа. Ваш ID: {user_id} — добавьте его в настройках панели.")
        return
    if m.get("voice") or m.get("audio"):  # хозяин записал своё голосовое для ответов клиентам
        ask_clip_target(chat_id, user_id, m.get("voice") or m.get("audio"))
        return
    if user_id in WAITING_CAPTION and m.get("text") and not text.startswith("/"):
        did = WAITING_CAPTION.pop(user_id)
        d = _draft(did)
        d["review"]["caption_override"] = text
        db.execute("UPDATE drafts SET review=? WHERE id=?", (json.dumps(d["review"], ensure_ascii=False), did))
        ask_approval(did, "✏️ Подпись обновлена.")
        return
    if f:
        if text.lower().startswith(("реф", "ref")) and kind == "video":
            threading.Thread(target=handle_ref, args=(chat_id, msg_id, f, text)).start()
        elif kind == "video" and re.search(r"сторис|исходник|нарежь", text.lower()):
            threading.Thread(target=stories_from_file, args=(chat_id, msg_id, f, text)).start()
        else:
            threading.Thread(target=new_draft, args=(chat_id, msg_id, f, kind, text, "")).start()
    elif text.startswith("/"):
        handle_command(chat_id, text)
    elif URL_RE.search(text):
        threading.Thread(target=handle_ref, args=(chat_id, msg_id, None, text)).start()
    elif text and not handle_request(chat_id, text, reply_did, msg_id):
        answer_question(chat_id, text)


def answer_question(chat_id: int, text: str) -> None:
    """Обычные вопросы хозяина: про группы, очередь видео, план и т.п."""
    t = text.lower()
    if re.search(r"групп|чат", t):
        send(chat_id, chats_text())
    elif re.search(r"видео|выгруз|очеред|ждут|одобр|разбер", t):
        send(chat_id, queue_text())
    elif re.search(r"план|расписан|когда выйд", t):
        handle_command(chat_id, "/plan")
    elif re.search(r"страниц|аккаунт|профил", t):
        handle_command(chat_id, "/pages")
    elif re.search(r"реклам|объявлен|таргет", t):
        page = next((p for p in ads_report.get()["pages"]
                     if p.lower().split(".")[0].split("_")[0] in t.replace(" ", "")), None)
        if page:
            send_long(chat_id, ads_report.page_text(page))
        else:
            ads_menu(chat_id)
    elif re.search(r"запис|клиент", t):
        acc = next((a for a in accounts.all_() if a["name"].lower().split(".")[0] in t.replace(" ", "")
                    or a["name"].lower().replace(".", " ") in t or a["name"].lower() in t), None)
        send(chat_id, booking.report_text(acc["id"] if acc else None))
    elif re.search(r"отчёт|отчет|статист|аналитик", t):
        handle_command(chat_id, "/report")
    elif re.search(r"иде|что снимать", t):
        handle_command(chat_id, "/ideas")
    else:
        send(chat_id, "Я понимаю: «сколько записей с perm.men», «в каких ты группах», «какие видео ждут», «план», «страницы», «отчёт», "
                      "«идеи», а также просьбы вроде «сторис на perm.men с 18 до 20». /help — подсказка.")


def _on_publish(post: dict, acc: dict | None, ok: bool, err: str) -> None:
    name = acc["name"] if acc else ""
    kind = "Сторис" if post["media_type"] == "STORIES" else "Пост"
    notify_admins(f"✅ {kind} вышел на {name}" if ok else f"⚠️ {kind} на {name} не вышел: {err}")


def _on_booked(acc: dict, b: dict) -> None:
    when = _fmt(b["start_at"])
    how = "🎤 голосом" if b["via_voice"] else "💬 текстом"
    notify_admins(f"📅 Новая запись на {acc['name']}\n👤 {b['client_name']} {b['phone']}\n💇 {b['service']} — {when}\n"
                  f"📍 Откуда: {attribution.label(b)} ({how})" + (f"\n{b['source_url']}" if b["source_url"] else ""))


def _on_manual(post: dict, acc: dict | None) -> None:
    manager = (acc or {}).get("manager_tg", "").lstrip("@")
    link = f"https://t.me/{manager}" if manager else "(впишите @менеджера в настройках страницы)"
    for cid in settings.admin_ids():
        send_video(cid, settings.MEDIA_DIR / post["media_file"],
                   f"🔗 Пора выложить сторис на {(acc or {}).get('name', '')}!\n1) Сохраните видео\n"
                   f"2) Instagram → Сторис → стикер «Ссылка»\n3) Вставьте: {link}")


def run_forever() -> None:
    publisher.on_result = _on_publish
    publisher.on_manual = _on_manual
    booking.on_booked = _on_booked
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
