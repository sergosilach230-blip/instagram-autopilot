"""Сервер: панель управления, вебхук Instagram, планировщик и Telegram-бот"""
import json
import logging
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import (BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query,
                     Request, UploadFile)
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import mcp_server, viewers, oauth, accounts, ai, analytics, booking, calendar_api, content, db, dm, instagram, publisher, settings, telegram_bot, voice

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
THEME_FILE = settings.CONFIG_DIR / "theme.json"
STATIC = settings.ROOT / "app" / "static"
ALLOWED = {".jpg", ".jpeg", ".png", ".mp4", ".mov"}

app = FastAPI(title="Instagram Autopilot")
app.mount("/media", StaticFiles(directory=settings.MEDIA_DIR), name="media")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
scheduler = BackgroundScheduler(timezone=settings.get("TIMEZONE"))


def _safe(fn):
    def wrapper():
        try:
            fn()
        except Exception as e:
            logging.getLogger("jobs").error("%s: %s", fn.__name__, e)
    wrapper.__name__ = fn.__name__
    return wrapper


def daily_report():
    analytics.sync()
    telegram_bot.notify_admins(analytics.report_text(1))


def weekly_report():
    analytics.sync()
    text = analytics.report_text(7)
    if ai.available():
        text += "\n\n💡 Идеи на неделю:\n" + analytics.advice()
    telegram_bot.notify_admins(text)


def schedule_reports():
    cfg = content.load()
    h, m = map(int, cfg.get("daily_report_time", "21:00").split(":"))
    scheduler.add_job(_safe(daily_report), "cron", hour=h, minute=m, id="daily", replace_existing=True)
    scheduler.add_job(_safe(weekly_report), "cron", day_of_week=cfg.get("weekly_report_day", "sun"),
                      hour=h, minute=m + 1 if m < 59 else m, id="weekly", replace_existing=True)


@app.on_event("startup")
def startup():
    db.init()
    accounts.migrate_from_settings()
    scheduler.add_job(_safe(publisher.publish_due), "interval", minutes=1, id="publish", max_instances=1)
    scheduler.add_job(_safe(analytics.sync), "interval", hours=3, id="sync")
    scheduler.add_job(_safe(instagram.refresh_tokens), "interval", days=7, id="token")
    schedule_reports()
    scheduler.start()
    telegram_bot.start()


@app.on_event("shutdown")
def shutdown():
    scheduler.shutdown(wait=False)


def who(x_password: str = Header(default="")) -> dict:
    """Кто зашёл: хозяин (полный доступ) или наблюдатель (только просмотр)"""
    if x_password and x_password == settings.get("DASHBOARD_PASSWORD"):
        return {"role": "admin", "viewer": None}
    v = viewers.by_password(x_password)
    if v:
        return {"role": "viewer", "viewer": v}
    raise HTTPException(401, "Неверный пароль")


def auth(u: dict = Depends(who)):
    if u["role"] != "admin":
        raise HTTPException(403, "Только просмотр")


def _ids(u: dict) -> list[int] | None:
    return viewers.page_ids(u["viewer"])


def _scope(u: dict, account_id: int):
    """Какие страницы можно показать: одна выбранная, все разрешённые или все"""
    ids = _ids(u)
    if account_id:
        if ids is not None and account_id not in ids:
            raise HTTPException(403, "Нет доступа к этой странице")
        return account_id
    return ids  # None = все


VERSION = str(int(max(f.stat().st_mtime for f in STATIC.iterdir())))


