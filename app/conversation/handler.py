import logging

from app.agents.research import run_research
from app.channels.base import IncomingMessage
from app.conversation import tools
from app.conversation.context_builder import HISTORY_LIMIT, build_contents, load_system_prompt
from app.core import llm
from app.database.repository import ConversationRepository, UserRepository
from app.memory import extractor, retriever
from app.memory.manager import MemoryManager

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 3

# F4 — guard chống model "trả lời từ trí nhớ" cho câu data realtime: hoặc từ chối
# "không thể truy cập dữ liệu thời gian thực", hoặc bịa câu trả lời kèm số liệu bừa
# mà KHÔNG thực sự gọi tool (Qwen hay hứa "đã gọi research" nhưng không emit tool_call).
REFUSAL_MARKERS = (
    "không thể truy cập",
    "không có khả năng truy cập",
    "dữ liệu thời gian thực",
    "không có quyền truy cập",
)
# Chỉ từ khoá data thật sự — bỏ "hôm nay/hiện tại..." (câu "hôm nay thứ mấy" trả lời
# bằng đồng hồ trong system prompt là đúng, không được ép research).
REALTIME_HINTS = (
    "giá", "tỷ giá", "thời tiết", "tin ", "sự kiện", "kết quả",
    "bitcoin", "crypto", "chứng khoán", "vàng", "usd", "mới nhất",
)
# Nhánh A — lượt trước ĐÃ research (kết quả nằm trong tool messages) nhưng vẫn từ chối:
ANSWER_FROM_CONTEXT_NUDGE = (
    "[Hệ thống] Kết quả research ĐÃ CÓ trong lượt trước (các message tool). "
    "Trả lời câu hỏi DỰA TRÊN kết quả đó: nêu số liệu cụ thể kèm nguồn/link. "
    "TUYỆT ĐỐI KHÔNG nói mình không thể truy cập dữ liệu thời gian thực."
)
# Nhánh B — model CHƯA gọi research → handler tự chạy pipeline rồi đưa kết quả đây:
RESEARCH_DONE_NUDGE = (
    "[Hệ thống] Tool research ĐÃ ĐƯỢC THỰC HIỆN, đây là KẾT QUẢ:\n\n{results}\n\n"
    "Trả lời câu hỏi của người dùng DỰA TRÊN kết quả trên: nêu số liệu cụ thể (nếu có) "
    "kèm nguồn/link. TUYỆT ĐỐI KHÔNG nói mình không thể truy cập dữ liệu thời gian thực."
)


def _is_refusal(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in REFUSAL_MARKERS)


def _needs_research_retry(user_text: str, reply: str, research_called: bool) -> bool:
    """Câu hỏi cần dữ liệu mới mà reply từ chối HOẶC chưa từng gọi research → retry 1 lượt.

    Hai triệu chứng của cùng một bệnh (lịch sử hội thoại kéo model trả lời "từ đầu"):
    - từ chối rõ ràng: "không thể truy cập dữ liệu thời gian thực"
    - trả lời từ trí nhớ (link "biết sẵn") mà không research — giữ momentum xấu.
    """
    lowered = (user_text or "").lower()
    if not any(hint in lowered for hint in REALTIME_HINTS):
        return False
    return _is_refusal(reply) or not research_called

async def handle_message(message: IncomingMessage, session) -> str:
    user_repo = UserRepository(session)
    user = await user_repo.get_or_create(message.channel, message.user_id, message.username)
    preferences = await user_repo.get_preferences(user.id)

    memory_manager = MemoryManager(session)
    memories = await retriever.retrieve(session, user.id, message.text)

    conversation_repo = ConversationRepository(session)
    conversation = await conversation_repo.get_or_create(user.id)
    history = await conversation_repo.recent_messages(conversation.id, HISTORY_LIMIT)  # T31: bộ nhớ ngắn hạn

    contents = build_contents(history, message.text)
    system_prompt = load_system_prompt(preferences, memories)
    reply, research_called = await _reply(system_prompt, contents, user.id, session)
    if _needs_research_retry(message.text, reply, research_called):
        if research_called:
            # Nhánh A: kết quả research đã trong context → nudge trả lời từ đó
            logger.info("Đã research nhưng vẫn từ chối — nudge trả lời từ context (user %s)", user.id)
            nudged = contents + [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": ANSWER_FROM_CONTEXT_NUDGE},
            ]
            retry, _ = await _reply(system_prompt, nudged, user.id, session)
            if not _is_refusal(retry):
                reply = retry
        else:
            # Nhánh B: model không emit tool_call thật (hay bịa "đã gọi") →
            # handler tự chạy pipeline research — deterministic, không phụ thuộc model.
            logger.info("Chưa research — tự chạy pipeline research (user %s)", user.id)
            try:
                outcome = await run_research(message.text, preferences, user.id, session)
            except Exception:
                logger.exception("Lỗi research trực tiếp — giữ reply hiện tại")
                outcome = None
            if outcome is not None:
                nudged = contents + [
                    {"role": "user", "content": RESEARCH_DONE_NUDGE.format(results=outcome.formatted)},
                ]
                reply, _ = await _reply(system_prompt, nudged, user.id, session)

    await conversation_repo.add_message(conversation.id, "user", message.text)
    await conversation_repo.add_message(conversation.id, "assistant", reply)

    extractor.spawn(user.id, message.text, reply)  # T32: trích xuất ký ức nền, không chặn phản hồi
    return reply


async def _reply(
    system_prompt: str,
    contents: list[dict],
    user_id: int,
    session,
) -> tuple[str, bool]:
    """Trả (text, research_called) — research_called để guard F4 biết lượt này có tra cứu không."""
    research_called = False
    for _ in range(MAX_TOOL_ROUNDS):
        response = await llm.generate(
            system_prompt,
            contents,
            tools=tools.TOOLS,
        )
        if any(call.name == "research" for call in response.function_calls):
            research_called = True
        if not response.function_calls:
            return (response.text or ""), research_called
        # gửi kết quả tool ngược lại cho model để nó ra câu trả lời cuối
        contents.append(
            {
                "role": "assistant",
                "content": response.text or None,
                "tool_calls": [{"name": call.name, "args": call.args} for call in response.function_calls],
            }
        )
        for call in response.function_calls:
            result = await tools.execute(call, user_id, session)
            contents.append({"role": "tool", "name": call.name, "content": result})
    return "Xin lỗi, mình chưa xử lý được yêu cầu lần này.", research_called
