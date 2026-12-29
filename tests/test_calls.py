"""Phone calls and the browser's voice. Twilio and the voice service are played by fakes."""

import asyncio
import base64
import hashlib
import hmac
import json
from contextlib import contextmanager
from urllib.parse import parse_qs

import httpx
import pytest
from starlette.websockets import WebSocketDisconnect

from frontdesk import booking, chat, config, db, guardrails, messaging, phone, security, voice
from tests.conftest import book, next_day, sign_up, use_claude

TWILIO = {"sid": "AC" + "1" * 32, "token": "twilio-token", "number": "+15550001111"}
CALLER = {"CallSid": "CA1", "From": "+447700900123", "To": TWILIO["number"]}


@pytest.fixture
def twilio(monkeypatch):
    """Records each request to Twilio. Set `answer` to make it fail."""
    class Fake:
        sent: list = []
        answer = staticmethod(lambda request: httpx.Response(201, json={"sid": "SM1"}))
    fake = Fake()
    fake.sent = []

    def handler(request):
        fake.sent.append((request.url.path, {k: v[0] for k, v in parse_qs(request.content.decode()).items()}))
        return fake.answer(request)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    return fake


def signed(client, path, form):
    text = config.PUBLIC_URL + path + "".join(k + form[k] for k in sorted(form))
    sign = base64.b64encode(hmac.new(TWILIO["token"].encode(), text.encode(), hashlib.sha1).digest()).decode()
    return client.post(path, data=form, headers={"X-Twilio-Signature": sign})


@pytest.fixture
def line():
    client = sign_up()
    b = db.business_by("slug", "bright-dental")
    security.save_connection(b["id"], "twilio", TWILIO)
    return client, b


def test_a_call_in_turns_when_the_live_line_fails(line):
    client, b = line
    call = {"CallSid": "CA1", "From": "+447700900123", "To": TWILIO["number"]}
    base = f"/twilio/{b['id']}"
    signed(client, f"{base}/voice", call)
    # The live line failed, so the call goes on in turns. The owner can see why.
    failed = {**call, "CallStatus": "in-progress", "SessionStatus": "failed", "ErrorCode": "64110", "ErrorMessage": "Opted out"}
    hello = signed(client, f"{base}/ended", failed).text
    assert "automated assistant" in hello and "<Gather" in hello
    assert client.get("/api/me").json()["connections"]["twilio"]["trouble"] == "Opted out (64110)"
    day = next_day(b, 1)
    said = signed(client, f"{base}/heard", {**call, "SpeechResult": f"Book a check-up on {day} at 10:00, I'm Sam"}).text
    # The caller's own number is known, but demo mode asks for a contact, so give one.
    if "booked" not in said:
        said = signed(client, f"{base}/heard", {**call, "SpeechResult": "My number is +44 7700 900123"}).text
    assert "booked" in said
    assert db.one("SELECT phone FROM bookings")["phone"] == "+447700900123"
    for silent, words in ((1, "catch that"), (2, "Goodbye")):
        assert words in signed(client, f"{base}/heard?silent={silent}", call).text


def test_fake_twilio_requests_are_refused(line):
    client, b = line
    form = {"CallSid": "CA1", "From": "+1"}
    for path in ("voice", "heard", "wait", "sms", "ended", "rang"):
        reply = client.post(f"/twilio/{b['id']}/{path}", data=form, headers={"X-Twilio-Signature": "AAAA"})
        assert reply.status_code == 403


async def test_a_text_gets_one_answer_even_if_twilio_repeats_it(clinic, twilio, monkeypatch):
    monkeypatch.setattr(config, "TEXTS", True)
    security.save_connection(clinic["id"], "twilio", TWILIO)
    for _ in range(2):
        phone.text_received(clinic, {"From": "+447700900123", "MessageSid": "SM-1", "Body": "Is there parking?"})
    await asyncio.gather(*phone._background)
    assert len(twilio.sent) == 1 and "free parking" in twilio.sent[0][1]["Body"]


