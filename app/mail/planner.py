"""Lập lịch hàng đợi email_outbox (EPIC 14).

- schedule_occurrence: sinh row lead + fire cho 1 occurrence (ON CONFLICT DO NOTHING — chống trùng).
- replan_user: đổi lead_minutes → dựng lại các row lead đang pending từ row fire pending.
- clamp_to_window: dời thời điểm gửi vào khung giờ cho phép — CHỈ trỗi, không bao giờ sớm hơn.
- void_pending: hủy row pending khi reminder done / đổi lịch.

Module này CHỈ phụ thuộc models/repository/config (service.py gọi planner — tránh vòng lặp import).
"""

import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import EmailOutbox
from app.database.repository import UserRepository

logger = logging.getLogger(__name__)

PREF_EMAIL = "email"                    # địa chỉ nhận
PREF_ENABLED = "email_notifications"    # "on" / "off"
PREF_LEAD = "email_lead_minutes"        # nhắc trước N phút
PREF_WINDOW = "email_window"            # "HH:MM-HH:MM" | "" = 24h
DEFAULT_WINDOW = "08:00-21:00"          # mặc định hành vi "chỉ gửi trong khung giờ"
MAX_LEAD_MINUTES = 7 * 24 * 60          # tối đa 1 tuần nhắc trước


# ── Đọc cài đặt ────────────────────────────────────────────────

def lead_minutes(prefs: dict[str, str]) -> int:
    """Số phút nhắc trước — giá trị lỗi/khó hiểu → 0 (gửi đúng giờ)."""
    try:
        value = int(prefs.get(PREF_LEAD, "0"))
    except (TypeError, ValueError):
        return 0
    return max(0, min(value, MAX_LEAD_MINUTES))


def parse_window(raw: str | None) -> tuple[time, time] | None:
    """'HH:MM-HH:MM' → (start, end); rỗng/lỗi → None = 24h. Hỗ trợ window qua đêm (start > end)."""
    try:
        text = (raw or "").strip()
        if not text:
            return None
        left, right = text.split("-")
        sh, sm = (int(p) for p in left.strip().split(":"))
        eh, em = (int(p) for p in right.strip().split(":"))
        start, end = time(sh, sm), time(eh, em)
        if start == end:
            return None
        return start, end
    except (ValueError, AttributeError):
        logger.warning("email_window không hợp lệ %r — coi như 24h", raw)
        return None


def clamp_to_window(send_at: datetime, window: tuple[time, time] | None, tz: ZoneInfo) -> datetime:
    """Dời send_at (naive-UTC) vào khung giờ cho phép theo tz user — chỉ trỗi, không sớm hơn.

    Trước start (VD 06:00, window 08:00-21:00) → 08:00 cùng ngày.
    Sau end (VD 23:00) → 08:00 ngày kế tiếp.
    Window qua đêm (start > end): ngoài window → start cùng ngày.
    """
    if window is None:
        return send_at
    local = send_at.replace(tzinfo=UTC).astimezone(tz)
    start_t, end_t = window
    start = local.replace(hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0)
    end = local.replace(hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0)
    if start <= end:
        if start <= local <= end:
            return send_at
        target = start if local < start else start + timedelta(days=1)
    else:  # window qua đêm: 22:00-06:00
        if local >= start or local <= end:
            return send_at
        target = start
    return target.astimezone(UTC).replace(tzinfo=None)


# ── Sinh / sửa hàng đợi ────────────────────────────────────────

async def schedule_occurrence(
    session: AsyncSession,
    *,
    user_id: int,
    reminder_id: int,
    occurrence: datetime,
    prefs: dict[str, str],
) -> None:
    """Sinh row fire (+ lead nếu đang bật nhắc trước) cho 1 occurrence. Trùng → bỏ qua."""
    rows: list[EmailOutbox] = [EmailOutbox(
        user_id=user_id, reminder_id=reminder_id, kind="fire",
        occurrence=occurrence, send_at=occurrence, status="pending",
    )]
    lead = lead_minutes(prefs)
    if lead > 0:
        rows.append(EmailOutbox(
            user_id=user_id, reminder_id=reminder_id, kind="lead",
            occurrence=occurrence, send_at=occurrence - timedelta(minutes=lead),
            status="pending",
        ))
    for row in rows:
        stmt = (
            pg_insert(EmailOutbox)
            .values(
                user_id=row.user_id, reminder_id=row.reminder_id, kind=row.kind,
                occurrence=row.occurrence, send_at=row.send_at, status="pending",
            )
            .on_conflict_do_nothing(index_elements=[
                EmailOutbox.reminder_id, EmailOutbox.occurrence, EmailOutbox.kind,
            ])
        )
        await session.execute(stmt)
    await session.commit()


async def replan_user(session: AsyncSession, user_id: int) -> None:
    """Đổi lead_minutes → dựng lại row lead pending từ các row fire pending của user."""
    prefs = await UserRepository(session).get_preferences(user_id)
    lead = lead_minutes(prefs)
    # Lead chỉ phụ thuộc prefs hiện tại: xóa hết rồi sinh lại là idempotent nhất
    await session.execute(
        delete(EmailOutbox).where(
            EmailOutbox.user_id == user_id,
            EmailOutbox.kind == "lead",
            EmailOutbox.status == "pending",
        )
    )
    if lead > 0:
        fires = list((await session.execute(
            select(EmailOutbox).where(
                EmailOutbox.user_id == user_id,
                EmailOutbox.kind == "fire",
                EmailOutbox.status == "pending",
            )
        )).scalars().all())
        for fire in fires:
            session.add(EmailOutbox(
                user_id=user_id, reminder_id=fire.reminder_id, kind="lead",
                occurrence=fire.occurrence,
                send_at=fire.occurrence - timedelta(minutes=lead),
                status="pending",
            ))
    await session.commit()


async def void_pending(session: AsyncSession, reminder_id: int) -> None:
    """Hủy các email chưa gửi của reminder (done / hủy / đổi lịch)."""
    await session.execute(
        delete(EmailOutbox).where(
            EmailOutbox.reminder_id == reminder_id,
            EmailOutbox.status.in_(["pending", "sending"]),
        )
    )
    await session.commit()
