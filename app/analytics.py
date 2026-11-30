"""Аналитика видео: сбор статистики, лучшее время, отчёты, советы"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from . import accounts, ai, content, db, instagram, settings

log = logging.getLogger("analytics")
DAYS_RU = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def sync(limit: int = 50) -> int:
    """Скачивает свежую статистику по последним постам всех страниц"""
    n = 0
    for acc in accounts.all_(True):
        if not instagram.connected(acc):
            continue
        try:
            media = instagram.list_media(acc, limit)
        except Exception as e:
            log.warning("%s: не получил список постов: %s", acc["name"], e)
            continue
        for m in media:
            try:
                ins = instagram.media_insights(acc, m["id"], m.get("media_product_type", ""))
            except Exception:
                ins = {}
            db.execute("""INSERT INTO media_stats(media_id, account_id, caption, media_type, permalink, timestamp,
                          views, reach, likes, comments, saved, shares, avg_watch_ms, updated_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                          ON CONFLICT(media_id) DO UPDATE SET caption=excluded.caption, views=excluded.views,
                          reach=excluded.reach, likes=excluded.likes, comments=excluded.comments,
                          saved=excluded.saved, shares=excluded.shares, avg_watch_ms=excluded.avg_watch_ms,
                          account_id=excluded.account_id, updated_at=CURRENT_TIMESTAMP""",
                       (m["id"], acc["id"], m.get("caption", ""), m.get("media_product_type") or m.get("media_type"),
                        m.get("permalink", ""), m.get("timestamp", ""), ins.get("views", 0), ins.get("reach", 0),
                        m.get("like_count", 0), m.get("comments_count", 0), ins.get("saved", 0),
                        ins.get("shares", 0), ins.get("ig_reels_avg_watch_time", 0)))
            n += 1
    return n


def _local(ts: str) -> datetime:
    t = datetime.fromisoformat(ts.replace("+0000", "+00:00"))
    return t.astimezone(ZoneInfo(settings.get("TIMEZONE")))


def _score(r: dict) -> float:
    # просмотры + вовлечённость (сохранения и репосты ценнее лайков)
    return (r["views"] or r["reach"]) + 3 * r["likes"] + 10 * r["saved"] + 15 * r["shares"] + 5 * r["comments"]


def _data(account_id=None) -> list[dict]:
    if isinstance(account_id, (list, tuple)):
        ids = list(account_id) or [-1]
        return db.rows(f"SELECT * FROM media_stats WHERE timestamp != '' AND account_id IN ({','.join('?' * len(ids))})",
                       tuple(ids))
    if account_id:
        return db.rows("SELECT * FROM media_stats WHERE timestamp != '' AND account_id=?", (account_id,))
    return db.rows("SELECT * FROM media_stats WHERE timestamp != ''")


def best_hours(min_posts: int = 4, account_id=None) -> list[int]:
    data = _data(account_id)
    if len(data) < min_posts:
        return []
    by_hour = defaultdict(list)
    for r in data:
        by_hour[_local(r["timestamp"]).hour].append(_score(r))
    avg = {h: sum(v) / len(v) for h, v in by_hour.items()}
    return sorted(avg, key=avg.get, reverse=True)[:3]


def summary(days: int = 30, account_id=None) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    data = [r for r in _data(account_id) if _local(r["timestamp"]) >= since]
    totals = {k: sum(r[k] or 0 for r in data) for k in ("views", "reach", "likes", "comments", "saved", "shares")}
    by_day = defaultdict(list)
    for r in data:
        by_day[_local(r["timestamp"]).weekday()].append(_score(r))
    best_days = sorted(by_day, key=lambda d: sum(by_day[d]) / len(by_day[d]), reverse=True)[:2]
    top = sorted(data, key=_score, reverse=True)
    return {
        "days": days, "posts": len(data), "totals": totals,
        "best_hours": best_hours(account_id=account_id), "best_days": [DAYS_RU[d] for d in best_days],
        "top": [{k: r[k] for k in ("caption", "permalink", "views", "likes", "saved", "shares", "timestamp")}
                for r in top[:5]],
        "worst": [{k: r[k] for k in ("caption", "views", "likes", "saved")} for r in top[-3:]] if len(top) > 5 else [],
    }


def report_text(days: int) -> str:
    title = "📊 Отчёт за день" if days <= 1 else f"📊 Отчёт за {days} дн."
    parts = [title]
    for acc in accounts.all_(True) or [{"id": None, "name": "все"}]:
        s = summary(days, acc["id"])
        if not s["posts"]:
            parts.append(f"\n📄 {acc['name']}: новых публикаций нет")
            continue
        t = s["totals"]
        lines = [f"\n📄 {acc['name']} — публикаций: {s['posts']}",
                 f"👁 {t['views']:,}".replace(",", " ") + f"  ❤️ {t['likes']}  💾 {t['saved']}  ↗️ {t['shares']}"]
        if s["best_hours"]:
            lines.append("⏰ Лучшее время: " + ", ".join(f"{h}:00" for h in s["best_hours"]))
        if s["top"]:
            top = s["top"][0]
            lines.append(f"🏆 {(top['caption'] or '')[:50]}… — {top['views']} просм.\n{top['permalink']}")
        parts.append("\n".join(lines))
    return "\n".join(parts)


def advice() -> str:
    """Советы ИИ: что снимать дальше"""
    if not ai.available():
        return "Чтобы получать советы, добавьте ключ Claude в настройках."
    refs = db.rows("SELECT note, analysis FROM refs ORDER BY id DESC LIMIT 5")
    pages = "\n".join(f"- {a['name']} ({a.get('topic') or '—'}): {summary(30, a['id'])}" for a in accounts.all_(True))
    system = ("Ты продюсер Reels. Мы ведём несколько страниц Instagram. По статистике каждой страницы и разборам "
              "референсов дай для каждой страницы 2–3 конкретные идеи следующих видео (хук в первые 2 секунды, "
              "сюжет, длина) и 1 совет по времени. Пиши просто, коротко, без воды, по-русски.")
    user = (f"Страницы и статистика за 30 дней:\n{pages or summary(30)}\n\nРазборы референсов:\n" +
            "\n---\n".join((r['note'] + '\n' + r['analysis'])[:1200] for r in refs))
    return ai.ask(system, user, 1200)
