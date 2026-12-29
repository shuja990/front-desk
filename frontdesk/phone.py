"""Phone calls, through Twilio. (Texts too, but they are off unless TEXTS=1.)

A live call works like this. Twilio turns the caller's speech into text and sends it here over an
open line (a websocket). We ask the same brain as the website chat, and Twilio reads the answer out
in a natural voice. The caller can talk over it at any time. If the live line fails, for example
because the owner has not switched it on at Twilio, the call carries on in a simpler way: the
caller speaks, waits, and hears a plain voice.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from fastapi import WebSocket, WebSocketDisconnect

from . import booking, chat, config, db, memory, messaging, security, voice

log = logging.getLogger(__name__)
# Twilio hangs up after 15 seconds of silence from us, so answer sooner and ask it to come back.
WAIT = 9
CALL_FROM, CALL_UNTIL = 9, 20
GREETING = 12.0              # seconds it takes to say hello
QUIET = 12.0                 # seconds of silence before we ask if the caller is still there
FILLERS = ((3.2, "One moment."), (9.0, "Still looking, thank you for waiting."), (15.0, "Nearly there."))
LONGEST = 15 * 60            # seconds. Every minute costs the owner money

_thinking: dict[str, asyncio.Task[str | None]] = {}
_background: set[asyncio.Task[Any]] = set()
_seen: dict[str, None] = {}


def _signed(token: str, text: str, signature: str) -> bool:
    digest = hmac.new(token.encode(), text.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)


def genuine(business_id: int, path: str, form: dict[str, str], signature: str) -> bool:
    """Proves that a request really came from Twilio and not from someone pretending."""
    settings = security.connection(business_id, "twilio")
    if not settings:
        return False
    return _signed(settings["token"], config.PUBLIC_URL + path + "".join(k + form[k] for k in sorted(form)), signature)


def _live_url(business_id: int) -> str:
    return "ws" + config.PUBLIC_URL.removeprefix("http") + f"/twilio/{business_id}/live"


def genuine_line(business_id: int, signature: str) -> bool:
    """The same proof for the live line. Some of Twilio's services sign the address with a slash at the end."""
    settings = security.connection(business_id, "twilio")
    url = _live_url(business_id)
    return settings is not None and any(_signed(settings["token"], u, signature) for u in (url, url + "/"))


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


def _hello(business: dict[str, Any], row: dict[str, Any] | None) -> str:
    hello = f"Hello, this is the automated assistant for {business['name']}."
    if row:
        return hello + (f" You have {row['service_name']} booked for {booking.nice(business, row['starts_at'])}. "
                        "Is that still fine, or would you like to move or cancel it?")
    return hello + " How can I help?"


def _live(business: dict[str, Any], hello: str, conversation_id: str) -> str:
    """Ask Twilio to open a live line to us. "multi" means it works out the caller's language."""
    names = [business["name"], *(r["name"] for r in db.all_rows(
        "SELECT name FROM services WHERE business_id = ? ORDER BY id LIMIT 30", business["id"]))]
    options = {
        "url": _live_url(business["id"]), "welcomeGreeting": hello, "language": "multi", "ttsProvider": "ElevenLabs",
        "transcriptionProvider": "Deepgram", "interruptSensitivity": "medium", "speechTimeout": "700",
        "partialPrompts": "true", "hints": ",".join(n.replace(",", " ") for n in names)[:500]}
    after = f"{config.PUBLIC_URL}/twilio/{business['id']}/ended"
    return _xml(f"<Connect action={quoteattr(after)}><ConversationRelay "
                + " ".join(f"{k}={quoteattr(v)}" for k, v in options.items())
                + f'><Parameter name="chat" value={quoteattr(conversation_id)}/></ConversationRelay></Connect>')


