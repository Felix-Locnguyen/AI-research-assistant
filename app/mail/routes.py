"""Routes email (EPIC 14): link hành động từ email + API cài đặt thông báo.

- GET /mail/act?token=... — token HMAC là auth duy nhất (web không auth);
  payload gắn user_id + reminder_id → đổi id = sai chữ ký → 400 (chống IDOR).
- GET/PUT /notifications/settings — cài đặt cho user local; GET chỉ đọc
  (chưa có user → mặc định, không tạo rác), PUT mới get_or_create.
"""

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.channels.web import CHANNEL, USERNAME, USER_ID
from app.database.connection import SessionLocal
from app.database.models import User
from app.database.repository import ReminderRepository, UserRepository
from app.mail import planner, settings_service, tokens

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Link hành động trong email ─────────────────────────────────

def _page(title: str, message: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        status_code=status,
        content=(
            '<div style="font-family:Segoe UI,Roboto,sans-serif;max-width:420px;'
            'margin:80px auto;text-align:center;color:#0f172a;">'
            f"<h2>{title}</h2><p>{message}</p>"
            "<p style=\"font-size:13px;color:#94a3b8;\">Nexus AI — nhắc nhở trên máy của bạn.</p></div>"
        ),
    )


@router.get("/mail/act")
async def mail_act(token: str) -> HTMLResponse:
    result = tokens.verify(token)
    if result is None:
        return _page("Link không hợp lệ", "Token sai hoặc đã hết hạn (90 ngày).", status=400)
    action, user_id, reminder_id = result
    async with SessionLocal() as session:
        if action == "done":
            reminder = await ReminderRepository(session).get(user_id, reminder_id)
            if reminder is None:
                return _page("Không tìm thấy", "Lời nhắc đã bị xóa.", status=404)
            reminder.is_done = True
            await session.commit()
            await planner.void_pending(session, reminder_id)   # hủy email chưa gửi của nhắc này
            return _page("Đã đánh dấu xong ✓", f"Nhắc nhở “{reminder.text[:80]}” đã hoàn tất.")
        if action == "cancel":
            deleted = await ReminderRepository(session).delete(user_id, reminder_id)
            if not deleted:
                return _page("Không tìm thấy", "Lời nhắc đã bị xóa trước đó.", status=404)
            return _page("Đã hủy lời nhắc ✓", "Lời nhắc đã được xóa khỏi danh sách.")
        if action == "disable":
            await UserRepository(session).set_preference(user_id, planner.PREF_ENABLED, "off")
            return _page("Đã tắt email ✓", "Bạn sẽ không nhận email nhắc nhở nữa. Bật lại bất cứ lúc nào ở trang chat.")
    return _page("Không hỗ trợ", "Hành động không xác định.", status=400)


# ── Cài đặt thông báo ──────────────────────────────────────────

class NotificationSettingsIn(BaseModel):
    email: str | None = None
    enabled: bool | None = None
    lead_minutes: int | None = None
    window: str | None = None
    timezone: str | None = None


async def _local_user_id(session) -> int | None:
    user = (
        await session.execute(
            select(User).where(User.channel == CHANNEL, User.channel_user_id == USER_ID)
        )
    ).scalar_one_or_none()
    return user.id if user else None


@router.get("/notifications/settings")
async def get_notification_settings() -> dict:
    async with SessionLocal() as session:
        user_id = await _local_user_id(session)
        return await settings_service.get_settings(session, user_id)


@router.put("/notifications/settings")
async def put_notification_settings(payload: NotificationSettingsIn) -> dict:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_or_create(CHANNEL, USER_ID, USERNAME)
        try:
            return await settings_service.update_settings(
                session, user.id, **payload.model_dump()
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
