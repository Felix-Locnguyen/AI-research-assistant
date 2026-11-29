"""E2E LIVE với Gemini thật — chạy TAY khi quota reset. Ngoài CI.

Chạy:  .venv/bin/python -m scripts.e2e_live   (cwd = root dự án)

- Dùng DATABASE_URL trong .env (DB dev, KHÔNG phải nexus_ai_test) — tự dọn sạch
  user e2e-live ở cuối (thứ tự FK tường minh, không phụ thuộc CASCADE).
- Gọi handle_message TRỰC TIẾP (không webhook/kênh) → không gửi tin ra Telegram.
  Đường gửi kênh (send_text) đã được test unit/mock bao phủ — không cần live.
- Thoát 0 khi toàn bộ pass; 1 khi quota 429 / thiếu key / assert thất bại.
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from app.channels.base import IncomingMessage
from app.conversation.handler import handle_message
from app.core import llm
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import (
    Article,
    Conversation,
    Memory,
    Message,
    Reminder,
    Subscription,
    User,
    UserPreference,
)
from app.database.repository import MemoryRepository
from app.memory import extractor

FALLBACK_REPLY = "Xin lỗi, mình chưa xử lý được yêu cầu lần này."
CHANNEL = "telegram"
CHANNEL_USER_ID = "e2e-live"

MEMORY_PROMPT = "Hãy ghi nhớ: tôi thích cà phê vào buổi sáng"
REMINDER_PROMPT = "nhắc tôi uống nước lúc 8h sáng ngày mai"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # naive-UTC, khớp func.now()


async def probe_quota() -> bool:
    """Gọi LLM tối thiểu. 429 → False (llm.generate KHÔNG retry 429)."""
    try:
        await llm.generate(
            "Bạn là hệ thống kiểm tra. Trả lời đúng một chữ: ok",
            [{"role": "user", "parts": [{"text": "ping"}]}],
        )
        return True
    except Exception as exc:
        if getattr(exc, "code", None) == 429:
            return False
        raise


def _cancel_extractor_tasks() -> None:
    """Huỷ extractor nền: tiết kiệm quota + verify deterministic (tool-calling đã lưu memory)."""
    for task in list(extractor._pending_tasks):
        task.cancel()


async def _reply_to(text_in: str) -> str:
    async with SessionLocal() as session:
        reply = await handle_message(
            IncomingMessage(channel=CHANNEL, user_id=CHANNEL_USER_ID, username="e2e", text=text_in),
            session,
        )
    _cancel_extractor_tasks()
    return reply


async def _user_id() -> int | None:
    async with SessionLocal() as session:
        return (
            await session.execute(
                select(User.id).where(User.channel == CHANNEL, User.channel_user_id == CHANNEL_USER_ID)
            )
        ).scalar_one_or_none()


async def run_checks() -> None:
    # ── 1) Memory qua tool-calling ──
    reply = await _reply_to(MEMORY_PROMPT)
    if not reply or reply == FALLBACK_REPLY:
        raise AssertionError(f"Trả lời không hợp lệ (rỗng/fallback): {reply!r}")
    user_id = await _user_id()
    if user_id is None:
        raise AssertionError("User e2e-live chưa được tạo qua handle_message")
    async with SessionLocal() as session:
        memories = await MemoryRepository(session).list_active(user_id)
    if not memories:
        raise AssertionError("Không có Memory nào được lưu qua save_memory tool")
    print(f"✓ Memory: {memories[0].content!r}")

    # ── 2) Reminder qua tool-calling ──
    reply2 = await _reply_to(REMINDER_PROMPT)
    if not reply2 or reply2 == FALLBACK_REPLY:
        raise AssertionError(f"Trả lời reminder không hợp lệ: {reply2!r}")
    async with SessionLocal() as session:
        reminder = (
            await session.execute(
                select(Reminder)
                .where(Reminder.user_id == user_id)
                .order_by(Reminder.id.desc())
                .limit(1)
            )
        ).scalars().first()
    if reminder is None:
        raise AssertionError("Không có Reminder nào được tạo qua create_reminder tool")
    if reminder.remind_at <= _now():
        raise AssertionError(f"remind_at không ở tương lai: {reminder.remind_at}")
    print(f"✓ Reminder: id={reminder.id} remind_at={reminder.remind_at}")


async def cleanup() -> None:
    """Xóa theo thứ tự FK tường minh (messages → conversations → … → users)."""
    async with SessionLocal() as session:
        user_ids = list(
            (
                await session.execute(
                    select(User.id).where(User.channel == CHANNEL, User.channel_user_id == CHANNEL_USER_ID)
                )
            ).scalars()
        )
        if user_ids:
            conv_ids = list(
                (
                    await session.execute(
                        select(Conversation.id).where(Conversation.user_id.in_(user_ids))
                    )
                ).scalars()
            )
            if conv_ids:
                await session.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))
                await session.execute(delete(Conversation).where(Conversation.id.in_(conv_ids)))
            await session.execute(delete(Memory).where(Memory.user_id.in_(user_ids)))
            await session.execute(delete(Reminder).where(Reminder.user_id.in_(user_ids)))
            await session.execute(delete(Subscription).where(Subscription.user_id.in_(user_ids)))
            await session.execute(delete(UserPreference).where(UserPreference.user_id.in_(user_ids)))
            await session.execute(delete(Article).where(Article.user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.id.in_(user_ids)))
        await session.commit()


async def main() -> int:
    if not settings.gemini_api_key:
        print("❌ Thiếu GEMINI_API_KEY trong .env")
        return 1
    if not await probe_quota():
        print("⏳ Quota Gemini chưa reset (429 RESOURCE_EXHAUSTED). Thử lại sau khi quota hằng ngày được cấp lại.")
        return 1
    try:
        await run_checks()
    except AssertionError as exc:
        print(f"❌ E2E live thất bại: {exc}")
        return 1
    except Exception as exc:
        if getattr(exc, "code", None) == 429:
            print("⏳ Hết quota giữa chừng (429) — thử lại sau khi quota reset.")
            return 1
        raise
    finally:
        await cleanup()
    print("✅ E2E live PASS: hội thoại + memory + reminder đều hoạt động với Gemini thật. Đã dọn dữ liệu e2e-live.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
