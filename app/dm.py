"""Автоответы в директ"""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from . import ai, db, instagram, settings

log = logging.getLogger("dm")
REPLIES_FILE = settings.CONFIG_DIR / "replies.json"


def load_rules() -> dict:
    return json.loads(REPLIES_FILE.read_text(encoding="utf-8"))


def save_rules(data: dict) -> None:
    REPLIES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def signature_ok(body: bytes, header: str | None) -> bool:
    if not settings.APP_SECRET:
        return True  # проверка выключена, пока не задан APP_SECRET
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(settings.APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def _recently_answered(sender: str, hours: int) -> bool:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    return bool(db.rows("SELECT 1 FROM messages WHERE sender_id=? AND source='default' "
                        "AND created_at>=? LIMIT 1", (sender, since)))


def choose_reply(sender: str, text: str) -> tuple[str, str]:
    cfg = load_rules()
    if not cfg.get("enabled", True):
        return "", "skipped"
    low = text.lower()
    for rule in cfg.get("rules", []):
        if any(k.lower() in low for k in rule.get("keywords", [])):
            return rule["reply"], "rule"
    if cfg.get("ai_enabled") and ai.available():
        try:
            return ai.dm_reply(cfg.get("ai_instructions", ""), text), "ai"
        except Exception as e:
            log.error("ИИ не ответил: %s", e)
    if _recently_answered(sender, cfg.get("default_cooldown_hours", 12)):
        return "", "skipped"
    return cfg.get("default_reply", ""), "default"


def handle_webhook(payload: dict) -> None:
    for entry in payload.get("entry", []):
        for event in entry.get("messaging", []):
            msg = event.get("message") or {}
            if msg.get("is_echo") or not msg.get("text"):
                continue
            sender = event["sender"]["id"]
            if sender == settings.IG_USER_ID:
                continue
            reply, source = choose_reply(sender, msg["text"])
            if reply:
                try:
                    instagram.send_message(sender, reply)
                except Exception as e:
                    source, reply = "error", f"Ошибка отправки: {e}"
            db.execute("INSERT INTO messages(sender_id, text, reply, source) VALUES(?,?,?,?)",
                       (sender, msg["text"], reply, source))