@app.middleware("http")
async def no_stale_cache(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"  # после обновления браузер всегда берёт свежие файлы
    return resp


_LEGAL = """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{font-family:system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 16px;line-height:1.6;color:#222}}</style></head>
<body>{body}</body></html>"""

PRIVACY = """<h1>Политика конфиденциальности / Privacy Policy</h1>
<p>Сервис «Autopilot Salons» помогает салонам красоты Hair Couture, PERM MEN, Ksenia Hair Expert и Pumping.uz
отвечать клиентам в Instagram Direct, записывать их на услуги и публиковать контент.</p>
<h2>Какие данные мы получаем</h2>
<p>Через официальный API Meta мы получаем сообщения, которые вы отправляете нашим страницам в Instagram
(текст и голосовые), ваш идентификатор и имя пользователя Instagram, а также сведения о рекламе или публикации,
с которой вы нам написали. Если вы записываетесь, мы сохраняем указанные вами имя, телефон, услугу и время.</p>
<h2>Зачем</h2>
<p>Только чтобы ответить вам, записать на услугу, напомнить о записи и понять, какая публикация или реклама
помогла вам нас найти. Мы не продаём и не передаём ваши данные третьим лицам, кроме сервисов, которые нужны для работы
(Meta, Google Календарь, Anthropic для анализа без передачи ваших контактов).</p>
<h2>Хранение и удаление</h2>
<p>Данные хранятся на нашем сервере не дольше 2 лет. Чтобы удалить свои данные, напишите «удалите мои данные»
в Direct любой из наших страниц или следуйте инструкции на странице <a href="/data-deletion">удаления данных</a>.</p>
<hr><p lang="en">We receive the messages you send to our Instagram pages via the official Meta API, your Instagram ID and
username, and the ad or post you came from. If you book, we store the name, phone, service and time you provide.
We use this only to reply, book and remind you, and to measure which posts and ads work. We do not sell your data.
To delete your data, message "delete my data" to any of our pages or see <a href="/data-deletion">data deletion</a>.</p>"""

DELETION = """<h1>Удаление данных / Data deletion</h1>
<p>Чтобы удалить все ваши данные (переписку, запись, контакты), напишите «удалите мои данные» в Direct любой из наших
страниц в Instagram: @hair.couture.salon, @perm.men, @ksenia_hair_expert_, @pumping.uz. Мы удалим их в течение 7 дней
и подтвердим в ответном сообщении.</p>
<p lang="en">To delete all your data, send "delete my data" in Instagram Direct to any of our pages. We will delete it
within 7 days and confirm by message.</p>"""


@app.get("/privacy")
def privacy_page():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_LEGAL.format(title="Политика конфиденциальности", body=PRIVACY))


@app.get("/data-deletion")
def deletion_page():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_LEGAL.format(title="Удаление данных", body=DELETION))


@app.get("/")
def index():
    from fastapi.responses import HTMLResponse
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    html = html.replace("/static/app.js", f"/static/app.js?v={VERSION}").replace("/static/style.css", f"/static/style.css?v={VERSION}")
    return HTMLResponse(html)


@app.get("/api/status")
def status(u: dict = Depends(who)):
    accs = [a for a in accounts.all_(True) if _ids(u) is None or a["id"] in _ids(u)]
    return {"instagram_connected": any(instagram.connected(a) for a in accs),
            "pages": len(accs), "pages_connected": sum(instagram.connected(a) for a in accs),
            "ai_available": ai.available(),
            "voice_in": voice.can_transcribe(), "voice_out": voice.can_speak(),
            "telegram": bool(settings.get("TELEGRAM_BOT_TOKEN")), "timezone": settings.get("TIMEZONE"),
            "role": u["role"], "viewer_name": (u["viewer"] or {}).get("name", "")}


# ---------- Публикации ----------
@app.get("/api/posts")
def list_posts(u: dict = Depends(who)):
    rows = db.rows("SELECT p.*, a.name AS account_name FROM posts p LEFT JOIN accounts a ON a.id=p.account_id "
                   "ORDER BY p.publish_at DESC LIMIT 300")
    ids = _ids(u)
    return rows if ids is None else [r for r in rows if r["account_id"] in ids]


@app.get("/api/next-slot", dependencies=[Depends(auth)])
def next_slot(account_id: int = 0, media_type: str = "REELS"):
    acc = accounts.get(account_id) or accounts.default()
    return {"at": content.next_free_slot(acc, media_type).strftime("%Y-%m-%dT%H:%M")}


# ---------- Страницы ----------
@app.get("/api/accounts")
def list_accounts(u: dict = Depends(who)):
    return [accounts.public(a) for a in viewers.allowed_accounts(u["viewer"])]


@app.put("/api/accounts", dependencies=[Depends(auth)])
async def save_account(request: Request):
    data = await request.json()
    if not (data.get("name") or "").strip():
        raise HTTPException(400, "Нужно название страницы")
    return {"id": accounts.save(data)}


@app.post("/api/accounts/{acc_id}/connect", dependencies=[Depends(auth)])
def connect_account(acc_id: int):
    if not oauth.ready():
        raise HTTPException(400, "Сначала впишите в ⚙︎ ID приложения, ID конфигурации и секрет приложения Meta")
    return {"url": oauth.start_url(acc_id)}


@app.get("/oauth/instagram/callback")
def oauth_callback(code: str = "", state: str = "", error_description: str = ""):
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote
    if not code:
        return RedirectResponse(f"/?connect_error={quote(error_description or 'Отменено')}")
    try:
        names = oauth.finish(code, state)
        return RedirectResponse(f"/?connected={quote(', '.join('@' + n for n in names if n))}")
    except Exception as e:
        return RedirectResponse(f"/?connect_error={quote(str(e)[:200])}")


