"""Skills: short how-to guides that the AI opens only when it needs them.

Putting every instruction in front of the AI all the time costs money and makes it miss
things. So it sees a list of titles, and reads a guide in full only when it is useful.
The general ones are files in the skills folder. Owners can add their own.
"""

from functools import cache
from typing import Any

from . import config, db


@cache
def built_in() -> tuple[dict[str, str], ...]:
    found = []
    for path in sorted((config.ROOT / "skills").glob("*.md")):
        _, head, body = path.read_text().split("---\n", 2)
        fields = dict(line.split(":", 1) for line in head.strip().splitlines())
        found.append({"name": fields["name"].strip(), "when": fields["when"].strip(),
                      "label": fields.get("label", "").strip(), "steps": body.strip()})
    return tuple(found)


def for_business(business_id: int) -> list[dict[str, Any]]:
    """The owner's skills, then the built in ones they have not replaced."""
    own = db.all_rows("SELECT id, name, when_to_use AS 'when', steps FROM skills "
                      "WHERE business_id = ? ORDER BY id", business_id)
    names = {s["name"].lower() for s in own}
    return own + [dict(s) for s in built_in() if s["name"].lower() not in names]


def for_label(business_id: int, label: str) -> dict[str, Any] | None:
    """When the classifier already knows what this is, open the guide straight away."""
    usual = next((s for s in built_in() if s["label"] and s["label"] == label), None)
    if not usual:
        return None
    return next(s for s in for_business(business_id) if s["name"].lower() == usual["name"].lower())
