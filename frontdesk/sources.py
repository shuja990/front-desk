"""Connecting a business's own tables: a spreadsheet (CSV), a SQLite file or PostgreSQL.

The AI never writes SQL. It can only say "search this table for these words", and only in
the tables and columns the owner ticked. So a trick message has nothing useful to attack.
"""

import asyncio
import csv
import io
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from . import config, db, security

MAX_ROWS = 10
SECONDS = 5


class SourceError(Exception):
    pass


def _folder() -> Path:
    path = config.DATA_DIR / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _open_file(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(f"{Path(path).as_uri()}?mode=ro", uri=True)
    con.execute("PRAGMA trusted_schema = OFF")
    stop = time.monotonic() + SECONDS
    con.set_progress_handler(lambda: time.monotonic() > stop, 10_000)
    return con


def save_upload(name: str, data: bytes) -> str:
    """Store an uploaded file as SQLite and return its path."""
    path = _folder() / f"{uuid.uuid4().hex}.db"
    if data.startswith(b"SQLite format 3\0"):
        path.write_bytes(data)
        return str(path)
    try:
        rows = [r for r in csv.reader(io.StringIO(data.decode("utf-8-sig"))) if any(c.strip() for c in r)]
    except (UnicodeDecodeError, csv.Error):
        raise SourceError("Use a CSV file or a SQLite database file.") from None
    if len(rows) < 2 or len(rows[0]) > 200:
        raise SourceError("The CSV needs a heading row and at least one more row.")
    heads: list[str] = []
    for i, head in enumerate(rows[0]):
        head = head.strip() or f"column {i + 1}"
        heads.append(head if head.lower() not in {h.lower() for h in heads} else f"{head} {i + 1}")
    table = re.sub(r"\W+", "_", Path(name).stem).strip("_").lower() or "table"
    if table.startswith("sqlite_"):
        table = f"my_{table}"
    con = sqlite3.connect(path)
    with con:
        con.execute(f"CREATE TABLE {_quote(table)} ({', '.join(_quote(h) + ' TEXT' for h in heads)})")
        con.executemany(f"INSERT INTO {_quote(table)} VALUES ({', '.join('?' * len(heads))})",
                        [(r + [""] * len(heads))[:len(heads)] for r in rows[1:]])
    con.close()
    return str(path)


async def _postgres(address: str) -> psycopg.AsyncConnection[Any]:
    parts = urlsplit(address)
    if parts.scheme not in ("postgres", "postgresql") or parts.query or "," in parts.netloc:
        raise SourceError("Use an address like postgresql://user:password@host:5432/name")
    try:
        port = parts.port or 5432
        await security.check_host(parts.hostname, port)
        con = await psycopg.AsyncConnection.connect(address, connect_timeout=SECONDS, autocommit=True)
        await con.execute("SET default_transaction_read_only = on")
        await con.execute(sql.SQL("SET statement_timeout = {}").format(SECONDS * 1000))
        return con
    except (psycopg.Error, ValueError) as error:
        if isinstance(error, security.UnsafeAddress):
            raise SourceError(str(error)) from None
        raise SourceError("Could not connect. Check the address, user and password.") from None


async def tables(kind: str, secret: dict[str, Any]) -> dict[str, list[str]]:
    """Every table and its columns, so the owner can choose what to share."""
    found: dict[str, list[str]] = {}
    if kind == "file":
        def read() -> None:
            con = _open_file(secret["path"])
            try:
                for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                           "AND name NOT LIKE 'sqlite_%'").fetchall():
                    found[name] = [r[1] for r in con.execute(f"PRAGMA table_info({_quote(name)})")]
            finally:
                con.close()
        try:
            await asyncio.to_thread(read)
        except sqlite3.Error:
            raise SourceError("That database file could not be read.") from None
        return found
    con = await _postgres(secret["url"])
    async with con:
        rows = await con.execute(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') "
            "ORDER BY table_schema, table_name, ordinal_position")
        async for schema, table, column in rows:
            found.setdefault(table if schema == "public" else f"{schema}.{table}", []).append(column)
    return found


async def look_up(source: dict[str, Any], table: str, words: str) -> list[dict[str, str]]:
    columns = source["allowed"].get(table)
    if not columns:
        raise SourceError(f"There is no table called '{table}'. "
                          f"The tables are: {', '.join(source['allowed']) or 'none'}.")
    # Every word must appear somewhere in the row.
    terms = [f"%{re.sub(r'([%_!])', r'!\1', w)}%" for w in words.split()[:8]]
    secret = security.unlock(source["secret"])
    if source["kind"] == "file":
        test = "(" + " OR ".join(f"CAST({_quote(c)} AS TEXT) LIKE ? ESCAPE '!'" for c in columns) + ")"
        query = (f"SELECT {', '.join(map(_quote, columns))} FROM {_quote(table)}"
                 + (f" WHERE {' AND '.join([test] * len(terms))}" if terms else "") + f" LIMIT {MAX_ROWS}")

        def read() -> list[tuple[Any, ...]]:
            con = _open_file(secret["path"])
            try:
                return con.execute(query, [t for t in terms for _ in columns]).fetchall()
            finally:
                con.close()
        try:
            rows = await asyncio.to_thread(read)
        except sqlite3.Error:
            raise SourceError("That table could not be read.") from None
    else:
        names = sql.SQL(", ").join(map(sql.Identifier, columns))
        test_pg = sql.SQL("({})").format(sql.SQL(" OR ").join(
            sql.SQL("{}::text ILIKE %s ESCAPE '!'").format(sql.Identifier(c)) for c in columns))
        query_pg = sql.SQL("SELECT {} FROM {}").format(names, sql.Identifier(*table.split(".", 1)))
        if terms:
            query_pg += sql.SQL(" WHERE ") + sql.SQL(" AND ").join([test_pg] * len(terms))
        query_pg += sql.SQL(" LIMIT {}").format(MAX_ROWS)
        con = await _postgres(secret["url"])
        try:
            async with con:
                rows = await (await con.execute(query_pg, [t for t in terms for _ in columns])).fetchall()
        except psycopg.Error:
            raise SourceError("That table could not be read.") from None
    return [{c: str(v)[:300] for c, v in zip(columns, row, strict=True) if v is not None} for row in rows]


def for_business(business_id: int) -> list[dict[str, Any]]:
    import json
    rows = db.all_rows("SELECT * FROM sources WHERE business_id = ? ORDER BY id", business_id)
    for row in rows:
        row["allowed"] = json.loads(row["allowed"])
    return rows


def remove(business_id: int, source_id: int) -> None:
    row = db.one("SELECT * FROM sources WHERE id = ? AND business_id = ?", source_id, business_id)
    if row:
        if row["kind"] == "file":
            Path(security.unlock(row["secret"])["path"]).unlink(missing_ok=True)
        db.run("DELETE FROM sources WHERE id = ? AND business_id = ?", source_id, business_id)
