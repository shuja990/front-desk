"""Emails, texts and calls. No real message is sent: the outside services are played by fakes."""

import base64
import hashlib
import hmac
import smtplib
from urllib.parse import parse_qs

import httpx
import pytest

from frontdesk import booking, chat, config, db, messaging, phone, security
from tests.conftest import book, next_day, sign_up

TWILIO = {"sid": "AC" + "1" * 32, "token": "twilio-token", "number": "+15550001111"}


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


@pytest.fixture
def mail(monkeypatch):
    class Server:
        sent: list = []
        error = None

        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def close(self): pass

        def send_message(self, message):
            if Server.error:
                raise Server.error
            Server.sent.append(message)
    Server.sent, Server.error = [], None
    monkeypatch.setattr(smtplib, "SMTP", Server)

    async def fine(*a): pass
    monkeypatch.setattr(security, "check_host", fine)
    return Server


def email_on(b):
    security.save_connection(b["id"], "email", {"host": "smtp.example.com", "port": 587, "user": "u",
                                                "password": "p", "from": "desk@example.com"})


def outbox():
    return [(r["subject"], r["status"]) for r in db.all_rows("SELECT * FROM outbox ORDER BY id")]


def test_only_promises_a_message_that_can_be_sent(clinic):
    row = book(clinic)
    assert "No confirmation" in messaging.note_for(clinic["id"], row)
    security.save_connection(clinic["id"], "email", {"host": "smtp.example.com"})
    assert messaging.note_for(clinic["id"], row) == "A confirmation will go to sam@example.com."


async def test_confirmation_with_a_calendar_file(clinic, mail):
    email_on(clinic)
    row = book(clinic, next_day(clinic, 3))
    assert await messaging.send_waiting() >= 1 and await messaging.send_waiting() == 0
    message = mail.sent[0]
    assert str(message["From"]) == "\"Business 0\" <desk@example.com>" or str(message["From"]) == "Business 0 <desk@example.com>"
    assert message["To"] == "sam@example.com" and row["ref"] in message.get_body().get_content()
    assert [a.get_filename() for a in message.iter_attachments()] == ["booking.ics"]
    assert len([m for m in mail.sent if "booked in" in m["Subject"]]) == 1


@pytest.fixture
def resend(monkeypatch):
    """Records each request to Resend. Set `answer` to change what it says."""
    class Fake:
        sent: list = []
        answer: object = httpx.Response(200, json={"id": "1"})

    def post(url, **request):
        Fake.sent.append((url, request))
        if isinstance(Fake.answer, Exception):
            raise Fake.answer
        return Fake.answer
    Fake.sent = []
    monkeypatch.setattr(httpx, "post", post)
    return Fake


RESEND = {"host": "smtp.resend.com", "port": 587, "user": "resend", "password": "re_1", "from": "desk@example.com"}


async def test_resend_goes_over_the_web(clinic, resend):
    security.save_connection(clinic["id"], "email", RESEND)
    row = book(clinic)
    await messaging.send_waiting()
    url, request = resend.sent[0]
    assert url == "https://api.resend.com/emails" and request["headers"]["Authorization"] == "Bearer re_1"
    assert request["json"]["to"] == ["sam@example.com"] and row["ref"] in request["json"]["text"]
    invite = base64.b64decode(request["json"]["attachments"][0]["content"]).decode()
    assert invite.startswith("BEGIN:VCALENDAR") and outbox()[0][1] == "sent"


async def test_resend_is_only_retried_when_it_cannot_send_twice(clinic, resend):
    security.save_connection(clinic["id"], "email", RESEND)
    book(clinic)
    resend.answer = httpx.ReadTimeout("slow")
    await messaging.send_waiting()
    assert outbox()[0][1] == "waiting"                          # has a key, so Resend spots a repeat
    db.run("UPDATE outbox SET send_at = 0 WHERE status = 'waiting' AND tries = 1")
    await messaging.send_waiting()
    keys = [r["headers"]["Idempotency-Key"] for _, r in resend.sent]
    assert len(keys) == 2 and keys[0] == keys[1]
    with pytest.raises(messaging.Unsure):                       # an account email has no key
        messaging.send_email(RESEND, {"recipient": "a@example.com", "subject": "s", "body": "b"}, None)
    resend.answer = httpx.Response(403, json={"message": "The domain is not verified."})
    with pytest.raises(messaging.CannotSend, match="not verified"):
        messaging.send_email(RESEND, {"recipient": "a@example.com", "subject": "s", "body": "b"}, None)


