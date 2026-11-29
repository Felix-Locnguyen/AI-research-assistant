"""REST API quản trị /api — scope đọc + xóa memory/reminder, xác thực X-API-Key.

API_KEY trống = tắt toàn bộ (404, không quảng cáo sự tồn tại);
thiếu/sai key khi đã bật = 401. PII (memories/preferences/channel_user_id)
chỉ trả về khi có key hợp lệ.
"""

import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    ArticleOut,
    DeletedOut,
    MemoryOut,
    MessageOut,
    ReminderOut,
    StatsOut,
    UserOut,
)
from app.core import queue
from app.core.config import settings
from app.database.connection import get_session
from app.database.models import Article, Conversation, Memory, Message, Reminder, User
from app.database.repository import (
    ArticleRepository,
    ConversationRepository,
    MemoryRepository,
    ReminderRepository,
    UserRepository,
)

logger = logging.getLogger(__name__)


async def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Dependency xác thực: 404 khi API tắt, 401 khi thiếu/sai key (so sánh hằng thời gian)."""
    if not settings.api_key:
        raise HTTPException(status_code=404, detail="Không tìm thấy")
    if x_api_key is None:
        raise HTTPException(status_code=401, detail="Thiếu header X-API-Key")
    # bytes: an toàn với key không phải ASCII (str compare_digest chỉ nhận ASCII)
    if not hmac.compare_digest(x_api_key.encode("utf-8"), settings.api_key.encode("utf-8")):
        raise HTTPException(
            status_code=401,
            detail="Sai API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )


# Router-level dependency: chạy TRƯỚC mọi endpoint param (kể cả get_session)
# → 401/404 không bao giờ mở session DB.
router = APIRouter(
    prefix="/api",
    tags=["api"],
    dependencies=[Depends(require_api_key)],
)


async def _user_or_404(session: AsyncSession, user_id: int) -> User:
    user = await UserRepository(session).get(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy user")
    return user


@router.get("/users", response_model=list[UserOut])
async def list_users(session: AsyncSession = Depends(get_session)) -> list[User]:
    return await UserRepository(session).list()


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(user_id: int, session: AsyncSession = Depends(get_session)) -> User:
    return await _user_or_404(session, user_id)


@router.get("/users/{user_id}/preferences", response_model=dict[str, str])
async def get_preferences(user_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    await _user_or_404(session, user_id)
    return await UserRepository(session).get_preferences(user_id)


@router.get("/users/{user_id}/memories", response_model=list[MemoryOut])
async def get_memories(user_id: int, session: AsyncSession = Depends(get_session)) -> list[Memory]:
    await _user_or_404(session, user_id)
    return await MemoryRepository(session).list_active(user_id)


@router.delete("/users/{user_id}/memories/{memory_id}", response_model=DeletedOut)
async def delete_memory(user_id: int, memory_id: int, session: AsyncSession = Depends(get_session)) -> DeletedOut:
    # delete đã scope theo user_id → user khác / id sai đều False → 404
    deleted = await MemoryRepository(session).delete(user_id, memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không tìm thấy ký ức")
    return DeletedOut(deleted=True)


@router.get("/users/{user_id}/reminders", response_model=list[ReminderOut])
async def get_reminders(user_id: int, session: AsyncSession = Depends(get_session)) -> list[Reminder]:
    await _user_or_404(session, user_id)
    return await ReminderRepository(session).list_for_user(user_id)


@router.delete("/users/{user_id}/reminders/{reminder_id}", response_model=DeletedOut)
async def delete_reminder(user_id: int, reminder_id: int, session: AsyncSession = Depends(get_session)) -> DeletedOut:
    deleted = await ReminderRepository(session).delete(user_id, reminder_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không tìm thấy lời nhắc")
    return DeletedOut(deleted=True)


@router.get("/users/{user_id}/articles", response_model=list[ArticleOut])
async def get_articles(user_id: int, session: AsyncSession = Depends(get_session)) -> list[Article]:
    await _user_or_404(session, user_id)
    return await ArticleRepository(session).recent_for_user(user_id)


@router.get("/users/{user_id}/messages", response_model=list[MessageOut])
async def get_messages(user_id: int, session: AsyncSession = Depends(get_session)) -> list[Message]:
    await _user_or_404(session, user_id)
    conversation = await ConversationRepository(session).get_latest(user_id)  # chỉ đọc — không get_or_create
    if conversation is None:
        return []
    return await ConversationRepository(session).recent_messages(conversation.id)


@router.get("/stats", response_model=StatsOut)
async def get_stats() -> StatsOut:
    # lazy import: app.main import routes ở top-level → import cấp module sẽ circular
    import app.main as main_mod

    return StatsOut(queue=queue.stats(), errors=main_mod._error_count)
