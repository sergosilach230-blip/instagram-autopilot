"""Автоответы в директ: текст и голосовые"""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from . import accounts, ai, db, instagram, settings, voice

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
    cfg = load_rules()
    if not cfg.get("enabled", True):
        return "", "skipped"
    low = text.lower()
    for rule in cfg.get("rules", []):
        if any(k.lower() in low for k in rule.get("keywords", []) if k):
            return rule["reply"], "rule"
    if cfg.get("ai_enabled") and ai.available() and text:
        try:
            instr = cfg.get("ai_instructions", "")
            if acc:
                instr += f"\nТы отвечаешь от имени страницы «{acc['name']}» ({acc.get('topic') or ''})."
            return ai.dm_reply(instr, text, voice=is_voice), "ai"
        except Exception as e:
            log.error("ИИ не ответил: %s", e)
    if _recently_answered(sender, cfg.get("default_cooldown_hours", 12)):
        return "", "skipped"
    return cfg.get("default_reply", ""), "default"


def want_voice_reply(client_sent_voice: bool) -> bool:
    mode = load_rules().get("voice_mode", "mirror")  # off | mirror | always
    return voice.can_speak() and (mode == "always" or (mode == "mirror" and client_sent_voice))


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

    reply, source = choose_reply(sender, text, is_voice, acc) if text else ("", "skipped")
    if is_voice and not text:  # голосовое без расшифровки
        reply, source = load_rules().get("default_reply", ""), "default"

    voiced = False
    if reply:
        try:
            if want_voice_reply(is_voice):
                try:
                    instagram.send_audio(acc, sender, voice.speak(reply))
                    voiced = True
                except Exception as e:
                    log.error("Не озвучил ответ, отправлю текстом: %s", e)
            if not voiced:
                instagram.send_message(acc, sender, reply)
        except Exception as e:
            source, reply = "error", f"Ошибка отправки: {e}"
    db.execute("INSERT INTO messages(account_id, sender_id, text, reply, source, voice, voice_reply) "
               "VALUES(?,?,?,?,?,?,?)",
               (acc["id"], sender, text or "🎤 (голосовое)", reply, source, int(is_voice), int(voiced)))


def handle_webhook(payload: dict) -> None:
    for entry in payload.get("entry", []):
        for event in entry.get("messaging", []):
            try:
                handle_event(event, str(entry.get("id", "")))
            except Exception as e:
                log.error("Ошибка обработки сообщения: %s", e)
