"""Разбор референсов: почему чужое видео «зашло» и что взять себе"""
from pathlib import Path
from . import ai, content, db, media_tools, voice

SYSTEM = ("Ты продюсер Reels. Тебе показывают кадры чужого вирусного видео (первые 3 кадра — первые "
          "2–3 секунды), его текст и заметку. Разбери, ПОЧЕМУ оно зашло: хук, первые 2 секунды, сюжет "
          "и темп, текст на экране, звук/речь, длина, подпись, призыв. Потом дай 3 конкретные идеи, как "
          "снять похожее для мужского салона химзавивки PERM MEN. Пиши по-русски, просто, списком, коротко.")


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
    dur = media_tools.duration(path)
    text = (f"Длина: {dur:.0f} сек.\nЗаметка: {note or '—'}\n"
            f"Речь в видео: {transcript[:2000] or 'нет / не распознано'}\n"
            f"Наши ключевые слова: {', '.join(content.load().get('keywords', []))}")
    analysis = ai.ask(SYSTEM, ai.images_content(frames, text), 1500)
    db.execute("INSERT INTO refs(source, note, analysis) VALUES(?,?,?)", (path.name, note, analysis))
    return analysis


def analyze_link(url: str, note: str = "") -> str:
    """По ссылке видео не скачиваем (правила Instagram/TikTok) — разбор по описанию"""
    if not ai.available():
        return "Чтобы разбирать референсы, добавьте ключ Claude в настройках."
    analysis = ai.ask(SYSTEM, f"Ссылка: {url}\nОписание от пользователя: {note or '—'}\n"
                              "Самого видео нет — разбери по описанию и дай идеи.", 1000)
    db.execute("INSERT INTO refs(source, note, analysis) VALUES(?,?,?)", (url, note, analysis))
    return analysis
