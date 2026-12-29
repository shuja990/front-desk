"""Accounts, privacy between businesses, payments and links."""

import hashlib
import hmac
import json
import time

import httpx
import pytest

from frontdesk import config, db, security
from tests.conftest import book, next_day, sign_up


def test_log_in_and_out(owner):
    assert owner.get("/api/me").json()["name"] == "Bright Dental"
    owner.post("/api/logout")
    assert owner.get("/api/me").status_code == 401
    assert owner.post("/api/login", json={"email": "owner@example.com", "password": "wrong"}).status_code == 400
    assert owner.post("/api/login", json={"email": "OWNER@example.com", "password": "password1"}).status_code == 200
    assert "password1" not in db.one("SELECT password FROM businesses")["password"]


def test_guessing_passwords_is_slowed_down(owner):
    codes = [owner.post("/api/login", json={"email": "owner@example.com", "password": "x"}).status_code
             for _ in range(25)]
    assert codes[-1] == 429


def test_other_websites_cannot_act_as_the_owner(owner):
    reply = owner.put("/api/services", json=[], headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403
    assert owner.put("/api/services", json=[], headers={"Origin": "http://testserver"}).status_code == 200


def test_one_business_cannot_reach_another():
    first, second = sign_up(), sign_up("Other", "other@example.com")
    b = db.business_by("slug", "bright-dental")
    row = book(b)
    chat_id = first.post("/api/public/bright-dental/start", json={}).json()["id"]
    first.post(f"/api/public/bright-dental/chat/{chat_id}", json={"text": "Hello"})
    source_id = first.post("/api/sources/file", files={"file": ("a.csv", b"a,b\n1,2")}).json()["id"]
    first.post("/api/documents", files={"file": ("a.txt", b"Secret plan")})
    first.post("/api/skills", json={"name": "Mine", "when": "x", "steps": "y"})
    day = next_day(b)
    assert second.get(f"/api/bookings?date={day}").json() == [] and len(first.get(f"/api/bookings?date={day}").json()) == 1
    for method, path in [("post", f"/api/bookings/{row['ref']}/cancel"), ("get", f"/api/conversations/{chat_id}"),
                         ("get", f"/api/sources/{source_id}"), ("post", f"/api/conversations/{chat_id}/status/human"),
                         ("get", f"/api/public/other/chat/{chat_id}")]:
        assert getattr(second, method)(path).status_code in (400, 404), path
    second.delete(f"/api/sources/{source_id}")
    second.delete("/api/documents/1")
    second.delete("/api/skills/1")
    assert len(first.get("/api/data").json()["sources"]) == 1 and len(first.get("/api/data").json()["documents"]) == 1
    assert any(s["name"] == "Mine" for s in first.get("/api/skills").json())
    assert second.get("/api/activity").json()["runs"] == [] and second.get("/api/conversations").json() == []


def test_every_owner_page_needs_a_login():
    from fastapi.testclient import TestClient

    from frontdesk.main import app
    client, open_paths = TestClient(app), {"/api/signup", "/api/login", "/api/logout", "/api/forgot",
                                            "/api/reset", "/api/confirm"}
    checked = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/") and path not in open_paths and not path.startswith("/api/public"):
            for method in route.methods - {"HEAD"}:
                url = path.replace("{kind}", "connector").replace("{status}", "ai").replace("{plan}", "pro")
                for name in ("skill_id", "customer_id", "document_id", "source_id", "ref", "conversation_id"):
                    url = url.replace("{" + name + "}", "1")
                assert client.request(method, url).status_code == 401, (method, path)
                checked += 1
    assert checked > 30


def test_secrets_are_never_sent_to_the_screen(owner):
    key = "sk-super-secret-1234"
    owner.put("/api/connections/ai", json={"provider": "openai", "key": key, "model": "m"})
    text = owner.get("/api/me").text
    assert key not in text and "ends in 1234" in text
    # Changing the model later does not need the key again, but changing the company does.
    assert owner.put("/api/connections/ai", json={"provider": "openai", "model": "m2"}).status_code == 200
    assert owner.put("/api/connections/ai", json={"provider": "google", "model": "m2"}).status_code == 400


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://localhost:8000/x", "http://169.254.169.254/latest",
                                 "http://10.0.0.5/x", "http://[::1]/x", "file:///etc/passwd"])
