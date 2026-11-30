from datetime import datetime
from pathlib import Path

from app.database.models import Memory, Message
from app.memory.manager import build_context_markdown

PROMPT_FILE = Path(__file__).resolve().parents[2] / "prompts" / "assistant.md"
HISTORY_LIMIT = 20
_WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def load_system_prompt(preferences: dict[str, str], memories: list[Memory] | None = None) -> str:
    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    # Model local không có đồng hồ — cần "hôm nay" để tính "ngày mai"/"tuần sau" (EPIC 13)
    now = datetime.now()
    time_block = (
        "\n## Thời gian\n\n"
        f"- Bây giờ là **{_WEEKDAYS[now.weekday()]}, {now.strftime('%d/%m/%Y %H:%M')}** (giờ địa phương máy). "
        "Mọi lời nhắc/tính thời gian đều lấy mốc từ đây; `remind_at` viết theo ISO 8601 cùng giờ.\n"
    )
    return prompt + time_block + build_context_markdown(preferences, memories)

def build_contents(history: list[Message], user_text: str) -> list[dict]:
    contents = [
        {"role": "user" if msg.role == "user" else "assistant", "content": msg.content}
        for msg in history
    ]
    contents.append({"role": "user", "content": user_text})
    return contents
