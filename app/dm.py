"""Автоответы в директ: текст и голосовые"""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from . import accounts, ai, attribution, booking, booking_flow, db, instagram, prices, settings, voice

log = logging.getLogger("dm")
REPLIES_FILE = settings.CONFIG_DIR / "replies.json"


def load_rules() -> dict:
    data = json.loads(REPLIES_FILE.read_text(encoding="utf-8"))
    data.setdefault("voice_mode", "mirror")
    return data


def save_rules(data: dict) -> None:
    REPLIES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def signature_ok(body: bytes, header: str | None) -> bool:
    secret = settings.get("APP_SECRET")
    if not secret:
        return True  # проверка выключена, пока не задан APP_SECRET
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def _recently_answered(sender: str, hours: int) -> bool:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    return bool(db.rows("SELECT 1 FROM messages WHERE sender_id=? AND source='default' "
                        "AND created_at>=? LIMIT 1", (sender, since)))


def choose_reply(sender: str, text: str, is_voice: bool = False, acc: dict | None = None) -> tuple[str, str]:
    reply, source, _ = choose_reply_key(sender, text, is_voice, acc)
    return reply, source


def choose_reply_key(sender: str, text: str, is_voice: bool = False, acc: dict | None = None) -> tuple[str, str, str]:
    """(ответ, откуда ответ, ключ для записанного голосового)"""
    cfg = load_rules()
    if not cfg.get("enabled", True):
        return "", "skipped", ""
    low = text.lower()
    for i, rule in enumerate(cfg.get("rules", [])):
        if rule.get("greeting") and len(low) > 40:  # приветствие — только на короткие «здравствуйте»
            continue
        if any(k.lower() in low for k in rule.get("keywords", []) if k):
            return rule["reply"], "rule", f"rule:{i}"
    if cfg.get("ai_enabled") and ai.available() and text:
        try:
            instr = cfg.get("ai_instructions", "")
            if acc:
                instr += f"\nТы отвечаешь от имени страницы «{acc['name']}» ({acc.get('topic') or ''})."
            return ai.dm_reply(instr, text, voice=is_voice), "ai", ""
        except Exception as e:
            log.error("ИИ не ответил: %s", e)
    if _recently_answered(sender, cfg.get("default_cooldown_hours", 12)):
        return "", "skipped", ""
    return cfg.get("default_reply", ""), "default", "default"


def want_voice_reply(client_sent_voice: bool) -> bool:
    mode = load_rules().get("voice_mode", "mirror")  # off | mirror | always
    return (voice.can_speak() or bool(voice.clips())) and (mode == "always" or (mode == "mirror" and client_sent_voice))


def _audio_url(msg: dict) -> str:
    for att in msg.get("attachments", []) or []:
        if att.get("type") == "audio":
            return (att.get("payload") or {}).get("url", "")
    return ""


