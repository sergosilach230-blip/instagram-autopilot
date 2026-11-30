"""Ключевые слова, подписи и выбор времени публикации"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from . import ai, db, settings

CONTENT_FILE = settings.CONFIG_DIR / "content.json"


def load() -> dict:
    return json.loads(CONTENT_FILE.read_text(encoding="utf-8"))


def save(data: dict) -> None:
    CONTENT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_caption(idea: str, transcript: str = "") -> str:
    cfg = load()
    if ai.available():
        try:
            return ai.caption(cfg, idea, transcript)
        except Exception:
            pass
    return (idea + "\n\n" + " ".join(cfg.get("hashtags", []))).strip()


def _slots() -> list[str]:
    cfg = load()
    if cfg.get("use_best_hours"):
        from . import analytics
        best = [h for h in analytics.best_hours() if 8 <= h <= 23]  # не ставим посты на ночь
        if len(best) >= 2:
            return [f"{h:02d}:00" for h in best[:2]]
    return cfg.get("post_slots") or ["19:00"]


def next_free_slot(exclude_post: int | None = None) -> datetime:
    """Ближайший свободный слот, начиная с текущего часа + 30 минут"""
    tz = ZoneInfo(settings.get("TIMEZONE"))
    now = datetime.now(tz) + timedelta(minutes=30)
    taken = {datetime.fromisoformat(p["publish_at"]).astimezone(tz).replace(second=0, microsecond=0)
             for p in db.rows("SELECT publish_at FROM posts WHERE status IN ('scheduled','publishing','pending') "
                              "AND id != ?", (exclude_post or -1,))}
    for day in range(0, 60):
        date = (now + timedelta(days=day)).date()
        for s in sorted(_slots()):
            h, m = map(int, s.split(":"))
            t = datetime(date.year, date.month, date.day, h, m, tzinfo=tz)
            if t > now and t not in taken:
                return t
    return now + timedelta(hours=1)
