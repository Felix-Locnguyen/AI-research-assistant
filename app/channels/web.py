"""Kênh chat web local — thay cho Telegram/Zalo/Messenger.

Luồng: trang chat POST /chat → queue (T58) → worker xử lý → hub.publish(reply).
Lời nhắc chủ động (notifier) cũng đi qua cùng hub → SSE push tới mọi tab đang mở.

- Không auth: chỉ bind localhost (docker-compose ports 127.0.0.1:8000:8000).
- User cố định: channel="web", channel_user_id="local" (một người dùng local).
- Hub in-process: mỗi tab 1 asyncio.Queue, publish bắn cho mọi subscriber;
  không có tab nào mở thì tin mất (nhưng đã lưu DB → hiện lại qua /chat/history).
"""

import asyncio
import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import IncomingMessage
from app.core.queue import QueueFullError, enqueue
from app.database.connection import SessionLocal
from app.database.models import User
from app.database.repository import ConversationRepository

logger = logging.getLogger(__name__)
router = APIRouter()

CHANNEL = "web"
USER_ID = "local"          # channel_user_id cố định cho user local
USERNAME = "local"
HISTORY_LIMIT = 100        # số tin hiển thị khi mở trang (context LLM vẫn 20)
HEARTBEAT_SECONDS = 25     # SSE ping giữ kết nối sống

INDEX_FILE = Path(__file__).resolve().parents[1] / "static" / "index.html"


# ── SSE hub in-process ──────────────────────────────────────────

_subscribers: set[asyncio.Queue] = set()


def subscribe() -> asyncio.Queue:
    """Đăng ký nhận tin — mỗi kết nối SSE một queue riêng."""
    queue: asyncio.Queue = asyncio.Queue()
    _subscribers.add(queue)
    return queue


def unsubscribe(queue: asyncio.Queue) -> None:
    _subscribers.discard(queue)


def publish(text: str) -> None:
    """Bắn tin tới mọi tab đang mở (reply của worker / lời nhắc của notifier)."""
    payload = json.dumps({"text": text}, ensure_ascii=False)
    for queue in list(_subscribers):
        queue.put_nowait(payload)


async def send_text(user_id: str, text: str, proactive: bool = False) -> None:
    """Điểm vào cho dispatcher base.send_text + notifier — push qua SSE hub."""
    publish(text)


# ── Endpoints ────────────────────────────────────────────────────


class ChatIn(BaseModel):
    text: str = Field(min_length=1)


@router.get("/")
async def index() -> FileResponse:
    """Trang chat (UI 1 file, không build tool)."""
    return FileResponse(INDEX_FILE)


@router.post("/chat")
async def chat(message: ChatIn) -> dict:
    """Nhận tin từ trang chat — đưa vào queue, worker sẽ xử lý + push reply qua SSE."""
    text = message.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Tin nhắn rỗng")
    incoming = IncomingMessage(channel=CHANNEL, user_id=USER_ID, username=USERNAME, text=text)
    try:
        enqueue(incoming)
    except QueueFullError:
        raise HTTPException(status_code=503, detail="Hàng đợi tin nhắn đầy, thử lại sau")
    # 202: đã nhận vào queue — reply sẽ tới qua SSE (/chat/stream)
    return JSONResponse(status_code=202, content={"status": "queued"})


@router.get("/chat/stream")
async def chat_stream() -> StreamingResponse:
    """SSE: nhận reply + lời nhắc chủ động. EventSource tự reconnect khi mất kết nối."""

    async def event_stream():
        queue = subscribe()
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"  # heartbeat — trình duyệt không idle-timeout
                    continue
                yield f"data: {payload}\n\n"
        finally:
            unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _local_user(session: AsyncSession) -> User | None:
    """Chỉ đọc — không tạo user rác trên đường read."""
    stmt = select(User).where(User.channel == CHANNEL, User.channel_user_id == USER_ID)
    return (await session.execute(stmt)).scalar_one_or_none()


@router.get("/chat/history")
async def chat_history() -> dict:
    """Lịch sử hội thoại gần nhất để hiển thị khi mở trang (chưa có hội thoại → rỗng)."""
    async with SessionLocal() as session:
        user = await _local_user(session)
        if user is None:
            return {"messages": []}
        conversation = await ConversationRepository(session).get_latest(user.id)
        if conversation is None:
            return {"messages": []}
        messages = await ConversationRepository(session).recent_messages(
            conversation.id, HISTORY_LIMIT
        )
        return {
            "messages": [
                {"role": m.role, "content": m.content, "created_at": m.created_at.isoformat()}
                for m in messages
            ]
        }
