"""Finds days, times, names and contact details in what a customer typed or said. Used by demo mode.

Speech software writes "ten thirty", "check up" and "sam at example dot com", so all of those count too.
"""

import difflib
import re
from datetime import date, timedelta
from typing import Any

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
DIGITS = {"zero": "0", "oh": "0", "o": "0", "nought": "0", "one": "1", "two": "2", "three": "3", "four": "4",
          "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
NUMBERS = {**{word: int(n) for word, n in DIGITS.items() if n != "0"}, "ten": 10, "eleven": 11, "twelve": 12,
           "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
# Words in a service's name that customers also use for other things.
VAGUE = {"change", "service", "check", "full", "lesson", "session", "appointment", "visit", "treatment", "with", "book"}
NOT_NAMES = set(
    "a about another different day days slot slots clock half quarter past noon midday next make instead again "
    "actually afternoon after ah all also am an and any anything appointment are as asking at available be "
    "because book booking but by bye call called calling can cancel change could did do does else email er erm "
    "fine for free from get go going good great had happy have having hello help here hey hi hmm how i if in "
    "interested is it its just later like looking me monday morning my name need needing no not now number of off "
    "oh ok okay on one or our out phone please pm quite ready really right running said say see she he should so "
    "some sorry still sure thank thanks that the their there they this time to today tomorrow too trying uh um "
    "very wait waiting want wanted wanting was we well were what when where which who why will with would yeah "
    "yep yes yet you your tuesday wednesday thursday friday saturday sunday nothing none nope never mind".split())


def plain(text: str) -> str:
    text = text.lower().replace("’", "'")
    return re.sub(r"\b([ap])\.?\s?m\b\.?", r"\1m", text)


def day(text: str, today: date) -> str:
    text = plain(text)
    if found := ISO.search(text):
        return found[0]
    if "day after tomorrow" in text:
        return str(today + timedelta(days=2))
    if "tomorrow" in text:
        return str(today + timedelta(days=1))
    if re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", text):
        return str(today)
    months = "|".join(MONTHS)
    if found := (re.search(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<m>{months})\b", text)
                 or re.search(rf"\b(?P<m>{months}) (?:the )?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b", text)):
        return _next(today, int(found["d"]), MONTHS.index(found["m"]) + 1)
    if found := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", text):
        return _next(today, int(found[1]))
    for number, name in enumerate(DAYS):
        if re.search(rf"\b{name}\b", text):
            return str(today + timedelta(days=(number - today.weekday() - 1) % 7 + 1))
    return ""


def _next(today: date, number: int, month: int = 0) -> str:
    """The next day with this number, such as "the 5th"."""
    for ahead in range(366):
        found = today + timedelta(days=ahead)
        if found.day == number and month in (0, found.month):
            return str(found)
    return ""


def part_of_day(text: str) -> str:
    found = re.search(r"\b(morning|afternoon|evening)\b", plain(text))
    return found[1] if found else ""


def clock(text: str, asked: bool = False) -> str:
    """A time like 10:30. With asked, a bare "ten" is a time too, because we just asked for one."""
    text = _without_phone(ISO.sub(" ", plain(text)))
    text = re.sub(r"\b\d{1,2}(st|nd|rd|th)\b|[$£€]\s?\d+", " ", text)
    if re.search(r"\b(noon|midday)\b", text):
        return "12:00"
    text = re.sub(r"\b(?:that|this|first|second|third|last|which|other|early|earlier|later|next|no) one\b", " ", text)
    text = re.sub(r"\b(" + "|".join(NUMBERS) + r")\b", lambda m: str(NUMBERS[m[0]]), text)
    text = re.sub(r"\b([2-5]0)[ -]([1-9])\b", lambda m: str(int(m[1]) + int(m[2])), text)   # "40 5" is 45
    text = re.sub(r"\b(?:oh|o) (\d)\b", r"0\1", text)                                       # "ten oh five"
    hour, half = r"(?P<h>[01]?\d|2[0-3])", r"\s*(?P<half>am|pm)?\b"
    before = r"\b(?:at|around|about|for|by|to|say|maybe)\s+"
    if found := re.search(rf"\b(?P<m>half|quarter|\d{{1,2}})\s+(?:minutes )?(?P<way>past|to|after)\s+{hour}{half}", text):
        minutes = {"half": 30, "quarter": 15}.get(found["m"]) or int(found["m"]) if found["m"] != "0" else 0
        total = int(found["h"]) * 60 + (-minutes if found["way"] == "to" else minutes)
        if minutes < 60 and (found["way"] != "to" or minutes in (5, 10, 15, 20, 25)):
            return _time(total // 60, total % 60, found["half"], text)
    patterns = [rf"\b{hour}[:.](?P<m>[0-5]\d){half}", rf"\bhalf (?P<h>\d{{1,2}}){half}", rf"\b{hour}\s*(?P<half>am|pm)\b",
                rf"\b{hour} (?P<m>[0-5]\d){half}", rf"\b{hour} ?o'? ?clock{half}",
                rf"{before}{hour}(?P<m>[0-5]\d)?{half}(?! (?:people|person|weeks|days|minutes))"]
    if asked:
        patterns.append(rf"\b{hour}(?P<m>[0-5]\d)?{half}")
    for pattern in patterns:
        if found := re.search(pattern, text):
            parts = found.groupdict()
            minute = 30 if "half (" in pattern else int(parts.get("m") or 0)
            if int(parts["h"]) < 24:
                return _time(int(parts["h"]), minute, parts.get("half"), text)
    return ""


def _time(hour: int, minute: int, half: str | None, text: str) -> str:
    half = half or {"morning": "am", "afternoon": "pm", "evening": "pm"}.get(part_of_day(text), "")
    # Nobody books a haircut at three in the night, so "at three" means the afternoon.
    if hour < 12 and (half == "pm" or (not half and hour < 7)):
        hour += 12
    return f"{0 if half == 'am' and hour == 12 else hour % 24:02}:{minute:02}"


def _digits(text: str) -> list[tuple[int, int, str]]:
    """Runs of digits, said or typed, with where they start and end."""
    runs: list[tuple[int, int, str]] = []
    begin, end, number, times = -1, -1, "", 1
    for found in [*re.finditer(r"[a-z']+|\+?\d+|[^\w\s]", text), None]:
        word = found[0] if found else ""
        digit = DIGITS.get(word, word if re.fullmatch(r"\+?\d+", word) else "")
        if digit and found:
            begin = found.start() if begin < 0 else begin
            end, number, times = found.end(), number + digit * times, 1
        elif number and word in ("hundred", "thousand"):   # "nine hundred" is 900
            number += "00" if word == "hundred" else "000"
            end = found.end() if found else end
        elif word in ("double", "triple"):
            times = 2 if word == "double" else 3
        elif word == "plus" and not number and found:
            begin, number = found.start(), "+"
        elif not found or word not in ("-", "(", ")", ".", ","):
            if number.strip("+"):
                runs.append((begin, end, number))
            begin, number, times = -1, "", 1
    return runs


def phone(text: str) -> str:
    text = re.sub(r"\d{1,2}:\d{2}", " and ", ISO.sub(" and ", plain(text)))
    return next((n for _, _, n in _digits(text) if 7 <= len(n.strip("+")) <= 15), "")


def _without_phone(text: str) -> str:
    for begin, end, number in reversed(_digits(text)):
        if len(number.strip("+")) >= 7:
            text = f"{text[:begin]} and {text[end:]}"
    return text


def email(text: str) -> str:
    for old, new in (("dot", "."), ("underscore", "_"), ("dash", "-"), ("hyphen", "-"), ("plus", "+")):
        text = re.sub(rf"\s+{old}\s+", new, text, flags=re.I)
    if found := re.search(r"[\w.+-]+@[\w-]+\.[\w.]*\w", text):
        return found[0]
    found = re.search(r"([\w.+-]+)\s+at\s+([\w-]+(?:\.[\w-]+)+)", text, re.I)
    return f"{found[1]}@{found[2]}".lower() if found else ""


def name(text: str, asked: bool = False) -> str:
    """A name after "I'm" or "my name is". With asked, "Sarah Jones" alone is a name too."""
    text = text.replace("’", "'")
    for found in re.finditer(r"\b(?:name is|name's|name:|i'm|i am|call me|this is)\s+(.+)", text, re.I):
        if words := _name_words(found[1]):
            return words
    if not asked or "?" in text:
        return ""
    text = re.sub(r"\S+@\S+|\b\S+ at \S+ ?(?:\.|dot).*", " ", text, flags=re.I)
    said = re.split(r"[\s,.!]+", text.strip())
    while said and said[0].lower().replace("'s", "") in NOT_NAMES | {"it", "first"}:
        said.pop(0)
    return _name_words(" ".join(said)) if len(said) <= 9 else ""


def _name_words(text: str) -> str:
    kept: list[str] = []
    for word in text.split():
        clean = word.strip(",.!?;:")
        if not re.fullmatch(r"[^\W\d_][^\W\d_'-]*", clean) or clean.lower() in NOT_NAMES | set(NUMBERS) | set(DIGITS):
            break
        kept.append(clean if clean != clean.lower() else clean.title())
        if clean != word or len(kept) == 3:
            break
    return " ".join(kept)


def reference(text: str) -> str:
    """A booking reference, typed ("CEEF7W") or spelled out ("C E E F 7 W")."""
    if found := re.search(r"\b(?=\d*[A-Z])[A-Z0-9]{6}\b", text):
        return found[0]
    tokens = [DIGITS.get(t, t) if t != "o" else t for t in re.findall(r"\w+", text.lower())]
    run = ""
    for token in [*tokens, "end"]:
        if len(token) == 1:
            run += token
        else:
            if len(run) >= 6 and re.search(r"[a-z]", run):
                return run[-6:].upper()
            run = ""
    return ""


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("colour", "color"))


def service(text: str, services: list[dict[str, Any]]) -> str:
    """The service they mean: "check up", "hair cut" and "a clean" all work. Empty if it is not clear."""
    whole = _squash(text)
    for item in sorted(services, key=lambda s: -len(s["name"])):
        if _squash(item["name"]) in whole:
            return str(item["name"])
    said = [_squash(w) for w in re.findall(r"[\w']+", text) if len(w) > 2]
    scores = {}
    for item in services:
        words = [_squash(w) for w in re.findall(r"\w+", item["name"]) if len(w) > 3 and w.lower() not in VAGUE]
        scores[item["name"]] = sum(any(_same(w, s) for s in said) for w in words)
    best = [n for n, score in scores.items() if score and score == max(scores.values())]
    return best[0] if len(best) == 1 else ""


def _same(word: str, said: str) -> bool:
    stem = re.sub(r"(ing|es|s|ed)$", "", word)
    return (len(stem) > 3 and said.startswith(stem) or said == "cut" and word.endswith("cut")
            or len(said) > 4 and difflib.SequenceMatcher(None, word, said).ratio() > 0.84)
