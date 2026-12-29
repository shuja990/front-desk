"""Emails and texts.

Messages are first saved in the "outbox" and sent a moment later. That way a slow mail
server never holds up a chat, and a failed message can be tried again.
"""

import asyncio
import base64
import hashlib
import logging
import re
import smtplib
import sqlite3
import ssl
from email.message import EmailMessage
from email.utils import quote
from typing import Any

import httpx

from . import config, db, security

log = logging.getLogger(__name__)
MAX_TRIES = 4
REMIND_BEFORE = 24 * 3600
SMTP_PORTS = {465, 587, 2525}
RESEND = "smtp.resend.com"


class CannotSend(Exception):
    """It was definitely not sent, so trying again is safe."""


class Unsure(Exception):
    """It may have been sent. Trying again could send it twice, so we do not."""


def valid_email(text: str) -> bool:
    return bool(re.fullmatch(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\".]+", text.strip()))


def clean_phone(text: str) -> str | None:
    """Turns "+44 (0)7700 900-123" into "+447700900123"."""
    digits = re.sub(r"[^\d+]", "", text.replace("(0)", ""))
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    return digits if re.fullmatch(r"\+?\d{7,15}", digits) else None


def note_for(business_id: int, row: dict[str, Any]) -> str:
    """What the AI may promise. Nothing is really sent until the owner connects email or texts."""
    channel, to = ("email", row["email"]) if row["email"] else ("twilio", row["phone"])
    if to and security.connection(business_id, channel) and (row["email"] or config.TEXTS):
        return f"A confirmation will go to {to}."
    return "No confirmation message will be sent, so the customer should note the reference."


def booking_messages(con: sqlite3.Connection, business: dict[str, Any], row: dict[str, Any],
                     event: str) -> None:
    """Queue the confirmation and the reminder. Runs in the same transaction as the booking,
    so there is never a booking without its message, or a message without its booking."""
    from . import booking
    channel, to = ("email", row["email"]) if row["email"] else ("sms", row["phone"])
    if not to or (channel == "sms" and not config.TEXTS):
        return
    con.execute("UPDATE outbox SET status = 'dropped' WHERE booking_id = ? AND status = 'waiting'",
                (row["id"],))
    when, where = booking.nice(business, row["starts_at"]), business["profile"]["address"]
    lines = {
        "booked": f"You're booked in at {business['name']}.",
        "moved": f"Your booking at {business['name']} has moved.",
        "cancelled": f"Your booking at {business['name']} is cancelled.",
    }
    details = [f"{row['service_name']}, {when}"]
    if where and event != "cancelled":
        details.append(where)
    details.append(f"Reference: {row['ref']}")
    items = [(event, lines[event], db.now())]
    if event != "cancelled" and row["starts_at"] - REMIND_BEFORE > db.now():
        items.append(("reminder", f"A reminder of your booking at {business['name']}.",
                      row["starts_at"] - REMIND_BEFORE))
    for kind, first, send_at in items:
        con.execute(
            "INSERT OR IGNORE INTO outbox (business_id, booking_id, dedupe, channel, recipient, "
            "subject, body, send_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (business["id"], row["id"], f"{row['id']}:{row['version']}:{kind}", channel, to,
             first.rstrip("."), "\n".join([first, "", *details]), send_at, db.now()))


def _by_resend(settings: dict[str, Any], item: dict[str, Any], invite: str | None) -> None:
    """Resend can be reached like a normal web page. Many hosting companies block mail ports."""
    message: dict[str, Any] = {"from": settings["from"], "to": [item["recipient"]],
                               "subject": " ".join(item["subject"].split()), "text": item["body"]}
    if invite:
        message["attachments"] = [{"filename": "booking.ics", "content_type": "text/calendar",
                                   "content": base64.b64encode(invite.encode()).decode()}]
    headers = {"Authorization": f"Bearer {settings['password']}", "User-Agent": "front-desk"}
    unsure: type[Exception] = Unsure
    if item.get("dedupe"):
        # Resend sends the same key only once a day, so trying again is safe even when we are unsure.
        same = "\n".join([item["dedupe"], settings["from"], item["recipient"], item["body"]])
        headers["Idempotency-Key"] = hashlib.sha256(same.encode()).hexdigest()
        unsure = CannotSend
    try:
        reply = httpx.post("https://api.resend.com/emails", json=message, headers=headers, timeout=20)
    except httpx.ConnectError:
        raise CannotSend("Could not reach Resend.") from None
    except httpx.HTTPError:
        raise unsure("Resend did not answer in time.") from None
    if reply.status_code >= 500:
        raise unsure(f"Resend had a problem ({reply.status_code}).")
    if reply.status_code >= 400:
        try:
            reason = reply.json().get("message", "")
        except ValueError:
            reason = ""
        raise CannotSend(f"Resend said no: {reason or reply.status_code}")


