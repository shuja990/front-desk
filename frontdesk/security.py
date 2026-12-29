"""Passwords, logins, encryption and safe web addresses."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

from . import config, db

LOGIN_DAYS = 30


# Passwords: stored as a slow one way hash, so a stolen database does not reveal them.

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    again = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(again.hex(), digest)


# Logins

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_login(business_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO logins VALUES (?, ?, ?)",
           hash_token(token), business_id, db.now() + LOGIN_DAYS * 86400)
    return token


def who_is(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    row = db.one("SELECT business_id FROM logins WHERE token_hash = ? AND expires_at > ?",
                 hash_token(token), db.now())
    return db.business(row["business_id"]) if row else None


def end_login(token: str) -> None:
    db.run("DELETE FROM logins WHERE token_hash = ?", hash_token(token))


# Encryption: API keys must be readable by the server (customers chat while the owner is
# away), so they are locked with a key that is kept outside the database.

def _box() -> Fernet:
    key = os.environ.get("APP_SECRET")
    if not key:
        path = config.DATA_DIR / "secret.key"
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        key = path.read_text()
    return Fernet(key)


def lock(value: Any) -> str:
    return _box().encrypt(json.dumps(value).encode()).decode()


def unlock(value: str) -> Any:
    return json.loads(_box().decrypt(value.encode()))


def save_connection(business_id: int, kind: str, value: dict[str, Any]) -> None:
    db.run("INSERT INTO connections VALUES (?, ?, ?) "
           "ON CONFLICT (business_id, kind) DO UPDATE SET value = excluded.value",
           business_id, kind, lock(value))


def connection(business_id: int, kind: str) -> dict[str, Any] | None:
    row = db.one("SELECT value FROM connections WHERE business_id = ? AND kind = ?",
                 business_id, kind)
    return unlock(row["value"]) if row else None


# Safe addresses: stops an owner pointing us at the server's own private network.

class UnsafeAddress(ValueError):
    pass


async def check_host(host: str | None, port: int) -> None:
    if not host:
        raise UnsafeAddress("That address is missing a host name.")
    if config.ALLOW_PRIVATE_NETWORK:
        return
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise UnsafeAddress(f"Could not find {host}.") from None
    if any(not ipaddress.ip_address(item[4][0]).is_global for item in found):
        raise UnsafeAddress("That address is on a private network, which is not allowed here.")


async def check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeAddress("The address must start with https://")
    await check_host(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))


# Rate limits: a simple "at most N per window" counter kept in memory.

_hits: dict[str, deque[float]] = defaultdict(deque)


def too_many(key: str, limit: int, seconds: int) -> bool:
    if len(_hits) > 50_000:
        _hits.clear()
    hits, cutoff = _hits[key], time.monotonic() - seconds
    while hits and hits[0] < cutoff:
        hits.popleft()
    if len(hits) >= limit:
        return True
    hits.append(time.monotonic())
    return False
