"""MCP in both directions over a real connection, and Langfuse tracing."""

import asyncio
import json
import threading
import time

import pytest
import uvicorn
from pydantic_ai.mcp import MCPToolset

from frontdesk import chat, config, db, security, tracing
from tests.conftest import book, new_business, next_day, use_claude


async def test_mcp_both_ways(claude, monkeypatch):
    from frontdesk.main import app
    monkeypatch.setattr(config, "ALLOW_PRIVATE_NETWORK", True)
    b, other = new_business(), new_business()
    row = book(other, email="private@example.com")
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/connect"
    try:
        # In: the owner's own Claude uses this business through the connector.
        async with MCPToolset(f"{base}/{b['connector_token']}/mcp") as tools:
            offered = {t.name: t.annotations for t in await tools.list_tools()}
            assert len(offered) == 10
            assert offered["recent_chats"].read_only_hint and offered["cancel_booking"].destructive_hint
            chat.save(chat.start(b, "phone", "+447700900123"), "customer", "Do you do whitening?")
            chat.save(chat.start(b, "chat"), "customer", "Typed on the website")
            calls = str(await tools.direct_call_tool("recent_chats", {"only_phone_calls": True}))
            assert "whitening" in calls and "Typed" not in calls
            with pytest.raises(Exception, match="No booking has that reference"):   # the reason reaches the owner
                await tools.direct_call_tool("call_with_reminder", {"reference": "NOPE00"})
            made = await tools.direct_call_tool("add_booking", {
                "service": "Cleaning", "date": next_day(b), "time": "10:00", "customer": "Ana", "email": "a@example.com"})
            found = await tools.direct_call_tool("list_bookings", {"date": next_day(b)})
            assert "Ana" in str(found) and "private@example.com" not in str(found), made
            try:
                stolen = str(await tools.direct_call_tool("cancel_booking", {"reference": row["ref"]}))
            except Exception as error:
                stolen = str(error)
            assert "Cancelled" not in stolen
        assert db.one("SELECT status FROM bookings WHERE id = ?", row["id"])["status"] == "booked"
        try:
            async with MCPToolset(f"{base}/wrong-secret/mcp") as tools:
                await tools.list_tools()
            raise AssertionError("a wrong secret was accepted")
        except AssertionError:
            raise
        except Exception:
            pass

        # Out: this business connects someone else's MCP server and allows one of its tools.
        use_claude(b)
        db.run("INSERT INTO sources (business_id, kind, name, secret, allowed, created_at) VALUES (?, 'mcp', 'Other', ?, ?, 1)",
               b["id"], security.lock({"url": f"{base}/{other['connector_token']}/mcp", "token": ""}),
               json.dumps({"tools": ["free_times"]}))
        conversation_id = chat.start(b, "chat")
        conversation = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
        claude.replies = [("tool1_free_times", {"service": "Check-up", "date": next_day(other)}), "09:00 is free."]
        assert await chat.handle(b, conversation, "What is free at the other place?") == "09:00 is free."
        names = [t["name"] for t in claude.main[0]["tools"]]
        assert "tool1_free_times" in names and "tool1_cancel_booking" not in names
        assert "Used " in db.one("SELECT steps FROM runs")["steps"]
        assert "09:00" in json.dumps(claude.main[1]["messages"][-1])

        # A server that is down must not break the chat.
        db.run("UPDATE sources SET secret = ?", security.lock({"url": "http://127.0.0.1:9/mcp", "token": ""}))
        claude.replies = ["Still here."]
        assert await chat.handle(b, conversation, "Hello?") == "Still here."
    finally:
        server.should_exit = True
        await asyncio.to_thread(thread.join, 10)


async def test_langfuse_gets_the_steps_but_not_the_words(clinic, claude):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    kept = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(kept))
    tracing.use(provider)
    use_claude(clinic)
    conversation_id = chat.start(clinic, "chat")
    row = db.one("SELECT * FROM conversations WHERE id = ?", conversation_id)
    claude.replies = [("search_documents", {"question": "pineapple"}), "No idea."]
    await chat.handle(clinic, row, "My secret word is pineapple")
    spans = kept.get_finished_spans()
    assert len({s.context.trace_id for s in spans}) == 1 and len(spans) >= 5
    top = next(s for s in spans if s.name == "reply")
    assert top.attributes["langfuse.trace.tags"] == ("chat", "question", "answered")
    everything = " ".join(s.to_json() for s in spans)
    assert "pineapple" not in everything and conversation_id not in everything and "gen_ai.usage" in everything
