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


def _json(out: str) -> dict:
    match = re.search(r"\{.*\}", out, re.S)
    return json.loads(match.group(0)) if match else {}


def review_for_pages(pages: list[dict], frames: list, transcript: str, note: str, duration: float,
                     refs: list[dict]) -> dict:
    """Разбор нашего видео: оценка, сравнение с референсами (похожими чужими страницами),
    какие наши страницы подходят и готовая подпись для каждой."""
    pages_txt = "\n".join(
        f"- id={p['id']} «{p['name']}»: тема — {p.get('topic') or '—'}; ключевые слова — {p.get('keywords') or '—'}; "
        f"хэштеги — {p.get('hashtags') or '—'}; стиль — {p.get('caption_style') or '—'}" for p in pages)
    refs_txt = "\n---\n".join((r.get("note", "") + ": " + r.get("analysis", ""))[:600] for r in refs) or "нет"
    system = ("Ты продюсер Reels. Мы ведём несколько страниц Instagram. Тебе показывают кадры нашего видео "
              "(первые 3 — первые 2–3 секунды). Сделай: 1) оценку; 2) сравнение с референсами — чужими "
              "похожими страницами (что у них сильнее, что у нас); 3) для КАЖДОЙ нашей страницы — насколько "
              "видео подходит (0–10) и готовую подпись под её стиль, ключевые слова и хэштеги. "
              "Верни ТОЛЬКО JSON: {\"score\": 1-10, \"verdict\": \"коротко\", \"hook\": \"про первые 2 сек\", "
              "\"compare\": \"1–2 предложения сравнения с референсами\", \"tips\": [\"до 3 советов\"], "
              "\"pages\": [{\"id\": 1, \"fit\": 0-10, \"why\": \"кратко\", \"caption\": \"подпись\"}]}. "
              "По-русски, просто.")
    text = (f"Наши страницы:\n{pages_txt}\n\nРеференсы (чужие похожие видео):\n{refs_txt}\n\n"
            f"Длина: {duration:.0f} сек.\nКомментарий автора: {note or '—'}\n"
            f"Речь в видео: {transcript[:1500] or 'нет / не распознано'}")
    return _json(ask(system, images_content(frames, text) if frames else text, 2500))


def parse_request(text: str, page_names: list[str]) -> dict:
    """Разбирает просьбу вида «сторис на perm.men с 18 до 20» в JSON"""
    system = ("Разбери просьбу о публикации в Instagram. Верни ТОЛЬКО JSON: "
              "{\"action\": \"story|feed|window|reject|other\", \"pages\": [имена из списка или \"all\"], "
              "\"from\": \"HH:MM или null\", \"to\": \"HH:MM или null\", \"every_min\": число или null, "
              "\"day\": \"today|tomorrow|YYYY-MM-DD|null\"}. "
              "window — если просят ПОМЕНЯТЬ постоянное окно/расписание страницы. reject — не выкладывать. "
              f"Наши страницы: {', '.join(page_names)}")
    return _json(ask(system, text, 300))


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
