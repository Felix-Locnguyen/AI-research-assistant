"""Schema phản hồi cho REST API /api (pydantic v2 — datetime → ISO tự động)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    channel: str
    channel_user_id: str
    username: str | None = None
    created_at: datetime


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    content: str
    created_at: datetime
    expires_at: datetime | None = None


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    text: str
    remind_at: datetime
    repeat: str
    is_done: bool
    created_at: datetime


class ArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None = None
    title: str
    url: str
    source: str | None = None
    published_at: datetime | None = None
    summary: str | None = None
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    role: str
    content: str
    created_at: datetime


class DeletedOut(BaseModel):
    deleted: bool


class StatsOut(BaseModel):
    queue: dict[str, int]
    errors: int