def test_private_addresses_are_refused(owner, url):
    assert owner.put("/api/connections/calendar", json={"url": url}).status_code == 400
    assert owner.post("/api/sources", json={"kind": "mcp", "name": "x", "url": url}).status_code == 400


def test_new_private_links_replace_the_old(owner):
    old = owner.get("/api/me").json()["links"]["calendar"]
    assert owner.get(old).status_code == 200
    owner.post("/api/links/calendar/new")
    assert owner.get(old).status_code == 404


def test_only_the_chat_can_sit_inside_other_sites(owner):
    assert "frame-ancestors *" in owner.get("/c/bright-dental").headers["content-security-policy"]
    assert "frame-ancestors 'none'" in owner.get("/app").headers["content-security-policy"]


def test_a_person_can_take_over(owner):
    chat_id = owner.post("/api/public/bright-dental/start", json={}).json()["id"]
    url = f"/api/public/bright-dental/chat/{chat_id}"
    owner.post(url, json={"text": "I want to speak to a person"})
    assert owner.get("/api/me").json()["waiting"] == 1
    owner.post(f"/api/conversations/{chat_id}/reply", json={"text": "Hi, Maria here."})
    owner.post(url, json={"text": "Thanks Maria"})
    assert [m["sender"] for m in owner.get(url).json()["messages"]] == ["customer", "ai", "human", "customer"]


def test_a_customer_sees_their_own_booking(owner):
    base = "/api/public/bright-dental"
    first, second = (owner.post(f"{base}/start", json={}).json()["id"] for _ in range(2))
    row = book(db.business_by("slug", "bright-dental"), conversation_id=first)
    assert [b["ref"] for b in owner.get(f"{base}/chat/{first}").json()["bookings"]] == [row["ref"]]
    assert owner.get(f"{base}/chat/{second}").json()["bookings"] == []
    assert "BEGIN:VEVENT" in owner.get(f"{base}/chat/{first}/{row['ref']}.ics").text
    assert owner.get(f"{base}/chat/{second}/{row['ref']}.ics").status_code == 404


def test_the_week_and_the_charts(owner):
    business = db.business_by("slug", "bright-dental")
    row = book(business)
    week = owner.get(f"/api/week?date={next_day(business)}").json()
    assert len(week) == 7 and [len(d["hours"]) for d in week] == [2, 2, 2, 2, 2, 0, 0]
    assert row["ref"] in [b["ref"] for d in week for b in d["bookings"]]
    chat_id = owner.post("/api/public/bright-dental/start", json={}).json()["id"]
    owner.post(f"/api/public/bright-dental/chat/{chat_id}", json={"text": "Is there parking?"})
    for days in (7, 30, 90):
        data = owner.get(f"/api/activity?days={days}").json()
        assert len(data["days"]) == days
        assert sum(data["days"].values()) == data["totals"]["replies"] == sum(data["outcomes"].values()) == 1


def test_the_chat_colour_must_be_a_known_one(owner):
    profile = owner.get("/api/me").json()["profile"]
    bad = owner.put("/api/business", json={"name": "x", "profile": {**profile, "color": "red;}"}})
    assert bad.status_code == 422
    owner.put("/api/business", json={"name": "x", "profile": {**profile, "color": "plum"}})
    assert owner.get("/api/public/bright-dental").json()["color"] == "#7a2459"


def test_a_line_break_in_the_name_is_removed(owner):
    profile = owner.get("/api/me").json()["profile"]
    owner.put("/api/business", json={"name": " Bright\r\n Dental ", "profile": profile})
    assert owner.get("/api/me").json()["name"] == "Bright Dental"


def test_hours_must_make_sense(owner):
    profile = owner.get("/api/me").json()["profile"]
    profile["hours"][0] = ["17:00", "09:00"]
    reply = owner.put("/api/business", json={"name": "x", "profile": profile})
    assert reply.status_code == 422 and "Closing time" in reply.text


