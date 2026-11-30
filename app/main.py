"""Сервер: панель управления + приём сообщений от Instagram"""
import json
import logging
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import ai, db, dm, instagram, publisher, settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
THEME_FILE = settings.CONFIG_DIR / "theme.json"
STATIC = settings.ROOT / "app" / "static"
ALLOWED = {".jpg", ".jpeg", ".png", ".mp4", ".mov"}

app = FastAPI(title="Instagram Autopilot")
app.mount("/media", StaticFiles(directory=settings.MEDIA_DIR), name="media")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
scheduler = BackgroundScheduler(timezone=settings.TIMEZONE)


@app.on_event("startup")
def startup():
    db.init()
    scheduler.add_job(publisher.publish_due, "interval", minutes=1, id="publish", max_instances=1)
    if settings.IG_ACCESS_TOKEN:
        scheduler.add_job(instagram.refresh_token, "interval", days=7, id="token")
    scheduler.start()


@app.on_event("shutdown")
def shutdown():
    scheduler.shutdown(wait=False)


def auth(x_password: str = Header(default="")):
    if x_password != settings.DASHBOARD_PASSWORD:
        raise HTTPException(401, "Неверный пароль")


# ---------- Панель ----------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status", dependencies=[Depends(auth)])
def status():
    return {"instagram_connected": bool(settings.IG_ACCESS_TOKEN and settings.IG_USER_ID),
            "ai_available": ai.available(), "timezone": settings.TIMEZONE}


# ---------- Публикации ----------
@app.get("/api/posts", dependencies=[Depends(auth)])
def list_posts():
    return db.rows("SELECT * FROM posts ORDER BY publish_at DESC")


@app.post("/api/posts", dependencies=[Depends(auth)])
async def create_post(file: UploadFile = File(...), caption: str = Form(""),
                      media_type: str = Form("IMAGE"), publish_at: str = Form(...)):
    ext = "." + file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED:
        raise HTTPException(400, "Нужен файл jpg, png, mp4 или mov")
    if media_type not in ("IMAGE", "REELS", "STORIES"):
        raise HTTPException(400, "Тип: IMAGE, REELS или STORIES")
    when = datetime.fromisoformat(publish_at)
    if when.tzinfo is None:
        when = when.replace(tzinfo=ZoneInfo(settings.TIMEZONE))
    name = f"{uuid.uuid4().hex}{ext}"
    (settings.MEDIA_DIR / name).write_bytes(await file.read())
    pid = db.execute("INSERT INTO posts(media_file, media_type, caption, publish_at) VALUES(?,?,?,?)",
                     (name, media_type, caption, when.isoformat()))
    return {"id": pid}


@app.post("/api/posts/{pid}/publish-now", dependencies=[Depends(auth)])
def publish_now(pid: int):
    posts = db.rows("SELECT * FROM posts WHERE id=?", (pid,))
    if not posts:
        raise HTTPException(404, "Пост не найден")
    scheduler.add_job(publisher.publish_post, args=[posts[0]])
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


@app.get("/api/messages", dependencies=[Depends(auth)])
def get_messages():
    return db.rows("SELECT * FROM messages ORDER BY id DESC LIMIT 200")


@app.post("/api/replies/test", dependencies=[Depends(auth)])
async def test_reply(request: Request):
    text = (await request.json()).get("text", "")
    reply, source = dm.choose_reply("test-user", text)
    return {"reply": reply, "source": source}


# ---------- Оформление ----------
@app.get("/api/theme")
def get_theme():
    return json.loads(THEME_FILE.read_text(encoding="utf-8"))


@app.put("/api/theme", dependencies=[Depends(auth)])
async def put_theme(request: Request):
    THEME_FILE.write_text(json.dumps(await request.json(), ensure_ascii=False, indent=2),
                          encoding="utf-8")
    return {"ok": True}


@app.post("/api/theme/ai", dependencies=[Depends(auth)])
async def theme_by_request(request: Request):
    if not ai.available():
        raise HTTPException(400, "Добавьте ANTHROPIC_API_KEY в .env")
    new = ai.restyle_theme(get_theme(), (await request.json()).get("request", ""))
    THEME_FILE.write_text(json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")
    return new


# ---------- Вебхук Instagram ----------
@app.get("/webhook")
def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
           challenge: str = Query("", alias="hub.challenge")):
    if mode == "subscribe" and token == settings.WEBHOOK_VERIFY_TOKEN:
        return PlainTextResponse(challenge)
    raise HTTPException(403, "Неверный токен")


@app.post("/webhook")
async def webhook(request: Request):
    body = await request.body()
    if not dm.signature_ok(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403, "Неверная подпись")
    dm.handle_webhook(json.loads(body or b"{}"))
    return {"ok": True}
