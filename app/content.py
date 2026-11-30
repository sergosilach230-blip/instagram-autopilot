"""Ключевые слова, подписи и выбор времени публикации (окна у каждой страницы свои)"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from . import ai, db, settings

CONTENT_FILE = settings.CONFIG_DIR / "content.json"


def load() -> dict:
    return json.loads(CONTENT_FILE.read_text(encoding="utf-8"))


def save(data: dict) -> None:
    CONTENT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_caption(idea: str, transcript: str = "", cfg: dict | None = None) -> str:
    cfg = cfg or load()
    if ai.available():
        try:
            return ai.caption(cfg, idea, transcript)
        except Exception:
            pass
    return (idea + "\n\n" + " ".join(cfg.get("hashtags", []))).strip()


def _hm(s: str) -> tuple[int, int]:
    h, _, m = str(s).partition(":")
    return int(h), int(m or 0)


def slots_for_day(date, start: str, end: str, step_min: int, tz) -> list[datetime]:
    sh, sm = _hm(start)
    eh, em = _hm(end)
    t = datetime(date.year, date.month, date.day, sh, sm, tzinfo=tz)
    stop = datetime(date.year, date.month, date.day, eh, em, tzinfo=tz)
    out = []
    while t <= stop:
        out.append(t)
        t += timedelta(minutes=max(int(step_min or 60), 5))
    return out


def next_free_slot(acc: dict | None = None, media_type: str = "REELS", start: str | None = None,
                   end: str | None = None, step_min: int | None = None, day=None,
                   exclude_post: int | None = None) -> datetime:
    """Ближайший свободный слот страницы в её окне (или в окне из запроса)."""
    tz = ZoneInfo(settings.get("TIMEZONE"))
    now = datetime.now(tz) + timedelta(minutes=10)
    acc = acc or {}
    start = start or acc.get("window_start") or "09:00"
    end = end or acc.get("window_end") or "22:00"
    step = step_min or acc.get("interval_min") or 60
    story = media_type.startswith("STOR")
    taken = {datetime.fromisoformat(p["publish_at"]).astimezone(tz).replace(second=0, microsecond=0)
             for p in db.rows("SELECT publish_at, media_type FROM posts WHERE status IN ('scheduled','publishing') "
                              "AND IFNULL(account_id, 0)=? AND id != ?", (acc.get("id") or 0, exclude_post or -1))
             if p["media_type"].startswith("STOR") == story}  # сторис и лента не мешают друг другу
    first_day = day or now.date()
    for d in range(0, 60):
        date = first_day + timedelta(days=d)
        for t in slots_for_day(date, start, end, step, tz):
            if t > now and t not in taken:
                return t
    return now + timedelta(hours=1)
