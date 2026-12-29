"""Whole conversations with demo mode, the way people really talk. The clock is fixed to a Tuesday."""

from datetime import UTC, date, datetime
from typing import Any

import pytest

from frontdesk import chat, db
from frontdesk import demo_words as words

TUESDAY = date(2026, 12, 29)
SERVICES = [{"name": n} for n in ("Check-up", "Haircut", "Colour", "Blow dry", "Full service", "Brake check")]


@pytest.mark.parametrize(("said", "asked", "time"), [
    ("half past ten", False, "10:30"), ("ten thirty works", False, "10:30"), ("eleven o'clock", False, "11:00"),
    ("12 o'clock", False, "12:00"), ("twelve", True, "12:00"), ("noon please", False, "12:00"),
    ("2 in the afternoon", True, "14:00"), ("at 3", False, "15:00"), ("quarter to four", False, "15:45"),
    ("10 30", False, "10:30"), ("3 p.m.", False, "15:00"), ("9.15", False, "09:15"), ("ten oh five", False, "10:05"),
    ("12 am", False, "00:00"), ("the first one", True, ""), ("the 5th of January", True, ""), ("ten", False, ""),
    ("my number is 0 7 7 0 0 9 0 0 1 2 3", True, ""), ("it costs $10", True, ""), ("2026-12-30", True, ""),
])
def test_times(said: str, asked: bool, time: str) -> None:
    assert words.clock(said, asked) == time


@pytest.mark.parametrize(("said", "day"), [
    ("tomorrow morning", "2026-12-30"), ("today", "2026-12-29"), ("the day after tomorrow", "2026-12-31"),
    ("on saturday", "2027-01-02"), ("next tuesday", "2027-01-05"), ("the 5th of January", "2027-01-05"),
    ("January 5", "2027-01-05"), ("the 30th", "2026-12-30"), ("2027-02-01", "2027-02-01"), ("whenever", ""),
])
def test_days(said: str, day: str) -> None:
    assert words.day(said, TUESDAY) == day


@pytest.mark.parametrize(("said", "asked", "name"), [
    ("my name is John Smith", False, "John Smith"), ("it's Sarah", True, "Sarah"), ("sarah", True, "Sarah"),
    ("I'm looking for a haircut", False, ""), ("I'm free on monday", False, ""), 
    ("Peter Jones 07700 900123", True, "Peter Jones"),
    ("twelve o'clock on monday", True, ""), ("what about another day", True, ""), ("yes", True, ""),
])
def test_names(said: str, asked: bool, name: str) -> None:
    assert words.name(said, asked) == name


def test_contact_details() -> None:
    assert words.email("sarah dot jones at gmail dot com") == "sarah.jones@gmail.com"
    assert words.email("I'm at home") == ""
    assert words.phone("0 7 7 0 0 9 0 0 1 2 3") == "07700900123"
    assert words.phone("oh seven seven double oh nine hundred one two three") == "07700900123"
    assert words.phone("at 10:30 on 2026-12-30") == ""
    assert words.reference("C E E F 7 W") == words.reference("it is CEEF7W") == "CEEF7W"


@pytest.mark.parametrize(("said", "name"), [
    ("a check up", "Check-up"), ("hair cut please", "Haircut"), ("I want my hair cut", "Haircut"), ("color", "Colour"),
    ("blow-dry", "Blow dry"), ("the brakes", "Brake check"), ("something nice", ""),
])
def test_services(said: str, name: str) -> None:
    assert words.service(said, SERVICES) == name


@pytest.fixture
def talk(clinic: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Any:
    """Say several things in one spoken chat, and get all the answers back. The clinic is closed at weekends."""
    now = int(datetime(2026, 12, 29, 8, 0, tzinfo=UTC).timestamp())
    monkeypatch.setattr(db, "now", lambda: now)
    conversation = chat.start(clinic, "chat")

    async def say(*turns: str) -> list[str]:
        return [await chat.handle(clinic, db.one("SELECT * FROM conversations WHERE id = ?", conversation), text,
                                  spoken=True) or "" for text in turns]
    return say


def booked() -> list[dict[str, Any]]:
    return db.all_rows("SELECT * FROM bookings WHERE status = 'booked'")


async def test_a_closed_day_leads_to_the_next_free_one(talk: Any) -> None:
    replies = await talk("I want a check up", "on saturday", "what slots are available", "when do you have free slots",
                         "12 o'clock", "monday", "Ali Khan", "0300 1234567")
    assert "closed on Saturdays" in replies[1] and "Monday 4 January" in replies[1]
    assert "Wednesday 30 December" in replies[2] and "Monday 4 January" in replies[3]
    assert all(a != b for a, b in zip(replies, replies[1:], strict=False))
    assert "12:00 is fine" in replies[4] and "12:00 on Monday 4 January is free" in replies[5]
    assert "You're booked" in replies[7] and booked()[0]["customer_name"] == "Ali Khan"


async def test_twelve_o_clock_after_the_next_free_day(talk: Any) -> None:
    replies = await talk("can I get a cleaning on sunday", "12 o'clock", "it's Maria", "maria at example dot com")
    assert "12:00 on Monday 4 January is free" in replies[1]
    assert "You're booked" in replies[3] and booked()[0]["email"] == "maria@example.com"


async def test_move_and_cancel_by_voice(talk: Any) -> None:
    replies = await talk("book a check up tomorrow at half past ten", "my name is Omar", "07700 900 123",
                         "make it eleven o'clock instead", "actually cancel it", "bye")
    assert "at 11:00" in replies[3] and "Cancelled" in replies[4] and "Goodbye" in replies[5]
    assert not booked()


async def test_small_talk_and_getting_stuck(talk: Any) -> None:
    replies = await talk("can you hear me", "what's your name", "are you open on saturday", "book something", "blah", "blah blah",
                         "yes please")
    assert "I can hear you" in replies[0] and "assistant" in replies[1] and "closed on Saturday" in replies[2]
    assert "team" in replies[5] and "told the team" in replies[6]