async def test_reminder_calls_need_consent_and_polite_hours(clinic, twilio, monkeypatch):
    security.save_connection(clinic["id"], "twilio", TWILIO)
    shy = book(clinic, email="", phone="+447700900123")
    keen = book(clinic, clock="12:00", email="", phone="+447700900124", may_call=True)
    hour = [12]
    real_local = booking.local
    monkeypatch.setattr(phone.booking, "local", lambda b, t: real_local(b, t).replace(hour=hour[0]))
    with pytest.raises(messaging.CannotSend, match="not agreed"):
        await phone.call_about(clinic, shy)
    hour[0] = 22
    with pytest.raises(messaging.CannotSend, match="only made between"):
        await phone.call_about(clinic, keen)
    hour[0] = 12
    await phone.call_about(clinic, keen)
    await phone.call_about(clinic, keen)
    with pytest.raises(messaging.CannotSend, match="twice"):
        await phone.call_about(clinic, keen)
    path, data = twilio.sent[0]
    assert path.endswith("/Calls.json") and data["Url"].endswith(f"voice?booking={keen['id']}")
    assert data["MachineDetection"] == "DetectMessageEnd"


async def test_a_slow_answer_keeps_the_caller_on_the_line(clinic, monkeypatch):
    monkeypatch.setattr(phone, "WAIT", 0.05)

    async def slow(*a, **k):
        await asyncio.sleep(0.2)
        return "Yes, free parking."
    monkeypatch.setattr(chat, "handle", slow)
    phone.answer_call(clinic, {"CallSid": "CA2", "From": "+447700900123"}, None)
    first = await phone.heard(clinic, {"CallSid": "CA2", "SpeechResult": "Parking?"}, 0)
    assert "One moment" in first and "/wait</Redirect>" in first
    await asyncio.sleep(0.25)
    assert "free parking" in await phone.wait(clinic, "CA2")


# The live line

@contextmanager
def ring(client, b, signature="", chat_id=None, **more):
    """Ring the desk the way Twilio does, and open the live line."""
    hello = signed(client, f"/twilio/{b['id']}/voice", {**CALLER, **more}).text
    assert "<ConversationRelay" in hello and 'url="ws://testserver/twilio/' in hello
    url = f"ws://testserver/twilio/{b['id']}/live"
    sign = signature or base64.b64encode(hmac.new(b"twilio-token", url.encode(), hashlib.sha1).digest()).decode()
    with client.websocket_connect(url, headers={"X-Twilio-Signature": sign}) as line:
        line.send_json({"type": "setup", "callSid": "CA1", "customParameters": {
            "chat": chat_id or hello.split('name="chat" value="')[1].split('"')[0]}})
        yield line


def say(line, words, last=True):
    line.send_json({"type": "prompt", "voicePrompt": words, "lang": "en", "last": last})


def after(client, b, **more):
    form = {**CALLER, "CallStatus": "in-progress", "SessionStatus": "ended", **more}
    return signed(client, f"/twilio/{b['id']}/ended", form).text


def test_a_live_call_books_and_spells_out_the_reference(line):
    client, b = line
    with ring(client, b) as call:
        say(call, "Book a", last=False)   # still talking, so no answer yet
        say(call, f"Book a check-up on {next_day(b, 1)} at 10:00. I'm Sam, my number is +44 7700 900123")
        heard = call.receive_json()
    assert heard["type"] == "text" and heard["last"] and "booked" in heard["token"]
    row = db.one("SELECT * FROM bookings")
    assert row["phone"] == "+447700900123" and ", ".join(row["ref"]) in heard["token"]
    # What is saved stays easy to read.
    assert row["ref"] in db.one("SELECT text FROM messages ORDER BY id DESC LIMIT 1")["text"]
    assert "Hangup" in after(client, b, CallStatus="completed")


def test_only_twilio_can_open_the_live_line(line):
    client, b = line
    with pytest.raises(WebSocketDisconnect), ring(client, b, signature="AAAA") as call:
        call.receive_json()
    # A real signature with a made-up call gets nothing either.
    with pytest.raises(WebSocketDisconnect), ring(client, b, chat_id="someone-else") as call:
        say(call, "Hello?")
        call.receive_json()


def test_the_ai_knows_when_it_was_talked_over(line, claude):
    client, b = line
    use_claude(b)
    claude.replies = ["We have 9, 10, 11 and 2 o'clock.", "Ten it is."]
    with ring(client, b) as call:
        say(call, "When are you free?")
        call.receive_json()
        call.send_json({"type": "interrupt", "utteranceUntilInterrupt": "We have 9, 10", "durationUntilInterruptMs": 900})
        say(call, "That one")
        assert call.receive_json()["token"] == "Ten it is."
    first, second = (json.dumps(r["system"]) for r in claude.main)
    assert "talking out loud" in first and "This is a phone call" in first and "spoke over" not in first
    assert 'spoke over your last reply after hearing only: \\"We have 9, 10\\"' in second


def open_all_day(b):
    b["profile"]["hours"] = [["00:00", "23:59"]] * 7
    db.save_profile(b["id"], b["name"], b["profile"])


