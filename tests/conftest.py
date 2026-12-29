"""Shared set up. Every test gets its own empty database, and nothing leaves this computer."""

import json
import os
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import pytest
from fastapi.testclient import TestClient

from frontdesk import booking, config, db, security, tracing
from frontdesk.templates import TEMPLATES


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "PUBLIC_URL", "http://testserver")
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config, "MAIL", {"host": "", "from": ""})
    monkeypatch.setattr(config, "ALLOW_PRIVATE_NETWORK", False)
    monkeypatch.delenv("APP_SECRET", raising=False)
    tracing.use(None)
    security._hits.clear()
    db.init()


def new_business(kind: str = "dental", **profile: Any) -> dict[str, Any]:
    template = TEMPLATES[kind]
    full = {k: v for k, v in template.items() if k not in ("services", "faqs")}
    full["faqs"] = [{"q": q, "a": a} for q, a in template["faqs"]]
    full |= profile
    number = db.one("SELECT COUNT(*) AS n FROM businesses")["n"]
    business_id = db.run(
        "INSERT INTO businesses (slug, email, password, name, profile, connector_token, calendar_token, created_at)"
        " VALUES (?, ?, 'x', ?, ?, ?, ?, ?)", f"b{number}", f"b{number}@example.com", f"Business {number}",
        json.dumps(full), db.new_token(), db.new_token(), db.now())
    for row in template["services"]:
        db.run("INSERT INTO services (business_id, name, minutes, price, description) VALUES (?, ?, ?, ?, ?)",
               business_id, *row)
    return db.business(business_id)


@pytest.fixture
def clinic():
    return new_business()


def next_day(business: dict[str, Any], weekday: int = 0) -> str:
    today = booking.local(business, db.now()).date()
    return str(today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1))


def book(business: dict[str, Any], day: str = "", clock: str = "10:00", **more: Any) -> dict[str, Any]:
    details = {"service_name": "Check-up", "name": "Sam Carter", "email": "sam@example.com"} | more
    return booking.create(business, day=day or next_day(business), clock=clock, **details)


def sign_up(name: str = "Bright Dental", email: str = "owner@example.com") -> TestClient:
    from frontdesk.main import app
    client = TestClient(app)   # no background jobs, so tests decide when things are sent
    reply = client.post("/api/signup", json={"email": email, "password": "password1", "name": name,
                                             "template": "dental"})
    assert reply.status_code == 200, reply.text
    return client


@pytest.fixture
def owner():
    return sign_up()


class FakeClaude:
    """A pretend Anthropic server. It records what we send, so tests can check the exact request."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.label = "question"
        self.replies: list[Any] = []    # text, (tool, arguments), or an error number
        self.notes: dict[str, Any] = {"name": "", "notes": []}
        self.summary = "A short summary."
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                status, content = fake.answer(body)
                stop = "tool_use" if any(c["type"] == "tool_use" for c in content) else "end_turn"
                message = {"id": "m1", "type": "message", "role": "assistant", "model": body["model"],
                           "content": content, "stop_reason": stop, "stop_sequence": None,
                           "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 50,
                                     "cache_creation_input_tokens": 0}}
                if status != 200:
                    message = {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}
                data = json.dumps(message).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, body: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
        self.requests.append(body)
        schema = body.get("output_config", {}).get("format", {}).get("schema", {}).get("properties", {})
        if "label" in schema:
            return 200, [{"type": "text", "text": json.dumps({"label": self.label, "reason": "test"})}]
        if "summary" in schema:
            return 200, [{"type": "text", "text": json.dumps({"summary": self.summary})}]
        if "notes" in schema:
            return 200, [{"type": "text", "text": json.dumps(self.notes)}]
        reply = self.replies.pop(0) if self.replies else "Hello!"
        if isinstance(reply, int):
            return reply, []
        if isinstance(reply, tuple):
            return 200, [{"type": "tool_use", "id": f"t{len(self.requests)}", "name": reply[0], "input": reply[1]}]
        return 200, [{"type": "text", "text": reply}]

    @property
    def main(self) -> list[dict[str, Any]]:
        """Only the requests from the receptionist, not the classifier or the note taker."""
        return [r for r in self.requests if r.get("tools")]


@pytest.fixture
def claude(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{fake.server.server_port}")
    yield fake
    fake.server.shutdown()


def use_claude(business: dict[str, Any]) -> None:
    security.save_connection(business["id"], "ai", {
        "provider": "anthropic", "key": "test-key", "model": "claude-opus-5-6", "small_model": "claude-haiku-5-5"})
