"""Голос: распознать голосовое клиента и ответить голосом.
Бесплатно — программы работают прямо на сервере:
  • распознавание: faster-whisper (модель скачивается один раз при первом голосовом)
  • озвучка: Piper (русский голос скачивается один раз)
  • или ваши записанные голосовые на частые вопросы (см. voice_clips)
Платные сервисы (OpenAI, ElevenLabs) используются, только если вы сами впишете их ключи."""
import json
import logging
import tempfile
import threading
import uuid
import wave
from pathlib import Path
import httpx
from . import media_tools, settings

log = logging.getLogger("voice")
VOICES_DIR = settings.DATA_DIR / "voices"
CLIPS_FILE = settings.CONFIG_DIR / "voice_clips.json"
PIPER_VOICE = "ru_RU-dmitri-medium"
PIPER_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/"
_lock = threading.Lock()
_whisper = None
_piper = None


def _has(module: str) -> bool:
    try:
        __import__(module)
        return True
    except Exception:
        return False


def can_transcribe() -> bool:
    return _has("faster_whisper") or bool(settings.get("OPENAI_API_KEY"))


def can_speak() -> bool:
    return _has("piper") or bool(settings.get("ELEVENLABS_API_KEY") and settings.get("ELEVENLABS_VOICE_ID"))


def download(url: str, suffix: str = ".mp4") -> Path:
    p = Path(tempfile.mkdtemp()) / f"in{suffix}"
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as r:
        r.raise_for_status()
        with open(p, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return p


# ---------- Распознавание ----------
def _transcribe_local(path: Path) -> str:
    global _whisper
    from faster_whisper import WhisperModel
    with _lock:
        if _whisper is None:
            _whisper = WhisperModel(settings.get("WHISPER_MODEL") or "base", device="cpu", compute_type="int8",
                                    download_root=str(settings.DATA_DIR / "whisper"))
        segments, _ = _whisper.transcribe(str(path), beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()


def _transcribe_openai(path: Path) -> str:
    with open(path, "rb") as f:
        r = httpx.post("https://api.openai.com/v1/audio/transcriptions",
                       headers={"Authorization": f"Bearer {settings.get('OPENAI_API_KEY')}"},
                       data={"model": "whisper-1"}, files={"file": (path.name, f)}, timeout=180)
    r.raise_for_status()
    return r.json().get("text", "").strip()


def transcribe(path: Path) -> str:
    if _has("faster_whisper"):
        try:
            return _transcribe_local(path)
        except Exception as e:
            log.error("Локальное распознавание не сработало: %s", e)
    if settings.get("OPENAI_API_KEY"):
        return _transcribe_openai(path)
    raise RuntimeError("Распознавание голосовых недоступно")


# ---------- Озвучка ----------
def _piper_voice():
    global _piper
    if _piper is None:
        VOICES_DIR.mkdir(exist_ok=True)
        onnx = VOICES_DIR / f"{PIPER_VOICE}.onnx"
        for name in (onnx.name, onnx.name + ".json"):
            target = VOICES_DIR / name
            if not target.exists():
                r = httpx.get(PIPER_URL + name, timeout=300, follow_redirects=True)
                r.raise_for_status()
                target.write_bytes(r.content)
        from piper import PiperVoice
        _piper = PiperVoice.load(str(onnx))
    return _piper


def _speak_local(text: str, wav_path: Path) -> None:
    with _lock:
        voice = _piper_voice()
        with wave.open(str(wav_path), "wb") as wf:
            if hasattr(voice, "synthesize_wav"):
                voice.synthesize_wav(text, wf)
            else:  # старые версии piper
                voice.synthesize(text, wf)


def _speak_elevenlabs(text: str, mp3_path: Path) -> None:
    r = httpx.post(f"https://api.elevenlabs.io/v1/text-to-speech/{settings.get('ELEVENLABS_VOICE_ID')}",
                   params={"output_format": "mp3_44100_128"}, headers={"xi-api-key": settings.get("ELEVENLABS_API_KEY")},
                   json={"text": text, "model_id": "eleven_multilingual_v2"}, timeout=120)
    r.raise_for_status()
    mp3_path.write_bytes(r.content)


def speak(text: str) -> str:
    """Озвучивает текст → media/voice/*.m4a, возвращает публичную ссылку"""
    tmp = Path(tempfile.mkdtemp())
    if settings.get("ELEVENLABS_API_KEY") and settings.get("ELEVENLABS_VOICE_ID"):
        src = tmp / "tts.mp3"
        _speak_elevenlabs(text, src)
    else:
        src = tmp / "tts.wav"
        _speak_local(text, src)
    name = f"{uuid.uuid4().hex}.m4a"
    media_tools.to_m4a(src, settings.MEDIA_DIR / "voice" / name)
    return f"{settings.get('PUBLIC_BASE_URL')}/media/voice/{name}"


# ---------- Ваши записанные голосовые ----------
def clips() -> dict:
    try:
        return json.loads(CLIPS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def set_clip(key: str, src: Path) -> str:
    name = f"clip_{key.replace(':', '_')}_{uuid.uuid4().hex[:6]}.m4a"
    media_tools.to_m4a(src, settings.MEDIA_DIR / "voice" / name)
    data = clips()
    data[key] = name
    CLIPS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return name


def clip_url(key: str) -> str:
    name = clips().get(key)
    return f"{settings.get('PUBLIC_BASE_URL')}/media/voice/{name}" if name else ""
