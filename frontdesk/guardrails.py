"""The guardrails: checks on every reply before the customer sees it.

Asking an AI to "never invent a price" helps, but does not guarantee it. These checks are
plain code. If one fails, the AI gets told why and tries again. If it fails again, the
customer gets a safe message and a human is alerted.
"""

import re
from typing import Any

MONEY = re.compile(r"(?:[£$€¥₹]|\b(?:rs|usd|gbp|eur|pkr|inr)\.?)\s?(\d[\d,]*(?:\.\d+)?)"
                   r"|\b(\d[\d,]*(?:\.\d+)?)\s?(?:pounds?|dollars?|euros?|rupees?|usd|gbp|eur|pkr|inr)\b", re.I)
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")
SAYS_BOOKED = re.compile(
    r"\b(?:you're|you are|i've|i have) (?:now |all |just )?booked\b"
    r"|\b(?:booking|appointment) (?:is|has been) (?:now )?(?:confirmed|made|booked)\b", re.I)
SAYS_CANCELLED = re.compile(
    r"\b(?:i've|i have) (?:now |just )?cancell?ed\b"
    r"|\b(?:booking|appointment) (?:is|has been) (?:now )?cancell?ed\b", re.I)


def squash(text: str) -> str:
    """"sam dot carter at example dot com" and "sam.carter@example.com" both become "samcarterexamplecom"."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(?:dot|at|dash|hyphen|underscore)\b", " ", text.lower()))


def _value(text: str) -> float:
    return float(text.replace(",", ""))


def money_in(text: str) -> set[float]:
    return {_value(a or b) for a, b in MONEY.findall(text)}


def numbers_in(text: str) -> set[float]:
    return {_value(n) for n in NUMBER.findall(text)}


class Facts:
    """What the AI has really been shown. Anything else it states is a guess."""

    def __init__(self, business: dict[str, Any], services: list[dict[str, Any]], said_before: list[str]):
        profile = business["profile"]
        self.prices: set[float] = set()
        self.emails: set[str] = set()
        self.heard = ""          # what a customer said out loud, squashed. An email sounds different to how it looks
        for item in services:
            self.prices |= numbers_in(item["price"])
            self.add(item["description"])
        for text in [profile["about"], profile["address"], profile["greeting"], *said_before,
                     *(f"{f['q']} {f['a']}" for f in profile["faqs"])]:
            self.add(text)

    def add(self, text: str) -> None:
        self.prices |= money_in(text)
        self.emails |= {e.lower() for e in EMAIL.findall(text)}

    def add_table(self, rows: list[dict[str, str]]) -> None:
        """A price in a spreadsheet is often just "45", with no currency sign."""
        for row in rows:
            for column, value in row.items():
                self.add(value)
                if re.search(r"price|cost|fee|rate|amount|total", column, re.I):
                    self.prices |= numbers_in(value)


def problem(reply: str, facts: Facts, booked: bool, cancelled: bool) -> tuple[str, str] | None:
    """Returns (short name, what to tell the AI), or None when the reply is fine."""
    plain = reply.replace("\u2019", "'")
    if not plain.strip():
        return "empty reply", "Your reply was empty. Answer the customer."
    unknown = money_in(plain) - facts.prices
    if unknown:
        listed = ", ".join(f"{n:g}" for n in sorted(unknown))
        return "price not in the data", (
            f"You mentioned an amount ({listed}) that is not in the business information. Only state "
            "prices exactly as written there. Do not add prices up or repeat a wrong price. If the "
            "price is not known, say so and offer to ask a member of the team.")
    unknown_emails = {e.lower() for e in EMAIL.findall(plain)} - facts.emails
    # Spoken letters are easy to mishear, so the AI may correct the part before the @, but not after it.
    if any(not facts.heard or squash(e.split("@")[1]) not in facts.heard for e in unknown_emails):
        return "unknown email address", "You mentioned an email address that nobody gave you. Leave it out."
    if SAYS_BOOKED.search(plain) and not booked:
        return "said booked, but it was not", (
            "You said the appointment is booked, but no booking was saved. Use the book_appointment "
            "tool, or ask for what is missing.")
    if SAYS_CANCELLED.search(plain) and not cancelled:
        return "said cancelled, but it was not", (
            "You said a booking is cancelled, but nothing was cancelled. Use the cancel_booking tool, "
            "or ask for the reference.")
    return None
