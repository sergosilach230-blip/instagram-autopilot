"""Голос: распознать голосовое клиента и озвучить ответ"""
import tempfile
import uuid
from pathlib import Path
import httpx
from . import media_tools, settings


def can_transcribe() -> bool:
    return bool(settings.get("OPENAI_API_KEY"))


def can_speak() -> bool:
    return bool(settings.get("ELEVENLABS_API_KEY") and settings.get("ELEVENLABS_VOICE_ID")) \
        or bool(settings.get("OPENAI_API_KEY"))


def download(url: str, suffix: str = ".mp4") -> Path:
    p = Path(tempfile.mkdtemp()) / f"in{suffix}"
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as r:
        r.raise_for_status()
        with open(p, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return p


def transcribe(path: Path) -> str:
    """Распознавание речи (OpenAI). Возвращает текст"""
    with open(path, "rb") as f:
        r = httpx.post("https://api.openai.com/v1/audio/transcriptions",
                       headers={"Authorization": f"Bearer {settings.get('OPENAI_API_KEY')}"},
                       data={"model": "whisper-1"}, files={"file": (path.name, f)}, timeout=180)
    r.raise_for_status()
    return r.json().get("text", "").strip()


def speak(text: str) -> str:
    """Озвучивает текст, сохраняет в media/voice/*.m4a, возвращает публичную ссылку.
    Если задан ElevenLabs — вашим (клонированным) голосом, иначе — голосом OpenAI."""
    tmp = Path(tempfile.mkdtemp()) / "tts.mp3"
    if settings.get("ELEVENLABS_API_KEY") and settings.get("ELEVENLABS_VOICE_ID"):
        r = httpx.post(f"https://api.elevenlabs.io/v1/text-to-speech/{settings.get('ELEVENLABS_VOICE_ID')}",
                       params={"output_format": "mp3_44100_128"},
                       headers={"xi-api-key": settings.get("ELEVENLABS_API_KEY")},
                       json={"text": text, "model_id": "eleven_multilingual_v2"}, timeout=120)
    else:
        r = httpx.post("https://api.openai.com/v1/audio/speech",
                       headers={"Authorization": f"Bearer {settings.get('OPENAI_API_KEY')}"},
                       json={"model": "gpt-4o-mini-tts", "voice": "onyx", "input": text,
                             "response_format": "mp3"}, timeout=120)
    r.raise_for_status()
    tmp.write_bytes(r.content)
    name = f"{uuid.uuid4().hex}.m4a"
    media_tools.to_m4a(tmp, settings.MEDIA_DIR / "voice" / name)
    return f"{settings.get('PUBLIC_BASE_URL')}/media/voice/{name}"
