"""Cài đặt thông báo của người dùng (EPIC 14) — đọc/ghi user_preferences + validation.

Lưu kiểu partial-update: field nào là None thì GIỮ NGUYÊN (chat tool truyền thiếu field).
Sau khi đổi lead → planner.replan_user dựng lại hàng đợi email.
"""

import re
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mailer
from app.database.repository import UserRepository
from app.mail import planner

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
WINDOW_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)$")
TIMEZONES = ("Asia/Ho_Chi_Minh", "Asia/Tokyo", "Asia/Bangkok", "Asia/Shanghai",
             "Asia/Singapore", "Europe/London", "America/New_York", "UTC")


def _validate_email(value: str) -> str:
    value = value.strip()
    if not value:
        return ""                                    # xóa địa chỉ = cho phép
    if not EMAIL_RE.match(value):
        raise ValueError(f"Địa chỉ email không hợp lệ: {value!r}")
    return value


def _validate_window(value: str) -> str:
    value = value.strip()
    if not value:
        return ""                                    # rỗng = gửi mọi giờ (24h)
    match = WINDOW_RE.match(value)
    if not match:
        raise ValueError(f"Khung giờ không hợp lệ: {value!r}. Dùng HH:MM-HH:MM, ví dụ 08:00-21:00.")
    sh, sm, eh, em = (int(g) for g in match.group(1, 2, 3, 4))
    if (sh, sm) == (eh, em):
        raise ValueError("Khung giờ bắt đầu phải khác kết thúc.")
    return f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"


def _validate_lead(value: int) -> int:
    if not 0 <= value <= planner.MAX_LEAD_MINUTES:
        raise ValueError(f"mốc nhắc trước phải 0–{planner.MAX_LEAD_MINUTES} phút (1 tuần).")
    return value


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except Exception:
        raise ValueError(f"Múi giờ không hợp lệ: {value!r}. Dùng IANA, ví dụ Asia/Ho_Chi_Minh.")
    return value


async def get_settings(session: AsyncSession, user_id: int | None) -> dict:
    """Đọc cài đặt đã lưu (user chưa tồn tại → mặc định)."""
    prefs = await UserRepository(session).get_preferences(user_id) if user_id else {}
    return {
        "email": prefs.get(planner.PREF_EMAIL, ""),
        "enabled": prefs.get(planner.PREF_ENABLED) == "on",
        "lead_minutes": planner.lead_minutes(prefs),
        "window": prefs.get(planner.PREF_WINDOW, planner.DEFAULT_WINDOW),
        "timezone": prefs.get("timezone", "Asia/Ho_Chi_Minh"),
        "smtp_configured": mailer.is_configured(),
    }


async def update_settings(
    session: AsyncSession,
    user_id: int,
    *,
    email: str | None = None,
    enabled: bool | None = None,
    lead_minutes: int | None = None,
    window: str | None = None,
    timezone: str | None = None,
) -> dict:
    """Partial update: None = giữ nguyên. ValueError khi giá trị không hợp lệ (caller trả 400)."""
    repo = UserRepository(session)
    if email is not None:
        await repo.set_preference(user_id, planner.PREF_EMAIL, _validate_email(email))
    if enabled is not None:
        await repo.set_preference(user_id, planner.PREF_ENABLED, "on" if enabled else "off")
    if lead_minutes is not None:
        await repo.set_preference(user_id, planner.PREF_LEAD, str(_validate_lead(lead_minutes)))
    if window is not None:
        await repo.set_preference(user_id, planner.PREF_WINDOW, _validate_window(window))
    if timezone is not None:
        await repo.set_preference(user_id, "timezone", _validate_timezone(timezone))
    # lead đổi → dựng lại hàng đợi email cho các reminder đang chờ
    if lead_minutes is not None:
        await planner.replan_user(session, user_id)
    return await get_settings(session, user_id)
