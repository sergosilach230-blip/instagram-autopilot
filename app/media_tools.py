"""ffmpeg: кадры из видео, звук из видео, конвертация аудио"""
import subprocess
import tempfile
from pathlib import Path


def _run(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True, timeout=300)


def duration(path: Path) -> float:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", str(path)],
                             capture_output=True, text=True, timeout=60).stdout
        return float(out.strip())
    except Exception:
        return 0.0


def frames(video: Path, count: int = 6) -> list[Path]:
    """Кадры: первые секунды (хук) чаще, остальное равномерно"""
    dur = duration(video) or 10
    points = [0.3, 1.2, 2.5] + [dur * k / (count - 2) for k in range(1, count - 2)]
    out_dir = Path(tempfile.mkdtemp())
    result = []
    for i, t in enumerate(points[:count]):
        p = out_dir / f"f{i}.jpg"
        try:
            _run(["-ss", f"{min(t, max(dur - 0.1, 0)):.2f}", "-i", str(video), "-frames:v", "1",
                  "-vf", "scale=512:-2", str(p)])
            if p.exists():
                result.append(p)
        except Exception:
            pass
    return result


def extract_audio(video: Path) -> Path | None:
    out = Path(tempfile.mkdtemp()) / "audio.mp3"
    try:
        _run(["-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(out)])
        return out if out.exists() and out.stat().st_size > 1000 else None
    except Exception:
        return None


def to_m4a(src: Path, dst: Path) -> Path:
    _run(["-i", str(src), "-c:a", "aac", "-b:a", "96k", str(dst)])
    return dst
