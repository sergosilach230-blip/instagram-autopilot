"""Работа с официальным Instagram API (Instagram API with Instagram Login)"""
import json
import time
import httpx
from . import settings


def _token() -> str:
    """Берёт обновлённый токен из data/token.json, если он есть"""
    try:
        return json.loads(settings.TOKEN_FILE.read_text())["access_token"]
    except Exception:
        return settings.IG_ACCESS_TOKEN


def _base() -> str:
    return f"https://graph.instagram.com/{settings.GRAPH_VERSION}"


def _check(r: httpx.Response) -> dict:
    data = r.json()
    if r.status_code >= 400 or "error" in data:
        raise RuntimeError(data.get("error", {}).get("message", r.text))
    return data


def create_container(media_type: str, media_url: str, caption: str) -> str:
    params = {"access_token": _token()}
    if media_type == "IMAGE":
        params.update(image_url=media_url, caption=caption)
    elif media_type == "REELS":
        params.update(media_type="REELS", video_url=media_url, caption=caption)
    elif media_type == "STORIES":
        key = "video_url" if media_url.lower().endswith((".mp4", ".mov")) else "image_url"
        params.update(media_type="STORIES", **{key: media_url})
    else:
        raise ValueError(f"Неизвестный тип: {media_type}")
    r = httpx.post(f"{_base()}/{settings.IG_USER_ID}/media", data=params, timeout=60)
    return _check(r)["id"]


def wait_until_ready(container_id: str, timeout_s: int = 600) -> None:
    """Видео обрабатывается в Instagram какое-то время — ждём статус FINISHED"""
    start = time.time()
    while time.time() - start < timeout_s:
        r = httpx.get(f"{_base()}/{container_id}",
                      params={"fields": "status_code", "access_token": _token()}, timeout=30)
        status = _check(r).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram не смог обработать файл: {status}")
        time.sleep(10)
    raise TimeoutError("Instagram слишком долго обрабатывает файл")


def publish(container_id: str) -> str:
    r = httpx.post(f"{_base()}/{settings.IG_USER_ID}/media_publish",
                   data={"creation_id": container_id, "access_token": _token()}, timeout=60)
    return _check(r)["id"]


def send_message(recipient_id: str, text: str) -> None:
    r = httpx.post(f"{_base()}/{settings.IG_USER_ID}/messages",
                   params={"access_token": _token()},
                   json={"recipient": {"id": recipient_id}, "message": {"text": text}},
                   timeout=30)
    _check(r)


def refresh_token() -> None:
    """Долгий токен живёт 60 дней — продлеваем его автоматически"""
    r = httpx.get("https://graph.instagram.com/refresh_access_token",
                  params={"grant_type": "ig_refresh_token", "access_token": _token()}, timeout=30)
    data = _check(r)
    settings.TOKEN_FILE.write_text(json.dumps({"access_token": data["access_token"],
                                               "refreshed_at": time.time()}))