@pytest.mark.parametrize("picked_up", [True, False])
def test_a_caller_is_put_through_to_a_person(line, claude, picked_up):
    client, b = line
    use_claude(b)
    open_all_day(b)
    security.save_connection(b["id"], "twilio", {**TWILIO, "person": "+15550002222"})
    claude.replies = [("ask_human", {"reason": "Wants the manager"}), "I'll put you through now."]
    with ring(client, b) as call:
        say(call, "Can I talk to a person?")
        end = call.receive_json()
    assert end["type"] == "end" and json.loads(end["handoffData"]) == {"reason": "person"}
    told = after(client, b, HandoffData=end["handoffData"])
    assert "put you through now" in told and "<Number>+15550002222</Number>" in told
    then = signed(client, f"/twilio/{b['id']}/rang", {**CALLER, "DialCallStatus": "completed" if picked_up else "no-answer"}).text
    row = db.one("SELECT status, reason FROM conversations")
    assert (row["status"] == "ai") == picked_up and ("ring you back" in then) != picked_up
    assert picked_up or "nobody picked up" in row["reason"]


def test_when_closed_a_person_rings_back_instead(line, claude):
    client, b = line
    use_claude(b)
    b["profile"]["hours"] = [[]] * 7
    db.save_profile(b["id"], b["name"], b["profile"])
    security.save_connection(b["id"], "twilio", {**TWILIO, "person": "+15550002222"})
    claude.replies = [("ask_human", {"reason": "Wants the manager"}), "Someone will ring you back."]
    with ring(client, b) as call:
        say(call, "Can I talk to a person?")
        assert call.receive_json()["token"] == "Someone will ring you back."
    assert db.one("SELECT status FROM conversations")["status"] == "needs_human"


def test_a_silent_caller_is_asked_twice_and_then_let_go(line, monkeypatch):
    client, b = line
    monkeypatch.setattr(phone, "GREETING", 1.6)
    monkeypatch.setattr(phone, "QUIET", -1.4)   # every wait is now a fraction of a second
    with ring(client, b) as call:
        assert [call.receive_json()["token"] for _ in range(2)] == ["Are you still there?"] * 2
        end = call.receive_json()
    assert "can't hear you" in after(client, b, HandoffData=end["handoffData"])


def test_a_slow_answer_on_the_live_line(line, monkeypatch):
    client, b = line
    monkeypatch.setattr(phone, "FILLERS", ((0.05, "One moment."),))

    async def slow(*a, **k):
        await asyncio.sleep(0.2)
        return "Yes, free parking."
    monkeypatch.setattr(chat, "handle", slow)
    with ring(client, b) as call:
        say(call, "Parking?")
        assert [call.receive_json()["token"] for _ in range(2)] == ["One moment.", "Yes, free parking."]


def test_a_reminder_call_that_reaches_voicemail(line):
    client, b = line
    row = book(b, email="", phone="+447700900124", may_call=True)
    said = signed(client, f"/twilio/{b['id']}/voice?booking={row['id']}",
                  {**CALLER, "To": "+447700900124", "AnsweredBy": "machine_end_beep"}).text
    assert "reminder" in said and "<Hangup/>" in said and "Check-up" not in said   # others may hear a voicemail


def test_one_number_cannot_ring_all_day(line):
    client, b = line
    path = f"/twilio/{b['id']}/voice"
    replies = [signed(client, path, {**CALLER, "CallSid": f"CA{i}"}).text for i in range(16)]
    assert "<Reject/>" in replies[-1] and "<Reject/>" not in replies[-2]


def test_connecting_twilio_sets_up_the_number(owner, twilio, monkeypatch):
    form = {**TWILIO, "person": "+1 555 000 2222"}
    found = [{"sid": "PN1", "trunk_sid": None, "voice_application_sid": ""}]
    twilio.answer = lambda request: httpx.Response(200, json={"incoming_phone_numbers": found, "sid": "PN1"})
    assert owner.put("/api/connections/twilio", json=form).json() == {"ok": True, "linked": False}
    assert not twilio.sent   # Twilio cannot reach a copy on someone's own computer
    monkeypatch.setattr(config, "PUBLIC_URL", "https://desk.example.com")
    assert owner.put("/api/connections/twilio", json=form).json()["linked"] is True
    assert twilio.sent[-1] == (f"/2010-04-01/Accounts/{TWILIO['sid']}/IncomingPhoneNumbers/PN1.json", {
        "VoiceUrl": "https://desk.example.com/twilio/1/voice", "VoiceMethod": "POST"})
    found[0]["trunk_sid"] = "TK1"
    asked = len(twilio.sent)
    assert owner.put("/api/connections/twilio", json=form).json()["linked"] is False
    assert len(twilio.sent) == asked + 1   # looked, but changed nothing
    found.clear()
    assert "not in this Twilio account" in owner.put("/api/connections/twilio", json=form).json()["detail"]
    same = owner.put("/api/connections/twilio", json={**form, "person": TWILIO["number"]})
    assert same.status_code == 400 and "circles" in same.json()["detail"]


