"""Kết nối LLM local qua OpenAI-compatible API (Ollama / LM Studio — EPIC 13).

Adapter 1 chỗ: module này là nơi DUY NHẤT biết wire-format OpenAI.
Caller truyền system prompt + list message (OpenAI chat format) + optional tools/JSON schema;
nhận LLMResponse(text, function_calls) — interface giống hệt bản Gemini cũ.
"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass

import openai
from openai import AsyncOpenAI

from app.core.config import settings
from app.core.ratelimit import LLM_GATE

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1  # 1s, 2s, 4s
TRANSIENT_CODES = {500, 502, 503, 504}  # 429 bỏ ra: retry chỉ tốn thêm thời gian vô ích
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


@dataclass(frozen=True)
class FunctionCall:
    """Một tool call model yêu cầu — tools.execute() đọc .name / .args."""

    name: str
    args: dict


@dataclass(frozen=True)
class LLMResponse:
    """Kết quả 1 lượt gọi LLM — cùng shape với response cũ của Gemini."""

    text: str
    function_calls: list[FunctionCall]


_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    # lazy: app vẫn khởi động được khi server local chưa chạy
    global _client
    if _client is None:
        if not settings.llm_base_url:
            raise RuntimeError("Thiếu LLM_BASE_URL trong .env")
        _client = AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key or "local",
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # tự xử lý retry trong generate() — tránh retry kép của lib
        )
    return _client


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, RuntimeError):  # lỗi cấu hình thì thử lại vô ích
        return False
    if isinstance(exc, openai.APIConnectionError):
        return True  # timeout / connection-refused (server chưa bật): đáng thử lại
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(code, int):
        return code in TRANSIENT_CODES
    return True  # lỗi chưa phân loại: đáng thử lại


def loads_json(text: str | None):
    """json.loads bền với output của local LLM: strip code-fence, trích chuỗi JSON
    nếu model viết thêm lời dẫn quanh. Ném json.JSONDecodeError nếu vẫn hỏng."""
    if not text:
        raise json.JSONDecodeError("empty", "", 0)
    candidates = [text]
    fenced = _FENCE_RE.search(text)
    if fenced:
        candidates.append(fenced.group(1))
    stripped = text.strip()
    for opener, closer in (("[", "]"), ("{", "}")):  # model hay viết "Kết quả: [...]"
        start, end = stripped.find(opener), stripped.rfind(closer)
        if 0 <= start < end:
            candidates.append(stripped[start : end + 1])
    last_exc: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_exc = exc
    raise last_exc  # type: ignore[union-attr]


def _build_messages(system_prompt: str, contents: list[dict]) -> list[dict]:
    """Chuyển message nội bộ → wire message OpenAI.

    Nội bộ: {"role": "user"|"assistant", "content"} + sau tool-call thì
    {"role": "assistant", "tool_calls": [{"name","args"}]} +
    {"role": "tool", "name", "content"} (theo thứ tự, ngay sau assistant turn).
    Wire format cần tool_call_id khớp — tổng hợp theo thứ tự khi translate.
    """
    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    pending_ids: list[str] = []  # id của các call chưa có tool-result tương ứng
    call_seq = 0
    for message in contents:
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            wire_calls = []
            for call in message["tool_calls"]:
                call_id = f"call_{call_seq}"
                call_seq += 1
                pending_ids.append(call_id)
                wire_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call.get("args") or {}, ensure_ascii=False),
                        },
                    }
                )
            messages.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": wire_calls}
            )
        elif role == "tool":
            call_id = pending_ids.pop(0) if pending_ids else "call_unknown"
            messages.append({"role": "tool", "tool_call_id": call_id, "content": str(message.get("content") or "")})
        else:
            messages.append({"role": role, "content": message.get("content") or ""})
    return messages


def _parse(completion) -> LLMResponse:
    message = completion.choices[0].message
    calls: list[FunctionCall] = []
    for tool_call in (message.tool_calls or []):
        raw = tool_call.function.arguments or "{}"
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Tool call args không phải JSON hợp lệ (%r) — dùng {}", raw)
            args = {}
        if not isinstance(args, dict):
            args = {}
        calls.append(FunctionCall(name=tool_call.function.name, args=args))
    return LLMResponse(text=message.content or "", function_calls=calls)


async def generate(
    system_prompt: str,
    contents: list[dict],
    tools: list[dict] | None = None,   # OpenAI tool dicts (xem conversation/tools.py)
    response_schema: type | dict | None = None,
) -> LLMResponse:
    """Gọi LLM 1 lượt. response_schema → response_format json_object (mất thì vẫn
    parse được nhờ prompt "CHỈ JSON" + loads_json). Retry: timeout/refused/5xx."""
    messages = _build_messages(system_prompt, contents)
    # temperature thấp: Qwen2.5-7B chọn tool ổn định hơn nhiều ở ~0.2 (fix "quên gọi research")
    # và JSON mode bền hơn — creativity của trợ lý không cần temp cao.
    base_kwargs: dict = {"model": settings.llm_model, "messages": messages, "temperature": 0.2}
    if tools:
        base_kwargs["tools"] = tools

    use_json_format = bool(response_schema)
    for attempt in range(MAX_RETRIES):
        kwargs = dict(base_kwargs)
        if use_json_format:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            # Gate QUANH mỗi attempt API — KHÔNG bao quanh backoff sleep
            async with LLM_GATE.acquire():
                completion = await _get_client().chat.completions.create(**kwargs)
            return _parse(completion)
        except openai.BadRequestError as exc:
            # một số server local không nhận response_format → bỏ json mode, thử lại
            if use_json_format:
                logger.warning("Server từ chối response_format — tắt json mode: %s", exc)
                use_json_format = False
                continue
            raise
        except Exception as exc:
            if attempt == MAX_RETRIES - 1 or not _is_transient(exc):
                raise
            wait = RETRY_BACKOFF_SECONDS * 2**attempt
            logger.warning("LLM lỗi tạm thời (%s), thử lại sau %ss: %s", type(exc).__name__, wait, exc)
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")