def send_email(settings: dict[str, Any], item: dict[str, Any], invite: str | None) -> None:
    if settings["host"].strip().lower() == RESEND:
        return _by_resend(settings, item, invite)
    mail = EmailMessage()
    mail["From"], mail["To"] = settings["from"], item["recipient"]
    mail["Subject"] = " ".join(item["subject"].split())
    mail.set_content(item["body"])
    if invite:
        mail.add_attachment(invite.encode(), maintype="text", subtype="calendar",
                            filename="booking.ics")
    port, context = int(settings["port"]), ssl.create_default_context()
    try:
        server: smtplib.SMTP
        if port == 465:
            server = smtplib.SMTP_SSL(settings["host"], port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(settings["host"], port, timeout=20)
    except OSError as error:
        raise CannotSend(f"Could not reach the mail server: {error}") from None
    try:
        if port != 465:
            server.starttls(context=context)
        server.login(settings["user"], settings["password"])
        server.send_message(mail)
    except smtplib.SMTPException as error:
        raise CannotSend(f"The mail server refused it: {type(error).__name__}") from None
    except OSError as error:
        raise Unsure(f"The connection dropped while sending: {error}") from None
    finally:
        server.close()


async def twilio(settings: dict[str, Any], what: str, data: dict[str, str], method: str = "POST") -> dict[str, Any]:
    """Texts and phone calls both go through Twilio."""
    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings['sid']}/{what}.json"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            sign_in = (settings["sid"], settings["token"])
            reply = await client.get(url, params=data, auth=sign_in) if method == "GET" \
                else await client.post(url, data=data, auth=sign_in)
    except httpx.ConnectError:
        raise CannotSend("Could not reach Twilio.") from None
    except httpx.HTTPError:
        raise Unsure("Twilio did not answer in time.") from None
    if reply.status_code >= 500:
        raise Unsure(f"Twilio had a problem ({reply.status_code}).")
    if reply.status_code >= 400:
        try:
            reason = reply.json().get("message", "")
        except ValueError:
            reason = ""
        raise CannotSend(f"Twilio said no: {reason or reply.status_code}")
    return reply.json()


async def _send(item: dict[str, Any]) -> str:
    from . import calendar
    settings = security.connection(item["business_id"], "email" if item["channel"] == "email" else "twilio")
    if item["channel"] == "sms" and not config.TEXTS:
        return "dropped"
    if not settings:
        return "test"   # nothing connected yet: only shown on the owner's screen
    if item["channel"] == "email":
        await security.check_host(settings["host"], int(settings["port"]))
        business = db.business(item["business_id"])
        if business:   # so the customer sees "Bright Dental", not just an address
            name = " ".join(business["name"].split())
            settings = {**settings, "from": f'"{quote(name)}" <{settings["from"]}>'}
        invite = calendar.invite(item["booking_id"]) if item["booking_id"] else None
        await asyncio.to_thread(send_email, settings, item, invite)
    else:
        await twilio(settings, "Messages",
                     {"To": item["recipient"], "From": settings["number"], "Body": item["body"]})
    return "sent"


async def send_waiting() -> int:
    """Send everything that is due. Returns how many were handled."""
    due = db.all_rows("SELECT * FROM outbox WHERE status = 'waiting' AND send_at <= ? "
                      "ORDER BY send_at LIMIT 50", db.now())
    handled = 0
    for item in due:
        # Claim it first. If two senders run at once, only one of them wins this line.
        if not db.changed("UPDATE outbox SET status = 'sending', tries = tries + 1 "
                          "WHERE id = ? AND status = 'waiting'", item["id"]):
            continue
        handled += 1
        try:
            status, error = await _send(item), ""
        except (CannotSend, security.UnsafeAddress) as problem:
            error = str(problem)
            status = "waiting" if item["tries"] + 1 < MAX_TRIES else "failed"
        except Unsure as problem:
            status, error = "unsure", str(problem)
        except Exception as problem:
            log.exception("Message %s failed", item["id"])
            status, error = "failed", type(problem).__name__
        wait = 60 * 5 ** item["tries"]   # 1 minute, 5 minutes, 25 minutes
        db.run("UPDATE outbox SET status = ?, error = ?, send_at = ? WHERE id = ?",
               status, error[:300], db.now() + wait if status == "waiting" else item["send_at"], item["id"])
    return handled


def recover() -> None:
    """After a crash, a half sent message is marked "unsure" instead of being sent again."""
    db.run("UPDATE outbox SET status = 'unsure', error = 'The server stopped while sending' "
           "WHERE status = 'sending'")
