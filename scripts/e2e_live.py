"""E2E LIVE với LLM local thật — chạy tay. Ngoài CI.

Chạy:  .venv/bin/python -m scripts.e2e_live   (cwd = root dự án)
Yêu cầu: Ollama/LM Studio đang chạy + model đã pull (LLM_BASE_URL/LLM_MODEL trong .env).

- Dùng DATABASE_URL trong .env (DB dev, KHÔNG phải nexus_ai_test) — tự dọn sạch
  user e2e-live ở cuối (thứ tự FK tường minh, không phụ thuộc CASCADE).
- Gọi handle_message TRỰC TIẾP (không qua queue/web) → không push lên SSE hub.
  Đường gửi kênh (send_text) đã được test unit/mock bao phủ — không cần live.
- Thoát 0 khi toàn bộ pass; 1 khi LLM không phản hồi / thiếu cấu hình / assert thất bại.
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from app.channels.base import IncomingMessage
from app.conversation.handler import handle_message
from app.core import llm
from app.core.config import settings
from app.database.connection import SessionLocal, init_db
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
CHANNEL = "web"
CHANNEL_USER_ID = "e2e-live"

MEMORY_PROMPT = "Hãy ghi nhớ: tôi thích cà phê vào buổi sáng"
REMINDER_PROMPT = "nhắc tôi uống nước lúc 8h sáng ngày mai"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # naive-UTC, khớp func.now()


async def probe_llm() -> bool:
    """Gọi LLM tối thiểu — server local không phản hồi → False."""
    try:
        await llm.generate(
            "Bạn là hệ thống kiểm tra. Trả lời đúng một chữ: ok",
            [{"role": "user", "content": "ping"}],
        )
        return True
    except Exception as exc:
        print(f"⚠️ LLM local không phản hồi ({type(exc).__name__}): {exc}")
        return False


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
    if not settings.llm_base_url:
        print("❌ Thiếu LLM_BASE_URL trong .env")
        return 1
    if not await probe_llm():
        print(f"⏳ LLM local chưa sẵn sàng — kiểm tra server tại {settings.llm_base_url} "
              f"(Ollama: `ollama serve` + `ollama pull {settings.llm_model}`; hoặc LM Studio).")
        return 1
    await init_db()   # create_all idempotent — chắc chắn có bảng mới (vd email_outbox)
    try:
        await run_checks()
    except AssertionError as exc:
        print(f"❌ E2E live thất bại: {exc}")
        return 1
    except Exception as exc:
        if getattr(exc, "status_code", None) == 429:
            print("⏳ Bị rate-limit (429) giữa chừng — thử lại sau.")
            return 1
        raise
    finally:
        await cleanup()
    print("✅ E2E live PASS: hội thoại + memory + reminder đều hoạt động với LLM local. Đã dọn dữ liệu e2e-live.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
