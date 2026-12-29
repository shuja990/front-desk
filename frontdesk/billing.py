"""Plans, monthly limits and payments through Stripe.

Without Stripe keys everything is unlimited, which is what you want when running it yourself.
"""

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

import httpx

from . import config, db

# Example prices. The amount charged is whatever you set in Stripe, so keep the two the same.
PLANS: dict[str, dict[str, Any]] = {
    "free": {"name": "Free", "price": "$0", "replies": 100},
    "starter": {"name": "Starter", "price": "$29", "replies": 1500},
    "pro": {"name": "Pro", "price": "$79", "replies": 10000},
}


class PaymentError(Exception):
    pass


def enabled() -> bool:
    return bool(config.STRIPE_SECRET_KEY)


def used_this_month(business_id: int) -> int:
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    row = db.one("SELECT COUNT(*) AS n FROM runs WHERE business_id = ? AND created_at >= ?",
                 business_id, int(start.timestamp()))
    return row["n"] if row else 0


def over_limit(business: dict[str, Any]) -> bool:
    return enabled() and used_this_month(business["id"]) >= PLANS[business["plan"]]["replies"]


async def checkout(business: dict[str, Any], plan: str) -> str:
    """Returns the Stripe page where the owner pays."""
    price = config.STRIPE_PRICES.get(plan)
    if not enabled() or not price:
        raise PaymentError("Payments are not set up on this server.")
    back = f"{config.PUBLIC_URL}/app#plan"
    if business["plan"] != "free":
        # Already paying. A second checkout would charge twice, so change the plan they have.
        return await _stripe("billing_portal/sessions",
                             {"customer": business["stripe_customer"], "return_url": back})
    data = {
        "mode": "subscription", "success_url": back, "cancel_url": back,
        "line_items[0][price]": price, "line_items[0][quantity]": "1",
        "client_reference_id": str(business["id"]), "metadata[plan]": plan,
    }
    data |= {"customer": business["stripe_customer"]} if business["stripe_customer"] \
        else {"customer_email": business["email"]}
    return await _stripe("checkout/sessions", data)


async def _stripe(what: str, data: dict[str, str]) -> str:
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            reply = await client.post(f"https://api.stripe.com/v1/{what}", data=data,
                                      auth=(config.STRIPE_SECRET_KEY, ""))
        reply.raise_for_status()
    except httpx.HTTPError:
        raise PaymentError("The payment page could not be opened. Try again.") from None
    return reply.json()["url"]


def check_signature(body: bytes, header: str) -> dict[str, Any]:
    """Proves the message really came from Stripe. Otherwise anyone could give themselves Pro."""
    pairs = [p.split("=", 1) for p in header.split(",") if "=" in p]
    stamp = next((v for k, v in pairs if k == "t"), "")
    expected = hmac.new(config.STRIPE_WEBHOOK_SECRET.encode(), stamp.encode() + b"." + body,
                        hashlib.sha256).hexdigest()
    good = any(k == "v1" and hmac.compare_digest(v, expected) for k, v in pairs)
    if not config.STRIPE_WEBHOOK_SECRET or not good or not stamp.isdigit() \
            or abs(db.now() - int(stamp)) > 300:
        raise PaymentError("Bad signature")
    return json.loads(body)


def handle(event: dict[str, Any]) -> None:
    item = event["data"]["object"]
    if event["type"] == "checkout.session.completed" and item.get("payment_status") != "unpaid":
        plan = (item.get("metadata") or {}).get("plan")
        if plan in PLANS and item.get("client_reference_id"):
            db.run("UPDATE businesses SET plan = ?, stripe_customer = ? WHERE id = ?",
                   plan, item.get("customer"), int(item["client_reference_id"]))
    elif event["type"] == "customer.subscription.updated":
        price = item["items"]["data"][0]["price"]["id"]
        plan = next((p for p, known in config.STRIPE_PRICES.items() if known and known == price), None)
        if plan and item.get("status") in ("active", "trialing", "past_due"):
            db.run("UPDATE businesses SET plan = ? WHERE stripe_customer = ?", plan, item["customer"])
    elif event["type"] == "customer.subscription.deleted":
        db.run("UPDATE businesses SET plan = 'free' WHERE stripe_customer = ?", item["customer"])
