"""Официальный Instagram API (Instagram API with Instagram Login). Работает с несколькими страницами:
каждая функция получает страницу (acc) — словарь с ig_user_id и token."""
import time
import httpx
from . import db, settings


def _base() -> str:
    host = "graph.facebook.com" if (settings.get("META_LOGIN_MODE") or "unified") == "unified" else "graph.instagram.com"
    return f"https://{host}/{settings.get('GRAPH_VERSION')}"


def connected(acc: dict | None) -> bool:
    return bool(acc and acc.get("token") and acc.get("ig_user_id"))


def _check(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(r.text[:300])
    if r.status_code >= 400 or "error" in data:
        raise RuntimeError(data.get("error", {}).get("message", r.text[:300]))
    return data


# ---------- Публикация ----------
def create_container(acc: dict, media_type: str, media_url: str, caption: str) -> str:
    params = {"access_token": acc["token"]}
    if media_type == "IMAGE":
        params.update(image_url=media_url, caption=caption)
    elif media_type == "REELS":
        params.update(media_type="REELS", video_url=media_url, caption=caption)
    elif media_type == "STORIES":
        key = "video_url" if media_url.lower().endswith((".mp4", ".mov")) else "image_url"
        params.update(media_type="STORIES", **{key: media_url})
    else:
        raise ValueError(f"Неизвестный тип: {media_type}")
    return _check(httpx.post(f"{_base()}/{acc['ig_user_id']}/media", data=params, timeout=60))["id"]


def wait_until_ready(acc: dict, container_id: str, timeout_s: int = 900) -> None:
    start = time.time()
    while time.time() - start < timeout_s:
        r = httpx.get(f"{_base()}/{container_id}",
                      params={"fields": "status_code", "access_token": acc["token"]}, timeout=30)
        status = _check(r).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram не смог обработать файл: {status}")
        time.sleep(10)
    raise TimeoutError("Instagram слишком долго обрабатывает файл")


def publish(acc: dict, container_id: str) -> str:
    r = httpx.post(f"{_base()}/{acc['ig_user_id']}/media_publish",
                   data={"creation_id": container_id, "access_token": acc["token"]}, timeout=60)
    return _check(r)["id"]


# ---------- Директ ----------
def _send(acc: dict, recipient_id: str, message: dict) -> None:
    r = httpx.post(f"{_base()}/{acc['ig_user_id']}/messages", params={"access_token": acc["token"]},
                   json={"recipient": {"id": recipient_id}, "message": message}, timeout=30)
    _check(r)


def send_message(acc: dict, recipient_id: str, text: str, quick_replies: list | None = None) -> None:
    msg = {"text": text}
    if quick_replies:
        msg["quick_replies"] = quick_replies
    _send(acc, recipient_id, msg)


def private_reply(acc: dict, comment_id: str, text: str) -> None:
    """Личное сообщение автору комментария"""
    r = httpx.post(f"{_base()}/{acc['ig_user_id']}/messages", params={"access_token": acc["token"]},
                   json={"recipient": {"comment_id": comment_id}, "message": {"text": text}}, timeout=30)
    _check(r)


def send_audio(acc: dict, recipient_id: str, audio_url: str) -> None:
    _send(acc, recipient_id, {"attachment": {"type": "audio", "payload": {"url": audio_url}}})


# ---------- Статистика ----------
def list_media(acc: dict, limit: int = 50) -> list[dict]:
    fields = "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count"
    r = httpx.get(f"{_base()}/{acc['ig_user_id']}/media",
                  params={"fields": fields, "limit": limit, "access_token": acc["token"]}, timeout=30)
    return _check(r).get("data", [])


def media_insights(acc: dict, media_id: str, product_type: str) -> dict:
    metrics = ["views", "reach", "saved", "shares", "total_interactions"]
    if product_type == "REELS":
        metrics.append("ig_reels_avg_watch_time")

    def fetch(ms):
        r = httpx.get(f"{_base()}/{media_id}/insights",
                      params={"metric": ",".join(ms), "access_token": acc["token"]}, timeout=30)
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


def refresh_tokens() -> None:
    """Токены «входа через Instagram» живут 60 дней — продлеваем. Токены единого входа бессрочные."""
    if (settings.get("META_LOGIN_MODE") or "unified") == "unified":
        return
    for acc in db.rows("SELECT * FROM accounts WHERE token != ''"):
        try:
            r = httpx.get("https://graph.instagram.com/refresh_access_token",
                          params={"grant_type": "ig_refresh_token", "access_token": acc["token"]}, timeout=30)
            db.execute("UPDATE accounts SET token=? WHERE id=?", (_check(r)["access_token"], acc["id"]))
        except Exception:
            pass
