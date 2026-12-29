"""Demo mode: a set of rules that acts like an AI, so the app works without a key.

It is not smart, but it can hold a short conversation: it remembers what was said, asks for one thing
at a time, and understands speech as well as typing. The tests also use it, to check bookings,
guardrails and handover without paying for a real model. It uses the same tools as a real one.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
from . import demo_words as words

BOOK = (r"\bbook|appointment|\bslot|come in\b|reserve|schedule|availab|an opening|free (on|at|time|tomorrow|today)"
        r"|(have|got|is there) (anything|something|any time|a time|space)|(when|what time)s? (are|do|can) (you|i|we) ")
YES = (r"^\W*(oh |um |uh )*(yes|yeah|yep|yup|sure|ok|okay|please|please do|go ahead|of course|definitely|that works"
       r"|sounds good)\b")
WHEN_FREE = r"\bslots?\b|availab|\bfree\b|what times?|(when|what day)s? (are|do|can|is)|any ?(time|thing) else"
OTHER_DAY = r"\b(another|other|different|next|some other) days?\b|any other time|day after that"
NO = r"^\W*(oh |um |uh )*(no|nope|nah|not really|no thanks|nothing)\b"
BYE = r"\b(bye|goodbye|that's all|that is all|that's it|thanks|thank you|cheers)\b"
QUESTION = (r"^\W*(so |and |um |uh |ok |okay |sorry )*(do|does|did|is|are|can|could|will|what|what's|where|when|who|how"
            r"|which|why)\b")
HUMAN = (r"\b(human|manager|staff|receptionist|refund|real person|(?<!in )(?<!one )person)\b"
         r"|\b(speak|talk|speaking|talking) (to|with) (someone|somebody|anyone)|put me through|(get|ask) (someone|somebody)")
AGAIN = (r"say (that|it) again|repeat|pardon|(didn't|did not|couldn't) (hear|catch|get)|what (was that|did you say)"
         r"|^\W*(sorry|what)\W*$")
CHANGE = (r"\b(cancel|reschedule|postpone)\b|\b(move|change)\b.{0,12}\b(booking|appointment|it|that|time|day|date|slot)\b"
          r"|\b(move|change) (my|the|to)\b|\bmake it\b|\binstead\b")
# How we ask. Seeing one of these in our last reply tells us what the customer is answering.
ASK_NAME, ASK_CONTACT, ASK_TIME = "What's your name?", "What's your phone number or email?", "Which time suits you?"
ASK_INSTEAD, ASK_REF, ASK_USED = ("What day and time would you like instead?", "What is your booking reference?",
                                  "What email or phone number did you book with?")
NEXT_DAY, FREE_DAYS = "The next free day is ", "The next days with free times are "
WHICH_DAY = "Which day would you like?"
WHICH_ONE, STUCK = "Which would you like: ", ("Sorry, I didn't catch that", "First I need to know")
OFFER, TEAM, STOPPED = "Would you like to book?", "Shall I ask the team?", "I've stopped that booking."
COMMON = {"what", "when", "your", "there", "have", "need", "work", "take", "with", "time", "first", "this", "that",
          "from", "much", "would", "like", "book", "does", "some", "will", "about", "they", "want", "could", "please"}


@dataclass
class Notes:
    """What the customer has told us so far."""
    booking: bool = False
    service: str = ""
    day: str = ""
    after: str = ""     # they want another day than this one
    clock: str = ""
    part: str = ""
    name: str = ""
    email: str = ""
    phone: str = ""


def _picked(text: str, offered: list[str]) -> str:
    """ "The first one", "any of them" and so on. """
    if not offered or words.part_of_day(text):   # "any time in the afternoon" is not a time yet
        return ""
    if re.search(r"\b(first|earliest|either|any (time|one|of)|anything|whatever|whichever|you (choose|pick)|don't mind"
                 r"|doesn't matter)\b", text):
        return offered[0]
    if re.search(r"\b(last|latest)\b", text):
        return offered[-1]
    return offered[0] if len(offered) == 1 and re.search(YES, text) else ""


def _hours(profile: dict[str, Any], asked: str) -> str:
    """Opening hours the way a person says them, not a list of seven days."""
    runs: list[list[Any]] = []
    for number, span in enumerate(profile["hours"]):
        if runs and runs[-1][2] == span:
            runs[-1][1] = number
        else:
            runs.append([number, number, span])
    names = [d.title() for d in words.DAYS]

    def days(run: list[Any]) -> str:
        return names[run[0]] + (f" {'and' if run[1] == run[0] + 1 else 'to'} {names[run[1]]}" if run[1] > run[0] else "")
    is_open = [f"{days(r)}, {r[2][0]} to {r[2][1]}" for r in runs if r[2]]
    closed = [days(r) for r in runs if not r[2]]
    text = (f"We're open {', and '.join(is_open)}." if is_open else "We're closed at the moment.") + (
        f" We're closed {' and '.join(closed)}." if closed and is_open else "")
    for number, name in enumerate(words.DAYS):
        if name in asked:
            span = profile["hours"][number]
            return f"Yes, we're open on {names[number]}, {span[0]} to {span[1]}." if span \
                else f"No, we're closed on {names[number]}. " + text.split(" We're closed")[0]
    return text


def _days_in(asked: str) -> list[str]:
    """The days that we listed in our last reply."""
    return re.findall(r"\b[A-Z][a-z]+ \d+ [A-Z][a-z]+", asked.split(FREE_DAYS)[1]) if FREE_DAYS in asked else []


def _last_words(messages: list[ModelMessage]) -> str:
    return next((str(p.content) for m in reversed(messages) for p in m.parts if isinstance(p, UserPromptPart)), "")


def _say_day(day: str) -> str:
    found = date.fromisoformat(day)
    return f"{found:%A} {found.day} {found:%B}"


def _near(slots: list[str], clock: str, most: int) -> list[str]:
    def minutes(t: str) -> int:
        return int(t[:2]) * 60 + int(t[3:])
    return sorted(sorted(slots, key=lambda s: abs(minutes(s) - minutes(clock)))[:most])


def _spans(slots: list[str]) -> str:
    """ "any time from 09:00 to 16:15", rather than a list of thirty times."""
    def minutes(t: str) -> int:
        return int(t[:2]) * 60 + int(t[3:])
    runs = [[slots[0], slots[0]]]
    for slot in slots[1:]:
        if minutes(slot) - minutes(runs[-1][1]) <= booking.STEP_MINUTES:
            runs[-1][1] = slot
        else:
            runs.append([slot, slot])
    return _list([a if a == b else f"{a} or {b}" if minutes(b) - minutes(a) == booking.STEP_MINUTES
                  else f"any time from {a} to {b}" for a, b in runs[:3]] + ["later"] * (len(runs) > 3))


def _list(items: list[str], last: str = "or") -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}"


def build(business: dict[str, Any], services: list[dict[str, Any]]) -> FunctionModel:
    today = booking.local(business, db.now()).date()
    profile = business["profile"]
    names = [s["name"] for s in services]

    def called(name: str, **args: Any) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart(name, args)])

    def say(text: str) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    def listen(turns: list[tuple[str, str]], info: str) -> Notes:
        """Goes through the whole chat and writes down each detail. A newer one replaces an older one."""
        notes = Notes()
        if known := re.search(r"using the phone number (\+?\d+)", info):
            notes.phone = known[1]
        for asked, said in turns:
            text = words.plain(said)
            if NEXT_DAY in asked:   # we offered another day, so that is the one we are talking about now
                notes.day, notes.after, notes.clock = words.day(asked.split(NEXT_DAY)[1], today), "", ""
            if re.search(r"You're booked|Cancelled booking|Your booking is now|" + STOPPED, asked):
                notes = Notes(name=notes.name, email=notes.email, phone=notes.phone)   # that visit is done
            if found := words.service(said, services):
                notes.service = found
            offered = re.findall(r"\b\d\d:\d\d\b", asked) if ASK_TIME in asked else []
            asks_when = bool(re.search(WHEN_FREE, text) or re.search(OTHER_DAY, text))
            time = words.clock(said, asked=bool(offered) or WHICH_DAY in asked) or ("" if asks_when else _picked(text, offered))
            found = words.day(said, today)
            if FREE_DAYS in asked and not (found or asks_when):   # "the first one" is a day here
                found = words.day(_picked(text, _days_in(asked)), today)
            if found and found != notes.day:
                notes.clock = "" if notes.day else notes.clock
                notes.day, notes.after = found, ""
            elif not found and not time and notes.day and (
                    re.search(OTHER_DAY, text) or ASK_TIME in asked and asks_when):
                # They heard our times for this day and ask again, so they want to hear about other days.
                other = re.search(OTHER_DAY, text)
                notes.day, notes.after, notes.clock = "", notes.day if other else "", ""
            notes.clock = time or notes.clock
            notes.part = words.part_of_day(said) or notes.part
            notes.email = words.email(said) or notes.email
            notes.phone = words.phone(said) or notes.phone
            notes.name = words.name(said, asked=ASK_NAME in asked and not (asks_when or found)) or notes.name
            if (re.search(BOOK, text) or OFFER in asked and re.search(YES, text) or notes.service) \
                    and not re.search(r"how much|price|cost", text):
                notes.booking = True
        return notes

    def look_ahead(notes: Notes, free: dict[str, str]) -> ModelResponse:
        """Find the next day with something free, up to two weeks ahead."""
        start = date.fromisoformat(notes.after or notes.day or str(today))
        start = max(start + timedelta(days=1), today) if notes.after or notes.day else today
        days = [str(start + timedelta(days=n)) for n in range(14)]
        for day in days:
            if free.get(day, "")[:1].isdigit():
                weekday = date.fromisoformat(notes.day).weekday() if notes.day else 0
                sorry = "" if not notes.day else (
                    f"We're closed on {words.DAYS[weekday].title()}s. " if not profile["hours"][weekday]
                    else f"Sorry, there is nothing free on {_say_day(notes.day)}. ")
                return say(f"{sorry}{NEXT_DAY}{_say_day(day)}. You can come {_spans(free[day].split(', '))}. {ASK_TIME}")
        missing = [d for d in days if d not in free][:7]
        if missing:
            return ModelResponse(parts=[ToolCallPart("free_times", {"service": notes.service, "date": d}) for d in missing])
        return say(f"Sorry, I can't find anything free in the next two weeks. {TEAM}")

    def free_days(notes: Notes, free: dict[str, str], asked: str) -> ModelResponse:
        """The answer to "when are you free?" when they did not name a day."""
        listed = _days_in(asked)
        start = date.fromisoformat(words.day(listed[-1], today)) + timedelta(days=1) if listed else today
        days = [str(start + timedelta(days=n)) for n in range(7)]
        if missing := [d for d in days if d not in free]:
            return ModelResponse(parts=[ToolCallPart("free_times", {"service": notes.service, "date": d}) for d in missing])
        found = [d for d in days if free[d][:1].isdigit()][:3]
        if not found:
            return look_ahead(notes, free)
        spans = {_spans(free[d].split(", ")) for d in found}
        times = f", {spans.pop()}" if len(spans) == 1 else ""
        return say(f"{FREE_DAYS}{_list([_say_day(d) for d in found], 'and')}{times}. {WHICH_DAY}")

    def next_step(notes: Notes, done: dict[str, str], free: dict[str, str], wants_any: bool, asked: str) -> ModelResponse:
        """Ask for the first thing that is missing, or book."""
        if not services:
            return say(f"I don't have a list of services yet, so I can't book you in. {TEAM}")
        if len(names) == 1:
            notes.service = names[0]
        if not notes.service:
            return say(f"{WHICH_ONE}{_list(names)}?")
        if not notes.day:
            if notes.after:
                return look_ahead(notes, free)
            if wants_any:
                return free_days(notes, free, asked)
            fine = f"{notes.clock} is fine. " if notes.clock else ""
            return say(f"{fine}Which day would you like for the {notes.service.lower()}?")
        if notes.day not in free:
            return called("free_times", service=notes.service, date=notes.day)
        found = free[notes.day]
        if not found[:1].isdigit():
            return look_ahead(notes, free) if "Nothing free" in found else say(found)
        slots = found.split(", ")
        if not notes.clock or notes.clock not in slots:
            if notes.clock:
                return say(f"Sorry, {notes.clock} is not free on {_say_day(notes.day)}. "
                           f"I have {_list(_near(slots, notes.clock, 2))}. {ASK_TIME}")
            fits = [s for s in slots if not notes.part or (s < "12:00") == (notes.part == "morning")]
            missing = f"There is nothing free in the {notes.part}. " if notes.part and not fits else ""
            return say(f"{missing}On {_say_day(notes.day)} you can come {_spans(fits or slots)}. {ASK_TIME}")
        if not notes.name:
            return say(f"{notes.clock} on {_say_day(notes.day)} is free. {ASK_NAME}")
        if not (notes.email or notes.phone):
            return say(f"Thanks, {notes.name.split()[0]}. {ASK_CONTACT}")
        return called("book_appointment", service=notes.service, date=notes.day, time=notes.clock,
                      customer_name=notes.name, email=notes.email, phone="" if notes.email else notes.phone)

    def change(turns: list[tuple[str, str]], notes: Notes, info: str) -> ModelResponse | None:
        """Move or cancel. None means that there is nothing to change, so carry on with the new booking."""
        since: list[str] = []   # what they said since they asked for the change
        for _, said in reversed(turns):
            since.insert(0, said)
            if re.search(CHANGE, words.plain(said)):
                break
        cancel = bool(re.search(r"\bcancel\b", words.plain(since[0])))
        # The context lists the bookings made in this chat, even when the messages about them are gone.
        mine = re.findall(r"(\w+ \d+ \w+ \d{4}) at \d\d:\d\d, reference (\w{6}), booked", info)
        given = next((r for s in reversed(since) if (r := words.reference(s))), "")
        if not given and not mine:
            if listen(turns[:-len(since)], info).booking:
                return say(f"OK, {STOPPED} Is there anything else I can help with?") if cancel else None
            return say(f"I can do that. {ASK_REF}")
        ref = given or mine[-1][1]
        contact = notes.email or notes.phone
        if not contact and ref not in [m[1] for m in mine]:
            return say(ASK_USED)
        if cancel:
            return called("cancel_booking", reference=ref, contact=contact)
        day = next((d for s in reversed(since) if (d := words.day(s, today))), "")
        clock = next((c for s in reversed(since) if (c := words.clock(s, asked=s != since[0]))), "")
        if clock and not day:   # "make it eleven" keeps the day
            day = next((str(datetime.strptime(when, "%A %d %B %Y").date()) for when, r in mine if r == ref), "")
        if day and not clock:
            return say(f"What time on {_say_day(day)} would you like instead?")
        if not day:
            return say(ASK_INSTEAD)
        return called("move_booking", reference=ref, contact=contact, date=day, time=clock)

    def inform(text: str, notes: Notes) -> str:
        """An answer to a question about the business, or nothing."""
        asks = "?" in text or bool(re.search(QUESTION, text))
        if re.search(r"how much|price|\bcosts?\b", text):
            about = words.service(text, services) or notes.service
            shown = [s for s in services if s["name"] == about] or services
            return ". ".join(f"{s['name']}: {s['price'] or 'price not listed'}" for s in shown) + "." if shown \
                else f"I don't have a price list yet. {TEAM}"
        if re.search(r"\b(services|offer|treatments)\b|what (do|can) you do", text):
            return f"We offer: {', '.join(names)}." if names else f"I don't have a list of services yet. {TEAM}"
        if re.search(r"\b(hours|open|opening times|close|closing)\b", text):
            return _hours(profile, text)
        if asks and re.search(r"\b(address|located|location|find you|where are you|where is)\b", text):
            return f"We're at {profile['address']}." if profile["address"] else f"I don't have the address here. {TEAM}"
        if re.search(r"(your|the) (phone )?number\b", text) and asks and profile["phone"]:
            return f"Our number is {profile['phone']}."
        asked = set(re.findall(r"\w{4,}", text)) - COMMON
        for faq in profile["faqs"]:
            if asked & (set(re.findall(r"\w{4,}", faq["q"].lower())) - COMMON) and (asks or not notes.booking):
                return str(faq["a"])
        return ""

    def small_talk(text: str) -> str:
        if re.search(r"can you hear me|are you there|is (anyone|anybody) there", text):
            return "Yes, I can hear you. How can I help?"
        if re.search(r"(who|what) are you|your name|are you (a |an )?(robot|ai|bot|real|human|machine|computer)", text):
            return f"I'm the automated assistant for {business['name']}. I can answer questions and book you in."
        if re.search(r"how are you|how's it going", text):
            return "I'm well, thank you. How can I help you today?"
        if re.search(r"^\W*(hi|hello|hey|good (morning|afternoon|evening))\b", text) and len(text.split()) < 5:
            return "Hello! How can I help? You can ask a question or book a visit."
        return ""

    def answer(messages: list[ModelMessage], agent: AgentInfo) -> ModelResponse:
        reply, asked, learned = think(messages, agent)
        text = reply.text or ""
        if not text or not asked or re.search(AGAIN, words.plain(_last_words(messages))):
            return reply
        # Never say the same thing twice in a row. It sounds like a broken record.
        if not learned and asked.startswith(STUCK) and (text in asked or text.startswith(WHICH_ONE)):
            return say(f"I'm having trouble understanding, sorry. {TEAM}")
        if text == asked and asked.startswith("I'm having trouble"):
            return say(f"I can tell you our prices and opening hours, or take a booking. {TEAM}")
        if text != asked:
            return reply
        if asked.startswith(WHICH_ONE):
            return say(f"{STUCK[1]} what it's for. We do {_list(names, 'and')}. Which one is it?")
        return say(("Thanks. " if learned else f"{STUCK[0]}. ") + re.sub(r"^Thanks(, [^.]+)?\. ", "", asked))

    def think(messages: list[ModelMessage], agent: AgentInfo) -> tuple[ModelResponse, str, bool]:
        info = agent.instructions or ""
        turns: list[tuple[str, str]] = []    # our last words, and what the customer said to them
        ours, done, free, dates = "", dict[str, str](), dict[str, str](), dict[str, str]()
        for m in messages:
            for p in m.parts:
                if isinstance(m, ModelRequest) and isinstance(p, UserPromptPart):
                    turns.append((ours, str(p.content)))
                    done, free = {}, {}
                elif isinstance(p, ToolCallPart) and p.tool_name == "free_times":
                    dates[p.tool_call_id] = p.args_as_dict()["date"]
                elif isinstance(p, ToolReturnPart):
                    done[p.tool_name] = str(p.content)
                    if p.tool_name == "free_times":
                        free[dates[p.tool_call_id]] = str(p.content)
                elif isinstance(p, TextPart) and p.content.strip():
                    ours = p.content
        asked, said = turns[-1]
        text, notes, before = words.plain(said), listen(turns, info), listen(turns[:-1], info)
        wants_any = bool(re.search(WHEN_FREE, text) or re.search(OTHER_DAY, text))
        return decide(asked, said, text, turns, notes, before, info, done, free, wants_any), asked, notes != before

    def decide(asked: str, said: str, text: str, turns: list[tuple[str, str]], notes: Notes, before: Notes, info: str,
               done: dict[str, str], free: dict[str, str], wants_any: bool) -> ModelResponse:
        # A tool has just answered.
        if found := done.get("book_appointment"):
            if found.startswith("Booked"):
                return say("You're booked! " + found.removeprefix("Booked: ").replace(
                    "No confirmation message will be sent, so the customer should note the reference.",
                    "Please keep the reference."))
            return say(found.removeprefix("Not booked. ").replace(" Offer another free time.", f" {ASK_TIME}"))
        if found := done.get("move_booking"):
            if found.startswith("Moved to "):
                return say(f"Done. Your booking is now {found.removeprefix('Moved to ')}")
            return say(f"{found.removeprefix('Not moved. ').replace(' Offer another free time.', '')} {ASK_INSTEAD}")
        if found := done.get("cancel_booking"):
            return say(found.removeprefix("Not cancelled. "))
        if found := done.get("ask_human"):
            return say("I'll put you through now." if "passed to a person" in found else
                       "I've told the team. A person will ring you back." if "ring them back" in found else
                       "I've told the team. A person will get back to you here.")
        if "forget_customer" in done:
            return say("Done. I've deleted the notes about you.")
        if found := done.get("search_documents"):
            return say(found.split("]\n", 1)[-1][:400] if found != "Nothing found." else f"I'm not sure about that. {TEAM}")
        if "free_times" in done:
            return next_step(notes, done, free, wants_any, asked)

        # What do they want?
        if re.search(r"forget (me|about me)|delete my (notes|data)", text):
            return called("forget_customer")
        chatty = small_talk(text)
        if not chatty and (re.search(HUMAN, text) or TEAM in asked and re.search(YES, text)):
            return called("ask_human", reason=said[:150])
        if re.search(AGAIN, text) and asked:
            return say(asked)
        changing = re.search(CHANGE, text) and not (
            words.service(said, services) and not re.search(r"booking|appointment|\bit\b|cancel", text))
        going_on = any(q in asked for q in (ASK_INSTEAD, ASK_REF, ASK_USED, "would you like instead?"))
        if (changing or going_on) and (step := change(turns, notes, info)):
            return step
        if TEAM in asked and re.search(NO, text):
            return say("No problem. Is there anything else I can help with?")

        fact = inform(text, notes) or chatty
        question = ""
        if notes.booking and fact:
            # Answer, then go back to where we were.
            question = next((q for q in re.findall(r"[^.!?:]*(?::[^.!?]*)?\?", asked) if TEAM not in q and "help" not in q), "")
        if fact:
            offer = f" {OFFER}" if re.search(r"how much|price|\bcosts?\b", text) and services and not question else ""
            return say(f"{fact}{' ' + question.strip() if question else offer}")
        if re.search(BYE, text) and not re.search(BOOK, text) and not (ASK_NAME in asked or ASK_CONTACT in asked):
            return say("You're welcome. Goodbye!")
        if notes.booking and (notes != before or wants_any or re.search(BOOK, text) or OFFER in asked and re.search(YES, text)):
            return next_step(notes, done, free, wants_any, asked)
        if "?" in said or re.search(QUESTION, text):
            return called("search_documents", question=said[:200])
        if notes.booking and "?" in asked:   # they answered, but we did not understand it
            return say(asked)
        if "You're booked" in asked or "Your booking is now" in asked:
            return say("Great. See you then!")
        if re.search(NO, text):
            return say("OK. Is there anything else I can help with?" if "anything else" not in asked else "OK. Goodbye!")
        return say("Sorry, I didn't catch that. You can ask about prices, opening hours or services, "
                   "or say that you'd like to book.")

    return FunctionModel(answer, model_name="demo")
