"""The web server: pages, the owner's API, the customer's API, and calls from outside services."""

import asyncio
import base64
import hashlib
import io
import json
import logging
import re
import secrets
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date as Day
from datetime import datetime, time, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlencode, urlsplit
from zoneinfo import available_timezones

import httpx
import segno
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
)
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import (
    accounts,
    billing,
    booking,
    calendar,
    chat,
    config,
    connector,
    db,
    knowledge,
    memory,
    messaging,
    phone,
    providers,
    security,
    skills,
    sources,
    tracing,
    voice,
)
from .templates import TEMPLATES

log = logging.getLogger("frontdesk")
WEB = config.ROOT / "web"
MAX_UPLOAD = 10_000_000


# Background jobs

async def _every(seconds: int, job: Callable[[], Awaitable[Any]]) -> None:
    while True:
        try:
            await job()
        except Exception:
            log.exception("A background job failed")
        await asyncio.sleep(seconds)


@asynccontextmanager
async def lifespan(_: FastAPI) -> Any:
    db.init()
    messaging.recover()
    tracing.start()
    jobs = [asyncio.create_task(_every(3, messaging.send_waiting)),
            asyncio.create_task(_every(60, memory.learn_from_finished)),
            asyncio.create_task(_every(600, calendar.sync_all))]
    async with connector.http_app.router.lifespan_context(connector.http_app):
        yield
    for job in jobs:
        job.cancel()
    tracing.stop()


