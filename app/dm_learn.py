"""Учимся у живых переписок: скачиваем директ всех страниц, расшифровываем голосовые (бесплатно),
один раз просим ИИ составить ответы «как отвечает хозяин» → правила (дальше ответы бесплатные).
Голосовые хозяина становятся готовыми голосовыми ответами на эти правила."""
import json
import logging
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
import httpx
from . import accounts, ai, dm, instagram, settings, voice

log = logging.getLogger("dm_learn")
RAW_FILE = settings.DATA_DIR / "dm_learn.json"
AUDIO_DIR = settings.DATA_DIR / "dm_learn_audio"
STATUS = {"state": "idle", "step": "", "error": "", "result": None}
MSG_FIELDS = "id,message,from,created_time,attachments{audio_data,file_url,type,mime_type}"


def _get(acc: dict, path: str, params: dict) -> dict:
    r = httpx.get(f"{instagram._base()}/{path}", params={**params, "access_token": acc["token"]}, timeout=60)
    return instagram._check(r)


def _conversations(acc: dict, max_convs: int) -> list[dict]:
    params = {"platform": "instagram", "limit": 25,
              "fields": f"updated_time,participants,messages.limit(25){{{MSG_FIELDS}}}"}
    try:
        data = _get(acc, f"{acc['ig_user_id']}/conversations", params)
    except RuntimeError as e:
        log.warning("%s: /ig/conversations не дал переписки (%s), пробую /me", acc["name"], e)
        data = _get(acc, "me/conversations", params)
    out = list(data.get("data", []))
    while len(out) < max_convs and (data.get("paging") or {}).get("next"):
        r = httpx.get(data["paging"]["next"], timeout=60)
        data = instagram._check(r)
        out += data.get("data", [])
    return out[:max_convs]


def _audio_url(m: dict) -> str:
    for a in (m.get("attachments") or {}).get("data", []):
        url = (a.get("audio_data") or {}).get("url") or (a.get("file_url") if "audio" in (a.get("mime_type") or a.get("type") or "") else "")
        if url:
            return url
    return ""


def collect(max_convs: int = 60, max_audio: int = 80) -> dict:
    """Скачивает переписки и расшифровывает голосовые. Возвращает {страница: [диалоги]}"""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    result, audio_left = {}, max_audio
    for acc in accounts.all_(True):
        if not instagram.connected(acc):
            continue
        STATUS["step"] = f"Скачиваю переписки @{acc['name']}"
        try:
            convs = _conversations(acc, max_convs)
        except Exception as e:
            result[acc["name"]] = {"error": str(e)}
            continue
        dialogs = []
        for c in convs:
            msgs = sorted((c.get("messages") or {}).get("data", []), key=lambda m: m.get("created_time", ""))
            lines = []
            for m in msgs:
                frm = m.get("from") or {}
                ours = frm.get("id") == acc["ig_user_id"] or (frm.get("username") or "").lower() == acc["name"].lower()
                text, audio_file = (m.get("message") or "").strip(), ""
                url = _audio_url(m)
                if url and audio_left > 0 and voice.can_transcribe():
                    audio_left -= 1
                    STATUS["step"] = f"Слушаю голосовые @{acc['name']} (осталось {audio_left})"
                    try:
                        p = voice.download(url, ".mp4")
                        if ours:
                            audio_file = str(AUDIO_DIR / f"{m['id'][-24:].replace('/', '_')}.mp4")
                            shutil.copy(p, audio_file)
                        text = (text + " " if text else "") + "[голосовое] " + voice.transcribe(p)
                    except Exception as e:
                        log.warning("Не расшифровал голосовое: %s", e)
                        text = text or "[голосовое — не расшифровано]"
                elif url:
                    text = text or "[голосовое]"
                if not text:
                    continue
                lines.append({"who": "we" if ours else "client", "text": text[:800], "id": m.get("id", ""),
                              "audio": audio_file, "time": m.get("created_time", "")})
            if any(x["who"] == "we" for x in lines) and any(x["who"] == "client" for x in lines):
                dialogs.append(lines)
        result[acc["name"]] = {"dialogs": dialogs, "fetched": len(convs)}
    RAW_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def _transcript(raw: dict, limit_chars: int = 90000) -> tuple[str, dict]:
    """Текст для ИИ + справочник голосовых хозяина v1, v2… → файл"""
    parts, voices, n = [], {}, 0
    for page, d in raw.items():
        for dlg in d.get("dialogs", []):
            rows = []
            for x in dlg:
                tag = ""
                if x["who"] == "we" and x.get("audio"):
                    n += 1
                    voices[f"v{n}"] = x["audio"]
                    tag = f" (голосовое v{n})"
                rows.append(f"{'Мы' if x['who'] == 'we' else 'Клиент'}{tag}: {x['text']}")
            parts.append(f"### @{page}\n" + "\n".join(rows))
    text = "\n\n".join(parts)
    return text[:limit_chars], voices


