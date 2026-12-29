"""Links sent to an owner's own email: one to confirm the address, one to choose a new password.

A link holds a long random code that works once and then expires. The database only keeps a hash
of the code, so someone who steals the database cannot use the links.
"""

import asyncio
import logging
import secrets
from typing import Any, Literal
from urllib.parse import urlsplit

from . import config, db, messaging, security

log = logging.getLogger(__name__)
Kind = Literal["confirm", "reset"]
LASTS = {"confirm": 3 * 86400, "reset": 3600}   # three days, one hour


def new_link(business_id: int, kind: Kind) -> str:
    """Make a link. Any older link of the same kind stops working."""
    code = secrets.token_urlsafe(32)
    with db.transaction() as con:
        con.execute("DELETE FROM links WHERE (business_id = ? AND kind = ?) OR expires_at < ?",
                    (business_id, kind, db.now()))
        con.execute("INSERT INTO links VALUES (?, ?, ?, ?)",
                    (security.hash_token(code), business_id, kind, db.now() + LASTS[kind]))
    # The part after # is never sent to a server, so the code stays out of web server logs.
    return f"{config.PUBLIC_URL}/#{kind}={code}"


def use_link(code: str, kind: Kind) -> int | None:
    """Returns whose link it was, or None. Deleting and reading in one step means it works only once."""
    with db.transaction() as con:
        row = con.execute("DELETE FROM links WHERE code_hash = ? AND kind = ? AND expires_at > ? "
                          "RETURNING business_id", (security.hash_token(code), kind, db.now())).fetchone()
    return int(row["business_id"]) if row else None


def set_password(business_id: int, password: str) -> None:
    """Save the new password and log out every device, in case someone else was in."""
    hashed = security.hash_password(password)   # slow on purpose, so do it before locking the database
    with db.transaction() as con:
        row = con.execute("SELECT confirmed FROM businesses WHERE id = ?", (business_id,)).fetchone()
        con.execute("UPDATE businesses SET password = ?, confirmed = 1 WHERE id = ?",
                    (hashed, business_id))
        con.execute("DELETE FROM logins WHERE business_id = ?", (business_id,))
        if row and not row["confirmed"]:
            # Someone else may have signed up with this address, so their private links must die too.
            con.execute("UPDATE businesses SET connector_token = ?, calendar_token = ? WHERE id = ?",
                        (db.new_token(), db.new_token(), business_id))


def must_confirm(business: dict[str, Any]) -> bool:
    """Only asked for when this server is able to send the email."""
    return config.can_mail() and not business["confirmed"]


async def _mail(to: str, subject: str, lines: list[str]) -> None:
    item = {"recipient": to, "subject": subject, "body": "\n\n".join(lines)}
    if not config.can_mail():
        # On your own computer, show the email in the window instead. Never on a real website,
        # because anyone who can read the logs could then take over an account.
        if urlsplit(config.PUBLIC_URL).hostname in ("localhost", "127.0.0.1"):
            print(f"\n--- Email to {to} (no mail server is set up) ---\n{item['body']}\n---\n", flush=True)
        else:
            log.error("Could not send '%s': set SMTP_HOST and MAIL_FROM. See .env.example.", subject)
        return
    try:
        await asyncio.to_thread(messaging.send_email, config.MAIL, item, None)
    except (messaging.CannotSend, messaging.Unsure) as error:
        log.error("Could not send '%s': %s", subject, error)


async def send_confirm(business: dict[str, Any]) -> None:
    await _mail(business["email"], "Confirm your email for Front Desk", [
        f"Welcome. Open this link to confirm the email address for {business['name']}:",
        new_link(business["id"], "confirm"),
        "It works for three days. If you did not sign up, ignore this email."])


async def send_reset(email: str) -> None:
    """Runs after the page has already answered, so nobody can tell whether the account exists."""
    email = email.strip().lower()
    business = db.business_by("email", email)
    if not business or security.too_many(f"reset:{email}", 3, 3600):
        return
    await _mail(email, "Choose a new password for Front Desk", [
        "Someone asked for a new password for your account. Open this link to choose one:",
        new_link(business["id"], "reset"),
        "It works once, for one hour. If this was not you, ignore this email. Your password stays the same."])


async def send_changed(business: dict[str, Any]) -> None:
    await _mail(business["email"], "Your Front Desk password was changed", [
        "Your password was just changed, and every device was logged out.",
        f"If this was not you, choose a new one now: {config.PUBLIC_URL}/#forgot"])
