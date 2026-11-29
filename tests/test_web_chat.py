"""Test kênh web local: /chat enqueue, hub SSE, history, trang chat."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.channels import web
from app.core import queue as job_queue
from app.main import app


@pytest.fixture(autouse=True)
def _clean_state():
    job_queue._reset_for_tests()
    while web._subscribers:
        web._subscribers.pop()
    yield
    job_queue._reset_for_tests()
    while web._subscribers:
        web._subscribers.pop()


@pytest.fixture
def client():
    # KHÔNG dùng context manager → lifespan/init_db/worker không chạy (D3)
    return TestClient(app)


def _queue_snapshot() -> list:
    items = []
    while True:
        try:
            items.append(job_queue._queue.get_nowait())
            job_queue._queue.task_done()
        except Exception:
            return items


# ── trang chat ───────────────────────────────────────────────

def test_index_serves_chat_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Nexus AI" in response.text
    assert "/chat/stream" in response.text  # page có EventSource


# ── POST /chat ───────────────────────────────────────────────

def test_chat_enqueues_web_user(client):
    response = client.post("/chat", json={"text": "xin chào"})
    assert response.status_code == 202
    items = _queue_snapshot()
    assert len(items) == 1
    assert (items[0].channel, items[0].user_id, items[0].username) == ("web", "local", "local")
    assert items[0].text == "xin chào"


def test_chat_strips_whitespace(client):
    response = client.post("/chat", json={"text": "  đếm  ký tự  "})
    assert response.status_code == 202
    assert _queue_snapshot()[0].text == "đếm  ký tự"


def test_chat_blank_400(client):
    assert client.post("/chat", json={"text": "\t\n "}).status_code == 400
    assert _queue_snapshot() == []


def test_chat_queue_full_503(client, monkeypatch):
    monkeypatch.setattr(
        web, "enqueue", lambda msg: (_ for _ in ()).throw(job_queue.QueueFullError())
    )
    response = client.post("/chat", json={"text": "x"})
    assert response.status_code == 503
    assert "Hàng đợi" in response.json()["detail"]


# ── hub SSE ──────────────────────────────────────────────────

def test_hub_publish_reaches_subscriber():
    async def scenario():
        queue = web.subscribe()
        web.publish("xin")
        payload = await asyncio.wait_for(queue.get(), timeout=1)
        assert json.loads(payload) == {"text": "xin"}
        web.unsubscribe(queue)
        assert queue not in web._subscribers

    asyncio.run(scenario())


def test_hub_publish_to_all_tabs():
    async def scenario():
        q1, q2 = web.subscribe(), web.subscribe()
        web.publish("cho cả hai")
        assert json.loads(await q1.get())["text"] == "cho cả hai"
        assert json.loads(await q2.get())["text"] == "cho cả hai"
        web.unsubscribe(q1)
        web.unsubscribe(q2)

    asyncio.run(scenario())


def test_hub_publish_no_subscriber_is_noop():
    web.publish("không có ai nghe")  # không ném lỗi


def test_send_text_dispatches_to_hub():
    async def scenario():
        queue = web.subscribe()
        await web.send_text("local", "nhắc bạn uống nước", proactive=True)
        assert json.loads(await queue.get())["text"] == "nhắc bạn uống nước"
        web.unsubscribe(queue)

    asyncio.run(scenario())


def test_base_dispatcher_web_channel(monkeypatch):
    from app.channels import base

    send = AsyncMock()
    monkeypatch.setattr("app.channels.web.send_text", send)
    asyncio.run(base.send_text("web", "local", "ok", proactive=True))
    send.assert_awaited_once_with("local", "ok", proactive=True)


def test_base_dispatcher_unknown_channel():
    from app.channels import base

    with pytest.raises(ValueError, match="Kênh không hỗ trợ"):
        asyncio.run(base.send_text("telegram", "u", "x"))


# ── GET /chat/stream (SSE) ───────────────────────────────────

def test_stream_content_type_and_heartbeat(client):
    with client.stream("GET", "/chat/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        # đóng kết nối ngay — generator finally → unsubscribe
    assert web._subscribers == set()


# ── GET /chat/history ────────────────────────────────────────

@pytest.mark.db
def test_history_empty_before_any_chat(db_run):
    async def scenario(session):
        # chưa có user local → endpoint trả rỗng (gọi trong loop của db_run)
        client = TestClient(app)
        response = client.get("/chat/history")
        assert response.status_code == 200
        assert response.json() == {"messages": []}

    db_run(scenario)


@pytest.mark.db
def test_history_returns_recent_messages(db_run):
    from app.database.repository import ConversationRepository, UserRepository

    async def scenario(session):
        user = await UserRepository(session).get_or_create("web", "local", "local")
        conversation = await ConversationRepository(session).get_or_create(user.id)
        await ConversationRepository(session).add_message(conversation.id, "user", "hi")
        await ConversationRepository(session).add_message(conversation.id, "assistant", "chào bạn")

        client = TestClient(app)
        response = client.get("/chat/history")
        assert response.status_code == 200
        messages = response.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert [m["content"] for m in messages] == ["hi", "chào bạn"]

    db_run(scenario)
