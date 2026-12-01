"""Test link hành động trong email (tokens + /mail/act) và cài đặt thông báo (T95).

HTTP pattern giống test_api_rest: sync TestClient (KHÔNG context manager),
seed/truncate bằng asyncio.run — NullPool cho phép cross-loop.
"""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy import select as sa_select

from app.database.models import Reminder
from app.mail import settings_service, tokens
from app.main import app
from tests.conftest import _TABLES, _TEST_ENGINE, _TEST_SESSION, _db_ready, _postgres_reachable


@pytest.fixture
def client():
    return TestClient(app)   # KHÔNG context manager — không chạy lifespan (D3)


@pytest.fixture
def seeded_db(_db_ready):
    if not _postgres_reachable():
        pytest.skip("Postgres không khả dụng")

    async def _truncate() -> None:
        async with _TEST_ENGINE.begin() as conn:
            await conn.execute(text(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY CASCADE"))

    async def _seed() -> dict:
        from app.database.repository import ReminderRepository, UserRepository

        async with _TEST_SESSION() as session:
            users = UserRepository(session)
            u1 = await users.get_or_create("web", "local", "local")
            u2 = await users.get_or_create("web", "u2", "bob")
            r1 = await ReminderRepository(session).add(
                u1.id, "họp team", datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
            )
            r2 = await ReminderRepository(session).add(
                u2.id, "việc của bob", datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=3)
            )
            return {"u1": u1.id, "u2": u2.id, "r1": r1.id, "r2": r2.id}

    asyncio.run(_truncate())
    ids = asyncio.run(_seed())
    yield ids
    asyncio.run(_truncate())


# ═══════════════════ pure: tokens ═══════════════════

def test_sign_verify_roundtrip():
    token = tokens.sign("done", 5, 42)
    assert tokens.verify(token) == ("done", 5, 42)


def test_verify_tampered_payload_rejected():
    token = tokens.sign("done", 5, 42)
    payload_b64, sig_b64 = token.split(".")
    # đổi user_id trong payload nhưng giữ nguyên chữ ký
    import base64
    payload = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
    tampered = payload.replace(b"|5|", b"|6|")
    tampered_b64 = base64.urlsafe_b64encode(tampered).rstrip(b"=").decode()
    assert tokens.verify(f"{tampered_b64}.{sig_b64}") is None


def test_verify_tampered_signature_rejected():
    token = tokens.sign("cancel", 1, 2)
    payload_b64, sig_b64 = token.split(".")
    bad_sig = ("A" * len(sig_b64)) if sig_b64[0] != "A" else ("B" * len(sig_b64))
    assert tokens.verify(f"{payload_b64}.{bad_sig}") is None


def test_verify_garbage_rejected():
    assert tokens.verify("") is None
    assert tokens.verify("khong-phai-token") is None
    assert tokens.verify("a.b") is None


def test_verify_expired_rejected(monkeypatch):
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    import base64
    import hashlib
    import hmac

    payload = f"done|1|2|{int(time.time()) - 10}"       # hết hạn 10s trước
    sig = hmac.new(b"k", payload.encode(), hashlib.sha256).digest()
    token = (
        base64.urlsafe_b64encode(payload.encode()).rstrip(b"=").decode()
        + "."
        + base64.urlsafe_b64encode(sig).rstrip(b"=").decode()
    )
    assert tokens.verify(token) is None


def test_sign_unknown_action_raises():
    with pytest.raises(ValueError, match="Action"):
        tokens.sign("hack", 1, 2)


def test_build_links_without_base_url(monkeypatch):
    monkeypatch.setattr(tokens.settings, "app_base_url", "")
    assert tokens.build_links(1, 2) is None


def test_build_links_with_base_url(monkeypatch):
    monkeypatch.setattr(tokens.settings, "app_base_url", "http://localhost:8000/")
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    links = tokens.build_links(7, 9)
    assert links["open"] == "http://localhost:8000/"
    assert "/mail/act?token=" in links["done"]
    assert tokens.verify(links["done"].split("token=")[1]) == ("done", 7, 9)
    assert tokens.verify(links["disable"].split("token=")[1]) == ("disable", 7, 0)


# ═══════════════════ HTTP: /mail/act ═══════════════════

def _get_reminder(reminder_id: int) -> Reminder | None:
    async def _load():
        async with _TEST_SESSION() as session:
            return (await session.execute(
                sa_select(Reminder).where(Reminder.id == reminder_id)
            )).scalar_one_or_none()
    return asyncio.run(_load())


def test_mail_act_done(client, seeded_db, monkeypatch):
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    token = tokens.sign("done", seeded_db["u1"], seeded_db["r1"])
    res = client.get("/mail/act", params={"token": token})
    assert res.status_code == 200
    assert "Đã đánh dấu xong" in res.text
    assert _get_reminder(seeded_db["r1"]).is_done is True


def test_mail_act_cancel_deletes(client, seeded_db, monkeypatch):
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    token = tokens.sign("cancel", seeded_db["u1"], seeded_db["r1"])
    res = client.get("/mail/act", params={"token": token})
    assert res.status_code == 200
    assert "Đã hủy" in res.text
    assert _get_reminder(seeded_db["r1"]) is None


def test_mail_act_disable_turns_off_email(client, seeded_db, monkeypatch):
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    token = tokens.sign("disable", seeded_db["u1"], 0)
    res = client.get("/mail/act", params={"token": token})
    assert res.status_code == 200
    assert "tắt email" in res.text.lower()

    async def _pref():
        from app.database.repository import UserRepository
        async with _TEST_SESSION() as session:
            prefs = await UserRepository(session).get_preferences(seeded_db["u1"])
            return prefs.get("email_notifications")
    assert asyncio.run(_pref()) == "off"


def test_mail_act_invalid_token_400(client, seeded_db):
    assert client.get("/mail/act", params={"token": "sai"}).status_code == 400


def test_mail_act_foreign_reminder_404(client, seeded_db, monkeypatch):
    """Token của user1 trỏ id của user2 → không tìm thấy (scope theo user_id)."""
    monkeypatch.setattr(tokens.settings, "mail_token_secret", "k")
    token = tokens.sign("cancel", seeded_db["u1"], seeded_db["r2"])   # r2 thuộc u2
    res = client.get("/mail/act", params={"token": token})
    assert res.status_code == 404
    assert _get_reminder(seeded_db["r2"]) is not None                  # không bị xóa


# ═══════════════════ HTTP: /notifications/settings ═══════════════════

def test_settings_get_defaults_without_user(client, seeded_db):
    res = client.get("/notifications/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["email"] == ""
    assert data["enabled"] is False
    assert data["lead_minutes"] == 0
    assert data["window"] == "08:00-21:00"
    assert data["timezone"] == "Asia/Ho_Chi_Minh"
    assert data["smtp_configured"] is False       # test không có SMTP


def test_settings_put_then_get(client, seeded_db):
    payload = {
        "email": "nam@test.dev",
        "enabled": True,
        "lead_minutes": 15,
        "window": "08:00-21:00",
        "timezone": "Asia/Tokyo",
    }
    res = client.put("/notifications/settings", json=payload)
    assert res.status_code == 200
    assert res.json()["email"] == "nam@test.dev"

    got = client.get("/notifications/settings").json()
    assert got["enabled"] is True
    assert got["lead_minutes"] == 15
    assert got["timezone"] == "Asia/Tokyo"


def test_settings_put_partial_keeps_other_fields(client, seeded_db):
    client.put("/notifications/settings", json={"email": "a@b.co", "enabled": True})
    res = client.put("/notifications/settings", json={"lead_minutes": 60})   # chỉ đổi lead
    assert res.status_code == 200
    got = client.get("/notifications/settings").json()
    assert got["email"] == "a@b.co"                # giữ nguyên
    assert got["lead_minutes"] == 60


@pytest.mark.parametrize("payload, keyword", [
    ({"email": "khong-phai-email"}, "email"),
    ({"window": "8h-21h"}, "Khung giờ"),
    ({"window": "08:00-08:00"}, "khác kết thúc"),
    ({"lead_minutes": 99999}, "phút"),
    ({"timezone": "Not/AZone"}, "Múi giờ"),
])
def test_settings_put_validation_400(client, seeded_db, payload, keyword):
    res = client.put("/notifications/settings", json=payload)
    assert res.status_code == 400
    assert keyword.lower() in res.json()["detail"].lower()


# ═══════════════════ pure: settings_service validation ═══════════════════

def test_validate_email_accepts_and_clears():
    assert settings_service._validate_email(" a@b.co ") == "a@b.co"
    assert settings_service._validate_email("") == ""        # xóa = hợp lệ


def test_validate_email_rejects():
    with pytest.raises(ValueError, match="email"):
        settings_service._validate_email("abc")
    with pytest.raises(ValueError, match="email"):
        settings_service._validate_email("a@b")


def test_validate_window_normalizes():
    assert settings_service._validate_window(" 08:00 - 21:30 ") == "08:00-21:30"
    assert settings_service._validate_window("") == ""
    assert settings_service._validate_window("22:00-06:00") == "22:00-06:00"
    assert settings_service._validate_window("8:05-21:00") == "08:05-21:00"   # zero-pad


def test_validate_lead_bounds():
    assert settings_service._validate_lead(0) == 0
    assert settings_service._validate_lead(1440) == 1440
    with pytest.raises(ValueError):
        settings_service._validate_lead(-1)
    with pytest.raises(ValueError):
        settings_service._validate_lead(999999)
