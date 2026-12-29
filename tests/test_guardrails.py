import pytest

from frontdesk import classifier, db
from frontdesk.guardrails import Facts, problem


@pytest.fixture
def facts(clinic):
    return Facts(clinic, db.all_rows("SELECT * FROM services WHERE business_id = ?", clinic["id"]), [])


@pytest.mark.parametrize("reply, blocked", [
    ("A cleaning is $85.", ""),
    ("A cleaning is $58.", "price"),
    ("That will be 58 dollars.", "price"),
    ("We're open 9 to 17, and a check-up takes 30 minutes.", ""),
    ("Write to boss@secret.com", "unknown email"),
    ("You're booked for Monday!", "said booked"),
    ("You\u2019re all booked!", "said booked"),
    ("Your appointment has been confirmed.", "said booked"),
    ("We are fully booked on Monday.", ""),
    ("I've cancelled that for you.", "said cancelled"),
    ("Would you like it cancelled?", ""),
    ("  ", "empty"),
])
def test_replies(facts, reply, blocked):
    found = problem(reply, facts, booked=False, cancelled=False)
    assert (found[0] if found else "").startswith(blocked) and bool(found) == bool(blocked)


def test_a_real_booking_may_be_announced(facts):
    assert problem("You're booked!", facts, booked=True, cancelled=False) is None
    assert problem("Your booking is cancelled.", facts, booked=False, cancelled=True) is None


def test_prices_from_tables_and_documents_are_allowed(facts):
    facts.add_table([{"item": "Retainer", "price": "210"}])
    facts.add("Whitening kit: £99.50")
    assert problem("The retainer is $210 and the kit is £99.50.", facts, False, False) is None


def test_emergency_words_are_found_without_an_ai(clinic):
    assert classifier.by_words(clinic, "I can\u2019t breathe").label == "emergency"
    assert classifier.by_words(clinic, "A KNOCKED OUT TOOTH!").label == "emergency"
    assert classifier.by_words(clinic, "Is there parking?") is None