@app.delete("/api/accounts/{acc_id}", dependencies=[Depends(auth)])
def delete_account(acc_id: int):
    accounts.delete(acc_id)
    return {"ok": True}


@app.post("/api/posts", dependencies=[Depends(auth)])
async def create_post(file: UploadFile = File(...), caption: str = Form(""),
                      media_type: str = Form("IMAGE"), publish_at: str = Form(...),
                      auto_caption: str = Form(""), account_id: int = Form(0)):
    ext = "." + file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED:
        raise HTTPException(400, "Нужен файл jpg, png, mp4 или mov")
    if media_type not in ("IMAGE", "REELS", "STORIES"):
        raise HTTPException(400, "Тип: IMAGE, REELS или STORIES")
    when = datetime.fromisoformat(publish_at)
    if when.tzinfo is None:
        when = when.replace(tzinfo=ZoneInfo(settings.get("TIMEZONE")))
    acc = accounts.get(account_id) or accounts.default()
    if auto_caption == "1":
        caption = content.make_caption(caption, cfg=accounts.content_cfg(acc))
    name = f"{uuid.uuid4().hex}{ext}"
    (settings.MEDIA_DIR / name).write_bytes(await file.read())
    pid = db.execute("INSERT INTO posts(account_id, media_file, media_type, caption, publish_at) VALUES(?,?,?,?,?)",
                     (acc["id"] if acc else None, name, media_type, caption, when.isoformat()))
    return {"id": pid, "caption": caption}


@app.post("/api/posts/{pid}/publish-now", dependencies=[Depends(auth)])
def publish_now(pid: int):
    posts = db.rows("SELECT * FROM posts WHERE id=?", (pid,))
    if not posts:
        raise HTTPException(404, "Пост не найден")
    scheduler.add_job(publisher.publish_post, args=[posts[0]])
    return {"ok": True}


@app.post("/api/posts/{pid}/approve", dependencies=[Depends(auth)])
def approve(pid: int):
    posts = db.rows("SELECT * FROM posts WHERE id=? AND status='pending'", (pid,))
    if not posts:
        raise HTTPException(404, "Нет такого поста на одобрении")
    when = datetime.fromisoformat(posts[0]["publish_at"])
    if when <= datetime.now(ZoneInfo("UTC")):
        when = content.next_free_slot(accounts.get(posts[0]["account_id"]), posts[0]["media_type"], exclude_post=pid)
    db.execute("UPDATE posts SET status='scheduled', publish_at=? WHERE id=?", (when.isoformat(), pid))
    return {"ok": True}


@app.delete("/api/posts/{pid}", dependencies=[Depends(auth)])
def delete_post(pid: int):
    posts = db.rows("SELECT * FROM posts WHERE id=?", (pid,))
    if posts:
        (settings.MEDIA_DIR / posts[0]["media_file"]).unlink(missing_ok=True)
        db.execute("DELETE FROM posts WHERE id=?", (pid,))
    return {"ok": True}


# ---------- Директ ----------
@app.get("/api/replies", dependencies=[Depends(auth)])
def get_replies():
    return dm.load_rules()


@app.put("/api/replies", dependencies=[Depends(auth)])
async def put_replies(request: Request):
    dm.save_rules(await request.json())
    return {"ok": True}


@app.get("/api/messages")
def get_messages(u: dict = Depends(who)):
    rows = db.rows("SELECT * FROM messages ORDER BY id DESC LIMIT 200")
    ids = _ids(u)
    return rows if ids is None else [r for r in rows if r["account_id"] in ids]


@app.post("/api/replies/test", dependencies=[Depends(auth)])
async def test_reply(request: Request):
    body = await request.json()
    is_voice = bool(body.get("voice"))
    reply, source = dm.choose_reply("test-user", body.get("text", ""), is_voice, accounts.default())
    audio = ""
    if reply and body.get("speak") and voice.can_speak():
        try:
            audio = voice.speak(reply)
        except Exception as e:
            raise HTTPException(400, f"Не удалось озвучить: {e}")
    return {"reply": reply, "source": source, "audio": audio,
            "would_voice": dm.want_voice_reply(is_voice)}


# ---------- Аналитика и референсы ----------
@app.get("/api/analytics")
def get_analytics(days: int = 30, account_id: int = 0, u: dict = Depends(who)):
    return analytics.summary(days, _scope(u, account_id))


@app.put("/api/ads/report", dependencies=[Depends(auth)])
async def ads_report_put(request: Request):
    from . import ads_report
    return ads_report.save(await request.json())


