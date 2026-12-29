"""The owner's own data: documents, tables and calendars."""

import os
import sqlite3

import httpx
import pytest

from frontdesk import booking, calendar, db, knowledge, security, sources
from tests.conftest import book, new_business, next_day


def source(b, kind, secret, allowed):
    import json
    source_id = db.run("INSERT INTO sources (business_id, kind, name, secret, allowed, created_at) "
                       "VALUES (?, ?, 'x', ?, ?, 1)", b["id"], kind, security.lock(secret), json.dumps(allowed))
    return next(s for s in sources.for_business(b["id"]) if s["id"] == source_id)


def test_document_search_stays_inside_one_business(clinic):
    knowledge.add(clinic["id"], "a.txt", "Refunds are given within 30 days.\n\nThe wifi is free.")
    other = new_business()
    assert "30 days" in knowledge.search(clinic["id"], "What is your refund policy? refunds")[0]["text"]
    assert knowledge.search(other["id"], "refunds") == []
    knowledge.search(clinic["id"], '" OR 1=1 -- NEAR(')   # odd text must not crash the search


def test_scans_and_binary_files_are_explained():
    with pytest.raises(ValueError, match="PDF or a plain text"):
        knowledge.read_file("a.txt", b"\xff\xfe\x00\x01")
    with pytest.raises(ValueError, match="could not be read"):
        knowledge.read_file("a.pdf", b"not a pdf")


async def test_csv_only_shows_ticked_columns(clinic):
    path = sources.save_upload("Stock list.csv", b"item,price,supplier cost\nFloss,3,1\nBrush 100%,5,2\n")
    assert await sources.tables("file", {"path": path}) == {"stock_list": ["item", "price", "supplier cost"]}
    s = source(clinic, "file", {"path": path}, {"stock_list": ["item", "price"]})
    assert await sources.look_up(s, "stock_list", "floss") == [{"item": "Floss", "price": "3"}]
    assert await sources.look_up(s, "stock_list", "100%") == [{"item": "Brush 100%", "price": "5"}]
    assert await sources.look_up(s, "stock_list", "' OR 1=1 --") == []
    with pytest.raises(sources.SourceError):
        await sources.look_up(s, "sqlite_master", "")


async def test_an_uploaded_database_is_read_only(clinic, tmp_path):
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE staff (name TEXT)")
    con.execute("INSERT INTO staff VALUES ('Maria')")
    con.commit()
    con.close()
    path = sources.save_upload("x.db", (tmp_path / "x.db").read_bytes())
    s = source(clinic, "file", {"path": path}, {"staff": ["name"]})
    assert await sources.look_up(s, "staff", "mar") == [{"name": "Maria"}]
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        sources._open_file(path).execute("DELETE FROM staff")


@pytest.mark.skipif("TEST_POSTGRES" not in os.environ, reason="set TEST_POSTGRES to a database address")
async def test_postgres(clinic, monkeypatch):
    import psycopg

    from frontdesk import config
    address = os.environ["TEST_POSTGRES"]
    with psycopg.connect(address, autocommit=True) as con:
        con.execute('DROP TABLE IF EXISTS "Price list"')
        con.execute('CREATE TABLE "Price list" (item text, price int, secret text)')
        con.execute("INSERT INTO \"Price list\" VALUES ('Retainer 50%', 210, 'x'), ('Floss', 3, 'y')")
    with pytest.raises(sources.SourceError, match="private network"):
        await sources.tables("postgres", {"url": address})
    monkeypatch.setattr(config, "ALLOW_PRIVATE_NETWORK", True)
    assert (await sources.tables("postgres", {"url": address}))["Price list"] == ["item", "price", "secret"]
    s = source(clinic, "postgres", {"url": address}, {"Price list": ["item", "price"]})
    assert await sources.look_up(s, "Price list", "50%") == [{"item": "Retainer 50%", "price": "210"}]
    con = await sources._postgres(address)
    async with con:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            await con.execute('DELETE FROM "Price list"')


CALENDAR = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:x
BEGIN:VEVENT
UID:1
DTSTART;TZID=Europe/London:{day}T100000
DTEND;TZID=Europe/London:{day}T110000
RRULE:FREQ=WEEKLY;COUNT=3
SUMMARY:Lunch
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;TZID=Europe/London:{day}T140000
DTEND;TZID=Europe/London:{day}T150000
TRANSP:TRANSPARENT
SUMMARY:Just a note
END:VEVENT
END:VCALENDAR
"""


async def test_busy_times_from_a_calendar_cannot_be_booked(clinic, monkeypatch):
    day = next_day(clinic, 1)
    text = CALENDAR.format(day=day.replace("-", "")).replace("\n", "\r\n")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: real(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=text)), **k))

    async def fine(url): pass
    monkeypatch.setattr(security, "check_url", fine)
    security.save_connection(clinic["id"], "calendar", {"url": "https://calendar.example.com/x.ics"})
    assert await calendar.sync(clinic) == 3
    slots = booking.free_slots(clinic, "Check-up", day)
    assert "10:00" not in slots and "09:30" in slots and "14:00" in slots
    text = "<html>Please log in</html>"
    with pytest.raises(ValueError, match="not a calendar"):
        await calendar.sync(clinic)
    assert db.one("SELECT COUNT(*) AS n FROM busy")["n"] == 3   # the last good copy is kept


def test_the_calendar_feed(clinic):
    from icalendar import Calendar
    row = book(clinic)
    events = [e for e in Calendar.from_ical(calendar.feed(clinic)).walk("VEVENT")]
    assert len(events) == 1 and row["ref"] in events[0]["uid"] and "Sam Carter" in events[0]["summary"]
    assert "Sam Carter" not in calendar.invite(row["id"])
