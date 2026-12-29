"""Texts and phone calls, through Twilio.

A call works in turns. Twilio turns the caller's speech into text and sends it here. We ask
the same brain as the website chat, and Twilio reads the answer out loud.
"""

import asyncio
import base64
import hashlib
import hmac
import logging
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from . import booking, chat, config, db, memory, messaging, security

log = logging.getLogger(__name__)
# Twilio hangs up after 15 seconds of silence from us, so answer sooner and ask it to come back.
WAIT = 9
CALL_FROM, CALL_UNTIL = 9, 20

_thinking: dict[str, asyncio.Task[str | None]] = {}
_background: set[asyncio.Task[Any]] = set()
_seen: dict[str, None] = {}


def genuine(business_id: int, path: str, form: dict[str, str], signature: str) -> bool:
    """Proves that a request really came from Twilio and not from someone pretending."""
    settings = security.connection(business_id, "twilio")
    if not settings:
        return False
    text = config.PUBLIC_URL + path + "".join(k + form[k] for k in sorted(form))
    digest = hmac.new(settings["token"].encode(), text.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)


def _xml(*parts: str) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?><Response>' + "".join(parts) + "</Response>"


def _say(text: str) -> str:
    return f"<Say>{escape(text)}</Say>"


def _listen(business_id: int, text: str, silent: int = 0) -> str:
    """Say something, then listen. If nobody speaks, ask again, then say goodbye."""
    again = f"/twilio/{business_id}/heard?silent={silent + 1}"
    return _xml(f'<Gather input="speech" speechTimeout="auto" action={quoteattr(f"/twilio/{business_id}/heard")}>'
                f"{_say(text)}</Gather>", f'<Redirect>{escape(again)}</Redirect>')


def _call_chat(business_id: int, call: str) -> dict[str, Any] | None:
    return db.one("SELECT * FROM conversations WHERE business_id = ? AND channel = 'phone' AND external = ?",
                  business_id, call)


def answer_call(business: dict[str, Any], form: dict[str, str], booking_id: int | None) -> str:
    """The first words of a call, either one coming in or a reminder we are making."""
    row = db.one("SELECT * FROM bookings WHERE id = ? AND business_id = ? AND status = 'booked'",
                 booking_id, business["id"]) if booking_id else None
    hello = f"Hello, this is the automated assistant for {business['name']}."
    if row:
        hello += (f" You have {row['service_name']} booked for {booking.nice(business, row['starts_at'])}. "
                  "Is that still fine, or would you like to move or cancel it?")
    else:
        hello += " How can I help?"
    call = form.get("CallSid", "")
    if not _call_chat(business["id"], call):
        contact = messaging.clean_phone(form.get("To" if row else "From", "")) or ""
        conversation_id = chat.start(business, "phone", contact, external=call,
                                     customer_key=memory.key_for("phone", contact) if contact else "")
        chat.save(conversation_id, "ai", hello + (f" (Reference {row['ref']})" if row else ""))
    return _listen(business["id"], hello)


async def heard(business: dict[str, Any], form: dict[str, str], silent: int) -> str:
    call, said = form.get("CallSid", ""), form.get("SpeechResult", "").strip()
    conversation = _call_chat(business["id"], call)
    if not conversation:
        return _xml("<Hangup/>")
    if not said:
        if silent >= 2:
            return _xml(_say("I can't hear you, so I'll end the call. Goodbye."), "<Hangup/>")
        return _listen(business["id"], "Sorry, I didn't catch that. Could you say it again?", silent)
    if call not in _thinking:
        _thinking[call] = asyncio.create_task(chat.handle(business, conversation, said))
    return await wait(business, call)


async def wait(business: dict[str, Any], call: str) -> str:
    task = _thinking.get(call)
    if not task:
        return _listen(business["id"], "Is there anything else?")
    done, _ = await asyncio.wait([task], timeout=WAIT)
    if not done:
        return _xml(_say("One moment."), f"<Redirect>/twilio/{business['id']}/wait</Redirect>")
    _thinking.pop(call, None)
    try:
        reply = task.result()
    except Exception:
        log.exception("Call failed")
        reply = None
    if reply is None:
        return _xml(_say("A member of the team will call you back. Goodbye."), "<Hangup/>")
    return _listen(business["id"], reply)


def text_received(business: dict[str, Any], form: dict[str, str]) -> None:
    """Answer in the background, because an AI can take longer than Twilio will wait."""
    number, message_id = messaging.clean_phone(form.get("From", "")), form.get("MessageSid", "")
    if not number or message_id in _seen or not form.get("Body", "").strip():
        return
    _seen[message_id] = None   # Twilio sends the same text again if it thinks we missed it
    if len(_seen) > 5000:
        _seen.pop(next(iter(_seen)))
    if security.too_many(f"sms:{business['id']}:{number}", 30, 3600):
        return
    task = asyncio.create_task(_answer_text(business, number, form["Body"]))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _answer_text(business: dict[str, Any], number: str, body: str) -> None:
    conversation = db.one(
        "SELECT * FROM conversations WHERE business_id = ? AND channel = 'sms' AND contact = ? "
        "AND updated_at > ? ORDER BY updated_at DESC LIMIT 1", business["id"], number, db.now() - 86400)
    conversation_id = conversation["id"] if conversation else chat.start(
        business, "sms", number, customer_key=memory.key_for("phone", number))
    conversation = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
    assert conversation
    try:
        reply = await chat.handle(business, conversation, body)
        if reply:
            await send_text(business["id"], number, reply)
    except Exception as error:
        log.warning("Text reply failed: %s", error)
        chat.flag(conversation_id, "A text reply could not be sent")


async def send_text(business_id: int, number: str, body: str) -> None:
    settings = security.connection(business_id, "twilio")
    if not settings:
        raise messaging.CannotSend("Connect Twilio first.")
    await messaging.twilio(settings, "Messages", {"To": number, "From": settings["number"], "Body": body})


async def call_about(business: dict[str, Any], row: dict[str, Any]) -> None:
    """Ring a customer about their booking. Only if they agreed, and only at polite hours."""
    settings = security.connection(business["id"], "twilio")
    if not settings:
        raise messaging.CannotSend("Connect Twilio first to make calls.")
    if row["status"] != "booked" or not row["phone"]:
        raise messaging.CannotSend("This booking has no phone number to call.")
    if not row["may_call"]:
        raise messaging.CannotSend("This customer has not agreed to be called.")
    if not CALL_FROM <= booking.local(business, db.now()).hour < CALL_UNTIL:
        raise messaging.CannotSend(f"Calls are only made between {CALL_FROM}:00 and {CALL_UNTIL}:00.")
    if security.too_many(f"call:{row['id']}", 2, 86400):
        raise messaging.CannotSend("This customer has already been called twice today.")
    query = urlencode({"booking": row["id"]})
    await messaging.twilio(settings, "Calls", {
        "To": row["phone"], "From": settings["number"],
        "Url": f"{config.PUBLIC_URL}/twilio/{business['id']}/voice?{query}"})
