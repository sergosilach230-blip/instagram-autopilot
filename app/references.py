"""Разбор референсов: почему чужое видео «зашло», что взять себе и какой нашей странице это подходит"""
import re
from pathlib import Path
from . import accounts, ai, content, db, media_tools, voice

SYSTEM = ("Ты продюсер Reels. Тебе показывают кадры чужого вирусного видео (первые 3 кадра — первые "
          "2–3 секунды), его текст и заметку. Разбери, ПОЧЕМУ оно зашло: хук, первые 2 секунды, сюжет "
          "и темп, текст на экране, звук/речь, длина, подпись, призыв. Потом дай 3 конкретные идеи, как "
          "снять похожее для наших страниц. Пиши по-русски, просто, списком, коротко. "
          "В самом конце отдельной строкой: «Подходит страницам: имя, имя» (из списка наших страниц).")


def _pages_txt() -> str:
    return "\n".join(f"- {a['name']}: {a.get('topic') or '—'}" for a in accounts.all_(True)) or "- perm.men"


def _pages_from(analysis: str) -> str:
    m = re.search(r"Подходит страницам:\s*(.+)", analysis)
    return m.group(1).strip() if m else ""


def analyze_video(path: Path, note: str = "") -> str:
    if not ai.available():
        return "Чтобы разбирать референсы, добавьте ключ Claude в настройках."
    frames = media_tools.frames(path)
    transcript = ""
    if voice.can_transcribe():
        audio = media_tools.extract_audio(path)
        if audio:
            try:
                transcript = voice.transcribe(audio)
            except Exception:
                pass
    text = (f"Длина: {media_tools.duration(path):.0f} сек.\nЗаметка: {note or '—'}\n"
            f"Речь в видео: {transcript[:2000] or 'нет / не распознано'}\n"
            f"Наши страницы:\n{_pages_txt()}\nКлючевые слова: {', '.join(content.load().get('keywords', []))}")
    analysis = ai.ask(SYSTEM, ai.images_content(frames, text), 1500)
    db.execute("INSERT INTO refs(source, note, analysis, pages) VALUES(?,?,?,?)",
               (path.name, note, analysis, _pages_from(analysis)))
    return analysis


def analyze_link(url: str, note: str = "") -> str:
    """По ссылке видео не скачиваем (правила Instagram/TikTok) — разбор по описанию"""
    if not ai.available():
        return "Чтобы разбирать референсы, добавьте ключ Claude в настройках."
    analysis = ai.ask(SYSTEM, f"Ссылка: {url}\nОписание: {note or '—'}\nНаши страницы:\n{_pages_txt()}\n"
                              "Самого видео нет — разбери по описанию и дай идеи.", 1000)
    db.execute("INSERT INTO refs(source, note, analysis, pages) VALUES(?,?,?,?)",
               (url, note, analysis, _pages_from(analysis)))
    return analysis


def recent(limit: int = 6) -> list[dict]:
    return db.rows("SELECT note, analysis, pages FROM refs ORDER BY id DESC LIMIT ?", (limit,))
