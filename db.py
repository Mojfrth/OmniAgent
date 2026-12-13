import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from croniter import croniter

DB_PATH = Path(__file__).parent / "data" / "harness.db"
DB_TIME = "%Y-%m-%d %H:%M:%S"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY,
    source     TEXT NOT NULL,                 -- who woke the agent: 'cli', later 'telegram', 'timer'
    text       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending',  -- pending -> processing -> done | failed
    reply      TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sessions (
    key        TEXT PRIMARY KEY,              -- a conversation, e.g. 'chat'
    session_id TEXT NOT NULL,                 -- the engine's session id
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS outbox (
    id         INTEGER PRIMARY KEY,
    channel    TEXT NOT NULL,                 -- where it goes: 'cli', later 'telegram'
    text       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending', -- pending -> sent
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS timers (
    id         INTEGER PRIMARY KEY,
    prompt     TEXT NOT NULL,                  -- what the agent should do when it fires
    due_at     TEXT NOT NULL,                  -- UTC, same format as CURRENT_TIMESTAMP
    cron       TEXT,                            -- recurring cron expression in local time
    status     TEXT NOT NULL DEFAULT 'pending', -- pending -> fired | cancelled
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS approvals (
    id         INTEGER PRIMARY KEY,
    channel    TEXT NOT NULL,
    request    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending', -- pending -> approved | denied | expired
    shown      INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def next_run(cron):
    """Return the next cron match, computed from now in local time, as UTC text."""
    local_now = datetime.now().astimezone()
    next_local = croniter(cron, local_now).get_next(datetime)
    return next_local.astimezone(timezone.utc).strftime(DB_TIME)


def last_channel(db):
    """Return the channel the person last used, defaulting to the CLI."""
    row = db.execute("""
        SELECT source FROM events
        WHERE source IN ('cli', 'telegram')
        ORDER BY id DESC LIMIT 1
    """).fetchone()
    return row["source"] if row else "cli"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, isolation_level=None)  # autocommit
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
    db.executescript(SCHEMA)
    # Migrate databases created before recurring schedules were supported.
    timer_columns = {row["name"] for row in db.execute("PRAGMA table_info(timers)")}
    if "cron" not in timer_columns:
        db.execute("ALTER TABLE timers ADD COLUMN cron TEXT")
    return db