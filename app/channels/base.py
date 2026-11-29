from dataclasses import dataclass

@dataclass(frozen=True)
class IncomingMessage:
    channel: str       # web (local)
    user_id: str
    username: str | None
    text: str


async def send_text(channel: str, user_id: str, text: str, proactive: bool = False) -> None:
    """Gửi tin nhắn tới user (dispatcher cho queue worker + notifier).

    Lazy-import để tránh circular import: web import IncomingMessage từ base.
    proactive=True dành cho gửi chủ động (lời nhắc) — kênh web luôn push qua SSE hub.
    """
    if channel == "web":
        from app.channels import web
        await web.send_text(user_id, text, proactive=proactive)
    else:
        raise ValueError(f"Kênh không hỗ trợ: {channel}")
