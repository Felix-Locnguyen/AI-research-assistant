"""Gửi email nhắc nhở qua SMTP stdlib (EPIC 14).

- 0 dependency mới: smtplib + email.message, chạy qua asyncio.to_thread (pattern alert.py).
- is_configured() False (thiếu SMTP_HOST) → caller bỏ qua, app vẫn chạy.
- render_reminder_email trả (subject, text, html) — hiển thị giờ theo tz của user.
"""

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 10
REPEAT_LABELS = {"daily": "hằng ngày", "weekly": "hằng tuần"}


def is_configured() -> bool:
    """SMTP_HOST trống = tắt tính năng email (giống pattern ALERT_WEBHOOK_URL)."""
    return bool(settings.smtp_host)


def render_reminder_email(
    *,
    kind: str,                 # "lead" | "fire"
    text: str,
    local_time: str,           # "%H:%M %d/%m/%Y" — đã đổi theo tz user
    tz_key: str,
    repeat: str,
    links: dict[str, str] | None = None,   # {"open": url, "done": url, "cancel": url, "disable": url}
) -> tuple[str, str, str]:
    """Trả (subject, plain, html). Nút hành động ẩn khi thiếu link (APP_BASE_URL chưa đặt)."""
    prefix = "Nhắc trước" if kind == "lead" else "Nhắc nhở"
    subject = f"🔔 {prefix}: {text[:80]}"
    repeat_line = f"\nLặp lại: {REPEAT_LABELS[repeat]}" if repeat in REPEAT_LABELS else ""
    plain = (
        f"🔔 {prefix}: {text}\n"
        f"Thời gian: {local_time} (giờ {tz_key}){repeat_line}\n"
    )
    buttons = ""
    if links:
        labels = {
            "open": "Mở Nexus AI",
            "done": "Đánh dấu đã xong",
            "cancel": "Hủy lời nhắc",
            "disable": "Tắt email",
        }
        anchors = "".join(
            f'<a href="{url}" style="display:inline-block;margin:4px 6px 4px 0;padding:9px 16px;'
            f'border-radius:8px;text-decoration:none;font-weight:600;font-size:14px;'
            f'{"background:#2563eb;color:#fff;" if key == "open" else "background:#f1f5f9;color:#334155;"}">'
            f"{label}</a>"
            for key, url in links.items()
            if key in labels
            for label in [labels[key]]
        )
        buttons = f'<p style="margin-top:18px;">{anchors}</p>'
    html = (
        '<div style="font-family:Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#0f172a;'
        'max-width:520px;margin:auto;padding:24px;">'
        f'<h2 style="font-size:18px;margin:0 0 8px;">🔔 {prefix}</h2>'
        f'<p style="font-size:16px;margin:4px 0;"><strong>{text}</strong></p>'
        f'<p style="font-size:14px;color:#475569;margin:4px 0;">'
        f"Thời gian: <strong>{local_time}</strong> (giờ {tz_key})"
        + (f"<br>Lặp lại: {REPEAT_LABELS[repeat]}" if repeat in REPEAT_LABELS else "")
        + "</p>"
        f"{buttons}"
        '<p style="font-size:12px;color:#94a3b8;margin-top:20px;">'
        "Email này được gửi bởi Nexus AI trên máy của bạn.</p></div>"
    )
    return subject, plain, html


def _build_message(to: str, subject: str, plain: str, html: str | None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject          # email lib tự encode RFC 2047 (tiếng Việt có dấu)
    msg.set_content(plain)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _send_sync(to: str, subject: str, plain: str, html: str | None) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT_SECONDS) as server:
        if settings.smtp_use_tls:
            server.starttls()
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(_build_message(to, subject, plain, html))


async def send(to: str, subject: str, plain: str, html: str | None = None) -> None:
    """Gửi 1 email. Ném exception khi thất bại — caller (scheduler) tự đếm attempts."""
    if not is_configured():
        raise RuntimeError("SMTP_HOST chưa cấu hình trong .env")
    # to_thread: smtplib blocking không được chặn event loop
    await asyncio.to_thread(_send_sync, to, subject, plain, html)
