"""Бесплатные ответы про услуги и цены в стиле бота салона Hair Couture (без ИИ).
Цены берутся из списка услуг страницы: «Название — минуты — цена — пометка»."""
import re
from . import accounts

PRICE_Q = re.compile(r"цен|стоит|стоимост|скольк|прайс|price|почём|почем|сум\b|\$", re.I)
ABOUT_Q = re.compile(r"расскаж|подробн|что так|что за|про\b|интерес|хочу|нужн", re.I)
LIST_Q = re.compile(r"прайс|все цены|какие услуги|какие у вас|ваши услуги|что вы делаете|услуги и цены|price ?list", re.I)
HARM_Q = re.compile(r"вред|вредн|безопасн|портит|испорт|сожж", re.I)
TIME_Q = re.compile(r"по времени|сколько длится|сколько занимает|сколько час|как долго|держится|сколько держ", re.I)

# (что ищем в сообщении, что должно быть в названии услуги) — порядок важен
SYNONYMS = [
    (r"антихим", "антихими"),
    (r"down ?perm|даун ?перм|даунперм", "down perm"),
    (r"digital|диджитал|дижитал|цифров", "digital"),
    (r"пампинг|pumping|памп", "pumping"),
    (r"корейск|прикорнев|объ[её]м|буст", "прикорнев"),
    (r"био|хими|химз|завив|перм|perm|кудр", "биозавив"),
    (r"выпрям", "выпрямл"),
    (r"трехэтап|тр[её]хэтап|3 ?этап", "трёхэтап"),
    (r"холодн", "холодн"),
    (r"spa|спа", "spa"),
    (r"полиров", "полиров"),
    (r"пилинг", "пилинг"),
    (r"кератин|ботокс", "кератин"),
    (r"корн", "окрашивание корней"),
    (r"окраш|покрас|цвет|колор|тонир", "окрашивани"),
    (r"hush|хаш", "hush"),
    (r"голливуд", "голливуд"),
    (r"укладк", "укладка"),
    (r"стрижк|подстри|постри", "стрижка"),
    (r"консультац", "консультац"),
]
GENDER = [(r"мужск|мужчин|для себя|парн|муж\b", "мужск"), (r"женск|девушк|жене|для жены|для мамы", "женск"),
          (r"детск|ребен|ребён|дет(ям|ей)|сын|дочь|дочк", "детск")]

BOOK_Q = "Подобрать вам ближайшее время для записи? 🤍"
CONSULT = "Точную стоимость мастер скажет на бесплатной консультации, когда посмотрит ваши волосы."
SAFE = "Мы работаем мягкими корейскими био-составами, они бережные и не травмируют структуру волоса."


def _items(acc: dict) -> list[dict]:
    out = []
    for i, line in enumerate((acc.get("services") or "").splitlines()):
        parts = [p.strip() for p in re.split(r"\s+[—–-]\s+", line) if p.strip()]
        if parts:
            out.append({"i": i, "name": parts[0], "price": parts[2] if len(parts) > 2 else "",
                        "note": parts[3] if len(parts) > 3 else ""})
    return out


def find(acc: dict, text: str) -> dict | None:
    t = (text or "").lower()
    items = _items(acc)
    for pat, key in SYNONYMS:
        if not re.search(pat, t):
            continue
        cands = [s for s in items if key in s["name"].lower()]
        if not cands:
            continue
        for gpat, gword in GENDER:
            if re.search(gpat, t):
                g = [s for s in cands if gword in s["name"].lower()]
                if g:
                    return g[0]
        return cands[0]
    return None


def _price_phrase(s: dict) -> str:
    p = s["price"]
    if not p:
        return f"{s['name']}: цену подскажет мастер"
    return f"{s['name']} сейчас {p}" if p.lower().startswith("по акции") else f"{s['name']} стоит {p}"


def _qr(acc: dict, s: dict | None) -> list[dict]:
    payload = "BF:start"
    if s:
        names = [x["name"] for x in accounts.services(acc)]
        payload = f"BF:svc:{names.index(s['name'])}" if s["name"] in names else "BF:start"
    return [{"content_type": "text", "title": "📅 Записаться", "payload": payload}]


def answer(acc: dict, text: str) -> tuple[str, list]:
    """Ответ про цену/услугу или ("", []) если вопрос не про это"""
    t = text or ""
    s = find(acc, t)
    if s and (PRICE_Q.search(t) or ABOUT_Q.search(t) or HARM_Q.search(t) or TIME_Q.search(t) or len(t) < 40):
        parts = []
        asks_price = PRICE_Q.search(t) and not TIME_Q.search(t) or re.search(r"цен|стоит|стоимост|прайс", t, re.I)
        if asks_price or ABOUT_Q.search(t) or not (HARM_Q.search(t) or TIME_Q.search(t)):
            parts.append(f"{_price_phrase(s)} 😊 {CONSULT}")
        if s["note"]:
            parts.append(s["note"].rstrip(".") + ".")
        if HARM_Q.search(t):
            parts.append(SAFE + " Подойдёт ли процедура именно вашим волосам, мастер скажет на консультации.")
        if TIME_Q.search(t):
            parts.append("Сколько по времени и сколько держится, подскажет менеджер, он ответит здесь же.")
        return "\n\n".join([" ".join(parts), BOOK_Q]), _qr(acc, s)
    if LIST_Q.search(t) or (PRICE_Q.search(t) and not s):
        lines = [f"{x['name']} — {x['price']}" for x in _items(acc) if x["price"] and x["price"] != "бесплатно"]
        if not lines:
            return "", []
        msg = "С удовольствием! 😊 Цены в сумах, если не указан $.\n\n" + "\n".join(lines)
        tail = ("\n\nКонсультация с мастером бесплатная. Точную стоимость мастер скажет, "
                "когда посмотрит волосы. Подобрать ближайшее время для записи? 🤍")
        if len(msg) + len(tail) > 990:  # лимит сообщения в Instagram — 1000 знаков
            msg = msg[:990 - len(tail)].rsplit("\n", 1)[0]
        return msg + tail, _qr(acc, None)
    return "", []
