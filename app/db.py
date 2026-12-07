"""The FoxClipping database: one SQLite file. Simple to back up (copy the file) and free to run."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    email       TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    pw_hash     TEXT NOT NULL,
    plan        TEXT NOT NULL DEFAULT 'free',
    plan_until  REAL NOT NULL DEFAULT 0,
    is_admin    INTEGER NOT NULL DEFAULT 0,
    created     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token       TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created     REAL NOT NULL,
    expires     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL DEFAULT '',
    src_path    TEXT NOT NULL DEFAULT '',
    duration    REAL NOT NULL DEFAULT 0,
    width       INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    options     TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL DEFAULT 'queued',      -- queued, running, done, failed
    stage       TEXT NOT NULL DEFAULT '',
    progress    REAL NOT NULL DEFAULT 0,
    lang        TEXT NOT NULL DEFAULT '',
    error       TEXT NOT NULL DEFAULT '',
    charged     REAL NOT NULL DEFAULT 0,             -- seconds of credit taken for this video
    created     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
    id          TEXT PRIMARY KEY,
    video_id    TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    start       REAL NOT NULL,
    end_        REAL NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    hook        TEXT NOT NULL DEFAULT '',
    caption     TEXT NOT NULL DEFAULT '',
    score       INTEGER NOT NULL DEFAULT 0,
    layout      TEXT NOT NULL DEFAULT '',
    file        TEXT NOT NULL DEFAULT '',
    cover       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'queued'
);
CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    seconds     REAL NOT NULL,                       -- + added, - used
    reason      TEXT NOT NULL,
    ref         TEXT NOT NULL DEFAULT '',
    expires     REAL NOT NULL DEFAULT 0,             -- 0 = never
    grant_id    INTEGER NOT NULL DEFAULT 0,          -- for a use: the grant it was taken from
    created     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id          TEXT PRIMARY KEY,                    -- Razorpay order or subscription id
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,                       -- plan or topup
    item        TEXT NOT NULL,                       -- starter, pro, max, topup1
    amount      INTEGER NOT NULL,                    -- paise
    status      TEXT NOT NULL DEFAULT 'created',     -- created, paid, failed
    created     REAL NOT NULL,
    raw         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS videos_user ON videos(user_id, created);
CREATE INDEX IF NOT EXISTS clips_video ON clips(video_id, idx);
CREATE INDEX IF NOT EXISTS ledger_user ON ledger(user_id);
"""

_local = threading.local()
_init_lock = threading.Lock()
_ready = False


def connect() -> sqlite3.Connection:
    global _ready
    con = getattr(_local, "con", None)
    if con is None:
        settings.ensure_dirs()
        con = sqlite3.connect(settings.DB_FILE, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        _local.con = con
    if not _ready:
        with _init_lock:
            if not _ready:
                con.executescript(SCHEMA)
                _ready = True
    return con


def reset_for_tests() -> None:
    global _ready
    con = getattr(_local, "con", None)
    if con is not None:
        con.close()
    _local.con = None
    _ready = False


@contextmanager
def tx():
    con = connect()
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def one(sql: str, *args):
    row = connect().execute(sql, args).fetchone()
    return dict(row) if row else None


def all_(sql: str, *args) -> list:
    return [dict(r) for r in connect().execute(sql, args).fetchall()]


def run(sql: str, *args) -> None:
    connect().execute(sql, args)


def update(table: str, key: str, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
    connect().execute(f"UPDATE {table} SET {cols} WHERE id = ?", (*vals, key))


def now() -> float:
    return time.time()