def test_payments(owner, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "whsec")
    monkeypatch.setattr(config, "STRIPE_PRICES", {"starter": "price_s", "pro": "price_p"})
    sent = []

    def stripe(request):
        sent.append((request.url.path, request.content.decode()))
        return httpx.Response(200, json={"url": "https://stripe.example/pay"})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(stripe), **k))
    assert owner.post("/api/plan/starter").json()["url"].startswith("https://stripe.example")
    assert "checkout/sessions" in sent[0][0] and "price_s" in sent[0][1]

    def event(kind, item, secret="whsec", stamp=None):
        body = json.dumps({"type": kind, "data": {"object": item}})
        stamp = stamp or int(time.time())
        sign = hmac.new(secret.encode(), f"{stamp}.{body}".encode(), hashlib.sha256).hexdigest()
        return owner.post("/stripe/webhook", content=body, headers={"Stripe-Signature": f"t={stamp},v1={sign}"})
    paid = {"payment_status": "paid", "metadata": {"plan": "starter"}, "client_reference_id": "1", "customer": "cus_1"}
    assert event("checkout.session.completed", paid, secret="wrong").status_code == 400
    assert event("checkout.session.completed", paid, stamp=int(time.time()) - 4000).status_code == 400
    current = lambda: owner.get("/api/me").json()["plan"]["current"]  # noqa: E731
    assert current() == "free"
    assert event("checkout.session.completed", paid).status_code == 200 and current() == "starter"
    owner.post("/api/plan/pro")
    assert "billing_portal" in sent[-1][0]      # never a second subscription
    event("customer.subscription.updated", {"customer": "cus_1", "status": "active",
                                            "items": {"data": [{"price": {"id": "price_p"}}]}})
    assert current() == "pro"
    event("customer.subscription.deleted", {"customer": "cus_1"})
    assert current() == "free"


def test_openrouter_login(owner, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    go = owner.get("/openrouter/login", follow_redirects=False)
    asked = parse_qs(urlsplit(go.headers["location"]).query)
    assert asked["code_challenge_method"] == ["S256"] and asked["callback_url"] == ["http://testserver/openrouter/done"]
    sent = []

    def openrouter(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"key": "sk-or-1"})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(openrouter), **k))
    owner.get("/openrouter/done?code=abc", follow_redirects=False)
    import base64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(sent[0]["code_verifier"].encode()).digest()).decode().rstrip("=")
    assert [challenge] == asked["code_challenge"]
    assert security.connection(1, "ai")["key"] == "sk-or-1"


def test_ways_to_share_the_chat(owner):
    code = owner.get("/c/bright-dental/qr.svg")
    assert code.headers["content-type"] == "image/svg+xml" and code.content.count(b"<path") == 1
    assert "made-up website" in owner.get("/try/bright-dental").text
    assert owner.get("/try/nobody").status_code == owner.get("/c/nobody/qr.svg").status_code == 404
    assert owner.get("/api/me").json()["links"]["sms"] == ""   # texting is off


def test_visitors_behind_a_host_do_not_share_one_limit(owner, monkeypatch):
    def tries(visitor):
        form = {"email": "nobody@example.com", "password": "wrong-password"}
        return [owner.post("/api/login", json=form, headers={"x-real-ip": visitor}).status_code for _ in range(21)]
    monkeypatch.setattr(config, "VISITOR_HEADER", "x-real-ip")
    assert tries("203.0.113.1")[-1] == 429
    assert tries("203.0.113.2")[0] == 400
    monkeypatch.setattr(config, "VISITOR_HEADER", "")   # not behind a host: the header proves nothing
    assert tries("203.0.113.3")[-1] == tries("203.0.113.4")[0] == 429


def test_the_host_can_see_that_it_is_up(owner):
    assert owner.get("/health").json() == {"ok": True}


def test_a_message_typed_before_the_chat_is_ready_is_not_lost(owner):
    """A form that can be sent before its script has loaded reloads the page. Slow connections showed this."""
    assert 'id="send" aria-label="Send" disabled' in owner.get("/c/bright-dental").text