app = FastAPI(title="Front Desk", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def protect(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    # Stop other websites from sending requests as a logged in owner.
    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and request.method != "GET" and origin:
        if urlsplit(origin).netloc not in (request.headers.get("host"), urlsplit(config.PUBLIC_URL).netloc):
            return JSONResponse({"detail": "Wrong website"}, 403)
    response = await call_next(request)
    embeddable = request.url.path.startswith("/c/")   # the chat is meant to sit inside other sites
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        f"frame-ancestors {'*' if embeddable else chr(39) + 'none' + chr(39)}")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith("/static/fonts/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(booking.BookingError)
@app.exception_handler(sources.SourceError)
@app.exception_handler(providers.ProviderError)
@app.exception_handler(billing.PaymentError)
@app.exception_handler(security.UnsafeAddress)
@app.exception_handler(messaging.CannotSend)
@app.exception_handler(messaging.Unsure)
async def explain(_: Request, error: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 400)


@app.get("/health")
def health() -> dict[str, bool]:
    """For the hosting company, to see that the app is up and can read its disk."""
    db.one("SELECT 1 AS up")
    return {"ok": True}


# Accounts

def owner(request: Request) -> dict[str, Any]:
    found = security.who_is(request.cookies.get("login"))
    if not found:
        raise HTTPException(401, "Please log in.")
    return found


Owner = Annotated[dict[str, Any], Depends(owner)]


def confirmed_owner(business: Owner) -> dict[str, Any]:
    if accounts.must_confirm(business):
        raise HTTPException(403, "Confirm your email first. We sent you a link.")
    return business


# For anything that can send messages to other people.
ConfirmedOwner = Annotated[dict[str, Any], Depends(confirmed_owner)]


def limit(request: Request, name: str, most: int, seconds: int) -> None:
    who = (config.VISITOR_HEADER and request.headers.get(config.VISITOR_HEADER)) \
        or (request.client.host if request.client else "?")
    if security.too_many(f"{name}:{who}", most, seconds):
        raise HTTPException(429, "Too many tries. Please wait a few minutes.")


def _log_in(response: Response, business_id: int) -> dict[str, bool]:
    response.set_cookie("login", security.start_login(business_id), max_age=security.LOGIN_DAYS * 86400,
                        httponly=True, samesite="lax", secure=config.PUBLIC_URL.startswith("https://"))
    return {"ok": True}


class SignUp(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(min_length=1, max_length=80)
    template: str = "blank"
    timezone: str = "Europe/London"


class LogIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@app.post("/api/signup")
def sign_up(data: SignUp, request: Request, response: Response, after: BackgroundTasks) -> dict[str, bool]:
    limit(request, "signup", 10, 3600)
    email = data.email.strip().lower()
    if not messaging.valid_email(email):
        raise HTTPException(400, "That email address does not look right.")
    if db.business_by("email", email):
        raise HTTPException(400, "That email already has an account. Log in instead.")
    template = TEMPLATES.get(data.template, TEMPLATES["blank"])
    profile = {k: v for k, v in template.items() if k not in ("services", "faqs")}
    profile["faqs"] = [{"q": q, "a": a} for q, a in template["faqs"]]
    profile["timezone"] = data.timezone if data.timezone in available_timezones() else "Europe/London"
    base = re.sub(r"[^a-z0-9]+", "-", data.name.lower()).strip("-")[:40] or "desk"
    slug = base if not db.business_by("slug", base) else f"{base}-{secrets.token_hex(3)}"
    business_id = db.run(
        "INSERT INTO businesses (slug, email, password, name, profile, connector_token, calendar_token, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", slug, email, security.hash_password(data.password), " ".join(data.name.split()),
        json.dumps(profile), db.new_token(), db.new_token(), db.now())
    for name, minutes, price, description in template["services"]:
        db.run("INSERT INTO services (business_id, name, minutes, price, description) VALUES (?, ?, ?, ?, ?)",
               business_id, name, minutes, price, description)
    if config.can_mail() and (made := db.business(business_id)):
        after.add_task(accounts.send_confirm, made)
    return _log_in(response, business_id)


NOBODY = security.hash_password("nobody")


@app.post("/api/login")
def log_in(data: LogIn, request: Request, response: Response) -> dict[str, bool]:
    limit(request, "login", 20, 900)
    found = db.business_by("email", data.email.strip().lower())
    # Check a password even when the email is unknown, so timing does not reveal who has an account.
    good = security.check_password(data.password, found["password"] if found else NOBODY)
    if not found or not good:
        raise HTTPException(400, "That email and password do not match.")
    return _log_in(response, found["id"])


@app.post("/api/logout")
def log_out(request: Request, response: Response) -> dict[str, bool]:
    if token := request.cookies.get("login"):
        security.end_login(token)
    response.delete_cookie("login")
    return {"ok": True}


class Forgot(BaseModel):
    email: str = Field(max_length=200)


class NewPassword(BaseModel):
    code: str = Field(max_length=100)
    password: str = Field(min_length=8, max_length=200)


class Code(BaseModel):
    code: str = Field(max_length=100)


OLD_LINK = "This link is too old or was already used. Ask for a new one."


@app.post("/api/forgot")
def forgot(data: Forgot, request: Request, after: BackgroundTasks) -> dict[str, bool]:
    """Gives the same answer whether or not the account exists, so it cannot be used to find out."""
    limit(request, "forgot", 10, 3600)
    after.add_task(accounts.send_reset, data.email)
    return {"mail": config.can_mail()}


@app.post("/api/reset")
def reset(data: NewPassword, request: Request, response: Response, after: BackgroundTasks) -> dict[str, bool]:
    limit(request, "reset", 20, 3600)
    business_id = accounts.use_link(data.code, "reset")
    if not business_id:
        raise HTTPException(400, OLD_LINK)
    accounts.set_password(business_id, data.password)
    if config.can_mail() and (business := db.business(business_id)):
        after.add_task(accounts.send_changed, business)
    return _log_in(response, business_id)


@app.post("/api/confirm")
def confirm(data: Code, request: Request) -> dict[str, bool]:
    limit(request, "confirm", 20, 3600)
    business_id = accounts.use_link(data.code, "confirm")
    if not business_id:
        raise HTTPException(400, OLD_LINK)
    db.run("UPDATE businesses SET confirmed = 1 WHERE id = ?", business_id)
    return {"ok": True}


@app.post("/api/confirm/send")
def send_confirm(business: Owner, request: Request, after: BackgroundTasks) -> dict[str, bool]:
    limit(request, "send-confirm", 5, 3600)
    if accounts.must_confirm(business):
        after.add_task(accounts.send_confirm, business)
    return {"ok": True}


def _hidden(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the screen may show. Secrets are never sent back, not even to the owner."""
    if value is None:
        return None
    return {k: (f"ends in {v[-4:]}" if k in ("key", "token") else "saved")
            if k in ("key", "token", "password", "url") else v for k, v in value.items()}


@app.get("/api/me")
def me(business: Owner) -> dict[str, Any]:
    base = config.PUBLIC_URL
    return {
        "name": business["name"], "slug": business["slug"], "email": business["email"],
        "must_confirm": accounts.must_confirm(business),
        "profile": business["profile"],
        "today": f"{booking.local(business, db.now()):%Y-%m-%d}",
        "services": db.all_rows("SELECT * FROM services WHERE business_id = ? ORDER BY id", business["id"]),
        "connections": {k: _hidden(security.connection(business["id"], k))
                        for k in ("ai", "email", "twilio", "calendar")},
        "providers": providers.PROVIDERS,
        "links": {"chat": f"{base}/c/{business['slug']}",
                  "calendar": f"{base}/calendar/{business['calendar_token']}.ics",
                  "connector": f"{base}/connect/{business['connector_token']}/mcp",
                  "voice": f"{base}/twilio/{business['id']}/voice",
                  "sms": f"{base}/twilio/{business['id']}/sms" if config.TEXTS else ""},
        "embed": f'<script src="{base}/widget.js" data-desk="{business["slug"]}" '
                 f'data-color="{COLORS[business["profile"]["color"]]}" async></script>',
        "colors": COLORS,
        "langfuse": tracing.enabled(), "voice": voice.ready(business["id"]),
        "plan": {"current": business["plan"], "payments": billing.enabled(), "plans": billing.PLANS,
                 "used": billing.used_this_month(business["id"])},
        "waiting": len(db.all_rows("SELECT id FROM conversations WHERE business_id = ? "
                                   "AND status = 'needs_human'", business["id"])),
    }


# Business details

class Faq(BaseModel):
    q: str = Field(max_length=300)
    a: str = Field(max_length=1500)


# The colour of a business's own chat. White text is readable on all of them.
COLORS = {"teal": "#0b5157", "navy": "#1d3a8a", "plum": "#7a2459", "clay": "#a8401f", "forest": "#25603a",
          "graphite": "#2d3438"}


class Profile(BaseModel):
    color: Literal["teal", "navy", "plum", "clay", "forest", "graphite"] = "teal"
    type: str = Field("", max_length=80)
    about: str = Field("", max_length=3000)
    address: str = Field("", max_length=300)
    phone: str = Field("", max_length=40)
    timezone: str
    capacity: int = Field(1, ge=1, le=100)
    tone: str = Field("Warm and brief", max_length=100)
    greeting: str = Field("", max_length=300)
    emergency_words: str = Field("", max_length=500)
    emergency_message: str = Field("", max_length=600)
    remember: bool = True
    hours: list[list[str]] = Field(min_length=7, max_length=7)
    faqs: list[Faq] = Field(max_length=100)

    @field_validator("timezone")
    @classmethod
    def real_zone(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError("Unknown time zone")
        return value

    @field_validator("hours")
    @classmethod
    def real_hours(cls, value: list[list[str]]) -> list[list[str]]:
        for span in value:
            if span and (len(span) != 2 or not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in span)
                         or span[0] >= span[1]):
                raise ValueError("Closing time must be after opening time")
        return value


class Details(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    profile: Profile


class Service(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    minutes: int = Field(ge=5, le=720)
    price: str = Field("", max_length=60)
    description: str = Field("", max_length=300)


@app.put("/api/business")
def save_business(data: Details, business: Owner) -> dict[str, bool]:
    db.save_profile(business["id"], " ".join(data.name.split()), data.profile.model_dump())
    return {"ok": True}


@app.put("/api/services")
def save_services(items: list[Service], business: Owner) -> dict[str, bool]:
    names = [s.name.strip().lower() for s in items]
    if len(items) > 100 or len(set(names)) != len(names):
        raise HTTPException(400, "Each service needs its own name.")
    with db.transaction() as con:
        con.execute("DELETE FROM services WHERE business_id = ?", (business["id"],))
        con.executemany("INSERT INTO services (business_id, name, minutes, price, description) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [(business["id"], s.name.strip(), s.minutes, s.price.strip(), s.description.strip())
                         for s in items])
    return {"ok": True}


# Skills and customer notes

class Skill(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    when: str = Field(min_length=1, max_length=200)
    steps: str = Field(min_length=1, max_length=2500)


@app.get("/api/skills")
def skill_list(business: Owner) -> list[dict[str, Any]]:
    return skills.for_business(business["id"])


@app.post("/api/skills")
def save_skill(data: Skill, business: Owner) -> dict[str, bool]:
    """A skill with the same name is replaced. That is also how an owner changes a built in one."""
    counted = db.one("SELECT COUNT(*) AS n FROM skills WHERE business_id = ?", business["id"])
    if counted and counted["n"] >= 40:
        raise HTTPException(400, "You can have up to 40 skills.")
    with db.transaction() as con:
        con.execute("DELETE FROM skills WHERE business_id = ? AND lower(name) = lower(?)",
                    (business["id"], " ".join(data.name.split())))
        con.execute("INSERT INTO skills (business_id, name, when_to_use, steps) VALUES (?, ?, ?, ?)",
                    (business["id"], " ".join(data.name.split()), data.when.strip(), data.steps.strip()))
    return {"ok": True}


@app.delete("/api/skills/{skill_id}")
def remove_skill(skill_id: int, business: Owner) -> dict[str, bool]:
    db.run("DELETE FROM skills WHERE id = ? AND business_id = ?", skill_id, business["id"])
    return {"ok": True}


@app.get("/api/customers")
def customers(business: Owner) -> list[dict[str, Any]]:
    rows = db.all_rows(
        "SELECT id, name, contact, notes, seen_at, (SELECT COUNT(*) FROM bookings b JOIN conversations c "
        "ON c.id = b.conversation_id WHERE c.customer_key = customers.key AND b.business_id = customers.business_id "
        "AND b.status = 'booked') AS bookings FROM customers WHERE business_id = ? ORDER BY seen_at DESC LIMIT 200",
        business["id"])
    return [{**r, "notes": json.loads(r["notes"])} for r in rows]


@app.delete("/api/customers/{customer_id}")
def forget_customer(customer_id: int, business: Owner) -> dict[str, bool]:
    row = db.one("SELECT key FROM customers WHERE id = ? AND business_id = ?", customer_id, business["id"])
    if row:
        memory.forget(business["id"], row["key"])
    return {"ok": True}


# Data: documents, tables and MCP servers

async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(400, "Files can be up to 10 MB.")
    return data


@app.get("/api/data")
async def data_list(business: Owner) -> dict[str, Any]:
    return {
        "documents": db.all_rows("SELECT id, name, created_at FROM documents WHERE business_id = ? ORDER BY id",
                                 business["id"]),
        "sources": [{k: s[k] for k in ("id", "kind", "name", "allowed")}
                    for s in sources.for_business(business["id"])]}


@app.post("/api/documents")
async def add_document(business: Owner, file: Annotated[UploadFile, File()]) -> dict[str, int]:
    name, data = file.filename or "document", await _read(file)
    try:
        text = await asyncio.to_thread(knowledge.read_file, name, data)
        return {"pieces": knowledge.add(business["id"], name, text)}
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@app.delete("/api/documents/{document_id}")
def remove_document(document_id: int, business: Owner) -> dict[str, bool]:
    knowledge.remove(business["id"], document_id)
    return {"ok": True}


def _add_source(business_id: int, kind: str, name: str, secret: dict[str, Any]) -> int:
    return db.run("INSERT INTO sources (business_id, kind, name, secret, created_at) VALUES (?, ?, ?, ?, ?)",
                  business_id, kind, name[:80], security.lock(secret), db.now())


@app.post("/api/sources/file")
async def add_table_file(business: Owner, file: Annotated[UploadFile, File()]) -> dict[str, int]:
    name, data = file.filename or "table.csv", await _read(file)
    path = await asyncio.to_thread(sources.save_upload, name, data)
    try:
        await sources.tables("file", {"path": path})
    except sources.SourceError:
        from pathlib import Path
        Path(path).unlink(missing_ok=True)
        raise
    return {"id": _add_source(business["id"], "file", name, {"path": path})}


class OutsideSource(BaseModel):
    kind: Literal["postgres", "mcp"]
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=5, max_length=1000)
    token: str = Field("", max_length=4000)


@app.post("/api/sources")
async def add_source(data: OutsideSource, business: Owner) -> dict[str, int]:
    secret = {"url": data.url.strip(), "token": data.token.strip()}
    await _choices(data.kind, secret)   # prove that it works before saving it
    return {"id": _add_source(business["id"], data.kind, data.name, secret)}


async def _choices(kind: str, secret: dict[str, Any]) -> dict[str, Any]:
    if kind != "mcp":
        return {"tables": await sources.tables(kind, secret)}
    toolset = await chat.mcp_toolset(secret)
    try:
        async with asyncio.timeout(20):
            found = await toolset.list_tools()
    except Exception as error:
        log.info("MCP server not reached: %s", error)
        raise sources.SourceError("Could not reach that MCP server. Check the address and token.") from None
    return {"tools": [{"name": t.name, "description": (t.description or "")[:200]} for t in found]}


def _source(business_id: int, source_id: int) -> dict[str, Any]:
    row = db.one("SELECT * FROM sources WHERE id = ? AND business_id = ?", source_id, business_id)
    if not row:
        raise HTTPException(404, "Not found")
    return row


@app.get("/api/sources/{source_id}")
async def source_choices(source_id: int, business: Owner) -> dict[str, Any]:
    row = _source(business["id"], source_id)
    return {"kind": row["kind"], "name": row["name"], "allowed": json.loads(row["allowed"]),
            **await _choices(row["kind"], security.unlock(row["secret"]))}


@app.put("/api/sources/{source_id}")
async def choose(source_id: int, allowed: dict[str, list[str]], business: Owner) -> dict[str, bool]:
    row = _source(business["id"], source_id)
    real = await _choices(row["kind"], security.unlock(row["secret"]))
    if row["kind"] == "mcp":
        names = {t["name"] for t in real["tools"]}
        kept = {"tools": [n for n in allowed.get("tools", []) if n in names]}
    else:
        # Only keep names that really exist, since they become part of a database query.
        kept = {t: [c for c in real["tables"][t] if c in columns] for t, columns in allowed.items()
                if t in real["tables"] and columns}
        kept = {t: c for t, c in kept.items() if c}
    db.run("UPDATE sources SET allowed = ? WHERE id = ? AND business_id = ?",
           json.dumps(kept), source_id, business["id"])
    return {"ok": True}


@app.delete("/api/sources/{source_id}")
def remove_source(source_id: int, business: Owner) -> dict[str, bool]:
    sources.remove(business["id"], source_id)
    return {"ok": True}


# Connections: AI, email, Twilio and calendar

class AiKey(BaseModel):
    provider: Literal["anthropic", "openai", "google", "openrouter"]
    key: str = Field("", max_length=500)


class AiSettings(AiKey):
    model: str = Field(min_length=1, max_length=200)
    small_model: str = Field("", max_length=200)


class EmailSettings(BaseModel):
    host: str = Field(min_length=3, max_length=200)
    port: Literal[465, 587, 2525] = 587
    user: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=500)
    sender: str = Field(max_length=200)


class TwilioSettings(BaseModel):
    sid: str = Field(pattern=r"^AC[0-9a-fA-F]{32}$")
    token: str = Field(min_length=10, max_length=100)
    number: str = Field(max_length=30)
    person: str = Field("", max_length=30)   # who to ring when a caller wants a person


class CalendarSettings(BaseModel):
    url: str = Field(min_length=8, max_length=1000)


def _key(business_id: int, data: AiKey) -> str:
    """Use the key just typed, or the saved one when the box was left empty."""
    saved = security.connection(business_id, "ai")
    if data.key.strip():
        return data.key.strip()
    if saved and saved["provider"] == data.provider:
        return str(saved["key"])
    raise HTTPException(400, "Paste your API key first.")


@app.post("/api/ai/models")
async def ai_models(data: AiKey, business: Owner) -> list[str]:
    return await providers.models(data.provider, _key(business["id"], data))


@app.put("/api/connections/ai")
def save_ai(data: AiSettings, business: Owner) -> dict[str, bool]:
    security.save_connection(business["id"], "ai", {
        "provider": data.provider, "key": _key(business["id"], data), "model": data.model.strip(),
        "small_model": data.small_model.strip()})
    return {"ok": True}


@app.put("/api/connections/email")
async def save_email(data: EmailSettings, business: ConfirmedOwner) -> dict[str, bool]:
    if not messaging.valid_email(data.sender):
        raise HTTPException(400, "The sender must be an email address.")
    await security.check_host(data.host, data.port)
    security.save_connection(business["id"], "email", {
        "host": data.host.strip(), "port": data.port, "user": data.user.strip(),
        "password": data.password, "from": data.sender.strip()})
    return {"ok": True}


@app.put("/api/connections/twilio")
async def save_twilio(data: TwilioSettings, business: ConfirmedOwner) -> dict[str, bool]:
    number = messaging.clean_phone(data.number)
    if not number or not number.startswith("+"):
        raise HTTPException(400, "Write the number with its country code, like +447700900123.")
    person = messaging.clean_phone(data.person) if data.person.strip() else ""
    if data.person.strip() and (not person or not person.startswith("+")):
        raise HTTPException(400, "Write the team's number with its country code too.")
    if person == number:
        raise HTTPException(400, "The team's number must be a different one, or the call would go round in circles.")
    settings = {"sid": data.sid, "token": data.token, "number": number, "person": person}
    linked = await phone.link_number(business["id"], settings)
    security.save_connection(business["id"], "twilio", settings)
    return {"ok": True, "linked": linked}


@app.put("/api/connections/calendar")
async def save_calendar(data: CalendarSettings, business: Owner) -> dict[str, int]:
    before = security.connection(business["id"], "calendar")
    security.save_connection(business["id"], "calendar", {"url": data.url.strip()})
    try:
        return {"busy": await calendar.sync(business)}
    except (ValueError, httpx.HTTPError) as error:
        if before:
            security.save_connection(business["id"], "calendar", before)
        else:
            db.run("DELETE FROM connections WHERE business_id = ? AND kind = 'calendar'", business["id"])
        raise HTTPException(400, str(error) or "That calendar link did not work.") from None


@app.delete("/api/connections/{kind}")
def disconnect(kind: str, business: Owner) -> dict[str, bool]:
    db.run("DELETE FROM connections WHERE business_id = ? AND kind = ?", business["id"], kind)
    if kind == "calendar":
        db.run("DELETE FROM busy WHERE business_id = ?", business["id"])
    return {"ok": True}


@app.post("/api/links/{kind}/new")
def new_link(kind: Literal["connector", "calendar"], business: Owner) -> dict[str, bool]:
    """Replace a private link. The old one stops working at once."""
    db.run(f"UPDATE businesses SET {kind}_token = ? WHERE id = ?", db.new_token(), business["id"])
    return {"ok": True}


# OpenRouter login: the owner clicks a button instead of copying a key. This is OAuth with PKCE.

@app.get("/openrouter/login")
def openrouter_login(business: Owner) -> RedirectResponse:
    # Only this browser knows the verifier, so a stolen code is useless to anyone else.
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    reply = RedirectResponse("https://openrouter.ai/auth?" + urlencode({
        "callback_url": f"{config.PUBLIC_URL}/openrouter/done", "code_challenge": challenge,
        "code_challenge_method": "S256"}))
    reply.set_cookie("verifier", verifier, max_age=600, httponly=True, samesite="lax", path="/openrouter",
                     secure=config.PUBLIC_URL.startswith("https://"))
    return reply


@app.get("/openrouter/done")
async def openrouter_done(request: Request, business: Owner, code: str = "") -> RedirectResponse:
    verifier, key = request.cookies.get("verifier"), None
    if verifier and code:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                answer = await client.post("https://openrouter.ai/api/v1/auth/keys", json={
                    "code": code, "code_verifier": verifier, "code_challenge_method": "S256"})
                key = answer.json().get("key") if answer.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            pass
    if key:
        security.save_connection(business["id"], "ai", {
            "provider": "openrouter", "key": key, "model": providers.PROVIDERS["openrouter"]["model"],
            "small_model": ""})
    reply = RedirectResponse("/app#connections" if key else "/app?openrouter=failed#connections")
    reply.delete_cookie("verifier", path="/openrouter")
    return reply


# Bookings

class NewBooking(BaseModel):
    service: str
    date: str
    time: str
    name: str = Field(max_length=100)
    email: str = Field("", max_length=200)
    phone: str = Field("", max_length=40)
    may_call: bool = False


class NewTime(BaseModel):
    date: str
    time: str


@app.get("/api/bookings")
def bookings(date: str, business: Owner) -> list[dict[str, Any]]:
    rows = booking.on_day(business, date)
    for row in rows:
        start, end = (booking.local(business, row[k]) for k in ("starts_at", "ends_at"))
        row |= {"date": date, "from": f"{start:%H:%M}", "to": f"{end:%H:%M}"}
    return rows


@app.get("/api/week")
def week(date: str, business: Owner) -> list[dict[str, Any]]:
    """The seven days, Monday to Sunday, around one date."""
    middle = booking.parse_start(business, date, "12:00").date()
    days = [middle + timedelta(days=n - middle.weekday()) for n in range(7)]
    return [{"date": str(day), "hours": business["profile"]["hours"][day.weekday()],
             "bookings": bookings(str(day), business)} for day in days]


@app.get("/api/times")
def times(service: str, date: str, business: Owner) -> list[str]:
    return booking.free_slots(business, service, date)


@app.post("/api/bookings")
def add_booking(data: NewBooking, business: Owner) -> dict[str, str]:
    row = booking.create(business, service_name=data.service, day=data.date, clock=data.time, name=data.name,
                         email=data.email, phone=data.phone, may_call=data.may_call)
    return {"ref": row["ref"]}


@app.post("/api/bookings/{ref}/move")
def move_booking(ref: str, data: NewTime, business: Owner) -> dict[str, bool]:
    booking.move(business, booking.find(business["id"], ref), data.date, data.time)
    return {"ok": True}


@app.post("/api/bookings/{ref}/cancel")
def cancel_booking(ref: str, business: Owner) -> dict[str, bool]:
    booking.cancel(business, booking.find(business["id"], ref))
    return {"ok": True}


@app.post("/api/bookings/{ref}/call")
async def call_booking(ref: str, business: Owner) -> dict[str, bool]:
    await phone.call_about(business, booking.find(business["id"], ref))
    return {"ok": True}


# Conversations

class Text(BaseModel):
    text: str = Field(min_length=1, max_length=chat.MAX_MESSAGE)


def _conversation(business_id: int, conversation_id: str) -> dict[str, Any]:
    row = db.one("SELECT * FROM conversations WHERE id = ? AND business_id = ?", conversation_id, business_id)
    if not row:
        raise HTTPException(404, "Not found")
    return row


@app.get("/api/conversations")
def conversations(business: Owner) -> list[dict[str, Any]]:
    return db.all_rows(
        "SELECT c.*, (SELECT text FROM messages WHERE conversation_id = c.id ORDER BY id DESC LIMIT 1) AS last, "
        "(SELECT customer_name FROM bookings WHERE conversation_id = c.id ORDER BY id DESC LIMIT 1) AS name "
        "FROM conversations c WHERE business_id = ? AND EXISTS "
        "(SELECT 1 FROM messages WHERE conversation_id = c.id AND sender = 'customer') "
        "ORDER BY (status = 'needs_human') DESC, updated_at DESC LIMIT 100", business["id"])


@app.get("/api/conversations/{conversation_id}")
def conversation(conversation_id: str, business: Owner) -> dict[str, Any]:
    row = _conversation(business["id"], conversation_id)
    row["messages"] = db.all_rows("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", conversation_id)
    row["bookings"] = [{**b, "when": booking.nice(business, b["starts_at"])} for b in db.all_rows(
        "SELECT ref, service_name, customer_name, email, phone, status, starts_at FROM bookings "
        "WHERE conversation_id = ? AND business_id = ? ORDER BY starts_at", conversation_id, business["id"])]
    known = memory.customer(business, row["customer_key"])
    row["notes"] = known["notes"] if known else []
    row["runs"] = [{**r, "steps": json.loads(r["steps"]), "context": json.loads(r["context"])} for r in db.all_rows(
        "SELECT * FROM runs WHERE conversation_id = ? ORDER BY id", conversation_id)]
    return row


@app.post("/api/conversations/{conversation_id}/reply")
async def human_reply(conversation_id: str, data: Text, business: Owner) -> dict[str, bool]:
    try:
        await connector.team_reply(business, _conversation(business["id"], conversation_id), data.text)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    return {"ok": True}


@app.post("/api/conversations/{conversation_id}/status/{status}")
def set_status(conversation_id: str, status: Literal["ai", "human"], business: Owner) -> dict[str, bool]:
    _conversation(business["id"], conversation_id)
    db.run("UPDATE conversations SET status = ?, reason = '' WHERE id = ?", status, conversation_id)
    return {"ok": True}


# Activity

@app.get("/api/activity")
def activity(business: Owner, days: Annotated[int, Query(ge=1, le=90)] = 30) -> dict[str, Any]:
    today = booking.local(business, db.now()).date()
    first = today - timedelta(days=days - 1)
    since = int(datetime.combine(first, time(), booking.zone(business)).timestamp()) - 1
    per_day = {str(first + timedelta(days=n)): 0 for n in range(days)}
    labels, outcomes = Counter[str](), Counter[str]()
    for r in db.all_rows("SELECT created_at, label, outcome FROM runs WHERE business_id = ? AND created_at > ?",
                         business["id"], since):
        per_day[f"{booking.local(business, r['created_at']):%Y-%m-%d}"] += 1
        labels[r["label"] or "other"] += 1
        outcomes[r["outcome"]] += 1
    totals = db.one(
        "SELECT COUNT(*) AS replies, COALESCE(SUM(outcome = 'booked'), 0) AS booked, "
        "COALESCE(SUM(outcome IN ('handed over', 'emergency')), 0) AS handed, "
        "COALESCE(SUM(outcome = 'problem'), 0) AS problems, COALESCE(SUM(input_tokens), 0) AS input, "
        "COALESCE(SUM(output_tokens), 0) AS output, "
        "COALESCE(SUM(cached_tokens), 0) AS cached, COALESCE(AVG(ms), 0) AS ms "
        "FROM runs WHERE business_id = ? AND created_at > ?", business["id"], since)
    results = config.ROOT / "evals" / "results.json"
    return {
        "totals": totals, "days": per_day, "labels": dict(labels.most_common()), "outcomes": outcomes,
        "runs": [{**r, "steps": json.loads(r["steps"]), "context": json.loads(r["context"])} for r in db.all_rows(
            "SELECT * FROM runs WHERE business_id = ? ORDER BY id DESC LIMIT 50", business["id"])],
        "outbox": db.all_rows(
            "SELECT id, channel, recipient, subject, body, status, error, send_at FROM outbox "
            "WHERE business_id = ? AND status != 'dropped' ORDER BY id DESC LIMIT 50", business["id"]),
        "quality": json.loads(results.read_text()) if results.exists() else None}


# Plans

@app.post("/api/plan/{plan}")
async def choose_plan(plan: Literal["starter", "pro"], business: Owner) -> dict[str, str]:
    return {"url": await billing.checkout(business, plan)}


@app.post("/stripe/webhook")
async def stripe(request: Request) -> dict[str, bool]:
    billing.handle(billing.check_signature(await request.body(), request.headers.get("stripe-signature", "")))
    return {"ok": True}


# The customer's side. No login here, so it only ever shows public facts and the customer's own chat.

def _public(slug: str) -> dict[str, Any]:
    business = db.business_by("slug", slug)
    if not business:
        raise HTTPException(404, "There is no business at this address.")
    return business


def _open_now(business: dict[str, Any]) -> str:
    """A short line such as "Open until 17:00" for the top of the chat."""
    now = booking.local(business, db.now())
    for ahead in range(8):
        day: Day = now.date() + timedelta(days=ahead)
        span = business["profile"]["hours"][day.weekday()]
        if not span:
            continue
        if ahead == 0 and span[0] <= f"{now:%H:%M}" < span[1]:
            return f"Open until {span[1]}"
        if ahead or f"{now:%H:%M}" < span[0]:
            when = "" if ahead == 0 else " tomorrow" if ahead == 1 else f" {day:%A}"
            return f"Closed now, opens{when} at {span[0]}"
    return ""


@app.get("/plans.json")
def plans() -> dict[str, Any]:
    """For the front page. Empty when this server takes no payments."""
    return billing.PLANS if billing.enabled() else {}


def _greeting(business: dict[str, Any]) -> str:
    return business["profile"]["greeting"] or (f"Hello, this is the assistant for {business['name']}. "
                                               "I can answer questions and book you in.")


@app.get("/api/public/{slug}")
def public(slug: str) -> dict[str, Any]:
    business = _public(slug)
    profile = business["profile"]
    return {"name": business["name"], "type": profile["type"],
            "greeting": _greeting(business),
            "color": COLORS[profile["color"]], "open": _open_now(business), "phone": profile["phone"],
            "remember": profile["remember"], "voice": voice.ready(business["id"]),
            "demo": security.connection(business["id"], "ai") is None,
            "services": db.all_rows("SELECT name, minutes, price FROM services WHERE business_id = ? "
                                    "ORDER BY id LIMIT 4", business["id"])}


class Said(Text):
    spoken: bool = False


class Visitor(BaseModel):
    # A long random text that the customer's browser makes up and keeps.
    visitor: str = Field("", pattern=r"^([0-9a-f]{32,64})?$")


@app.post("/api/public/{slug}/start")
def public_start(slug: str, data: Visitor, request: Request) -> dict[str, str]:
    limit(request, "start", 30, 3600)
    business = _public(slug)
    remember = data.visitor and business["profile"]["remember"]
    return {"id": chat.start(business, "chat",
                             customer_key=memory.key_for("browser", data.visitor) if remember else "")}


@app.post("/api/public/{slug}/forget")
def public_forget(slug: str, data: Visitor) -> dict[str, bool]:
    if data.visitor:
        memory.forget(_public(slug)["id"], memory.key_for("browser", data.visitor))
    return {"ok": True}


def _chat(slug: str, conversation_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    business = _public(slug)
    row = _conversation(business["id"], conversation_id)
    if row["channel"] != "chat":
        raise HTTPException(404, "Not found")
    return business, row


@app.post("/api/public/{slug}/chat/{conversation_id}")
async def public_send(slug: str, conversation_id: str, data: Said, request: Request) -> dict[str, bool]:
    limit(request, "send", 60, 600)
    business, row = _chat(slug, conversation_id)
    await chat.handle(business, row, data.text, spoken=data.spoken)
    return {"ok": True}


@app.post("/api/public/{slug}/chat/{conversation_id}/hear")
async def public_hear(slug: str, conversation_id: str, request: Request) -> dict[str, str]:
    """A short recording from the customer's microphone, turned into text. The sound is not kept."""
    limit(request, "voice", 150, 600)
    business, _ = _chat(slug, conversation_id)
    kind = voice.FORMATS.get(request.headers.get("content-type", "").split(";")[0].strip())
    if not kind:
        raise HTTPException(415, "That kind of recording cannot be used.")
    sound = bytearray()
    async for piece in request.stream():
        sound += piece
        if len(sound) > voice.MOST_BYTES:
            raise HTTPException(413, "That was too long. Try a shorter sentence.")
    return {"text": await voice.hear(business["id"], base64.b64encode(sound).decode(), kind)}


SHORT = {"checking": "One moment."}


@app.get("/api/public/{slug}/chat/{conversation_id}/say/{what}")
async def public_say(slug: str, conversation_id: str, what: str, request: Request) -> StreamingResponse:
    """Reads one message out loud. Only messages from this chat, so nobody can use it to say anything else."""
    limit(request, "voice", 150, 600)
    business, _ = _chat(slug, conversation_id)
    if what == "hello":
        text = _greeting(business)
    elif what in SHORT:
        text = SHORT[what]
    else:
        row = db.one("SELECT text FROM messages WHERE conversation_id = ? AND id = ? AND sender IN ('ai', 'human')",
                     conversation_id, int(what) if what.isascii() and what.isdigit() and len(what) < 16 else 0)
        if not row:
            raise HTTPException(404, "Not found")
        text = row["text"]
    return StreamingResponse(await voice.speak(business["id"], text), media_type="audio/mpeg",
                             headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/public/{slug}/chat/{conversation_id}")
def public_read(slug: str, conversation_id: str, after: int = 0) -> dict[str, Any]:
    business, row = _chat(slug, conversation_id)
    booked = db.all_rows("SELECT ref, service_name, starts_at FROM bookings WHERE conversation_id = ? "
                         "AND status = 'booked' AND starts_at > ? ORDER BY starts_at", conversation_id, db.now())
    return {"status": row["status"], "bookings": [
        {"ref": b["ref"], "service": b["service_name"], "when": booking.nice(business, b["starts_at"])}
        for b in booked], "messages": db.all_rows(
        "SELECT id, sender, text, created_at FROM messages WHERE conversation_id = ? AND id > ? ORDER BY id",
        conversation_id, after)}


@app.get("/api/public/{slug}/chat/{conversation_id}/{ref}.ics")
def public_invite(slug: str, conversation_id: str, ref: str) -> Response:
    """Lets a customer add a booking made in this chat to their own calendar."""
    business, _ = _chat(slug, conversation_id)
    row = booking.find(business["id"], ref)
    if row["conversation_id"] != conversation_id:
        raise HTTPException(404, "Not found")
    return Response(calendar.invite(row["id"]), media_type="text/calendar",
                    headers={"Content-Disposition": "attachment; filename=booking.ics"})


@app.get("/calendar/{token}.ics")
def calendar_feed(token: str) -> Response:
    business = db.business_by("calendar_token", token)
    if not business:
        raise HTTPException(404)
    return Response(calendar.feed(business), media_type="text/calendar")


# Twilio

async def twilio_form(business_id: int, request: Request) -> tuple[dict[str, Any], dict[str, str]]:
    form = {k: str(v) for k, v in (await request.form()).items()}
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    business = db.business(business_id)
    if not business or not phone.genuine(business_id, path, form, request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403)
    return business, form


Twilio = Annotated[tuple[dict[str, Any], dict[str, str]], Depends(twilio_form)]


def _xml(text: str) -> Response:
    return Response(text, media_type="text/xml")


@app.post("/twilio/{business_id}/voice")
def twilio_voice(call: Twilio, booking: int | None = None) -> Response:
    return _xml(phone.answer_call(*call, booking))


@app.websocket("/twilio/{business_id}/live")
async def twilio_live(business_id: int, socket: WebSocket) -> None:
    business = db.business(business_id)
    if not business or not phone.genuine_line(business_id, socket.headers.get("x-twilio-signature", "")):
        await socket.close(1008)
        return
    await phone.live(business, socket)


@app.post("/twilio/{business_id}/ended")
def twilio_ended(call: Twilio) -> Response:
    return _xml(phone.after_live(*call))


@app.post("/twilio/{business_id}/rang")
def twilio_rang(call: Twilio) -> Response:
    return _xml(phone.after_ringing(*call))


@app.post("/twilio/{business_id}/heard")
async def twilio_heard(call: Twilio, silent: int = 0) -> Response:
    return _xml(await phone.heard(*call, silent))


@app.post("/twilio/{business_id}/wait")
async def twilio_wait(call: Twilio) -> Response:
    return _xml(await phone.wait(call[0], call[1].get("CallSid", "")))


@app.post("/twilio/{business_id}/sms")
async def twilio_sms(call: Twilio) -> Response:
    phone.text_received(*call)
    return _xml("<Response/>")


# Pages

app.mount("/connect", connector.app)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def home() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/app")
def dashboard() -> FileResponse:
    return FileResponse(WEB / "app.html")


@app.get("/c/{slug}/qr.svg")
def qr_code(slug: str) -> Response:
    picture = io.BytesIO()
    segno.make(f"{config.PUBLIC_URL}/c/{_public(slug)['slug']}", error="m").save(picture, kind="svg", scale=8, border=2)
    return Response(picture.getvalue(), media_type="image/svg+xml")


@app.get("/try/{slug}")
def sample_page(slug: str) -> FileResponse:
    """A made-up website with the owner's real button on it."""
    _public(slug)
    return FileResponse(WEB / "sample.html")


@app.get("/c/{slug}")
def chat_page(slug: str) -> FileResponse:
    _public(slug)
    return FileResponse(WEB / "chat.html")


@app.get("/widget.js")
def widget() -> FileResponse:
    return FileResponse(WEB / "widget.js", media_type="text/javascript")