def handle_event(event: dict, entry_id: str = "") -> None:
    msg = event.get("message") or {}
    if msg.get("is_echo"):
        return
    sender = (event.get("sender") or {}).get("id")
    recipient = (event.get("recipient") or {}).get("id") or entry_id
    acc = accounts.by_ig(recipient) or accounts.by_ig(entry_id) or accounts.default()
    if not sender or not acc or sender == acc.get("ig_user_id"):
        return
    src = attribution.detect(event)
    if src:
        attribution.remember(acc["id"], sender, src)
    text, is_voice = msg.get("text", ""), False
    audio = _audio_url(msg)
    if audio:
        is_voice = True
        if voice.can_transcribe():
            try:
                text = voice.transcribe(voice.download(audio, ".mp4"))
            except Exception as e:
                log.error("Не распознал голосовое: %s", e)
    if not text and not is_voice:
        return

    cfg = load_rules()
    payload = (msg.get("quick_reply") or {}).get("payload", "")
    quick, key = [], ""
    if not cfg.get("enabled", True):
        reply, source = "", "skipped"
    elif cfg.get("booking_agent") and ai.available() and text:  # ИИ-администратор (платно, по желанию)
        try:
            reply, source = booking.agent_reply(acc, sender, text, cfg.get("ai_instructions", ""), is_voice), "ai"
        except Exception as e:
            log.error("ИИ-администратор не ответил: %s", e)
            reply, source, key = choose_reply_key(sender, text, is_voice, acc)
    elif acc.get("booking_enabled", 1) and (booking_flow.active(acc, sender) or booking_flow.wants(text, payload)):
        reply, quick = booking_flow.handle(acc, sender, text, payload, is_voice)  # запись по сценарию (бесплатно)
        source, key = "booking", ("booked" if "Записали вас" in reply else "")
    elif text and prices.answer(acc, text)[0]:  # цены и услуги из прайса страницы (бесплатно)
        reply, quick = prices.answer(acc, text)
        source = "price"
    elif text:
        reply, source, key = choose_reply_key(sender, text, is_voice, acc)
    else:  # голосовое, которое не удалось распознать
        reply, source, key = cfg.get("default_reply", ""), "default", "default"

    voiced = False
    if reply:
        try:
            if want_voice_reply(is_voice):
                audio = voice.clip_url(key) if key else ""
                if not audio and not quick:
                    try:
                        audio = voice.speak(reply)
                    except Exception as e:
                        log.error("Не озвучил ответ: %s", e)
                if audio:
                    instagram.send_audio(acc, sender, audio)
                    voiced = True
            if not voiced or quick or source == "booking":  # кнопки и подтверждения записи всегда текстом
                instagram.send_message(acc, sender, reply, quick)
        except Exception as e:
            source, reply = "error", f"Ошибка отправки: {e}"
    db.execute("INSERT INTO messages(account_id, sender_id, text, reply, source, voice, voice_reply) "
               "VALUES(?,?,?,?,?,?,?)",
               (acc["id"], sender, text or "🎤 (голосовое)", reply, source, int(is_voice), int(voiced)))


def handle_comment(entry_id: str, value: dict) -> None:
    """Комментарий с кодовым словом → личное сообщение человеку + запоминаем публикацию как источник"""
    acc = accounts.by_ig(entry_id) or accounts.default()
    frm = value.get("from") or {}
    if not acc or not frm.get("id") or frm.get("id") == acc.get("ig_user_id"):
        return
    cfg = load_rules()
    words = [w.lower() for w in cfg.get("comment_keywords", []) if w]
    text = (value.get("text") or "").lower()
    media = value.get("media") or {}
    if not words or not any(w in text for w in words):
        return
    attribution.remember(acc["id"], frm["id"], {"kind": "comment", "media_id": str(media.get("id", "")),
                                                "url": "", "ad_id": str(media.get("ad_id", "")),
                                                "title": media.get("ad_title", "")}, frm.get("username", ""))
    reply = cfg.get("comment_dm_text") or "Здравствуйте! Подскажите, на какую услугу и день хотите записаться?"
    try:
        instagram.private_reply(acc, value.get("id") or value.get("comment_id"), reply)
        db.execute("INSERT INTO messages(account_id, sender_id, text, reply, source) VALUES(?,?,?,?,?)",
                   (acc["id"], frm["id"], f"💬 комментарий: {value.get('text', '')}", reply, "comment"))
    except Exception as e:
        log.error("Не ответил на комментарий: %s", e)


def handle_webhook(payload: dict) -> None:
    for entry in payload.get("entry", []):
        eid = str(entry.get("id", ""))
        for event in entry.get("messaging", []):
            try:
                handle_event(event, eid)
            except Exception as e:
                log.error("Ошибка обработки сообщения: %s", e)
        changes = entry.get("changes") or ([{"field": entry["field"], "value": entry.get("value", {})}]
                                           if entry.get("field") else [])
        for ch in changes:
            if ch.get("field") in ("messages", "messaging_postbacks", "messaging_referral"):
                try:
                    handle_event(ch.get("value") or {}, eid)
                except Exception as e:
                    log.error("Ошибка обработки сообщения: %s", e)
            elif ch.get("field") == "comments":
                try:
                    handle_comment(eid, ch.get("value") or {})
                except Exception as e:
                    log.error("Ошибка обработки комментария: %s", e)