@app.get("/api/ads/report")
def ads_report_get(u: dict = Depends(who)):
    from . import ads_report
    data = ads_report.get()
    ids = _ids(u)
    if ids is not None:
        names = {a["name"] for a in accounts.all_() if a["id"] in ids}
        data = {k: ([r for r in v if (r.get("page") if isinstance(r, dict) else r) in names]) for k, v in data.items()}
    return data


@app.post("/api/dm/learn", dependencies=[Depends(auth)])
def dm_learn_start():
    from . import dm_learn
    return dm_learn.start()


@app.get("/api/dm/learn", dependencies=[Depends(auth)])
def dm_learn_status():
    from . import dm_learn
    return dm_learn.STATUS


@app.post("/api/analytics/sync", dependencies=[Depends(auth)])
def sync_analytics():
    try:
        return {"synced": analytics.sync()}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/analytics/advice", dependencies=[Depends(auth)])
def get_advice():
    return {"text": analytics.advice()}


@app.get("/api/references")
def get_references(u: dict = Depends(who)):
    return db.rows("SELECT * FROM refs ORDER BY id DESC LIMIT 50")


# ---------- Записи клиентов ----------
@app.get("/api/bookings")
def get_bookings(account_id: int = 0, days: int = 3650, limit: int = 50, u: dict = Depends(who)):
    return booking.report(_scope(u, account_id), days, limit=min(max(limit, 1), 100000))


@app.get("/api/bookings/slots", dependencies=[Depends(auth)])
def get_slots(account_id: int, date: str, service: str = ""):
    acc = accounts.get(account_id)
    if not acc:
        raise HTTPException(404, "Нет такой страницы")
    try:
        return {"free": booking.free_slots(acc, date, service)}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/bookings", dependencies=[Depends(auth)])
async def add_booking(request: Request):
    """Ручная запись (например, клиент позвонил) — тоже попадает в таблицу"""
    b = await request.json()
    acc = accounts.get(b.get("account_id"))
    if not acc:
        raise HTTPException(400, "Выберите страницу")
    src = {"kind": b.get("source_kind") or "direct", "title": b.get("source_title", ""), "url": b.get("source_url", ""),
           "media_id": "", "ad_id": ""}
    res = booking.book(acc, "", b.get("client_name", ""), b.get("phone", ""), b.get("service", ""),
                       b.get("start", ""), created_by="manual", source=src)
    if not res["ok"]:
        raise HTTPException(400, res["error"])
    return res


@app.delete("/api/bookings/{bid}", dependencies=[Depends(auth)])
def cancel_booking(bid: int):
    db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
    return {"ok": True}


@app.get("/api/bookings.csv")
def bookings_csv(account_id: int = 0, u: dict = Depends(who)):
    import csv, io
    from fastapi.responses import Response
    r = booking.report(_scope(u, account_id), limit=100000)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Создано", "Страница", "Клиент", "Телефон", "Услуга", "Время", "Источник", "Ссылка", "Как", "Кто записал"])
    for b in r["recent"]:
        w.writerow([b["created_at"], b["account"], b["client_name"], b["phone"], b["service"], b["start_at"][:16],
                    b["source"], b["source_url"], "голосом" if b["via_voice"] else "текстом",
                    "бот" if b["created_by"] == "bot" else "вручную"])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=zapisi.csv"})


# ---------- Наблюдатели и коннектор Claude ----------
@app.get("/api/viewers", dependencies=[Depends(auth)])
def list_viewers():
    return [viewers.public(v) for v in viewers.all_()]


@app.post("/api/viewers", dependencies=[Depends(auth)])
async def add_viewer(request: Request):
    b = await request.json()
    if not (b.get("name") or "").strip():
        raise HTTPException(400, "Нужно имя")
    return viewers.create(b["name"].strip(), b.get("pages") or [])


@app.put("/api/viewers/{vid}", dependencies=[Depends(auth)])
async def edit_viewer(vid: int, request: Request):
    viewers.update_pages(vid, (await request.json()).get("pages") or [])
    return {"ok": True}


@app.delete("/api/viewers/{vid}", dependencies=[Depends(auth)])
def del_viewer(vid: int):
    viewers.delete(vid)
    return {"ok": True}


@app.post("/mcp/{token}")
async def mcp_endpoint(token: str, request: Request):
    from fastapi.responses import JSONResponse, Response
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
    if isinstance(body, list):
        out = [r for r in (mcp_server.handle(token, m) for m in body) if r]
        return JSONResponse(out) if out else Response(status_code=202)
    res = mcp_server.handle(token, body)
    return JSONResponse(res) if res else Response(status_code=202)