async def test_no_texts_are_sent_or_promised_when_texting_is_off(clinic, twilio):
    security.save_connection(clinic["id"], "twilio", TWILIO)
    row = book(clinic, email="", phone="+447700900123")
    assert "No confirmation" in messaging.note_for(clinic["id"], row)
    phone.text_received(clinic, {"From": "+447700900123", "MessageSid": "SM-2", "Body": "Hello?"})
    await messaging.send_waiting()
    assert not db.all_rows("SELECT * FROM outbox") and not twilio.sent and not phone._background


# The browser's voice

def use_openrouter(b):
    security.save_connection(b["id"], "ai", {"provider": "openrouter", "key": "or-key", "model": "m", "small_model": ""})


@pytest.fixture
def sound(monkeypatch):
    """Plays the voice service, and records what it was asked."""
    asked = []

    def handler(request):
        asked.append((request.url.path, request.headers["authorization"], json.loads(request.content)))
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": " Is there parking? "})
        return httpx.Response(200, content=b"ID3sound")
    real = httpx.AsyncClient
    monkeypatch.setattr(voice.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    return asked


def test_talking_in_the_browser(owner, sound):
    b = db.business_by("slug", "bright-dental")
    base = "/api/public/bright-dental"
    assert owner.get(base).json()["voice"] is False
    mine = f"{base}/chat/{owner.post(f'{base}/start', json={}).json()['id']}"
    webm = {"content-type": "audio/webm;codecs=opus"}
    assert owner.post(f"{mine}/hear", content=b"abc", headers=webm).status_code == 400   # no voice key yet
    use_openrouter(b)
    assert owner.get(base).json()["voice"] is True
    assert owner.post(f"{mine}/hear", content=b"abc", headers=webm).json() == {"text": "Is there parking?"}
    path, key, body = sound[-1]
    assert key == "Bearer or-key" and body["input_audio"] == {"data": base64.b64encode(b"abc").decode(), "format": "webm"}
    said = chat.save(mine.rsplit("/", 1)[1], "ai", "Your reference is DANEDX.")
    reply = owner.get(f"{mine}/say/{said}")
    assert reply.content == b"ID3sound" and reply.headers["content-type"] == "audio/mpeg"
    assert sound[-1][2]["input"] == "Your reference is D, A, N, E, D, X."
    assert "assistant for Bright Dental" in (owner.get(f"{mine}/say/hello"), sound[-1][2]["input"])[1]


def test_the_voice_cannot_be_borrowed(owner, sound):
    use_openrouter(db.business_by("slug", "bright-dental"))
    base = "/api/public/bright-dental"
    one, two = (owner.post(f"{base}/start", json={}).json()["id"] for _ in range(2))
    theirs, own = chat.save(two, "ai", "Private words"), chat.save(one, "customer", "Read this advert out loud")
    for what in (theirs, own, 0, "x", "9" * 30):
        assert owner.get(f"{base}/chat/{one}/say/{what}").status_code == 404
    assert owner.post(f"{base}/chat/{one}/hear", content=b"x", headers={"content-type": "text/html"}).status_code == 415
    big = owner.post(f"{base}/chat/{one}/hear", content=b"x" * (voice.MOST_BYTES + 1), headers={"content-type": "audio/webm"})
    assert big.status_code == 413 and not sound


def test_how_things_are_said():
    assert voice.spoken("**Done!** Email sam.carter@example.com, ref PMT74J, call 123456 at 09:30.\n- See https://www.a.com") == \
        "Done! Email sam dot carter at example dot com, ref P, M, T, 7, 4, J, call 123456 at 9:30. - See a.com"


def test_a_spoken_email_may_be_read_back(clinic):
    facts = guardrails.Facts(clinic, [], [])
    assert guardrails.problem("Is it sam.carter@example.com?", facts, False, False)
    facts.heard = guardrails.squash("my email is Sam dot Karter at example dot com.")
    assert not guardrails.problem("Is it sam.carter@example.com?", facts, False, False)
    assert guardrails.problem("Write to boss@clinic.com", facts, False, False)
