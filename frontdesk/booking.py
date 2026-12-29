"""The booking rules.

The AI asks for a booking, but this file decides. An AI can be wrong or be tricked,
so opening hours, double bookings and "is this your booking?" are all checked here.
"""

import secrets
import sqlite3
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import db, messaging

STEP_MINUTES = 15
MAX_DAYS_AHEAD = 180
MAX_ACTIVE_PER_CHAT = 3
# No letters or numbers that sound or look alike, because people read these on the phone.
REF_LETTERS = "ACDEFHJKMNPRTWXY34679"


class BookingError(Exception):
    """The message is safe to show to the AI and the customer."""


def zone(business: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(business["profile"]["timezone"])


def local(business: dict[str, Any], timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, zone(business))


def nice(business: dict[str, Any], timestamp: int) -> str:
    when = local(business, timestamp)
    return f"{when:%A} {when.day} {when:%B %Y at %H:%M}"


def parse_start(business: dict[str, Any], day: str, clock: str) -> datetime:
    try:
        return datetime.combine(date.fromisoformat(day), time.fromisoformat(clock), zone(business))
    except ValueError:
        raise BookingError("Use a date like 2026-03-14 and a time like 09:30.") from None


def _opening_times(business: dict[str, Any], day: date) -> list[tuple[datetime, datetime]]:
    spans = business["profile"]["hours"][day.weekday()]
    if spans and isinstance(spans[0], str):   # one span: ["09:00", "17:00"]
        spans = [spans]
    tz = zone(business)
    return [(datetime.combine(day, time.fromisoformat(a), tz),
             datetime.combine(day, time.fromisoformat(b), tz)) for a, b in spans]


def service(business_id: int, name: str) -> dict[str, Any]:
    services = db.all_rows("SELECT * FROM services WHERE business_id = ?", business_id)
    wanted = name.strip().lower()
    for item in services:
        if item["name"].lower() == wanted:
            return item
    close = [s for s in services if wanted and (wanted in s["name"].lower() or s["name"].lower() in wanted)]
    if len(close) == 1:
        return close[0]
    names = ", ".join(s["name"] for s in services) or "none yet"
    raise BookingError(f"There is no service called '{name}'. The services are: {names}.")


def _is_free(con: sqlite3.Connection, business: dict[str, Any], start: int, end: int,
             ignore: int = 0) -> bool:
    taken = con.execute(
        "SELECT starts_at, ends_at FROM bookings WHERE business_id = ? AND status = 'booked' "
        "AND id != ? AND starts_at < ? AND ends_at > ?",
        (business["id"], ignore, end, start)).fetchall()
    blocked = con.execute(
        "SELECT 1 FROM busy WHERE business_id = ? AND starts_at < ? AND ends_at > ? LIMIT 1",
        (business["id"], end, start)).fetchone()
    # Two short bookings one after the other only fill one chair, so look at the busiest moment.
    moments = [start] + [row["starts_at"] for row in taken if row["starts_at"] > start]
    busiest = max(sum(r["starts_at"] <= m < r["ends_at"] for r in taken) for m in moments)
    return not blocked and busiest < int(business["profile"]["capacity"])


def _check_time(business: dict[str, Any], start: datetime, minutes: int) -> tuple[int, int]:
    begin = int(start.timestamp())
    end = begin + minutes * 60
    if begin <= db.now():
        raise BookingError("That time has already passed.")
    if begin > db.now() + MAX_DAYS_AHEAD * 86400:
        raise BookingError(f"Bookings open {MAX_DAYS_AHEAD} days ahead.")
    inside = any(int(a.timestamp()) <= begin and end <= int(b.timestamp())
                 for a, b in _opening_times(business, start.date()))
    if not inside:
        raise BookingError("That is outside opening hours for this service.")
    return begin, end


def free_slots(business: dict[str, Any], service_name: str, day: str) -> list[str]:
    item = service(business["id"], service_name)
    try:
        wanted = date.fromisoformat(day)
    except ValueError:
        raise BookingError("Use a date like 2026-03-14.") from None
    slots = []
    con = db.connect()
    try:
        for opens, closes in _opening_times(business, wanted):
            start, last = int(opens.timestamp()), int(closes.timestamp()) - item["minutes"] * 60
            while start <= last:
                if start > db.now() and _is_free(con, business, start, start + item["minutes"] * 60):
                    slots.append(f"{local(business, start):%H:%M}")
                start += STEP_MINUTES * 60
    finally:
        con.close()
    return slots


def create(business: dict[str, Any], *, service_name: str, day: str, clock: str, name: str,
           email: str = "", phone: str = "", may_call: bool = False,
           conversation_id: str | None = None) -> dict[str, Any]:
    item = service(business["id"], service_name)
    if not name.strip():
        raise BookingError("A name is needed to book.")
    if not email.strip() and not phone.strip():
        raise BookingError("An email or phone number is needed to book.")
    if email.strip() and not messaging.valid_email(email):
        raise BookingError("That email address does not look right.")
    if phone.strip() and not messaging.clean_phone(phone):
        raise BookingError("That phone number does not look right.")
    start, end = _check_time(business, parse_start(business, day, clock), item["minutes"])

    # Check and save inside one transaction. Without this, two people asking at the same
    # moment could both see "free" and both get the slot.
    with db.transaction() as con:
        if conversation_id:
            mine = con.execute(
                "SELECT * FROM bookings WHERE business_id = ? AND conversation_id = ? "
                "AND status = 'booked' AND starts_at > ?",
                (business["id"], conversation_id, db.now())).fetchall()
            for row in mine:   # the AI asked twice for the same thing
                if row["starts_at"] == start and row["service_id"] == item["id"]:
                    return dict(row)
            if len(mine) >= MAX_ACTIVE_PER_CHAT:
                raise BookingError("This chat already has the most bookings allowed.")
        if not _is_free(con, business, start, end):
            raise BookingError("That time is already taken. Offer another free time.")
        while True:
            ref = "".join(secrets.choice(REF_LETTERS) for _ in range(6))
            if not con.execute("SELECT 1 FROM bookings WHERE business_id = ? AND ref = ?",
                               (business["id"], ref)).fetchone():
                break
        cur = con.execute(
            "INSERT INTO bookings (business_id, conversation_id, ref, service_id, service_name, "
            "customer_name, email, phone, may_call, starts_at, ends_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (business["id"], conversation_id, ref, item["id"], item["name"], name.strip()[:100],
             email.strip()[:200], messaging.clean_phone(phone) or "", int(may_call),
             start, end, db.now()))
        saved = dict(con.execute("SELECT * FROM bookings WHERE id = ?", (cur.lastrowid,)).fetchone())
        messaging.booking_messages(con, business, saved, "booked")
    return saved