def answer_call(business: dict[str, Any], form: dict[str, str], booking_id: int | None) -> str:
    """The first words of a call, either one coming in or a reminder we are making."""
    row = db.one("SELECT * FROM bookings WHERE id = ? AND business_id = ? AND status = 'booked'",
                 booking_id, business["id"]) if booking_id else None
    call, other = form.get("CallSid", ""), form.get("To" if booking_id else "From", "")
    if form.get("AnsweredBy", "").startswith(("machine", "fax")):
        # Anyone may play a voicemail, so do not say what the appointment is for.
        when = f" on {booking.nice(business, row['starts_at'])}" if row else ""
        return _xml(_say(f"Hello, this is the automated assistant for {business['name']}, with a reminder of your "
                         f"appointment{when}. To move or cancel it, please call us back. Goodbye."), "<Hangup/>")
    if not booking_id and (security.too_many(f"calls:{business['id']}:{other}", 15, 3600)
                           or security.too_many(f"calls:{business['id']}", 120, 3600)):
        return _xml("<Reject/>")
    hello, conversation = _hello(business, row), _call_chat(business["id"], call)
    if conversation:
        conversation_id = conversation["id"]
    else:
        contact = messaging.clean_phone(other) or ""
        conversation_id = chat.start(business, "phone", contact, external=call,
                                     customer_key=memory.key_for("phone", contact) if contact else "")
        chat.save(conversation_id, "ai", hello + (f" (Reference {row['ref']})" if row else ""))
    return _live(business, hello, conversation_id)


# The live line

async def live(business: dict[str, Any], socket: WebSocket) -> None:
    """One whole call. Twilio sends what the caller said, and we send back what to say."""
    await socket.accept()
    inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def listen() -> None:
        try:
            while True:
                message = await socket.receive_json()
                if isinstance(message, dict):
                    await inbox.put(message)
        except (WebSocketDisconnect, RuntimeError, ValueError, KeyError):
            await inbox.put(None)   # the caller hung up

    listener = asyncio.create_task(listen())
    try:
        async with asyncio.timeout(10):
            first = await inbox.get()
        conversation = _call_chat(business["id"], str((first or {}).get("callSid", "")))
        given = (first or {}).get("customParameters") or {}
        if first and first.get("type") == "setup" and conversation and given.get("chat") == conversation["id"]:
            _note_trouble(business["id"], "")
            await _talk(business, conversation, socket, inbox)
    except (WebSocketDisconnect, RuntimeError, TimeoutError):
        pass   # hung up while we were speaking
    finally:
        listener.cancel()
        try:
            await socket.close()
        except (WebSocketDisconnect, RuntimeError):
            pass   # already closed


async def _talk(business: dict[str, Any], conversation: dict[str, Any], socket: WebSocket,
                inbox: "asyncio.Queue[dict[str, Any] | None]") -> None:
    async def say(text: str) -> float:
        """Returns how long to wait for the caller: the time it takes to say this, and then some."""
        await socket.send_json({"type": "text", "token": voice.spoken(text), "last": True})
        return len(text) / 14 + QUIET

    async def end(reason: str) -> None:
        await socket.send_json({"type": "end", "handoffData": json.dumps({"reason": reason})})

    began, silent, cut_off = time.monotonic(), 0, ""
    patience = GREETING + QUIET
    while True:
        try:
            async with asyncio.timeout(patience):
                message = await inbox.get()
        except TimeoutError:
            silent += 1
            if silent > 2:
                return await end("quiet")
            patience = await say("Are you still there?")
            continue
        if message is None:
            return
        kind = message.get("type")
        if kind == "error":
            log.warning("Twilio said: %s", str(message.get("description"))[:300])
        elif kind == "interrupt":
            cut_off, patience = str(message.get("utteranceUntilInterrupt") or ""), QUIET
        elif kind == "prompt":
            silent, patience = 0, QUIET
            said = str(message.get("voicePrompt") or "").strip()
            if not message.get("last", True) or not said:
                continue   # still talking
            if time.monotonic() - began > LONGEST:
                return await end("long")
            note = f'They spoke over your last reply after hearing only: "{cut_off[-200:]}"' if cut_off else ""
            cut_off, signals = "", set[str]()
            thinking = asyncio.create_task(chat.handle(business, conversation, said, note=note, signals=signals,
                                                       transfer=bool(person_to_ring(business))))
            _background.add(thinking)   # it finishes even if the caller hangs up, so no booking is half made
            thinking.add_done_callback(_background.discard)
            for seconds, words in FILLERS:
                if (await asyncio.wait([thinking], timeout=seconds))[0]:
                    break
                await say(words)
            reply = await thinking
            if reply is None:
                return await end("later")
            if "person" in signals and person_to_ring(business):
                return await end("person")   # the reply is read out in after_live, just before it rings
            patience = await say(reply)


def person_to_ring(business: dict[str, Any]) -> str:
    """The team's own number, if they gave one and the business is open now."""
    settings = security.connection(business["id"], "twilio") or {}
    return settings.get("person", "") if booking.open_now(business) else ""


