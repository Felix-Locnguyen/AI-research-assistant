"""T62 — API tests qua TestClient: /health + /chat (KHÔNG chạy lifespan)."""

import pytest
from fastapi.testclient import TestClient

from app.core import queue as job_queue
from app.core.queue import QueueFullError
from app.main import app


@pytest.fixture(autouse=True)
def _clean_queue():
    import app.main as main_mod
    job_queue._reset_for_tests()
    main_mod._error_count = 0
    yield
    job_queue._reset_for_tests()
    main_mod._error_count = 0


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


# ── health ───────────────────────────────────────────────────

@pytest.mark.db
def test_health_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["queue"] == {"pending": 0, "dead_letters": 0}
    assert body["errors"] == 0


def test_health_degraded_when_db_down(client, monkeypatch):
    from unittest.mock import AsyncMock
    monkeypatch.setattr("app.main._db_ok", AsyncMock(return_value=False))
    response = client.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["db"] == "error"
    assert set(body["queue"]) == {"pending", "dead_letters"}


def test_error_count_increments_and_visible_in_health(client, monkeypatch):
    def _boom(msg):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.channels.web.enqueue", _boom)
    c = TestClient(app, raise_server_exceptions=False)
    r = c.post("/chat", json={"text": "x"})
    assert r.status_code == 500
    # health có thể 503 khi không PG — chỉ assert trường errors
    h = client.get("/health")
    assert h.json()["errors"] >= 1


def test_request_logging_excludes_health(client, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="app.main"):
        client.get("/health")
    assert not any("/health" in r.getMessage() for r in caplog.records)


def test_request_logging_chat(client, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="app.main"):
        client.post("/chat", json={"text": "xin chào"})
    assert any("POST /chat -> 202" in r.getMessage() for r in caplog.records)


# ── /chat ────────────────────────────────────────────────────

def test_chat_enqueues(client):
    response = client.post("/chat", json={"text": "xin chào"})
    assert response.status_code == 202
    assert response.json() == {"status": "queued"}
    items = _queue_snapshot()
    assert len(items) == 1
    assert items[0].channel == "web"
    assert items[0].user_id == "local"
    assert items[0].text == "xin chào"


def test_chat_blank_text_400(client):
    response = client.post("/chat", json={"text": "   "})
    assert response.status_code == 400
    assert _queue_snapshot() == []


def test_chat_missing_text_422(client):
    response = client.post("/chat", json={})
    assert response.status_code == 422
    assert _queue_snapshot() == []


def test_chat_queue_full_503(client, monkeypatch):
    def _full(msg):
        raise QueueFullError()

    monkeypatch.setattr("app.channels.web.enqueue", _full)
    response = client.post("/chat", json={"text": "x"})
    assert response.status_code == 503
    assert "Hàng đợi" in response.json()["detail"]


# ── global exception handler ─────────────────────────────────

def test_unhandled_exception_returns_500(monkeypatch):
    def _boom(msg):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.channels.web.enqueue", _boom)
    # raise_server_exceptions=False: ServerErrorMiddleware re-raise sau khi trả 500 (D4)
    c = TestClient(app, raise_server_exceptions=False)
    response = c.post("/chat", json={"text": "x"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