def open_now(business: dict[str, Any]) -> bool:
    now = local(business, db.now())
    span = business["profile"]["hours"][now.weekday()]
    return bool(span) and span[0] <= f"{now:%H:%M}" < span[1]


def find(business_id: int, ref: str) -> dict[str, Any]:
    row = db.one("SELECT * FROM bookings WHERE business_id = ? AND ref = ?",
                 business_id, ref.strip().upper().replace("-", "").replace(" ", ""))
    if not row:
        raise BookingError("No booking has that reference.")
    return row


def find_for_customer(business_id: int, ref: str, conversation_id: str, contact: str) -> dict[str, Any]:
    """A customer may only touch a booking they made in this chat, or can prove is theirs."""
    try:
        row = find(business_id, ref)
    except BookingError:
        row = None
    if row:
        given = contact.strip().lower()
        phone = messaging.clean_phone(contact)
        if row["conversation_id"] == conversation_id \
                or (given and given == row["email"].lower()) \
                or (phone and phone == row["phone"]):
            return row
    # Same message for "wrong reference" and "wrong person", so nobody can fish for bookings.
    raise BookingError("No booking matches that reference and that email or phone number.")


def cancel(business: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    with db.transaction() as con:
        done = con.execute(
            "UPDATE bookings SET status = 'cancelled', version = version + 1 "
            "WHERE id = ? AND business_id = ? AND status = 'booked'",
            (row["id"], business["id"])).rowcount
        if not done:
            raise BookingError("That booking is already cancelled.")
        saved = dict(con.execute("SELECT * FROM bookings WHERE id = ?", (row["id"],)).fetchone())
        messaging.booking_messages(con, business, saved, "cancelled")
    return saved


def move(business: dict[str, Any], row: dict[str, Any], day: str, clock: str) -> dict[str, Any]:
    minutes = (row["ends_at"] - row["starts_at"]) // 60
    start, end = _check_time(business, parse_start(business, day, clock), minutes)
    with db.transaction() as con:
        if not _is_free(con, business, start, end, ignore=row["id"]):
            raise BookingError("That time is already taken. Offer another free time.")
        done = con.execute(
            "UPDATE bookings SET starts_at = ?, ends_at = ?, version = version + 1 "
            "WHERE id = ? AND business_id = ? AND status = 'booked'",
            (start, end, row["id"], business["id"])).rowcount
        if not done:
            raise BookingError("That booking is cancelled, so it cannot be moved.")
        saved = dict(con.execute("SELECT * FROM bookings WHERE id = ?", (row["id"],)).fetchone())
        messaging.booking_messages(con, business, saved, "moved")
    return saved


def on_day(business: dict[str, Any], day: str) -> list[dict[str, Any]]:
    try:
        start = datetime.combine(date.fromisoformat(day), time(), zone(business))
    except ValueError:
        raise BookingError("Use a date like 2026-03-14.") from None
    end = datetime.combine(start.date() + timedelta(days=1), time(), zone(business))
    return db.all_rows(
        "SELECT * FROM bookings WHERE business_id = ? AND starts_at >= ? AND starts_at < ? "
        "ORDER BY starts_at", business["id"], int(start.timestamp()), int(end.timestamp()))