SYSTEM = """Ты изучаешь, как владелец салона красоты сам отвечает клиентам в директе Instagram, чтобы бот отвечал так же.
Тебе дают реальные диалоги: «Клиент» — клиент, «Мы» — владелец/администратор. Некоторые ответы «Мы» были голосовыми (v1, v2… — это их расшифровка).
Верни ТОЛЬКО JSON:
{
 "style": "5–8 предложений: как они пишут — обращение, длина, эмодзи, типичные фразы, как ведут к записи, чего избегают",
 "greeting": "типичный первый ответ на «здравствуйте/привет» их словами",
 "default_reply": "их типичный ответ, когда вопрос непонятен / нужно позвать мастера",
 "rules": [ {"topic": "о чём вопрос", "keywords": ["3–8 коротких основ слов, нижний регистр, как пишут клиенты, с ошибками"],
             "reply": "ответ их словами и в их стиле, 1–4 предложения", "voice": "v3 или пусто"} ]
}
Правила:
- 6–20 правил по самым частым вопросам: что это за процедура, вредно ли, сколько держится, сколько длится, подходит ли мужчинам/на короткие/тонкие волосы, уход после, как записаться, оплата, парковка и т.п.
- НЕ делай правил про цены, адрес и запись на время — это уже настроено отдельно.
- Ответы бери из того, что они реально писали/говорили, не выдумывай факты, цены и обещания. Не вставляй имена клиентов, телефоны и даты.
- keywords не должны быть слишком общими (не «волос», «сколько», «здравствуйте»), чтобы правило не срабатывало на всё подряд.
- "voice": укажи vN, только если это голосовое хозяина отвечает ровно на эту тему и без личных деталей клиента; иначе пусто."""


def analyze(raw: dict) -> dict:
    text, voices = _transcript(raw)
    if not text.strip():
        raise RuntimeError("Не нашёл переписок, где отвечали вы")
    out = ai._json(ai.ask(SYSTEM, text, 4000))
    if not out.get("rules"):
        raise RuntimeError("ИИ не смог составить ответы")
    out["_voices"] = voices
    return out


def apply(res: dict) -> dict:
    """Записывает выученное в настройки директа (старые — в резервную копию)"""
    cfg = dm.load_rules()
    backup = settings.CONFIG_DIR / f"replies.backup-{datetime.now():%Y%m%d-%H%M}.json"
    backup.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    keep = [r for r in cfg.get("rules", []) if not r.get("learned")]
    learned = []
    for r in res.get("rules", []):
        kw = [k.strip().lower() for k in r.get("keywords", []) if len(k.strip()) >= 3]
        if kw and r.get("reply"):
            learned.append({"keywords": kw, "reply": r["reply"].strip(), "learned": True,
                            "topic": r.get("topic", ""), "voice_ref": r.get("voice", "")})
    if res.get("greeting"):
        learned.append({"keywords": ["здравствуйте", "здраствуйте", "привет", "добрый день", "добрый вечер", "салам",
                                     "assalomu", "hello"], "reply": res["greeting"].strip(), "learned": True,
                        "topic": "приветствие", "greeting": True})
    cfg["rules"] = keep + learned
    if res.get("default_reply"):
        cfg["default_reply"] = res["default_reply"].strip()
    if res.get("style"):
        cfg["learned_style"] = res["style"].strip()
        base = cfg.get("ai_instructions", "").split("\n\nКак мы отвечаем:")[0]
        cfg["ai_instructions"] = base + "\n\nКак мы отвечаем: " + res["style"].strip()
    dm.save_rules(cfg)
    clips = voice.clips()  # голосовые на старых номерах выученных правил больше не подходят
    for i in range(len(keep), len(keep) + 40):
        clips.pop(f"rule:{i}", None)
    voice.CLIPS_FILE.write_text(json.dumps(clips, ensure_ascii=False, indent=2), encoding="utf-8")
    voices, n_voice = res.get("_voices", {}), 0
    for i, r in enumerate(cfg["rules"]):
        ref = r.get("voice_ref")
        if ref and voices.get(ref) and Path(voices[ref]).exists():
            try:
                voice.set_clip(f"rule:{i}", Path(voices[ref]))
                n_voice += 1
            except Exception as e:
                log.warning("Не сохранил голосовое: %s", e)
    return {"rules": len(learned), "voices": n_voice, "style": res.get("style", ""),
            "topics": [r.get("topic", "") for r in learned], "backup": backup.name}


def run() -> None:
    STATUS.update(state="running", step="Начинаю", error="", result=None)
    try:
        if not ai.available():
            raise RuntimeError("Нужен ключ Claude (ANTHROPIC_API_KEY) для разового анализа")
        raw = collect()
        errors = {p: d["error"] for p, d in raw.items() if "error" in d}
        n = sum(len(d.get("dialogs", [])) for d in raw.values())
        STATUS["step"] = f"ИИ изучает {n} переписок"
        if not n:
            info = "; ".join(f"@{p}: {d.get('error') or f"скачано {d.get('fetched', 0)}, с вашими ответами {len(d.get('dialogs', []))}"}"
                             for p, d in raw.items())
            raise RuntimeError("Не нашёл переписок, где отвечали вы. " + info)
        res = analyze(raw)
        out = apply(res)
        out.update(dialogs=n, errors=errors,
                   per_page={p: len(d.get("dialogs", [])) for p, d in raw.items()})
        STATUS.update(state="done", step="Готово", result=out)
    except Exception as e:
        log.exception("Обучение по перепискам не удалось")
        STATUS.update(state="error", error=str(e))


def start() -> dict:
    if STATUS["state"] == "running":
        return STATUS
    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.2)
    return STATUS
