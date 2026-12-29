"""Demo mode: a small set of rules that acts like an AI, so the app works without a key.

It is not smart. It is here so you can click around, and so the tests can check bookings,
guardrails and handover without paying for a real model. It uses the same tools as a real one.
"""

import re
from datetime import date, timedelta
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from . import booking, db

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _day(text: str, today: date) -> str:
    if found := re.search(r"\d{4}-\d{2}-\d{2}", text):
        return found[0]
    if "tomorrow" in text:
        return str(today + timedelta(days=1))
    if "today" in text:
        return str(today)
    for number, name in enumerate(DAYS):
        if name in text:
            return str(today + timedelta(days=(number - today.weekday() - 1) % 7 + 1))
    return ""


def _clock(text: str) -> str:
    if found := re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\s*(am|pm)?", text):
        hour, minute, half = int(found[1]), found[2], found[3]
    elif found := re.search(r"\b(1[0-2]|[1-9])\s*(am|pm)\b", text):
        hour, minute, half = int(found[1]), "00", found[2]
    else:
        return ""
    if half == "pm" and hour < 12:
        hour += 12
    return f"{0 if half == 'am' and hour == 12 else hour:02}:{minute}"


def _latest(texts: list[str], find: Any) -> str:
    return next((value for t in reversed(texts) if (value := find(t))), "")


def build(business: dict[str, Any], services: list[dict[str, Any]]) -> FunctionModel:
    today = booking.local(business, db.now()).date()

    def called(name: str, **args: Any) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart(name, args)])

    def say(text: str) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        said = [str(p.content) for m in messages if isinstance(m, ModelRequest)
                for p in m.parts if isinstance(p, UserPromptPart)]
        last_part = messages[-1].parts[-1]
        text = said[-1].lower()
        if isinstance(last_part, ToolReturnPart):
            result = str(last_part.content)
            if last_part.tool_name == "free_times":
                if not result[:1].isdigit():
                    return say(result)
                slots = result.split(", ")
                return say(f"I have {', '.join(slots[:: max(1, len(slots) // 5)][:5])}. Which suits you? "
                           "Please send your name and an email or phone number too.")
            if last_part.tool_name == "book_appointment" and result.startswith("Booked"):
                return say("You're booked! " + result.removeprefix("Booked: ").replace(
                    "No confirmation message will be sent, so the customer should note the reference.",
                    "Please keep the reference."))
            if last_part.tool_name == "search_documents":
                return say(result.split("]\n", 1)[-1][:400] if result != "Nothing found."
                           else "I'm not sure about that. Shall I ask the team?")
            if last_part.tool_name == "ask_human":
                return say("I've told the team. A person will get back to you here.")
            if last_part.tool_name == "forget_customer":
                return say("Done. I've deleted the notes about you.")
            return say(result.removeprefix("Not booked. "))

        # Look back only as far as the last finished booking, so old details are not reused.
        chat = said
        for i, m in enumerate(messages):
            if isinstance(m, ModelResponse) and "You're booked" in (m.text or ""):
                chat = [str(p.content) for later in messages[i:] if isinstance(later, ModelRequest)
                        for p in later.parts if isinstance(p, UserPromptPart)]
        lower = [t.lower() for t in chat]
        every = " ".join(said)
        email = _latest(chat, lambda t: (re.search(r"[\w.+-]+@[\w-]+\.[\w.]*\w", t) or [""])[0])
        phone = _latest(chat, lambda t: (re.search(r"\+?\d[\d\s]{8,}\d", t) or [""])[0])

        if "forget me" in text:
            return called("forget_customer")
        if re.search(r"\b(human|person|manager|someone|staff)\b", text) or "refund" in text:
            return called("ask_human", reason=said[-1][:150])
        if re.search(r"\b(cancel|move|reschedule|change)\b", " ".join(lower[-2:])):
            replies = " ".join(m.text or "" for m in messages if isinstance(m, ModelResponse))
            # In a long chat the message with the reference is gone, but the context still lists the booking.
            listed = " ".join(re.findall(r"reference (\w{6}), booked", info.instructions or ""))
            ref = re.findall(r"\b[A-Z0-9]{6}\b", f"{listed} {every} {replies}")
            if not ref:
                return say("What is your booking reference, and the email or phone number you used?")
            if "cancel" in " ".join(lower[-2:]):
                return called("cancel_booking", reference=ref[-1], contact=email or phone)
            day, clock = _day(text, today), _clock(text)
            if not (day and clock):
                return say("What day and time would you like instead?")
            return called("move_booking", reference=ref[-1], contact=email or phone, date=day, time=clock)

        wanted = _latest(lower, lambda t: next((s["name"] for s in services if s["name"].lower() in t), ""))
        day, clock = _latest(lower, lambda t: _day(t, today)), _latest(lower, _clock)
        if re.search(r"how much|price|cost", text):
            shown = [s for s in services if s["name"].lower() in text] or services
            return say(". ".join(f"{s['name']}: {s['price'] or 'price not listed'}" for s in shown) + ".")
        if re.search(r"\b(services|offer)\b", text):
            return say("We offer: " + ", ".join(s["name"] for s in services) + ".")
        if re.search(r"\b(hours|open|close)\b", text):
            from .context import hours_text
            return say("We're open:\n" + hours_text(business["profile"]))
        if re.search(r"book|appointment|slot|come in", " ".join(lower)) or wanted:
            if not wanted:
                return say("Which would you like: " + ", ".join(s["name"] for s in services) + "?")
            if not day:
                return say(f"Which day would you like for {wanted}?")
            name = _latest(chat, lambda t: (re.search(
                r"(?:my name is|name's|i'm|i am|name:)\s+([A-Z][\w'-]+(?: [A-Z][\w'-]+)?)", t, re.I) or ["", ""])[1])
            if not clock:
                return called("free_times", service=wanted, date=day)
            if not name or not (email or phone):
                return say("Great. What's your name, and an email or phone number?")
            return called("book_appointment", service=wanted, date=day, time=clock, customer_name=name,
                          email=email, phone="" if email else phone)
        for faq in business["profile"]["faqs"]:
            words = set(re.findall(r"\w{4,}", faq["q"].lower())) - {"what", "when", "your", "there", "have", "need"}
            if words & set(re.findall(r"\w{4,}", text)):
                return say(faq["a"])
        if "?" in text:
            return called("search_documents", question=said[-1][:200])
        return say(business["profile"]["greeting"] or f"Hello, this is {business['name']}. How can I help?")

    return FunctionModel(answer, model_name="demo")
