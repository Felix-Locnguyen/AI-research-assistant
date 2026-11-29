"""REST API /api — auth + endpoint (đọc + xóa). Cross-loop: NullPool cho phép
asyncio.run(seed) → sync TestClient → asyncio.run(truncate)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core import config
from app.main import app
from tests.conftest import _TABLES, _TEST_ENGINE, _TEST_SESSION, _db_ready, _postgres_reachable

TEST_API_KEY = "test-key-abc123"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config.settings, "api_key", TEST_API_KEY)
    return TestClient(app)  # KHÔNG context manager — không chạy lifespan


@pytest.fixture
def headers():
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture
def seeded_db(_db_ready):
    """TRUNCATE+seed bằng asyncio.run → yield (test chạy TestClient sync) → TRUNCATE lại.

    An toàn cross-loop nhờ NullPool: mỗi checkout tạo conn mới trong loop hiện tại.
    """
    if not _postgres_reachable():
        pytest.skip("Postgres không khả dụng")

    async def _truncate() -> None:
        async with _TEST_ENGINE.begin() as conn:
            await conn.execute(text(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY CASCADE"))

    async def _seed() -> dict:
        from app.database.repository import (
            ArticleRepository,
            ConversationRepository,
            MemoryRepository,
            ReminderRepository,
            UserRepository,
        )

        async with _TEST_SESSION() as session:
            users = UserRepository(session)
            u1 = await users.get_or_create("telegram", "u1", "alice")
            u2 = await users.get_or_create("telegram", "u2", "bob")
            await users.set_preference(u1.id, "timezone", "Asia/Ho_Chi_Minh")
            crepo = ConversationRepository(session)
            conv = await crepo.get_or_create(u1.id)
            await crepo.add_message(conv.id, "user", "xin chào")
            await crepo.add_message(conv.id, "assistant", "chào bạn")
            m1 = await MemoryRepository(session).add(u1.id, "thích cà phê buổi sáng")
            m2 = await MemoryRepository(session).add(u2.id, "ký ức của bob")
            future = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=3)
            r1 = await ReminderRepository(session).add(u1.id, "uống nước", future)
            r2 = await ReminderRepository(session).add(u2.id, "gọi điện cho sếp", future)
            a1 = await ArticleRepository(session).add(
                title="Bài test", url="https://example.com/a", user_id=u1.id
            )
            return {
                "u1": u1.id, "u2": u2.id,
                "mem1": m1.id, "mem2": m2.id,
                "rem1": r1.id, "rem2": r2.id,
                "art1": a1.id,
            }

    async def _seed_all() -> dict:
        await _truncate()
        return await _seed()

    ids = asyncio.run(_seed_all())
    yield ids
    asyncio.run(_truncate())


# ═══════════════════ auth (không cần PG) ═══════════════════

def test_api_disabled_returns_404(monkeypatch):
    monkeypatch.setattr(config.settings, "api_key", "")
    c = TestClient(app)
    assert c.get("/api/stats").status_code == 404
    assert c.get("/api/stats", headers={"X-API-Key": "x"}).status_code == 404


def test_missing_api_key_returns_401(client):
    response = client.get("/api/stats")
    assert response.status_code == 401
    assert "Thiếu" in response.json()["detail"]


def test_wrong_api_key_returns_401(client):
    response = client.get("/api/stats", headers={"X-API-Key": "sai"})
    assert response.status_code == 401
    assert "Sai" in response.json()["detail"]


def test_correct_api_key_returns_200_stats(client, headers):
    response = client.get("/api/stats", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body["queue"]) == {"pending", "dead_letters"}
    assert isinstance(body["errors"], int)


# ═══════════════════ GET (db) ═══════════════════

@pytest.mark.db
def test_list_users_returns_seeded(client, headers, seeded_db):
    response = client.get("/api/users", headers=headers)
    assert response.status_code == 200
    users = response.json()
    assert len(users) >= 2
    ids = {u["id"] for u in users}
    assert seeded_db["u1"] in ids and seeded_db["u2"] in ids
    sample = users[0]
    assert {"channel", "channel_user_id", "created_at"} <= set(sample)


@pytest.mark.db
def test_get_user_detail_200(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["channel_user_id"] == "u1"
    assert body["username"] == "alice"


@pytest.mark.db
def test_get_user_not_found_404(client, headers, seeded_db):
    assert client.get("/api/users/999999", headers=headers).status_code == 404


@pytest.mark.db
def test_get_preferences_200(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}/preferences", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"timezone": "Asia/Ho_Chi_Minh"}


@pytest.mark.db
def test_get_memories_200(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}/memories", headers=headers)
    assert response.status_code == 200
    memories = response.json()
    assert any(m["content"] == "thích cà phê buổi sáng" for m in memories)
    assert {"id", "created_at"} <= set(memories[0])


@pytest.mark.db
def test_get_reminders_200(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}/reminders", headers=headers)
    assert response.status_code == 200
    reminders = response.json()
    assert len(reminders) >= 1
    assert "remind_at" in reminders[0]
    assert reminders[0]["is_done"] is False


@pytest.mark.db
def test_get_articles_200(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}/articles", headers=headers)
    assert response.status_code == 200
    assert any(a["url"] == "https://example.com/a" for a in response.json())


@pytest.mark.db
def test_get_messages_200_ordered(client, headers, seeded_db):
    response = client.get(f"/api/users/{seeded_db['u1']}/messages", headers=headers)
    assert response.status_code == 200
    messages = response.json()
    assert len(messages) == 2
    assert [m["role"] for m in messages] == ["user", "assistant"]


@pytest.mark.db
def test_get_messages_no_conversation_returns_empty(client, headers, seeded_db):
    # u2 cố ý KHÔNG có conversation
    response = client.get(f"/api/users/{seeded_db['u2']}/messages", headers=headers)
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.db
def test_get_messages_unknown_user_404(client, headers, seeded_db):
    assert client.get("/api/users/999999/messages", headers=headers).status_code == 404


# ═══════════════════ DELETE (db) ═══════════════════

@pytest.mark.db
def test_delete_memory_200_and_gone(client, headers, seeded_db):
    url = f"/api/users/{seeded_db['u1']}/memories/{seeded_db['mem1']}"
    response = client.delete(url, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"deleted": True}

    remaining = client.get(f"/api/users/{seeded_db['u1']}/memories", headers=headers).json()
    assert all(m["id"] != seeded_db["mem1"] for m in remaining)
    # mem2 (user 2) không bị ảnh hưởng
    other = client.get(f"/api/users/{seeded_db['u2']}/memories", headers=headers).json()
    assert any(m["id"] == seeded_db["mem2"] for m in other)


@pytest.mark.db
def test_delete_memory_unknown_404(client, headers, seeded_db):
    response = client.delete(f"/api/users/{seeded_db['u1']}/memories/999999", headers=headers)
    assert response.status_code == 404


@pytest.mark.db
def test_delete_memory_cross_user_404(client, headers, seeded_db):
    # mem2 thuộc u2 — u1 không xóa được
    url = f"/api/users/{seeded_db['u1']}/memories/{seeded_db['mem2']}"
    assert client.delete(url, headers=headers).status_code == 404
    other = client.get(f"/api/users/{seeded_db['u2']}/memories", headers=headers).json()
    assert any(m["id"] == seeded_db["mem2"] for m in other)


@pytest.mark.db
def test_delete_reminder_200_and_gone(client, headers, seeded_db):
    url = f"/api/users/{seeded_db['u1']}/reminders/{seeded_db['rem1']}"
    response = client.delete(url, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    remaining = client.get(f"/api/users/{seeded_db['u1']}/reminders", headers=headers).json()
    assert all(r["id"] != seeded_db["rem1"] for r in remaining)


@pytest.mark.db
def test_delete_reminder_unknown_404(client, headers, seeded_db):
    response = client.delete(f"/api/users/{seeded_db['u1']}/reminders/999999", headers=headers)
    assert response.status_code == 404


@pytest.mark.db
def test_delete_reminder_cross_user_404(client, headers, seeded_db):
    url = f"/api/users/{seeded_db['u1']}/reminders/{seeded_db['rem2']}"
    assert client.delete(url, headers=headers).status_code == 404
    other = client.get(f"/api/users/{seeded_db['u2']}/reminders", headers=headers).json()
    assert any(r["id"] == seeded_db["rem2"] for r in other)
