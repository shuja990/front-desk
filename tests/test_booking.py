from concurrent.futures import ThreadPoolExecutor

import pytest

from frontdesk import booking, chat
from tests.conftest import book, new_business, next_day


def problem(call) -> str:
    with pytest.raises(booking.BookingError) as error:
        call()
    return str(error.value)


def test_twenty_people_want_the_same_slot_and_only_one_gets_it(clinic):
    def attempt(n):
        try:
            return book(clinic, name=f"Person {n}", email=f"p{n}@example.com")
        except booking.BookingError:
            return None
    with ThreadPoolExecutor(20) as pool:
        won = [r for r in pool.map(attempt, range(20)) if r]
    assert len(won) == 1


def test_capacity_counts_the_busiest_moment():
    b = new_business(capacity=2)
    book(b, clock="10:00")
    book(b, clock="10:30")
    # A 60 minute filling overlaps both, but never more than one at a time, so there is room.
    book(b, clock="10:00", service_name="Filling")
    assert "taken" in problem(lambda: book(b, clock="10:15"))


def test_opening_hours_past_times_and_far_future(clinic):
    assert "outside opening hours" in problem(lambda: book(clinic, clock="08:30"))
    assert "outside opening hours" in problem(lambda: book(clinic, clock="16:45"))
    assert "outside opening hours" in problem(lambda: book(clinic, day=next_day(clinic, 6)))
    assert "passed" in problem(lambda: book(clinic, day="2020-01-06"))
    assert "days ahead" in problem(lambda: book(clinic, day="2090-01-02"))
    assert "Use a date" in problem(lambda: book(clinic, day="next week"))


def test_details_are_required(clinic):
    assert "name" in problem(lambda: book(clinic, name=" "))
    assert "email or phone" in problem(lambda: book(clinic, email=""))
    assert "email" in problem(lambda: book(clinic, email="not-an-email"))
    assert "no service" in problem(lambda: book(clinic, service_name="Massage"))


def test_booked_slots_disappear_and_come_back_after_cancelling(clinic):
    day = next_day(clinic)
    row = book(clinic, day)
    assert "10:00" not in booking.free_slots(clinic, "Check-up", day)
    assert "10:30" in booking.free_slots(clinic, "Check-up", day)
    booking.cancel(clinic, row)
    assert "10:00" in booking.free_slots(clinic, "Check-up", day)
    assert "already cancelled" in problem(lambda: booking.cancel(clinic, row))


def test_the_same_chat_asking_twice_gets_one_booking(clinic):
    conversation_id = chat.start(clinic, "chat")
    first, second = (book(clinic, conversation_id=conversation_id) for _ in range(2))
    assert first["ref"] == second["ref"]


def test_moving(clinic):
    day = next_day(clinic)
    row = book(clinic, day)
    book(clinic, day, "11:00", email="other@example.com")
    assert "taken" in problem(lambda: booking.move(clinic, row, day, "11:00"))
    moved = booking.move(clinic, row, day, "10:15")   # overlapping its own old time is fine
    assert booking.nice(clinic, moved["starts_at"]).endswith("10:15")


def test_only_the_right_person_can_touch_a_booking(clinic):
    row = book(clinic)
    find = booking.find_for_customer
    assert find(clinic["id"], row["ref"].lower(), "x", "SAM@example.com")["id"] == row["id"]
    wrong_person = problem(lambda: find(clinic["id"], row["ref"], "x", "eve@example.com"))
    wrong_reference = problem(lambda: find(clinic["id"], "AAAAAA", "x", "sam@example.com"))
    assert wrong_person == wrong_reference
    assert problem(lambda: find(clinic["id"], row["ref"], "x", ""))
    assert problem(lambda: find(new_business()["id"], row["ref"], "x", "sam@example.com"))


def test_clocks_going_back_do_not_shift_bookings():
    b = new_business(timezone="America/New_York")
    row = book(b, clock="09:00")
    assert f"{booking.local(b, row['starts_at']):%H:%M}" == "09:00"
