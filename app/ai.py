"""ИИ (Claude): ответы, подписи, оформление, разбор видео, советы"""
import base64
import json
import re
from pathlib import Path
from . import settings


def available() -> bool:
    return bool(settings.get("ANTHROPIC_API_KEY"))


def ask(system: str, content, max_tokens: int = 600) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=settings.get("ANTHROPIC_API_KEY"))
    msg = client.messages.create(model=settings.get("CLAUDE_MODEL"), max_tokens=max_tokens,
                                 system=system, messages=[{"role": "user", "content": content}])
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def images_content(paths: list[Path], text: str) -> list:
    parts = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                          "data": base64.b64encode(p.read_bytes()).decode()}}
             for p in paths]
    return parts + [{"type": "text", "text": text}]


def dm_reply(instructions: str, text: str, voice: bool = False) -> str:
    system = (instructions + "\n\nОтвечай коротко (1–3 предложения), вежливо, на языке клиента. "
              "Не выдумывай цены и факты, которых нет в инструкции — предложи уточнить у мастера.")
    if voice:
        system += " Ответ будет озвучен голосом: без эмодзи, ссылок и списков, разговорным языком."
    return ask(system, text, 400)


def caption(content_cfg: dict, idea: str, transcript: str = "") -> str:
    system = ("Ты SMM-специалист мужского салона химзавивки PERM MEN. Пиши подпись к Reels. "
              f"Стиль: {content_cfg.get('caption_style', '')} "
              f"Естественно используй ключевые слова: {', '.join(content_cfg.get('keywords', []))}. "
              f"В конце добавь хэштеги: {' '.join(content_cfg.get('hashtags', []))}. "
              "Верни только текст подписи, до 600 символов.")
    user = f"Идея/описание видео: {idea or 'без описания'}"
    if transcript:
        user += f"\nЧто говорят в видео: {transcript[:1500]}"
    return ask(system, user, 500)


def review_video(content_cfg: dict, frames: list, transcript: str, note: str, duration: float) -> dict:
    """Разбор нашего видео перед публикацией: оценка, советы и готовая подпись"""
    system = ("Ты продюсер Reels мужского салона химзавивки PERM MEN. Тебе показывают кадры видео "
              "(первые 3 — первые 2–3 секунды). Оцени его перед публикацией. Верни ТОЛЬКО JSON: "
              '{"score": 1-10, "verdict": "коротко: выкладывать или доработать", '
              '"hook": "что в первые 2 секунды и цепляет ли", "tips": ["до 3 коротких советов"], '
              '"caption": "готовая подпись"}. '
              f"Подпись: стиль — {content_cfg.get('caption_style', '')}; ключевые слова — "
              f"{', '.join(content_cfg.get('keywords', []))}; в конце хэштеги "
              f"{' '.join(content_cfg.get('hashtags', []))}. Пиши по-русски, просто.")
    text = (f"Длина: {duration:.0f} сек.\nКомментарий автора: {note or '—'}\n"
            f"Речь в видео: {transcript[:1500] or 'нет / не распознано'}")
    out = ask(system, images_content(frames, text) if frames else text, 1200)
    match = re.search(r"\{.*\}", out, re.S)
    data = json.loads(match.group(0)) if match else {}
    data.setdefault("caption", "")
    return data


def restyle_theme(current: dict, request: str) -> dict:
    system = ("Ты дизайнер. Тебе дают JSON темы панели и просьбу. Верни ТОЛЬКО новый JSON "
              "с теми же ключами. Цвета — в формате #rrggbb, текст должен хорошо читаться на фоне.")
    out = ask(system, f"Тема:\n{json.dumps(current, ensure_ascii=False)}\n\nПросьба: {request}", 800)
    match = re.search(r"\{.*\}", out, re.S)
    if not match:
        raise ValueError("ИИ не вернул тему")
    new = json.loads(match.group(0))
    return {k: new.get(k, v) if not isinstance(v, dict) else {**v, **new.get(k, {})}
            for k, v in current.items()}
