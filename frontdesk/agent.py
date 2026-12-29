"""The agent: the main AI and the tools it can use.

The loop is: the AI reads the chat, picks a tool, sees the result, and repeats until it
can answer. Pydantic AI runs that loop. This file decides what the AI knows and may do.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import Agent, ModelRetry, RunContext

from . import booking, db, guardrails, knowledge, memory, messaging, skills, sources


@dataclass
class Desk:
    """Everything one reply needs. The AI cannot change any of this.

    The business and the chat come from here, not from the AI, so no message can talk it
    into opening another business's calendar.
    """
    business: dict[str, Any]
    conversation_id: str
    channel: str
    contact: str          # the phone number they are using, for texts and calls
    tables: list[dict[str, Any]]
    facts: guardrails.Facts
    changing: str = ""    # the part of the context that is different for every message
    customer_key: str = ""
    booked: list[dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False
    asked_human: str = ""
    transfer: bool = False   # on a call, and a person can be rung right now
    steps: list[dict[str, Any]] = field(default_factory=list)

    def step(self, name: str, detail: Any, ok: bool = True) -> None:
        text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        self.steps.append({"name": name, "detail": text[:600], "ok": ok})


desk_agent = Agent(deps_type=Desk, name="front desk", retries={"tools": 2, "output": 2})


@desk_agent.instructions
def changing_part(ctx: RunContext[Desk]) -> str:
    """The fixed part is passed in when the agent runs. See context.py for what goes where."""
    return ctx.deps.changing


@desk_agent.output_validator
def check_reply(ctx: RunContext[Desk], reply: str) -> str:
    desk = ctx.deps
    has_booking = bool(desk.booked) or bool(db.one(
        "SELECT 1 AS x FROM bookings WHERE business_id = ? AND conversation_id = ? AND status = 'booked'",
        desk.business["id"], desk.conversation_id))
    found = guardrails.problem(reply, desk.facts, has_booking, desk.cancelled)
    if found:
        desk.step("Guardrail", found[0], ok=False)
        raise ModelRetry(found[1])
    return reply.strip()


@desk_agent.tool
def search_documents(ctx: RunContext[Desk], question: str) -> str:
    """Search the business's documents.

    Args:
        question: What to look for, in a few key words.
    """
    found = knowledge.search(ctx.deps.business["id"], question)
    ctx.deps.step("Searched documents", f"{question}: {len(found)} found")
    text = "\n\n".join(f"[{f['source']}]\n{f['text']}" for f in found)
    ctx.deps.facts.add(text)
    return text or "Nothing found."


@desk_agent.tool
async def look_up_table(ctx: RunContext[Desk], table: str, words: str) -> str:
    """Search one of the business's tables, such as products, stock or staff.

    Args:
        table: The table's name, exactly as listed.
        words: Words that must all appear in the row. Leave empty to see the first rows.
    """
    desk = ctx.deps
    source = next((s for s in desk.tables if table in s["allowed"]), None)
    try:
        if not source:
            raise sources.SourceError("There is no table with that name.")
        rows = await sources.look_up(source, table, words)
    except sources.SourceError as error:
        desk.step("Looked up a table", str(error), ok=False)
        return str(error)
    desk.step("Looked up a table", f"{table}, '{words}': {len(rows)} rows")
    desk.facts.add_table(rows)
    return json.dumps(rows, ensure_ascii=False) if rows else "No rows match."


@desk_agent.tool
def free_times(ctx: RunContext[Desk], service: str, date: str) -> str:
    """See which start times are free on one day.

    Args:
        service: The service name.
        date: The day, like 2026-03-14.
    """
    desk = ctx.deps
    try:
        slots = booking.free_slots(desk.business, service, date)
    except booking.BookingError as error:
        desk.step("Checked free times", str(error), ok=False)
        return str(error)
    desk.step("Checked free times", f"{service} on {date}: {len(slots)} free")
    return ", ".join(slots) if slots else "Nothing free that day. Try another day."


@desk_agent.tool
def book_appointment(ctx: RunContext[Desk], service: str, date: str, time: str, customer_name: str,
                     email: str = "", phone: str = "", may_call: bool = False) -> str:
    """Save an appointment. Use only details the customer gave you.

    Args:
        service: The service name.
        date: The day, like 2026-03-14.
        time: The start time, like 09:30.
        customer_name: The customer's name.
        email: Their email. An email or a phone number is needed.
        phone: Their phone number, with the country code if they gave it.
        may_call: True only if they agreed to a reminder call.
    """
    desk = ctx.deps
    try:
        row = booking.create(desk.business, service_name=service, day=date, clock=time, name=customer_name,
                             email=email, phone=phone, may_call=may_call,
                             conversation_id=desk.conversation_id)
    except booking.BookingError as error:
        desk.step("Tried to book", str(error), ok=False)
        return f"Not booked. {error}"
    desk.booked.append(row)
    desk.facts.add(row["email"])
    desk.step("Booked", f"{row['service_name']}, {booking.nice(desk.business, row['starts_at'])}, {row['ref']}")
    return (f"Booked: {row['service_name']} on {booking.nice(desk.business, row['starts_at'])}. "
            f"Reference {row['ref']}. {messaging.note_for(desk.business['id'], row)}")


@desk_agent.tool
def move_booking(ctx: RunContext[Desk], reference: str, contact: str, date: str, time: str) -> str:
    """Move an existing appointment to a new time.

    Args:
        reference: The booking reference.
        contact: The email or phone number it was booked with. Empty if it was booked in this chat.
        date: The new day, like 2026-03-14.
        time: The new start time, like 09:30.
    """
    desk = ctx.deps
    try:
        row = booking.find_for_customer(desk.business["id"], reference, desk.conversation_id, contact or desk.contact)
        row = booking.move(desk.business, row, date, time)
    except booking.BookingError as error:
        desk.step("Tried to move a booking", str(error), ok=False)
        return f"Not moved. {error}"
    desk.booked.append(row)
    desk.step("Moved a booking", f"{row['ref']} to {booking.nice(desk.business, row['starts_at'])}")
    return f"Moved to {booking.nice(desk.business, row['starts_at'])}. Reference {row['ref']}."


@desk_agent.tool
def cancel_booking(ctx: RunContext[Desk], reference: str, contact: str) -> str:
    """Cancel an existing appointment.

    Args:
        reference: The booking reference.
        contact: The email or phone number it was booked with. Empty if it was booked in this chat.
    """
    desk = ctx.deps
    try:
        row = booking.find_for_customer(desk.business["id"], reference, desk.conversation_id, contact or desk.contact)
        booking.cancel(desk.business, row)
    except booking.BookingError as error:
        desk.step("Tried to cancel", str(error), ok=False)
        return f"Not cancelled. {error}"
    desk.cancelled = True
    desk.step("Cancelled a booking", row["ref"])
    return f"Cancelled booking {row['ref']}."


@desk_agent.tool
def ask_human(ctx: RunContext[Desk], reason: str) -> str:
    """Alert a member of the team, who will read this chat and reply.

    Args:
        reason: What the customer needs, in one short sentence.
    """
    ctx.deps.asked_human = reason[:200]
    ctx.deps.step("Asked a human", reason)
    if ctx.deps.transfer:
        return "The call is about to be passed to a person. Say so in one short sentence, and nothing else."
    if ctx.deps.channel == "phone":
        return "The team has been alerted. Tell the caller that a person will ring them back."
    return "The team has been alerted. Tell the customer that a person will get back to them."


@desk_agent.tool
def open_skill(ctx: RunContext[Desk], name: str) -> str:
    """Read one of the listed how-to guides in full.

    Args:
        name: The guide's title, exactly as listed.
    """
    found = next((s for s in skills.for_business(ctx.deps.business["id"])
                  if s["name"].lower() == name.strip().lower()), None)
    ctx.deps.step("Opened a skill", found["name"] if found else name, ok=bool(found))
    if not found:
        return "There is no guide with that title."
    ctx.deps.facts.add(found["steps"])
    return found["steps"]


@desk_agent.tool
def forget_customer(ctx: RunContext[Desk]) -> str:
    """Delete the notes kept about this customer. Use only when they ask for it."""
    memory.forget(ctx.deps.business["id"], ctx.deps.customer_key)
    ctx.deps.step("Forgot the customer", "Notes deleted")
    return "The notes are deleted. Bookings are kept, because the business needs them."