async def test_any_business_name_can_be_a_sender(clinic, mail, resend):
    db.run("UPDATE businesses SET name = ? WHERE id = ?", 'Zoë\'s "Best", <Café>', clinic["id"])
    email_on(clinic)
    book(clinic)
    await messaging.send_waiting()
    sender = mail.sent[0]["From"].addresses[0]
    assert (sender.display_name, sender.addr_spec) == ('Zoë\'s "Best", <Café>', "desk@example.com")


async def test_nothing_connected_is_shown_as_not_sent(clinic):
    book(clinic)
    await messaging.send_waiting()
    assert outbox()[0][1] == "test"


async def test_refused_mail_is_tried_again_then_fails(clinic, mail, monkeypatch):
    email_on(clinic)
    book(clinic)
    mail.error = smtplib.SMTPAuthenticationError(535, b"no")
    clock = [db.now()]
    monkeypatch.setattr(db, "now", lambda: clock[0])
    for _ in range(messaging.MAX_TRIES):
        await messaging.send_waiting()
        clock[0] += 3600
    row = db.one("SELECT * FROM outbox ORDER BY id LIMIT 1")
    assert row["status"] == "failed" and row["tries"] == messaging.MAX_TRIES


async def test_an_unsure_message_is_never_sent_twice(clinic, mail):
    email_on(clinic)
    book(clinic)
    mail.error = ConnectionResetError("gone")
    await messaging.send_waiting()
    mail.error = None
    await messaging.send_waiting()
    assert outbox()[0][1] == "unsure" and not [m for m in mail.sent if "booked in" in m["Subject"]]


def test_a_cancelled_booking_drops_its_reminder(clinic, monkeypatch):
    real = db.now()
    monkeypatch.setattr(db, "now", lambda: real - 0)
    row = book(clinic, str(booking.local(clinic, real + 14 * 86400).date()) if booking.local(
        clinic, real + 14 * 86400).weekday() < 5 else next_day(clinic, 3))
    booking.cancel(clinic, row)
    assert all(status == "dropped" for subject, status in outbox() if "reminder" in subject)
    assert outbox()[-1] == (f"Your booking at {clinic['name']} is cancelled", "waiting")


def test_header_tricks_in_an_email_address(clinic):
    assert not messaging.valid_email("a@example.com\nBcc: everyone@example.com")
    assert messaging.clean_phone("+44 (0)7700 900-123") == "+447700900123"


# Phone calls and texts arriving from Twilio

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


def test_a_whole_phone_call(line):
    client, b = line
    call = {"CallSid": "CA1", "From": "+447700900123", "To": TWILIO["number"]}
    base = f"/twilio/{b['id']}"
    hello = signed(client, f"{base}/voice", call).text
    assert "automated assistant" in hello and "<Gather" in hello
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
    for path in ("voice", "heard", "wait", "sms"):
        reply = client.post(f"/twilio/{b['id']}/{path}", data=form, headers={"X-Twilio-Signature": "AAAA"})
        assert reply.status_code == 403


async def test_a_text_gets_one_answer_even_if_twilio_repeats_it(clinic, twilio):
    import asyncio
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


async def test_a_slow_answer_keeps_the_caller_on_the_line(clinic, monkeypatch):
    import asyncio
    monkeypatch.setattr(phone, "WAIT", 0.05)

    async def slow(*a):
        await asyncio.sleep(0.2)
        return "Yes, free parking."
    monkeypatch.setattr(chat, "handle", slow)
    phone.answer_call(clinic, {"CallSid": "CA2", "From": "+447700900123"}, None)
    first = await phone.heard(clinic, {"CallSid": "CA2", "SpeechResult": "Parking?"}, 0)
    assert "One moment" in first and "/wait</Redirect>" in first
    await asyncio.sleep(0.25)
    assert "free parking" in await phone.wait(clinic, "CA2")
