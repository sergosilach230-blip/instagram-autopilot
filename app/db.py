"""База данных SQLite: посты по расписанию и журнал директа"""
import sqlite3
from contextlib import contextmanager
from .settings import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_file TEXT NOT NULL,
    media_type TEXT NOT NULL,          -- IMAGE | REELS | STORIES
    caption TEXT DEFAULT '',
    publish_at TEXT NOT NULL,          -- ISO-время с часовым поясом
    status TEXT DEFAULT 'scheduled',   -- scheduled | publishing | published | error
    error TEXT DEFAULT '',
    ig_media_id TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id TEXT NOT NULL,
    text TEXT DEFAULT '',
    reply TEXT DEFAULT '',
    source TEXT DEFAULT '',            -- rule | ai | default | skipped
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql, args=()):
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid
