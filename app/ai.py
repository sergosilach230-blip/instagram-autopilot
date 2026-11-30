"""ИИ (Claude): ответы в директ и смена оформления по просьбе словами"""
import json
import re
from . import settings


def available() -> bool:
    return bool(settings.ANTHROPIC_API_KEY)


def _ask(system: str, user: str, max_tokens: int = 400) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    msg = client.messages.create(model=settings.CLAUDE_MODEL, max_tokens=max_tokens,
                                 system=system, messages=[{"role": "user", "content": user}])
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def dm_reply(instructions: str, text: str) -> str:
    system = (instructions + "\n\nОтвечай коротко (1–3 предложения), вежливо, на языке клиента. "
              "Не выдумывай цены и факты, которых нет в инструкции — предложи уточнить у мастера.")
    return _ask(system, text)


def restyle_theme(current: dict, request: str) -> dict:
    system = ("Ты дизайнер. Тебе дают JSON темы панели и просьбу. Верни ТОЛЬКО новый JSON "
              "с теми же ключами. Цвета — в формате #rrggbb, текст должен хорошо читаться на фоне.")
    out = _ask(system, f"Тема:\n{json.dumps(current, ensure_ascii=False)}\n\nПросьба: {request}", 800)
    match = re.search(r"\{.*\}", out, re.S)
    if not match:
        raise ValueError("ИИ не вернул тему")
    new = json.loads(match.group(0))
    return {k: new.get(k, v) if not isinstance(v, dict) else {**v, **new.get(k, {})}
            for k, v in current.items()}