@app.get("/mcp/{token}")
def mcp_get(token: str):
    from fastapi.responses import Response
    return Response(status_code=405, headers={"Allow": "POST"})


# ---------- Настройки ----------
@app.get("/api/settings", dependencies=[Depends(auth)])
def get_settings():
    return {"fields": settings.masked(), "content": content.load(), "google_email": calendar_api.service_email(),
            "webhook_url": f"{settings.get('PUBLIC_BASE_URL')}/webhook", "oauth_redirect": oauth.redirect_uri()}


@app.put("/api/settings", dependencies=[Depends(auth)])
async def put_settings(request: Request):
    body = await request.json()
    settings.set_many({k: v for k, v in body.get("fields", {}).items() if v and "•••" not in v})
    if "content" in body:
        content.save(body["content"])
        schedule_reports()
    return {"ok": True}


# ---------- Оформление ----------
@app.get("/api/theme")
def get_theme():
    f = THEME_FILE if THEME_FILE.exists() else THEME_FILE.with_name("theme.default.json")
    return json.loads(f.read_text(encoding="utf-8"))


@app.put("/api/theme", dependencies=[Depends(auth)])
async def put_theme(request: Request):
    THEME_FILE.write_text(json.dumps(await request.json(), ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True}


@app.post("/api/theme/ai", dependencies=[Depends(auth)])
async def theme_by_request(request: Request):
    if not ai.available():
        raise HTTPException(400, "Добавьте ключ Claude в настройках")
    new = ai.restyle_theme(get_theme(), (await request.json()).get("request", ""))
    THEME_FILE.write_text(json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")
    return new


# ---------- Вебхук Instagram ----------
@app.get("/webhook")
def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
           challenge: str = Query("", alias="hub.challenge")):
    if mode == "subscribe" and token == settings.get("WEBHOOK_VERIFY_TOKEN"):
        return PlainTextResponse(challenge)
    raise HTTPException(403, "Неверный токен")


WEBHOOK_LOG: list = []  # последние входящие от Meta — для проверки, доходят ли сообщения


@app.get("/api/diag", dependencies=[Depends(auth)])
def diag(subscribe: int = 0):
    """Проверка связи с Instagram по каждой странице: профиль, подписка на директ, доступ к перепискам"""
    import httpx as _h
    out = {"app_secret_set": bool(settings.get("APP_SECRET")), "graph": settings.get("GRAPH_VERSION"),
           "webhooks_received": len(WEBHOOK_LOG), "pages": {}}
    for acc in accounts.all_():
        if not instagram.connected(acc):
            continue
        base, tok, ig = instagram._base(), acc["token"], acc["ig_user_id"]
        res = {}

        def call(name, method, path, **params):
            try:
                r = _h.request(method, f"{base}/{path}", params={**params, "access_token": tok}, timeout=30)
                res[name] = r.json() if r.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else r.text[:300]
            except Exception as e:
                res[name] = f"ошибка: {e}"

        call("profile", "GET", ig, fields="id,username")
        if subscribe:
            call("subscribe", "POST", f"{ig}/subscribed_apps",
                 subscribed_fields="messages,comments,messaging_referral,messaging_postbacks")
        call("subscribed_apps", "GET", f"{ig}/subscribed_apps")
        call("conversations", "GET", f"{ig}/conversations", platform="instagram", limit=1)
        call("me", "GET", "me", fields="id,name")
        call("permissions", "GET", "me/permissions")
        out["pages"][acc["name"]] = res
    return out


@app.get("/api/webhook/log", dependencies=[Depends(auth)])
def webhook_log():
    return WEBHOOK_LOG[-30:][::-1]


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks):
    body = await request.body()
    ok = dm.signature_ok(body, request.headers.get("x-hub-signature-256"))
    WEBHOOK_LOG.append({"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "signature_ok": ok,
                        "body": body[:600].decode("utf-8", "replace")})
    del WEBHOOK_LOG[:-50]
    if not ok:
        raise HTTPException(403, "Неверная подпись")
    data = json.loads(body or b"{}")
    if "sample" in data and "entry" not in data:  # тест из панели Meta
        smp = data["sample"]
        data = {"entry": [{"id": "", "changes" if smp.get("field") == "comments" else "messaging":
                           [smp] if smp.get("field") == "comments" else [smp.get("value", {})]}]}
    background.add_task(dm.handle_webhook, data)  # голосовые обрабатываются долго
    return {"ok": True}
