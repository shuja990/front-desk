"""What the AI is given to read: the right things, in the right order, within the limits."""

import json

from frontdesk import chat, context, db, security
from tests.conftest import book, new_business, next_day, use_claude


def ready(business, text="Hello", before=(), label="question", **conversation):
    row = {"id": "c", "channel": "chat", "contact": "", "customer_key": "", "summary": ""} | conversation
    services = db.all_rows("SELECT * FROM services WHERE business_id = ?", business["id"])
    return context.build(business, services, [], 0, row, list(before), text, label)


def test_the_fixed_part_is_the_same_for_every_customer(clinic):
    one = ready(clinic, "Is there parking?")
    two = ready(clinic, "Cancel it", label="change_booking", contact="+447700900123", summary="Wants a cleaning.")
    assert one.fixed == two.fixed
    assert "Wants a cleaning." in two.changing and "+447700900123" in two.changing
    assert "Now:" not in one.fixed   # the time changes, so it must not break the cache


def test_every_part_stays_within_its_limit():
    long = "word " * 5000
    b = new_business(about=long, faqs=[{"q": f"Question {i}?", "a": long[:1400]} for i in range(100)])
    for i in range(100):
        db.run("INSERT INTO services (business_id, name, minutes, price, description) VALUES (?, ?, 30, '$1', ?)",
               b["id"], f"Service {i}", "x" * 300)
    before = [{"sender": "customer" if i % 2 == 0 else "ai", "text": "y" * 2000} for i in range(40)]
    result = ready(b, "Question 7?", before, summary="z" * 9000)
    limits = {"Business details": "about", "Services": "services", "Questions and answers": "faqs",
              "Chat summary": "summary"}
    sizes = {s["name"]: s["tokens"] for s in result.sizes}
    for name, limit in limits.items():
        assert sizes[name] <= context.LIMITS[limit] + 15, name
    assert sum(sizes.values()) < 9000
    assert "(There is more that is not shown here.)" in result.fixed


def test_a_long_question_list_is_searched_not_pasted():
    faqs = [{"q": f"Do you sell product number {i}?", "a": "Yes. " + "Detail. " * 20} for i in range(60)]
    faqs.append({"q": "Is there a wheelchair ramp?", "a": "Yes, at the side door."})
    b = new_business(faqs=faqs)
    asked = ready(b, "I use a wheelchair, can I get in?")
    assert "side door" in asked.changing and "side door" not in asked.fixed
    assert "product number" not in asked.changing


def test_old_messages_drop_first_and_the_chat_starts_with_the_customer(clinic):
    before = [{"sender": "customer" if i % 2 == 0 else "ai", "text": f"message {i} " + "x" * 1500} for i in range(30)]
    history = ready(clinic, before=before).history
    assert history[0].kind == "request" and len(history) < 12
    assert "message 29" in str(history[-1])


async def test_the_real_request_to_claude(clinic, claude):
    """Checks the exact bytes we would send: cache marks, order, and no forced tool choice."""
    use_claude(clinic)
    conversation_id = chat.start(clinic, "chat")
    row = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
    claude.replies = ["Yes, free parking.", "A cleaning is $85."]
    assert await chat.handle(clinic, row, "Is there parking?") == "Yes, free parking."
    await chat.handle(clinic, row, "How much is a cleaning?")
    first, second = claude.main
    assert first["model"] == "claude-opus-5-6" and claude.requests[0]["model"] == "claude-haiku-5-5"
    assert first["tool_choice"] == {"type": "auto"}          # this model refuses a forced tool
    assert "temperature" not in first and first["thinking"]["type"] == "adaptive"
    assert "cache_control" in first["system"][0] and "cache_control" not in first["system"][-1]
    assert first["system"][0] == second["system"][0] and first["tools"] == second["tools"]
    assert first["system"][-1]["text"].startswith("Now:")
    assert [m["role"] for m in second["messages"]] == ["user", "assistant", "user"]
    run = db.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    assert run["cached_tokens"] == 100 and {"name": "Rules"}.items() <= json.loads(run["context"])[0].items()


async def test_a_long_chat_is_shortened_but_the_booking_is_still_exact(clinic, claude):
    use_claude(clinic)
    conversation_id = chat.start(clinic, "chat")
    row = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
    saved = book(clinic, next_day(clinic, 2), conversation_id=conversation_id)
    claude.summary = "The customer likes mornings."
    for i in range(14):
        await chat.handle(clinic, row, f"Message number {i}")
    await __import__("asyncio").gather(*chat._running)
    await chat.handle(clinic, row, "When is it?")
    last = claude.main[-1]
    assert len(last["messages"]) < 26 and "Message number 0" not in json.dumps(last)
    changing = last["system"][-1]["text"]
    assert "likes mornings" in changing and saved["ref"] in changing
    # The summary is only written once for the same messages.
    assert sum("summary" in json.dumps(r.get("output_config", {})) for r in claude.requests) == 1


async def test_a_failed_summary_loses_nothing(clinic, claude):
    from frontdesk import memory
    use_claude(clinic)
    conversation_id = chat.start(clinic, "chat")
    for i in range(30):
        chat.save(conversation_id, "customer" if i % 2 == 0 else "ai", f"m{i}")
    security.save_connection(clinic["id"], "ai", {"provider": "anthropic", "key": "k", "model": "claude-opus-5-6",
                                                  "small_model": ""})
    claude.answer = lambda body: (401, [])
    assert await memory.shorten(clinic, conversation_id) is False
    assert db.one("SELECT summary_upto FROM conversations WHERE id = ?", conversation_id)["summary_upto"] == 0
