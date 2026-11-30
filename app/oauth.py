"""Подключение страницы Instagram кнопкой (вход через Instagram) — без ручного копирования токенов"""
import secrets
import time
import httpx
from . import accounts, db, settings

SCOPES = ("instagram_business_basic,instagram_business_content_publish,"
          "instagram_business_manage_messages,instagram_business_manage_comments")
_states: dict[str, tuple[int, float]] = {}  # state -> (account_id, время)


def redirect_uri() -> str:
    return f"{settings.get('PUBLIC_BASE_URL')}/oauth/instagram/callback"


def ready() -> bool:
    return bool(settings.get("INSTAGRAM_APP_ID") and settings.get("APP_SECRET"))


def start_url(account_id: int) -> str:
    state = secrets.token_urlsafe(24)
    _states[state] = (account_id, time.time())
    return ("https://www.instagram.com/oauth/authorize?enable_fb_login=0&force_authentication=1"
            f"&client_id={settings.get('INSTAGRAM_APP_ID')}&redirect_uri={redirect_uri()}"
            f"&response_type=code&scope={SCOPES}&state={state}")


def finish(code: str, state: str) -> dict:
    acc_id, t = _states.pop(state, (None, 0))
    if not acc_id or time.time() - t > 900:
        raise ValueError("Ссылка устарела — нажмите «Подключить» ещё раз")
    r = httpx.post("https://api.instagram.com/oauth/access_token", timeout=30, data={
        "client_id": settings.get("INSTAGRAM_APP_ID"), "client_secret": settings.get("APP_SECRET"),
        "grant_type": "authorization_code", "redirect_uri": redirect_uri(), "code": code.split("#")[0]})
    short = r.json()
    if "access_token" not in short:
        raise ValueError(short.get("error_message") or str(short))
    r = httpx.get("https://graph.instagram.com/access_token", timeout=30, params={
        "grant_type": "ig_exchange_token", "client_secret": settings.get("APP_SECRET"),
        "access_token": short["access_token"]})
    token = r.json().get("access_token") or short["access_token"]
    base = f"https://graph.instagram.com/{settings.get('GRAPH_VERSION')}"
    me = httpx.get(f"{base}/me", params={"fields": "user_id,username", "access_token": token}, timeout=30).json()
    ig_id = str(me.get("user_id") or short.get("user_id"))
    acc = accounts.get(acc_id)
    vals = {"id": acc_id, "ig_user_id": ig_id, "token": token}
    if not (acc or {}).get("name"):
        vals["name"] = me.get("username", "")
    accounts.save(vals)
    # подписываем страницу на вебхуки: сообщения и комментарии
    try:
        httpx.post(f"{base}/{ig_id}/subscribed_apps", timeout=30,
                   params={"subscribed_fields": "messages,comments,messaging_referral", "access_token": token})
    except Exception:
        pass
    return {"username": me.get("username", ""), "ig_user_id": ig_id}
