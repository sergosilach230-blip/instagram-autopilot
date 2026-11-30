"""Официальный Instagram API (Instagram API with Instagram Login)"""
import json
import time
import httpx
from . import settings


def _token() -> str:
    try:
        return json.loads(settings.TOKEN_FILE.read_text())["access_token"]
    except Exception:
        return settings.get("IG_ACCESS_TOKEN")


def _base() -> str:
    return f"https://graph.instagram.com/{settings.get('GRAPH_VERSION')}"


def _uid() -> str:
    return settings.get("IG_USER_ID")


def connected() -> bool:
    return bool(_token() and _uid())


def _check(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(r.text[:300])
    if r.status_code >= 400 or "error" in data:
        raise RuntimeError(data.get("error", {}).get("message", r.text[:300]))
    return data


# ---------- Публикация ----------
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
    return _check(httpx.post(f"{_base()}/{_uid()}/media", data=params, timeout=60))["id"]


def wait_until_ready(container_id: str, timeout_s: int = 900) -> None:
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
    r = httpx.post(f"{_base()}/{_uid()}/media_publish",
                   data={"creation_id": container_id, "access_token": _token()}, timeout=60)
    return _check(r)["id"]


# ---------- Директ ----------
def _send(recipient_id: str, message: dict) -> None:
    r = httpx.post(f"{_base()}/{_uid()}/messages", params={"access_token": _token()},
                   json={"recipient": {"id": recipient_id}, "message": message}, timeout=30)
    _check(r)


def send_message(recipient_id: str, text: str) -> None:
    _send(recipient_id, {"text": text})


def send_audio(recipient_id: str, audio_url: str) -> None:
    _send(recipient_id, {"attachment": {"type": "audio", "payload": {"url": audio_url}}})


# ---------- Статистика ----------
def list_media(limit: int = 50) -> list[dict]:
    fields = "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count"
    r = httpx.get(f"{_base()}/{_uid()}/media",
                  params={"fields": fields, "limit": limit, "access_token": _token()}, timeout=30)
    return _check(r).get("data", [])


def media_insights(media_id: str, product_type: str) -> dict:
    """Возвращает {метрика: число}. Недоступные для этого типа поста метрики пропускает"""
    metrics = ["views", "reach", "saved", "shares", "total_interactions"]
    if product_type == "REELS":
        metrics.append("ig_reels_avg_watch_time")

    def fetch(ms):
        r = httpx.get(f"{_base()}/{media_id}/insights",
                      params={"metric": ",".join(ms), "access_token": _token()}, timeout=30)
        return {m["name"]: (m.get("values") or [{}])[0].get("value", 0) for m in _check(r).get("data", [])}

    try:
        return fetch(metrics)
    except RuntimeError:
        out = {}
        for m in metrics:
            try:
                out.update(fetch([m]))
            except RuntimeError:
                pass
        return out


def refresh_token() -> None:
    r = httpx.get("https://graph.instagram.com/refresh_access_token",
                  params={"grant_type": "ig_refresh_token", "access_token": _token()}, timeout=30)
    data = _check(r)
    settings.TOKEN_FILE.write_text(json.dumps({"access_token": data["access_token"],
                                               "refreshed_at": time.time()}))
