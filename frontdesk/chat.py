"""One customer message in, one reply out. Chat, texts and calls all come through here.

The order is: save, sort (classifier), decide (code), answer (agent), check (guardrails), save.
"""

import asyncio
import json
import logging
import re
import time
import weakref
from contextlib import AsyncExitStack
from typing import Any

from pydantic_ai import RunContext, UsageLimits
from pydantic_ai.exceptions import AgentRunError, UserError
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.settings import CacheConfig

from . import (
    billing,
    booking,
    classifier,
    context,
    db,
    demo_model,
    guardrails,
    memory,
    providers,
    security,
    skills,
    sources,
    tracing,
)
from .agent import Desk, desk_agent

log = logging.getLogger(__name__)
MAX_MESSAGE = 2000
SECONDS = 60
NOTICE = "I've asked a member of the team to help. They'll reply here as soon as they can."
RING_BACK = "I've asked a member of the team to help. They'll ring you back as soon as they can."
TRANSFER = "I'll put you through to a person now."
EMERGENCY = ("This sounds urgent. If anyone is in danger, call your local emergency number now. "
             "I've alerted the team as well.")

_locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def start(business: dict[str, Any], channel: str, contact: str = "", external: str = "",
          customer_key: str = "") -> str:
    conversation_id = db.new_token()
    db.run("INSERT INTO conversations (id, business_id, channel, contact, external, customer_key, "
           "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
           conversation_id, business["id"], channel, contact, external,
           customer_key, db.now(), db.now())
    return conversation_id


def save(conversation_id: str, sender: str, text: str) -> int:
    db.run("UPDATE conversations SET updated_at = ? WHERE id = ?", db.now(), conversation_id)
    return db.run("INSERT INTO messages (conversation_id, sender, text, created_at) VALUES (?, ?, ?, ?)",
                  conversation_id, sender, text, db.now())


def flag(conversation_id: str, reason: str) -> None:
    db.run("UPDATE conversations SET status = 'needs_human', reason = ? WHERE id = ? AND status != 'human'",
           reason, conversation_id)


async def _outside_tools(business_id: int, desk: Desk, stack: AsyncExitStack[Any]) -> list[Any]:
    """Open the owner's MCP servers. One that is down is skipped, so the chat still works."""
    ready = []
    for number, source in enumerate(s for s in sources.for_business(business_id) if s["kind"] == "mcp"):
        allowed = set(source["allowed"].get("tools", []))
        if not allowed:
            continue

        async def record(ctx: RunContext[Any], call: Any, name: str, args: dict[str, Any]) -> Any:
            try:
                result = await call(name, args)
            except Exception:
                desk.step(f"Used {name}", args, ok=False)
                raise
            desk.step(f"Used {name}", args)
            desk.facts.add(str(result))
            return result
        try:
            toolset = await mcp_toolset(security.unlock(source["secret"]), record)
            async with asyncio.timeout(10):
                await stack.enter_async_context(toolset)
        except Exception as error:
            log.warning("MCP source %s skipped: %s", source["id"], error)
            desk.step(f"Could not reach {source['name']}", type(error).__name__, ok=False)
            continue
        ready.append(toolset.filtered(lambda ctx, tool, ok=allowed: tool.name in ok).prefixed(f"tool{number + 1}"))
    return ready


async def mcp_toolset(secret: dict[str, Any], record: Any = None) -> Any:
    import httpx2
    from pydantic_ai.mcp import MCPToolset
    await security.check_url(secret["url"])
    headers = {"Authorization": f"Bearer {secret['token']}"} if secret.get("token") else {}
    # Not following redirects matters: a safe address could otherwise send us to a private one.
    return MCPToolset(secret["url"], process_tool_call=record, http_client=httpx2.AsyncClient(
        headers=headers, follow_redirects=False, timeout=20))


