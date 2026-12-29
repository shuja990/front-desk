"""Storage. One SQLite file, plus small helpers.

Almost every table has a business_id. Every query must filter by it, so one
business can never see another's data.
"""

import json
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    name TEXT NOT NULL,
    profile TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'free',
    stripe_customer TEXT,
    connector_token TEXT UNIQUE NOT NULL,
    calendar_token TEXT UNIQUE NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,   -- 1 once they opened the link we emailed
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS logins (
    token_hash TEXT PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
-- Links sent by email. Each works once. See accounts.py.
CREATE TABLE IF NOT EXISTS links (
    code_hash TEXT PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,          -- confirm or reset
    expires_at INTEGER NOT NULL
);
-- Passwords and API keys for outside services. The value is always encrypted.
CREATE TABLE IF NOT EXISTS connections (
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (business_id, kind)
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    price TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
    text, document_id UNINDEXED, business_id UNINDEXED, tokenize = 'porter unicode61'
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,          -- file, postgres or mcp
    name TEXT NOT NULL,
    secret TEXT NOT NULL,        -- encrypted path, address or token
    allowed TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);
-- How-to guides written by the owner.
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    when_to_use TEXT NOT NULL,
    steps TEXT NOT NULL
);
-- Notes about returning customers.
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    key TEXT NOT NULL,           -- a hash of their browser's or phone's identity
    name TEXT NOT NULL DEFAULT '',
    contact TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,
    seen_at INTEGER NOT NULL,
    UNIQUE (business_id, key)
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,         -- long random text, so it cannot be guessed
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    channel TEXT NOT NULL,       -- chat, sms, phone or test
    contact TEXT NOT NULL DEFAULT '',
    external TEXT NOT NULL DEFAULT '',   -- the phone company's id for this call
    status TEXT NOT NULL DEFAULT 'ai',   -- ai, needs_human or human
    label TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    customer_key TEXT NOT NULL DEFAULT '',   -- links chats by the same browser or phone
    summary TEXT NOT NULL DEFAULT '',        -- the older part of a long chat, shortened
    summary_upto INTEGER NOT NULL DEFAULT 0, -- the last message that the summary covers
    learned_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    sender TEXT NOT NULL,        -- customer, ai, human or system
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    conversation_id TEXT,
    ref TEXT NOT NULL,
    service_id INTEGER,
    service_name TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    may_call INTEGER NOT NULL DEFAULT 0,
    starts_at INTEGER NOT NULL,
    ends_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    version INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    UNIQUE (business_id, ref)
);
CREATE INDEX IF NOT EXISTS bookings_time ON bookings (business_id, starts_at);
-- Busy times read from the owner's own calendar.
CREATE TABLE IF NOT EXISTS busy (
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    starts_at INTEGER NOT NULL,
    ends_at INTEGER NOT NULL
);
-- Emails and texts wait here until the sender picks them up. dedupe stops repeats.
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    booking_id INTEGER,
    dedupe TEXT UNIQUE NOT NULL,
    channel TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting',
    tries INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    send_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
-- One row per AI reply: what it did, how long it took and what it used.
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,   -- the reply it produced
    label TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    steps TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT '[]',   -- how much of each part the AI was given
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    ms INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
"""

DEFAULT_PROFILE: dict[str, Any] = {
    "type": "",
    "color": "teal",
    "about": "",
    "address": "",
    "phone": "",
    "timezone": "Europe/London",
    "capacity": 1,
    "tone": "Warm and brief",
    "greeting": "",
    "emergency_words": "",
    "emergency_message": "",
    "remember": True,
    # Monday to Sunday. An empty list means closed.
    "hours": [["09:00", "17:00"]] * 5 + [[], []],
    "faqs": [],
}


def now() -> int:
    return int(time.time())


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "frontdesk.db", timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init() -> None:
    con = connect()
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    if "confirmed" not in {row["name"] for row in con.execute("PRAGMA table_info(businesses)")}:
        # A database from before this column. Accounts that already exist are trusted.
        con.execute("ALTER TABLE businesses ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0")
        con.execute("UPDATE businesses SET confirmed = 1")
    con.close()


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Everything inside happens fully or not at all, and one at a time."""
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def all_rows(sql: str, *args: Any) -> list[dict[str, Any]]:
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def one(sql: str, *args: Any) -> dict[str, Any] | None:
    found = all_rows(sql, *args)
    return found[0] if found else None


def run(sql: str, *args: Any) -> int:
    """Change something. Returns the new row's id."""
    con = connect()
    try:
        return con.execute(sql, args).lastrowid or 0
    finally:
        con.close()


def changed(sql: str, *args: Any) -> int:
    """Change something. Returns how many rows changed."""
    con = connect()
    try:
        return con.execute(sql, args).rowcount
    finally:
        con.close()


def business(business_id: int) -> dict[str, Any] | None:
    return _with_profile(one("SELECT * FROM businesses WHERE id = ?", business_id))


def business_by(column: str, value: str) -> dict[str, Any] | None:
    assert column in {"slug", "email", "connector_token", "calendar_token"}
    return _with_profile(one(f"SELECT * FROM businesses WHERE {column} = ?", value))


def _with_profile(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row:
        row["profile"] = {**DEFAULT_PROFILE, **json.loads(row["profile"])}
    return row


def save_profile(business_id: int, name: str, profile: dict[str, Any]) -> None:
    run("UPDATE businesses SET name = ?, profile = ? WHERE id = ?",
        name, json.dumps(profile), business_id)


def new_token() -> str:
    return secrets.token_urlsafe(24)
