"""Job nền: quét lời nhắc đến hạn (SSE — T50) + gửi email qua outbox (EPIC 14).

Email status machine (chống gửi trùng + chống restart gửi lại):
    pending --claim--> sending --ok--> sent
                          └--lỗi--> pending (thử lại) / failed (hết MAX attempts)
    sending kẹt (crash giữa chừng) → tick sau hồi phục về pending/failed (attempts đã tính ở claim)
    user tắt email / thiếu địa chỉ → skipped (terminal — không retry, không spam)
Row đã 'sent' KHÔNG BAO GIỜ được chọn lại → restart server không gửi trùng.
"""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import select

from app.core import alert, mailer
from app.database.connection import SessionLocal
from app.database.models import EmailOutbox
from app.database.repository import ReminderRepository, UserRepository
from app.mail import planner, tokens
from app.reminders import notifier, service

logger = logging.getLogger(__name__)

TICK_INTERVAL_SECONDS = 60
EMAIL_BATCH_LIMIT = 50        # email tối đa mỗi tick
MAX_EMAIL_ATTEMPTS = 3        # hết → failed + alert (đồng nhất triết lý queue.py)


async def run_once() -> None:
    """Quét một lượt: gửi lời nhắc SSE đến hạn rồi gửi email đến hạn."""
    now = datetime.now(UTC).replace(tzinfo=None)
    async with SessionLocal() as session:
        # ── SSE (T50 — không đổi) ──
        due = await ReminderRepository(session).list_due(now)
        for reminder in due:
            sent = await notifier.notify(session, reminder.user_id, reminder)
            if not sent:
                continue                      # giữ nguyên để tick sau thử lại
            await service.mark_fired(session, reminder)
            logger.info("Đã nhắc reminder id=%s (repeat=%s)", reminder.id, reminder.repeat)
        # ── Email (EPIC 14) ──
        await _process_due_emails(session, now)


async def _recover_stale_sending(session) -> int:
    """Row 'sending' tồn tại từ tick trước = crash giữa chừng (SMTP timeout 10s << tick 60s)."""
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = list((await session.execute(
        select(EmailOutbox).where(EmailOutbox.status == "sending")
    )).scalars().all())
    for row in rows:
        row.status = "failed" if row.attempts >= MAX_EMAIL_ATTEMPTS else "pending"
        row.last_error = f"Sending kẹt (crash giữa chừng) — hồi phục {now.isoformat()}"[:255]
    if rows:
        await session.commit()
        logger.warning("Hồi phục %s email row 'sending' kẹt → pending/failed", len(rows))
    return len(rows)


async def _process_due_emails(session, now: datetime) -> None:
    if not mailer.is_configured():
        return  # SMTP chưa cấu hình — giữ nguyên pending, cấu hình xong là tự gửi
    await _recover_stale_sending(session)
    due = list((await session.execute(
        select(EmailOutbox)
        .where(EmailOutbox.status == "pending", EmailOutbox.send_at <= now)
        .order_by(EmailOutbox.send_at.asc())
        .limit(EMAIL_BATCH_LIMIT)
    )).scalars().all())
    for row in due:
        try:
            await _send_email_row(session, row, now)
        except Exception:
            logger.exception("Lỗi xử lý email row id=%s", row.id)
            await session.rollback()


async def _send_email_row(session, row: EmailOutbox, now: datetime) -> None:
    prefs = await UserRepository(session).get_preferences(row.user_id)
    email = (prefs.get(planner.PREF_EMAIL) or "").strip()
    if prefs.get(planner.PREF_ENABLED) != "on" or not email:
        row.status = "skipped"           # terminal — không retry
        await session.commit()
        if row.kind == "fire":
            await _chain_next_occurrence(session, row, now)
        return

    # Khung giờ: ngoài window → dời sang đầu window kế tiếp (chỉ trỗi), gửi ở tick sau
    tz = await service.user_tz(session, row.user_id)
    window = planner.parse_window(prefs.get(planner.PREF_WINDOW, planner.DEFAULT_WINDOW))
    adjusted = planner.clamp_to_window(row.send_at, window, tz)
    if adjusted != row.send_at:
        row.send_at = adjusted
        await session.commit()
        logger.info("Email row id=%s dời vào khung giờ → %s", row.id, adjusted)
        return

    # Claim: attempts++ TRƯỚC khi gửi — crash giữa chừng vẫn được đếm (anti-spam)
    row.attempts += 1
    row.status = "sending"
    await session.commit()

    try:
        reminder = await ReminderRepository(session).get(row.user_id, row.reminder_id)
        if reminder is None:             # bị xóa trong lúc chờ gửi
            row.status = "skipped"
            await session.commit()
            return
        local = reminder.remind_at.replace(tzinfo=UTC).astimezone(tz)
        subject, plain, html = mailer.render_reminder_email(
            kind=row.kind,
            text=reminder.text,
            local_time=local.strftime("%H:%M %d/%m/%Y"),
            tz_key=tz.key,
            repeat=reminder.repeat,
            links=tokens.build_links(row.user_id, row.reminder_id),
        )
        await mailer.send(email, subject, plain, html)
        row.status = "sent"
        row.sent_at = now
        row.last_error = None
        await session.commit()
        logger.info("Đã gửi email row id=%s kind=%s → %s", row.id, row.kind, email)
        if row.kind == "fire":
            await _chain_next_occurrence(session, row, now)
    except Exception as exc:
        row.last_error = str(exc)[:255]
        if row.attempts >= MAX_EMAIL_ATTEMPTS:
            row.status = "failed"
            await session.commit()
            logger.error("EMAIL FAILED row id=%s sau %s lần thử: %s", row.id, row.attempts, exc)
            await alert.send_alert(
                f"[Nexus AI] EMAIL FAILED reminder={row.reminder_id} user={row.user_id}: {exc}"
            )
        else:
            row.status = "pending"       # thử lại ở tick sau (backoff = TICK_INTERVAL)
            await session.commit()
            logger.warning("Email row id=%s lỗi (lần %s/%s), thử lại tick sau: %s",
                           row.id, row.attempts, MAX_EMAIL_ATTEMPTS, exc)


async def _chain_next_occurrence(session, row: EmailOutbox, now: datetime) -> None:
    """Sau khi email fire xử lý xong (sent/skipped) của reminder lặp → sinh row cho occurrence kế."""
    reminder = await ReminderRepository(session).get(row.user_id, row.reminder_id)
    if reminder is None or reminder.repeat == "none":
        return
    next_at = service.next_occurrence(row.occurrence, reminder.repeat, now)
    if next_at is None:
        return
    prefs = await UserRepository(session).get_preferences(row.user_id)
    await planner.schedule_occurrence(
        session,
        user_id=row.user_id,
        reminder_id=row.reminder_id,
        occurrence=next_at,
        prefs=prefs,
    )


async def run_loop() -> None:
    while True:
        await asyncio.sleep(TICK_INTERVAL_SECONDS)
        try:
            await run_once()
        except Exception:
            logger.exception("Lỗi khi quét lời nhắc đến hạn")