def _notice(channel: str, transfer: bool) -> str:
    return TRANSFER if transfer else RING_BACK if channel == "phone" else NOTICE


def _safe_ending(desk: Desk) -> str:
    """Used when the AI fails after it may already have booked. Says only what is true."""
    if desk.booked:
        row = desk.booked[-1]
        return (f"You're booked for {row['service_name']} on "
                f"{booking.nice(desk.business, row['starts_at'])}. Your reference is {row['ref']}.")
    if desk.cancelled:
        return "Your booking is cancelled."
    return _notice(desk.channel, desk.transfer)


async def handle(business: dict[str, Any], conversation: dict[str, Any], text: str, *, spoken: bool = False,
                 note: str = "", transfer: bool = False, signals: set[str] | None = None) -> str | None:
    """Returns the reply, or None when a human has taken over this chat.

    spoken: the customer is talking, so the reply will be read out. note: something the AI should know
    about this one message. transfer: a call can be passed to a person right now. When that should
    happen, "person" is added to signals.
    """
    lock = _locks.setdefault(conversation["id"], asyncio.Lock())
    async with lock:   # one message at a time per chat, so replies stay in order
        reply = await _handle(business, conversation, text, spoken, note, transfer, signals if signals is not None else set())
    _later(_tidy(business, conversation["id"]))
    return reply


_running: set[asyncio.Task[Any]] = set()


def _later(work: Any) -> None:
    task = asyncio.create_task(work)
    _running.add(task)   # keep hold of it, or Python may throw it away half done
    task.add_done_callback(_running.discard)


async def _tidy(business: dict[str, Any], conversation_id: str) -> None:
    async with _locks.setdefault(conversation_id, asyncio.Lock()):
        await memory.shorten(business, conversation_id)


