"""Подключение страниц Instagram кнопкой.
Новые приложения Meta (с конца 2026) работают через «единый вход» (Unified Login):
вход через Facebook с configuration id → бессрочный токен системного пользователя →
список профилей из /me/assigned_instagram_accounts. Старый «вход через Instagram» тоже поддержан."""
import json
import secrets
import time
from urllib.parse import urlencode
import httpx
from . import accounts, db, settings

IG_SCOPES = ("instagram_business_basic,instagram_business_content_publish,"
             "instagram_business_manage_messages,instagram_business_manage_comments")
_states: dict[str, tuple[int, float]] = {}  # state -> (account_id или 0, время)


def unified() -> bool:
    return (settings.get("META_LOGIN_MODE") or "unified") == "unified"


def redirect_uri() -> str:
    return f"{settings.get('PUBLIC_BASE_URL')}/oauth/instagram/callback"


def ready() -> bool:
    if unified():
        return bool(settings.get("META_APP_ID") and settings.get("META_CONFIG_ID") and settings.get("APP_SECRET"))
    return bool(settings.get("INSTAGRAM_APP_ID") and settings.get("APP_SECRET"))


def start_url(account_id: int = 0) -> str:
    state = secrets.token_urlsafe(24)
    _states[state] = (account_id, time.time())
    if unified():
        return "https://www.facebook.com/dialog/oauth?" + urlencode({
            "client_id": settings.get("META_APP_ID"), "config_id": settings.get("META_CONFIG_ID"),
            "display": "page", "override_default_response_type": "true", "response_type": "code",
            "redirect_uri": redirect_uri(), "state": state})
    return ("https://www.instagram.com/oauth/authorize?enable_fb_login=0&force_authentication=1"
            f"&client_id={settings.get('INSTAGRAM_APP_ID')}&redirect_uri={redirect_uri()}"
            f"&response_type=code&scope={IG_SCOPES}&state={state}")


def _norm(name: str) -> str:
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def _attach(ig_id: str, username: str, token: str, preferred_acc: int = 0) -> str:
    """Привязывает профиль к странице в панели: по нику, иначе к выбранной, иначе создаёт новую"""
    target = None
    for a in accounts.all_():
        if a["ig_user_id"] == ig_id or (_norm(a["name"]) and (_norm(a["name"]) in _norm(username)
                                                             or _norm(username) in _norm(a["name"]))):
            target = a
            break
    if not target and preferred_acc and not (accounts.get(preferred_acc) or {}).get("ig_user_id"):
        target = accounts.get(preferred_acc)
    vals = {"ig_user_id": ig_id, "token": token}
    if target:
        accounts.save({"id": target["id"], **vals})
    else:
        accounts.save({"name": username, "enabled": 1, **vals})
    return username


def _subscribe(base: str, ig_id: str, token: str) -> None:
    """Подписываем профиль на вебхуки: директ и комментарии"""
    for fields in ("messages,comments,messaging_referral,messaging_postbacks", "messages,comments"):
        try:
            r = httpx.post(f"{base}/{ig_id}/subscribed_apps", timeout=30,
                           params={"subscribed_fields": fields, "access_token": token})
            if r.status_code < 400:
                return
        except Exception:
            pass


def finish(code: str, state: str) -> list[str]:
    acc_id, t = _states.pop(state, (None, 0))
    if acc_id is None or time.time() - t > 900:
        raise ValueError("Ссылка устарела — нажмите «Подключить» ещё раз")
    code = code.split("#")[0]
    ver = settings.get("GRAPH_VERSION")
    if unified():
        base = f"https://graph.facebook.com/{ver}"
        r = httpx.get(f"{base}/oauth/access_token", timeout=30, params={
            "client_id": settings.get("META_APP_ID"), "client_secret": settings.get("APP_SECRET"),
            "redirect_uri": redirect_uri(), "code": code})
        data = r.json()
        token = data.get("access_token")
        if not token:
            raise ValueError((data.get("error") or {}).get("message") or str(data))
        r = httpx.get(f"{base}/me/assigned_instagram_accounts", timeout=30,
                      params={"fields": "id,username", "access_token": token, "limit": 100})
        found = r.json().get("data", [])
        if not found:
            raise ValueError("Meta не передала ни одного профиля Instagram — при входе отметьте нужные профили")
        names = []
        for ig in found:
            names.append(_attach(str(ig["id"]), ig.get("username", ""), token, acc_id))
            _subscribe(base, str(ig["id"]), token)
        return names
    # старый режим: вход через Instagram
    r = httpx.post("https://api.instagram.com/oauth/access_token", timeout=30, data={
        "client_id": settings.get("INSTAGRAM_APP_ID"), "client_secret": settings.get("APP_SECRET"),
        "grant_type": "authorization_code", "redirect_uri": redirect_uri(), "code": code})
    short = r.json()
    if "access_token" not in short:
        raise ValueError(short.get("error_message") or str(short))
    r = httpx.get("https://graph.instagram.com/access_token", timeout=30, params={
        "grant_type": "ig_exchange_token", "client_secret": settings.get("APP_SECRET"),
        "access_token": short["access_token"]})
    token = r.json().get("access_token") or short["access_token"]
    base = f"https://graph.instagram.com/{ver}"
    me = httpx.get(f"{base}/me", params={"fields": "user_id,username", "access_token": token}, timeout=30).json()
    ig_id = str(me.get("user_id") or short.get("user_id"))
    name = _attach(ig_id, me.get("username", ""), token, acc_id)
    _subscribe(base, ig_id, token)
    return [name]
