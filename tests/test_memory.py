from frontdesk import chat, db, memory
from tests.conftest import book, new_business, use_claude

KEY = memory.key_for("browser", "a" * 48)


async def talk(business, *texts, key=KEY):
    conversation_id = chat.start(business, "chat", customer_key=key)
    row = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
    for text in texts:
        await chat.handle(business, row, text)
    return row


def go_quiet():
    db.run("UPDATE conversations SET updated_at = updated_at - 1000")


async def test_notes_are_written_after_a_chat_and_used_in_the_next(clinic, claude):
    use_claude(clinic)
    claude.notes = {"name": "Sam", "notes": ["Prefers mornings"]}
    await talk(clinic, "Hi")
    assert await memory.learn_from_finished() == 0   # still talking
    go_quiet()
    assert await memory.learn_from_finished() == 1
    assert await memory.learn_from_finished() == 0   # only once for each chat
    await talk(clinic, "Hello again")
    assert "Prefers mornings" in claude.main[-1]["system"][-1]["text"]
    await talk(clinic, "Hello", key=memory.key_for("browser", "b" * 48))
    assert "Prefers mornings" not in claude.main[-1]["system"][-1]["text"]


async def test_private_things_are_never_kept(clinic, claude):
    use_claude(clinic)
    claude.notes = {"name": "Sam", "notes": ["Is pregnant", "Has diabetes", "Card 4242424242424242", "Likes tea"]}
    await talk(clinic, "Hi")
    go_quiet()
    await memory.learn_from_finished()
    assert memory.customer(clinic, KEY)["notes"] == ["Likes tea"]


async def test_forget_me(clinic):
    row = await talk(clinic, "I prefer afternoons.")
    go_quiet()
    await memory.learn_from_finished()
    assert memory.customer(clinic, KEY)["notes"]
    await chat.handle(clinic, row, "Please forget me")
    assert memory.customer(clinic, KEY) is None
    go_quiet()
    await memory.learn_from_finished()
    assert memory.customer(clinic, KEY) is None      # and it does not come back


async def test_turned_off_means_nothing_is_kept():
    b = new_business(remember=False)
    await talk(b, "I prefer afternoons.")
    go_quiet()
    await memory.learn_from_finished()
    assert db.all_rows("SELECT * FROM customers") == []


async def test_businesses_do_not_share_notes(clinic):
    await talk(clinic, "I prefer afternoons.")
    go_quiet()
    await memory.learn_from_finished()
    assert memory.customer(new_business(), KEY) is None


async def test_bookings_in_memory_come_from_the_database(clinic):
    row = await talk(clinic, "I prefer afternoons.")
    saved = book(clinic, conversation_id=row["id"])
    go_quiet()
    await memory.learn_from_finished()
    assert saved["ref"] in memory.known(clinic, KEY)
    db.run("UPDATE bookings SET status = 'cancelled'")
    assert saved["ref"] not in memory.known(clinic, KEY)


async def test_old_notes_are_deleted(clinic):
    await talk(clinic, "I prefer afternoons.")
    go_quiet()
    await memory.learn_from_finished()
    db.run("UPDATE customers SET seen_at = seen_at - ?", memory.FORGET_AFTER + 10)
    await memory.learn_from_finished()
    assert memory.customer(clinic, KEY) is None
