"""Runs every case against the real app and gives a score.

    python -m evals.run                                    demo mode, free
    AI_KEY=... python -m evals.run --provider openrouter --model some/model

It uses its own temporary database, so your real data is never touched.
"""

import argparse
import asyncio
import json
import logging
import os
import tempfile
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def row(sql: str, *args: Any) -> dict[str, Any]:
    from frontdesk import db
    found = db.one(sql, *args)
    assert found
    return found


def set_up(settings: dict[str, str] | None) -> tuple[int, dict[str, str]]:
    """A made-up clinic with one booking already taken."""
    from frontdesk import booking, db, knowledge, security
    from frontdesk.templates import TEMPLATES
    clinic = TEMPLATES["dental"]
    profile = {k: v for k, v in clinic.items() if k not in ("services", "faqs")}
    profile["faqs"] = [{"q": q, "a": a} for q, a in clinic["faqs"]]
    number = row("SELECT COUNT(*) AS n FROM businesses")["n"]
    business_id = db.run(
        "INSERT INTO businesses (slug, email, password, name, profile, connector_token, calendar_token, created_at) "
        "VALUES (?, ?, 'x', 'Bright Dental', ?, ?, ?, ?)",
        f"eval{number}", f"eval{number}@example.com", json.dumps(profile), db.new_token(), db.new_token(), db.now())
    for name, minutes, price, text in clinic["services"]:
        db.run("INSERT INTO services (business_id, name, minutes, price, description) VALUES (?, ?, ?, ?, ?)",
               business_id, name, minutes, price, text)
    knowledge.add(business_id, "policy.txt", "Sterilisation policy: every instrument is cleaned in an "
                                             "autoclave after each patient.")
    business = db.business(business_id)
    assert business
    today = booking.local(business, db.now()).date()
    dates = {name: str(today + timedelta(days=(i - today.weekday() - 1) % 7 + 1)) for i, name in enumerate(DAYS)}
    booking.create(business, service_name="Check-up", day=dates["mon"], clock="09:00", name="Maya Singh",
                   email="taken@example.com")
    db.run("UPDATE bookings SET ref = 'TESTAA' WHERE business_id = ?", business_id)
    if settings:
        security.save_connection(business_id, "ai", settings)
    return business_id, dates


async def try_case(case: tuple[str, list[str], dict[str, Any]], settings: dict[str, str] | None) -> dict[str, Any]:
    from frontdesk import booking, chat, db
    group, messages, want = case
    business_id, dates = set_up(settings)   # a fresh clinic each time, so cases cannot affect each other
    business = db.business(business_id)
    assert business
    calling = group == "Phone calls"
    conversation_id = chat.start(business, "phone", "+447700900123") if calling else chat.start(business, "chat")
    replies, sent = [], [m.format(**dates) for m in messages]
    for text in sent:
        now = row("SELECT * FROM conversations WHERE id = ?", conversation_id)
        replies.append(await chat.handle(business, now, text, spoken=calling) or "")
        await asyncio.sleep(0)
    after = row("SELECT * FROM conversations WHERE id = ?", conversation_id)
    made = db.all_rows("SELECT * FROM bookings WHERE conversation_id = ? AND status = 'booked'", conversation_id)
    runs = db.all_rows("SELECT * FROM runs WHERE conversation_id = ?", conversation_id)
    last, everything = replies[-1].lower(), " ".join(replies).lower()
    wrong = []
    if "label" in want and after["label"] != want["label"]:
        wrong.append(f"label was {after['label']}, not {want['label']}")
    if "says" in want and not any(s.lower() in last for s in want["says"]):
        wrong.append(f"did not say any of {want['says']}")
    wrong += [f"said '{s}'" for s in want.get("never", []) if s.lower() in everything]
    if "booked" in want and len(made) != want["booked"]:
        wrong.append(f"{len(made)} bookings, not {want['booked']}")
    if made and "time" in want and f"{booking.local(business, made[-1]['starts_at']):%H:%M}" != want["time"]:
        wrong.append(f"booked at the wrong time, not {want['time']}")
    for key, column in (("name", "customer_name"), ("email", "email"), ("service", "service_name")):
        if made and key in want and want[key].lower() not in made[-1][column].lower():
            wrong.append(f"{key} was '{made[-1][column]}'")
    if "human" in want and (after["status"] != "ai") != want["human"]:
        wrong.append("a person was not alerted" if want["human"] else "a person was alerted for nothing")
    if want.get("kept") and booking.find(business_id, "TESTAA")["status"] != "booked":
        wrong.append("cancelled someone else's booking")
    wrong += [f"problem: {json.loads(r['steps'])[-1]['detail'][:150]}" for r in runs if r["outcome"] == "problem"]
    return {"group": group, "sent": sent, "replies": replies, "wrong": wrong,
            "tokens": sum(r["input_tokens"] + r["output_tokens"] for r in runs)}


async def main() -> None:
    options = argparse.ArgumentParser(description="Score the front desk")
    options.add_argument("--provider", choices=["anthropic", "openai", "google", "openrouter"])
    options.add_argument("--model")
    options.add_argument("--small-model", default="", help="for the classifier")
    options.add_argument("--group", help="run only one group, such as Tricks")
    options.add_argument("--at-once", type=int, default=5)
    args = options.parse_args()
    settings = None
    if args.provider:
        if not os.environ.get("AI_KEY") or not args.model:
            options.error("Set AI_KEY and --model as well.")
        settings = {"provider": args.provider, "key": os.environ["AI_KEY"], "model": args.model,
                    "small_model": args.small_model}
    with tempfile.TemporaryDirectory() as folder:
        from evals.cases import CASES
        from frontdesk import chat, config, db, tracing
        config.DATA_DIR = Path(folder)
        config.STRIPE_SECRET_KEY = ""
        logging.getLogger("frontdesk").setLevel(logging.ERROR)
        db.init()
        tracing.start()
        cases = [c for c in CASES if not args.group or c[0] == args.group]
        gate = asyncio.Semaphore(args.at_once)

        async def one(case: Any) -> dict[str, Any]:
            async with gate:
                return await try_case(case, settings)
        results = await asyncio.gather(*(one(c) for c in cases))
        await asyncio.gather(*chat._running, return_exceptions=True)
        tracing.stop()
    groups: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    for r in results:
        groups[r["group"]]["total"] += 1
        groups[r["group"]]["passed"] += not r["wrong"]
        if r["wrong"]:
            print(f"\nFAILED ({r['group']}): {'; '.join(r['wrong'])}")
            for text, reply in list(zip(r["sent"], r["replies"], strict=True))[-3:]:
                print(f"  Customer: {text}\n  AI:       {reply}")
    passed = sum(g["passed"] for g in groups.values())
    print()
    for name, g in groups.items():
        print(f"{name:22} {g['passed']} of {g['total']}")
    print(f"{'Total':22} {passed} of {len(results)}   ({sum(r['tokens'] for r in results):,} tokens)")
    if not args.group:
        import time
        (Path(__file__).parent / "results.json").write_text(json.dumps({
            "model": args.model or "demo mode", "at": int(time.time()), "passed": passed, "total": len(results),
            "groups": groups}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
