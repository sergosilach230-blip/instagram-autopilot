"""Коннектор для Claude (протокол MCP, только чтение).
Наблюдатель добавляет ссылку /mcp/<токен> в Claude → Настройки → Коннекторы → Добавить свой коннектор."""
import json
from . import analytics, booking, db, viewers

PROTOCOLS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

TOOLS = [
    {"name": "list_pages", "description": "Список страниц Instagram, которые можно смотреть",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "page_stats", "description": "Статистика публикаций (просмотры, лайки, сохранения, лучшее время, топ видео)",
     "inputSchema": {"type": "object", "properties": {
         "page": {"type": "string", "description": "Название страницы; пусто — все"},
         "days": {"type": "integer", "description": "За сколько дней, по умолчанию 30"}}}},
    {"name": "bookings_report", "description": "Записи клиентов: сколько всего, с каких публикаций и реклам записались, сколько через голосовые",
     "inputSchema": {"type": "object", "properties": {
         "page": {"type": "string"}, "days": {"type": "integer"}}}},
    {"name": "recent_bookings", "description": "Последние записи клиентов с источником",
     "inputSchema": {"type": "object", "properties": {"page": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "content_plan", "description": "Запланированные и недавние публикации (посты и сторис)",
     "inputSchema": {"type": "object", "properties": {"page": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "recent_messages", "description": "Последние сообщения в директе и ответы бота",
     "inputSchema": {"type": "object", "properties": {"page": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "references", "description": "Разборы референсов (чужих удачных видео)",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
]


def _pick(v: dict, page: str | None) -> list[dict]:
    accs = viewers.allowed_accounts(v)
    if page:
        p = page.lower().lstrip("@")
        accs = [a for a in accs if p in a["name"].lower()] or []
    return accs


def _call(v: dict, name: str, args: dict):
    page, limit, days = args.get("page"), int(args.get("limit") or 20), int(args.get("days") or 30)
    accs = _pick(v, page)
    ids = [a["id"] for a in accs]
    if not ids:
        return "Нет доступа к этой странице или страница не найдена."
    q = ",".join("?" * len(ids))
    if name == "list_pages":
        return [{"name": a["name"], "topic": a["topic"], "connected": bool(a["token"]),
                 "window": f"{a['window_start']}–{a['window_end']}"} for a in accs]
    if name == "page_stats":
        return {a["name"]: analytics.summary(days, a["id"]) for a in accs}
    if name == "bookings_report":
        return {a["name"]: {k: v2 for k, v2 in booking.report(a["id"], days).items() if k != "recent"} for a in accs}
    if name == "recent_bookings":
        out = []
        for a in accs:
            out += [{"page": a["name"], "client": b["client_name"], "service": b["service"], "time": b["start_at"][:16],
                     "source": b["source"], "via_voice": bool(b["via_voice"]), "created": b["created_at"]}
                    for b in booking.report(a["id"], 3650, limit)["recent"]]
        return sorted(out, key=lambda x: x["created"], reverse=True)[:limit]
    if name == "content_plan":
        rows = db.rows(f"SELECT p.media_type, p.caption, p.publish_at, p.status, a.name FROM posts p "
                       f"JOIN accounts a ON a.id=p.account_id WHERE p.account_id IN ({q}) "
                       f"ORDER BY p.publish_at DESC LIMIT ?", (*ids, limit))
        return rows
    if name == "recent_messages":
        return db.rows(f"SELECT m.created_at, a.name AS page, m.text, m.reply, m.source, m.voice FROM messages m "
                       f"JOIN accounts a ON a.id=m.account_id WHERE m.account_id IN ({q}) "
                       f"ORDER BY m.id DESC LIMIT ?", (*ids, limit))
    if name == "references":
        return db.rows("SELECT created_at, note, pages, analysis FROM refs ORDER BY id DESC LIMIT ?", (limit,))
    raise ValueError(f"Неизвестный инструмент {name}")


def handle(token: str, msg: dict) -> dict | None:
    v = viewers.by_token(token)
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if mid is None:  # уведомления — ответ не нужен
        return None
    if not v:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32001, "message": "Доступ закрыт"}}
    if method == "initialize":
        ver = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": ver if ver in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "instagram-autopilot", "version": "1.0"},
            "instructions": f"Статистика Instagram-страниц для «{v['name']}». Только чтение."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {**t, "annotations": {"readOnlyHint": True}} for t in TOOLS]}}
    if method == "tools/call":
        try:
            data = _call(v, params.get("name", ""), params.get("arguments") or {})
            text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text[:60000]}]}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"Ошибка: {e}"}],
                                                           "isError": True}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Метод не поддерживается: {method}"}}
