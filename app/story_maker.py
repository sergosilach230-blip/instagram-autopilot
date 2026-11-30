"""Нарезка сторис из исходников: ИИ выбирает лучшие моменты, ffmpeg делает вертикальные ролики с текстом"""
import json
import logging
import re
import subprocess
import tempfile
import textwrap
import uuid
from pathlib import Path
from . import accounts, ai, media_tools, settings

log = logging.getLogger("stories")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def _frames_with_time(video: Path, every: float = 1.5, max_frames: int = 30) -> list[tuple[float, Path]]:
    dur = media_tools.duration(video) or 10
    step = max(every, dur / max_frames)
    out_dir = Path(tempfile.mkdtemp())
    res, t = [], 0.2
    while t < dur and len(res) < max_frames:
        p = out_dir / f"f{len(res)}.jpg"
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                            "-frames:v", "1", "-vf", "scale=320:-2", str(p)], check=True, timeout=60)
            if p.exists():
                res.append((round(t, 1), p))
        except Exception:
            pass
        t += step
    return res


def _clean(text: str) -> str:
    # шрифт не рисует эмодзи — убираем их
    return "".join(ch for ch in (text or "") if ord(ch) < 0x2600 or 0x0400 <= ord(ch) <= 0x04FF).strip()


def plan(video: Path, note: str, count: int, pages: list[dict]) -> list[dict]:
    """Возвращает [{start, end, text, page_ids}]"""
    dur = media_tools.duration(video) or 10
    if not ai.available():
        n = max(1, min(count, int(dur // 6) or 1))
        seg = min(12.0, dur / n)
        return [{"start": round(i * dur / n, 1), "end": round(i * dur / n + seg, 1), "text": "",
                 "page_ids": [p["id"] for p in pages[:1]]} for i in range(n)]
    frames = _frames_with_time(video)
    pages_txt = "\n".join(f"- id={p['id']} «{p['name']}»: {p.get('topic') or '—'}" for p in pages)
    system = ("Ты монтажёр сторис для салонов красоты. Тебе дают кадры исходника с отметками времени (секунды). "
              f"Выбери до {count} лучших отрезков для отдельных сторис: каждый 5–15 секунд, с сильным первым кадром "
              "(результат, эмоция, процесс крупно). Для каждого придумай короткий текст поверх видео "
              "(до 40 символов, без эмодзи, по-русски) и выбери подходящие страницы. Отрезки не должны "
              f"пересекаться и выходить за длину видео ({dur:.1f} сек). Верни ТОЛЬКО JSON: "
              '{"stories": [{"start": 0.0, "end": 8.0, "text": "...", "page_ids": [1]}]}')
    parts = []
    for t, p in frames:
        parts += [{"type": "text", "text": f"t={t}"}] + ai.images_content([p], "")[:1]
    parts.append({"type": "text", "text": f"Страницы:\n{pages_txt}\nКомментарий: {note or '—'}"})
    out = ai.ask(system, parts, 1200)
    m = re.search(r"\{.*\}", out, re.S)
    stories = (json.loads(m.group(0)) if m else {}).get("stories", [])
    clean = []
    for s in stories[:count]:
        start = max(0.0, float(s.get("start", 0)))
        end = min(dur, float(s.get("end", start + 10)))
        if end - start < 3:
            end = min(dur, start + 8)
        if end - start > 15:
            end = start + 15
        clean.append({"start": start, "end": end, "text": _clean(s.get("text", ""))[:60],
                      "page_ids": [int(i) for i in s.get("page_ids", []) if str(i).isdigit()]})
    return clean


def render(video: Path, start: float, end: float, text: str, cta: str) -> Path:
    """Вертикальное видео 1080x1920 с текстом сверху и призывом снизу"""
    out = settings.MEDIA_DIR / f"story_{uuid.uuid4().hex[:12]}.mp4"
    tmp = Path(tempfile.mkdtemp())
    filters = ["scale=1080:1920:force_original_aspect_ratio=increase", "crop=1080:1920", "setsar=1"]
    for content, y, size, name in ((text, "h*0.12", 68, "top"), (cta, "h*0.80", 56, "cta")):
        content = _clean(content)
        if not content:
            continue
        f = tmp / f"{name}.txt"
        f.write_text("\n".join(textwrap.wrap(content, 22)), encoding="utf-8")
        filters.append(f"drawtext=fontfile={FONT}:textfile={f}:fontsize={size}:fontcolor=white:line_spacing=10:"
                       f"box=1:boxcolor=black@0.45:boxborderw=26:x=(w-text_w)/2:y={y}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}",
                    "-i", str(video), "-vf", ",".join(filters), "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                    str(out)], check=True, timeout=600)
    return out


def cta_for(page_ids: list[int]) -> str:
    acc = accounts.get(page_ids[0]) if page_ids else accounts.default()
    manager = (acc or {}).get("manager_tg", "")
    return f"Записаться: {manager}" if manager else "Записаться — пиши в директ"


def make(video: Path, note: str = "", count: int = 3) -> list[dict]:
    """Нарезает сторис. Возвращает [{file, text, page_ids, start, end}]"""
    pages = accounts.all_(True)
    result = []
    for s in plan(video, note, count, pages):
        ids = s["page_ids"] or [p["id"] for p in pages[:1]]
        try:
            f = render(video, s["start"], s["end"], s["text"], cta_for(ids))
            result.append({**s, "page_ids": ids, "file": f.name})
        except Exception as e:
            log.error("Не смог нарезать отрезок %s: %s", s, e)
    return result
