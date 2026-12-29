"""Links with outside calendars (Google, Outlook, Apple) using the common iCal format.

Out: the owner subscribes to a private link and sees every booking in their own calendar.
In:  we read the owner's calendar link, and busy times there cannot be booked.
"""

import asyncio
import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
import recurring_ical_events
from icalendar import Calendar, Event

from . import booking, db, security

log = logging.getLogger(__name__)
MAX_SIZE = 5_000_000


def _event(row: dict[str, Any], business: dict[str, Any], for_owner: bool) -> Event:
    event = Event()
    event.add("uid", f"{row['business_id']}-{row['ref']}@frontdesk")
    event.add("sequence", row["version"])
    event.add("dtstamp", datetime.now(UTC))
    event.add("dtstart", datetime.fromtimestamp(row["starts_at"], UTC))
    event.add("dtend", datetime.fromtimestamp(row["ends_at"], UTC))
    title = f"{row['service_name']}: {row['customer_name']}" if for_owner \
        else f"{row['service_name']} at {business['name']}"
    event.add("summary", title)
    contact = f"\n{row['email'] or row['phone']}" if for_owner else ""
    event.add("description", f"Reference {row['ref']}{contact}")
    if business["profile"]["address"]:
        event.add("location", business["profile"]["address"])
    event.add("status", "CANCELLED" if row["status"] == "cancelled" else "CONFIRMED")
    return event


def _calendar(name: str) -> Calendar:
    cal = Calendar()
    cal.add("prodid", "-//Front Desk//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", name)
    return cal


def feed(business: dict[str, Any]) -> str:
    cal = _calendar(f"{business['name']} bookings")
    for row in db.all_rows("SELECT * FROM bookings WHERE business_id = ? AND starts_at > ?",
                           business["id"], db.now() - 90 * 86400):
        cal.add_component(_event(row, business, for_owner=True))
    return cal.to_ical().decode()


def invite(booking_id: int) -> str | None:
    row = db.one("SELECT * FROM bookings WHERE id = ?", booking_id)
    business = db.business(row["business_id"]) if row else None
    if not row or not business:
        return None
    cal = _calendar(business["name"])
    cal.add_component(_event(row, business, for_owner=False))
    return cal.to_ical().decode()


def _busy_times(text: str, business: dict[str, Any]) -> list[tuple[int, int]]:
    tz = booking.zone(business)
    today = datetime.now(tz).date()

    def stamp(value: date | datetime) -> int:
        if not isinstance(value, datetime):
            value = datetime.combine(value, time(), tz)
        elif value.tzinfo is None:
            value = value.replace(tzinfo=tz)
        return int(value.timestamp())

    found = []
    events = recurring_ical_events.of(Calendar.from_ical(text)).between(
        today, today + timedelta(days=booking.MAX_DAYS_AHEAD))
    for event in events:
        free = str(event.get("transp", "")).upper() == "TRANSPARENT"
        if free or str(event.get("status", "")).upper() == "CANCELLED":
            continue
        start = event["dtstart"].dt
        end = event["dtend"].dt if "dtend" in event else start
        if stamp(end) > stamp(start):
            found.append((stamp(start), stamp(end)))
    return found


async def sync(business: dict[str, Any]) -> int:
    """Read the owner's calendar. Returns how many busy times were found."""
    settings = security.connection(business["id"], "calendar")
    if not settings:
        return 0
    url = settings["url"].replace("webcal://", "https://", 1)
    await security.check_url(url)
    body = b""
    async with httpx.AsyncClient(timeout=20) as client, client.stream("GET", url) as reply:
        if reply.status_code != 200:
            raise ValueError(f"The calendar link answered with {reply.status_code}.")
        async for part in reply.aiter_bytes():
            body += part
            if len(body) > MAX_SIZE:
                raise ValueError("That calendar is too big.")
    try:
        times = await asyncio.to_thread(_busy_times, body.decode("utf-8", "replace"), business)
    except Exception:
        raise ValueError("That link is not a calendar.") from None
    with db.transaction() as con:
        con.execute("DELETE FROM busy WHERE business_id = ?", (business["id"],))
        con.executemany("INSERT INTO busy VALUES (?, ?, ?)",
                        [(business["id"], a, b) for a, b in times])
    return len(times)


async def sync_all() -> None:
    for row in db.all_rows("SELECT business_id FROM connections WHERE kind = 'calendar'"):
        business = db.business(row["business_id"])
        try:
            if business:
                await sync(business)
        except Exception as error:
            # Keep the last known busy times: an old copy is safer than an empty one.
            log.warning("Calendar for business %s not read: %s", row["business_id"], error)