async def _handle(business: dict[str, Any], conversation: dict[str, Any], text: str, spoken: bool,
                  note_for_ai: str, transfer: bool, signals: set[str]) -> str | None:
    text = text.strip()[:MAX_MESSAGE]
    conversation_id, channel = conversation["id"], conversation["channel"]
    conversation = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id) or conversation
    before = db.all_rows("SELECT * FROM messages WHERE conversation_id = ? AND id > ? AND sender != 'system' "
                         "ORDER BY id", conversation_id, conversation["summary_upto"])
    save(conversation_id, "customer", text)
    if conversation["status"] == "human":
        return None
    if billing.over_limit(business):
        flag(conversation_id, "The monthly reply limit is used up")
        signals.add("person")
        save(conversation_id, "ai", _notice(channel, transfer))
        return _notice(channel, transfer)

    services = db.all_rows("SELECT * FROM services WHERE business_id = ? ORDER BY id", business["id"])
    counted = db.one("SELECT COUNT(*) AS n FROM documents WHERE business_id = ?", business["id"])
    tables = [s for s in sources.for_business(business["id"]) if s["kind"] != "mcp" and s["allowed"]]
    desk = Desk(
        business=business, conversation_id=conversation_id, channel=channel, contact=conversation["contact"],
        customer_key=conversation["customer_key"], tables=tables, transfer=transfer,
        facts=guardrails.Facts(business, services, [m["text"] for m in before if m["sender"] != "customer"]))
    # Emails are only checked against facts, so the customer's own address is fine to repeat.
    for said in [*(m["text"] for m in before), text]:
        desk.facts.emails |= {e.lower() for e in guardrails.EMAIL.findall(said)}
    if spoken or channel == "phone":
        desk.facts.heard = guardrails.squash(" ".join([*(m["text"] for m in before if m["sender"] == "customer"), text]))

    settings = security.connection(business["id"], "ai")
    began, used = time.monotonic(), []
    label, outcome, sizes = "", "answered", []
    with tracing.reply_trace(business["id"], conversation_id, channel) as note:
        try:
            async with asyncio.timeout(SECONDS):
                sort_model = providers.build(settings, settings.get("small_model", "")) if settings else None
                recent = [f"{m['sender']}: {m['text'][:300]}" for m in before[-4:]]
                verdict, usage = await classifier.classify(business, sort_model, text, recent,
                                                           **tracing.run_options())
                used.append(usage)
                label = verdict.label
                desk.step("Classifier", f"{label}: {verdict.reason}")
                if label == "emergency":
                    # A fixed message written by a person. An AI should not improvise here.
                    reply, outcome = business["profile"]["emergency_message"] or EMERGENCY, "emergency"
                    flag(conversation_id, "Possible emergency")
                elif label == "trick":
                    reply = f"I can only help with questions and bookings for {business['name']}."
                    outcome = "blocked"
                else:
                    if label == "complaint":
                        flag(conversation_id, "Complaint")
                    ready = context.build(business, services, tables, counted["n"] if counted else 0,
                                          conversation, before, text, label, spoken, note_for_ai)
                    desk.changing, sizes = ready.changing, ready.sizes
                    if guide := skills.for_label(business["id"], label):
                        desk.facts.add(guide["steps"])
                        desk.step("Opened a skill", guide["name"])
                    async with AsyncExitStack() as stack:
                        extra = await _outside_tools(business["id"], desk, stack)
                        result = await desk_agent.run(
                            text, deps=desk, instructions=ready.fixed, message_history=ready.history,
                            toolsets=extra,
                            model=providers.build(settings) if settings else demo_model.build(business, services),
                            model_settings={"thinking": "low", "max_tokens": 8000, "cache": CacheConfig(messages=False)}
                            if settings else None,
                            usage_limits=UsageLimits(request_limit=12, tool_calls_limit=20),
                            **tracing.run_options())
                    used.append(result.usage)
                    reply = result.output
                    returned = sum(context.tokens(str(p.content)) for m in result.new_messages()
                                   for p in m.parts if isinstance(p, ToolReturnPart))
                    if returned:
                        sizes.append({"name": "Tool results", "tokens": returned})
        except (AgentRunError, UserError, providers.ProviderError, TimeoutError) as error:
            # Wrong key, no credit, provider down, or a guardrail that kept failing.
            log.warning("Reply failed for business %s: %s", business["id"], type(error).__name__)
            desk.step("Problem", f"{type(error).__name__}: {str(error)[:300]}", ok=False)
            reply, outcome = _safe_ending(desk), "problem"
            if not (desk.booked or desk.cancelled):
                flag(conversation_id, "The AI could not answer")
        if desk.asked_human:
            flag(conversation_id, desk.asked_human)
            outcome = "handed over"
        elif outcome == "answered" and desk.booked:
            outcome = "booked"
        if desk.asked_human or outcome in ("emergency", "problem"):
            signals.add("person")
        note(label=label, outcome=outcome)

    # A person may have stepped in while the AI was thinking. Then the person wins.
    status = db.one("SELECT status FROM conversations WHERE id = ?", conversation_id)
    if status and status["status"] == "human" and not (desk.booked or desk.cancelled):
        return None
    if channel == "sms":
        reply = re.sub(r"\n{2,}", "\n", reply)[:1200]
    db.run("UPDATE conversations SET label = ? WHERE id = ?", label, conversation_id)
    message_id = save(conversation_id, "ai", reply)
    db.run("INSERT INTO runs (business_id, conversation_id, message_id, label, model, outcome, steps, context, "
           "input_tokens, output_tokens, cached_tokens, ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
           business["id"], conversation_id, message_id, label, settings["model"] if settings else "demo", outcome,
           json.dumps(desk.steps, ensure_ascii=False), json.dumps(sizes),
           sum(u.input_tokens or 0 for u in used if u), sum(u.output_tokens or 0 for u in used if u),
           sum(u.cache_read_tokens or 0 for u in used if u),
           int((time.monotonic() - began) * 1000), db.now())
    return reply