def _note_trouble(business_id: int, trouble: str) -> None:
    """Keep the reason the live line failed, so the owner can see it on the Connections page."""
    settings = security.connection(business_id, "twilio")
    if settings and settings.get("trouble", "") != trouble:
        security.save_connection(business_id, "twilio", {**settings, "trouble": trouble})


def after_live(business: dict[str, Any], form: dict[str, str]) -> str:
    """Twilio asks what to do next once the live line has closed."""
    conversation = _call_chat(business["id"], form.get("CallSid", ""))
    if not conversation or form.get("CallStatus") == "completed":
        return _xml("<Hangup/>")
    if form.get("SessionStatus") == "failed":
        _note_trouble(business["id"], f"{form.get('ErrorMessage', 'Unknown')} ({form.get('ErrorCode', '?')})"[:300])
        started = db.one("SELECT 1 AS x FROM messages WHERE conversation_id = ? AND sender = 'customer'", conversation["id"])
        first = db.one("SELECT text FROM messages WHERE conversation_id = ? ORDER BY id LIMIT 1", conversation["id"])
        return _listen(business["id"], "Sorry, the line dropped for a moment. Could you say that again?" if started or not first
                       else first["text"].split(" (Reference")[0])
    try:
        reason = json.loads(form.get("HandoffData") or "{}").get("reason", "")
    except (ValueError, AttributeError):
        reason = ""
    number = person_to_ring(business)
    if reason == "person" and number:
        last = db.one("SELECT text FROM messages WHERE conversation_id = ? AND sender = 'ai' ORDER BY id DESC LIMIT 1",
                      conversation["id"])
        after = f"{config.PUBLIC_URL}/twilio/{business['id']}/rang"
        return _xml(_say(voice.spoken(last["text"]) if last else "I'll put you through now."),
                    f'<Dial timeout="25" action={quoteattr(after)}><Number>{escape(number)}</Number></Dial>')
    words = {"quiet": "I can't hear you, so I'll end the call. Goodbye.",
             "long": "We have reached the time limit for one call. Please ring again if you need more help. Goodbye.",
             "person": "A member of the team will ring you back. Goodbye.",
             "later": "A member of the team will ring you back. Goodbye."}
    return _xml(_say(words[reason]) if reason in words else "", "<Hangup/>")


def after_ringing(business: dict[str, Any], form: dict[str, str]) -> str:
    """The team picked up and has now finished, or nobody picked up."""
    conversation = _call_chat(business["id"], form.get("CallSid", ""))
    if form.get("DialCallStatus") == "completed":
        if conversation:
            db.run("UPDATE conversations SET status = 'ai' WHERE id = ? AND status = 'needs_human'", conversation["id"])
        return _xml("<Hangup/>")
    if conversation:
        chat.flag(conversation["id"], "Wanted a person, but nobody picked up. Please ring back")
    return _xml(_say("Sorry, nobody could pick up just now. A member of the team will ring you back. Goodbye."), "<Hangup/>")


# The simpler way, in turns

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
        return _xml(_say("A member of the team will ring you back. Goodbye."), "<Hangup/>")
    return _listen(business["id"], voice.spoken(reply))


def text_received(business: dict[str, Any], form: dict[str, str]) -> None:
    """Answer in the background, because an AI can take longer than Twilio will wait."""
    if not config.TEXTS:
        return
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


async def link_number(business_id: int, settings: dict[str, Any]) -> bool:
    """Point the owner's Twilio number at this assistant, so they do not have to. Also proves the
    keys work. Returns False when it has to be done by hand."""
    if not config.PUBLIC_URL.startswith("https://"):
        return False   # Twilio cannot reach a copy on someone's own computer
    found = await messaging.twilio(settings, "IncomingPhoneNumbers", {"PhoneNumber": settings["number"]}, "GET")
    numbers = found.get("incoming_phone_numbers") or []
    if not numbers:
        raise messaging.CannotSend("That phone number is not in this Twilio account.")
    if numbers[0].get("trunk_sid") or numbers[0].get("voice_application_sid"):
        return False   # it belongs to another set-up at Twilio, so leave it alone
    await messaging.twilio(settings, f"IncomingPhoneNumbers/{numbers[0]['sid']}", {
        "VoiceUrl": f"{config.PUBLIC_URL}/twilio/{business_id}/voice", "VoiceMethod": "POST"})
    return True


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
        "MachineDetection": "DetectMessageEnd",   # wait for the beep, then leave a short message
        "Url": f"{config.PUBLIC_URL}/twilio/{business['id']}/voice?{query}"})
