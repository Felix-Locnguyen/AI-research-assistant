"""Unit test cho core.mailer: render template + send qua SMTP mock (EPIC 14, T95)."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from app.core import mailer
from app.core.config import settings


# ── is_configured ──────────────────────────────────────────────

def test_is_configured_follows_smtp_host(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    assert mailer.is_configured() is False
    monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
    assert mailer.is_configured() is True


# ── render ─────────────────────────────────────────────────────

def _render(**overrides):
    kwargs = dict(
        kind="fire", text="họp sprint", local_time="08:00 01/12/2026",
        tz_key="Asia/Ho_Chi_Minh", repeat="none", links=None,
    )
    kwargs.update(overrides)
    return mailer.render_reminder_email(**kwargs)


def test_render_fire_email_text_and_html():
    subject, plain, html = _render()
    assert subject == "🔔 Nhắc nhở: họp sprint"
    assert "họp sprint" in plain
    assert "08:00 01/12/2026" in plain
    assert "Asia/Ho_Chi_Minh" in plain
    assert "Lặp lại" not in plain
    assert "họp sprint" in html
    assert "08:00 01/12/2026" in html


def test_render_lead_prefix_and_repeat_label():
    subject, plain, _ = _render(kind="lead", repeat="daily")
    assert subject.startswith("🔔 Nhắc trước:")
    assert "hằng ngày" in plain


def test_render_with_links_has_action_buttons():
    links = {
        "open": "http://localhost:8000/",
        "done": "http://localhost:8000/mail/act?token=aaa",
        "cancel": "http://localhost:8000/mail/act?token=bbb",
        "disable": "http://localhost:8000/mail/act?token=ccc",
    }
    _, _, html = _render(links=links)
    for url in links.values():
        assert f'href="{url}"' in html
    assert "Mở Nexus AI" in html
    assert "Đánh dấu đã xong" in html
    assert "Hủy lời nhắc" in html
    assert "Tắt email" in html


def test_render_without_links_has_no_anchor():
    _, _, html = _render(links=None)
    assert "<a href" not in html


# ── send ───────────────────────────────────────────────────────

def test_send_raises_when_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    with pytest.raises(RuntimeError, match="SMTP_HOST"):
        asyncio.run(mailer.send("a@b.co", "s", "p"))


def test_send_uses_smtp_with_tls_and_login(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_port", 587)
    monkeypatch.setattr(settings, "smtp_use_tls", True)
    monkeypatch.setattr(settings, "smtp_user", "u@test")
    monkeypatch.setattr(settings, "smtp_password", "secret")

    fake_server = MagicMock()
    fake_cm = MagicMock()
    fake_cm.__enter__ = MagicMock(return_value=fake_server)
    fake_cm.__exit__ = MagicMock(return_value=False)

    with patch("smtplib.SMTP", return_value=fake_cm) as smtp_cls:
        asyncio.run(mailer.send("to@x.com", "Tiêu đề tiếng Việt", "plain", "<p>html</p>"))

    smtp_cls.assert_called_once_with("smtp.test", 587, timeout=mailer.SMTP_TIMEOUT_SECONDS)
    fake_server.starttls.assert_called_once()
    fake_server.login.assert_called_once_with("u@test", "secret")
    fake_server.send_message.assert_called_once()
    msg = fake_server.send_message.call_args[0][0]
    assert msg["To"] == "to@x.com"
    assert msg["Subject"] == "Tiêu đề tiếng Việt"
    # có cả plain lẫn html
    assert msg.get_body(preferencelist=("plain",)).get_content().strip() == "plain"
    assert msg.get_body(preferencelist=("html",)) is not None


def test_send_failure_propagates(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    with patch("smtplib.SMTP", side_effect=OSError("connection refused")):
        with pytest.raises(OSError, match="connection refused"):
            asyncio.run(mailer.send("to@x.com", "s", "p"))
