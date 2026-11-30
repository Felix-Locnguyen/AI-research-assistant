"""Unit test cho core.llm: _is_transient, _get_client, retry loop, parse, loads_json (T61/T78)."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import openai
import pytest

from app.core import llm


class FakeAPIError(Exception):
    def __init__(self, code: int, msg: str = "api error"):
        super().__init__(msg)
        self.status_code = code


def _completion(content=None, tool_calls=None) -> SimpleNamespace:
    """Completion giả có shape như openai ChatCompletion (choices[0].message)."""
    message = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _tool_call(name: str, arguments: str) -> SimpleNamespace:
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def _fake_client(outcomes: list):
    """Client giả: mỗi lần gọi lấy outcome kế tiếp (Exception → raise, còn lại trả về)."""
    client = MagicMock()
    index = {"n": 0}
    seen_kwargs: list = []

    async def _create(**kwargs):
        seen_kwargs.append(kwargs)
        i = index["n"]
        index["n"] += 1
        outcome = outcomes[i]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    client.chat.completions.create = _create
    client.call_count = lambda: index["n"]
    client.seen_kwargs = seen_kwargs
    return client


# ── _is_transient ────────────────────────────────────────────

def test_is_transient_runtime_error_false():
    # RuntimeError = lỗi cấu hình — retry vô ích
    assert llm._is_transient(RuntimeError("config")) is False


def test_is_transient_known_codes():
    assert llm._is_transient(FakeAPIError(503)) is True
    assert llm._is_transient(FakeAPIError(400)) is False
    assert llm._is_transient(FakeAPIError(429)) is False  # rate-limit: retry không cải thiện gì


def test_is_transient_connection_error_true():
    # server local chưa bật / timeout → đáng thử lại
    exc = openai.APIConnectionError(request=httpx.Request("GET", "http://localhost:11434"))
    assert llm._is_transient(exc) is True


def test_is_transient_unknown_exception_true():
    assert llm._is_transient(Exception("network")) is True


# ── _get_client ──────────────────────────────────────────────

def test_get_client_raises_without_base_url(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_base_url", "")
    monkeypatch.setattr(llm, "_client", None)
    with pytest.raises(RuntimeError, match="Thiếu LLM_BASE_URL"):
        llm._get_client()


def test_get_client_builds_async_openai(monkeypatch):
    monkeypatch.setattr(llm, "_client", None)
    client = llm._get_client()
    assert isinstance(client, openai.AsyncOpenAI)
    assert str(client.base_url).rstrip("/") == llm.settings.llm_base_url.rstrip("/")
    assert client.api_key  # openai lib bắt buộc key (mặc định "local")


# ── generate retry loop ──────────────────────────────────────

def test_generate_retries_transient_then_succeeds(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    completion = _completion(content="ok")
    client = _fake_client([FakeAPIError(503), completion])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    out = asyncio.run(llm.generate("sys", [{"role": "user", "content": "hi"}]))
    assert out.text == "ok"
    assert out.function_calls == []
    assert client.call_count() == 2


def test_generate_no_retry_on_non_transient(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    client = _fake_client([RuntimeError("config")])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    with pytest.raises(RuntimeError, match="config"):
        asyncio.run(llm.generate("sys", []))
    assert client.call_count() == 1


def test_generate_gives_up_after_max_retries(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    client = _fake_client([FakeAPIError(503)] * llm.MAX_RETRIES)
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    with pytest.raises(FakeAPIError):
        asyncio.run(llm.generate("sys", []))
    assert client.call_count() == llm.MAX_RETRIES


def test_generate_acquires_gate(monkeypatch):
    """Gate bọc quanh call API (EPIC 09)."""
    from contextlib import asynccontextmanager

    class RecordingGate:
        def __init__(self):
            self.entered = 0

        @asynccontextmanager
        async def acquire(self):
            self.entered += 1
            yield

    gate = RecordingGate()
    monkeypatch.setattr(llm, "LLM_GATE", gate)
    client = _fake_client([_completion(content="x")])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    asyncio.run(llm.generate("sys", []))
    assert gate.entered == 1
    assert client.call_count() == 1


# ── json mode + tools ────────────────────────────────────────

def test_generate_sends_json_format_with_schema(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    client = _fake_client([_completion(content='[1]')])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    asyncio.run(llm.generate("sys", [], response_schema={"type": "array"}))
    assert client.seen_kwargs[0]["response_format"] == {"type": "json_object"}


def test_generate_drops_json_format_on_bad_request(monkeypatch):
    """Server local không nhận response_format → thử lại NGAY không json mode."""
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    bad = openai.BadRequestError(
        "bad response_format", response=httpx.Response(400, request=httpx.Request("POST", "http://x")), body=None
    )
    client = _fake_client([bad, _completion(content='[]')])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    out = asyncio.run(llm.generate("sys", [], response_schema={"type": "array"}))
    assert out.text == "[]"
    assert client.call_count() == 2
    assert "response_format" not in client.seen_kwargs[1]


def test_generate_sends_tools(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_BACKOFF_SECONDS", 0)
    tools = [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]
    client = _fake_client([_completion(content="")])
    monkeypatch.setattr(llm, "_get_client", lambda: client)

    asyncio.run(llm.generate("sys", [], tools=tools))
    assert client.seen_kwargs[0]["tools"] == tools


# ── _parse ───────────────────────────────────────────────────

def test_parse_plain_text():
    out = llm._parse(_completion(content="xin chào"))
    assert (out.text, out.function_calls) == ("xin chào", [])


def test_parse_none_content_becomes_empty():
    assert llm._parse(_completion(content=None)).text == ""


def test_parse_tool_calls():
    completion = _completion(
        content=None,
        tool_calls=[
            _tool_call("save_user_preference", '{"key": "city", "value": "HN"}'),
            _tool_call("list_memories", "{}"),
        ],
    )
    out = llm._parse(completion)
    assert out.function_calls[0].name == "save_user_preference"
    assert out.function_calls[0].args == {"key": "city", "value": "HN"}
    assert out.function_calls[1].args == {}


def test_parse_malformed_tool_args_becomes_empty_dict():
    completion = _completion(tool_calls=[_tool_call("save_memory", "not-json{")])
    out = llm._parse(completion)
    assert out.function_calls[0].args == {}


# ── loads_json ───────────────────────────────────────────────

def test_loads_json_plain_array():
    assert llm.loads_json('["a", "b"]') == ["a", "b"]


def test_loads_json_strips_code_fence():
    assert llm.loads_json('```json\n[1, 2]\n```') == [1, 2]
    assert llm.loads_json("```\n[]\n```") == []


def test_loads_json_extracts_json_around_prose():
    assert llm.loads_json('Kết quả của bạn:\n["q1", "q2"]\nHy vọng hữu ích!') == ["q1", "q2"]


def test_loads_json_empty_and_invalid_raise():
    with pytest.raises(json.JSONDecodeError):
        llm.loads_json("")
    with pytest.raises(json.JSONDecodeError):
        llm.loads_json(None)
    with pytest.raises(json.JSONDecodeError):
        llm.loads_json("hoàn toàn không phải json")


# ── _build_messages ──────────────────────────────────────────

def test_build_messages_prepends_system():
    out = llm._build_messages("sys", [{"role": "user", "content": "hi"}])
    assert out == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
    ]


def test_build_messages_history_mapping():
    contents = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
    ]
    out = llm._build_messages("sys", contents)
    assert out[1]["role"] == "user"
    assert out[2]["role"] == "assistant"
    assert out[2]["content"] == "b"


def test_build_messages_tool_roundtrip_ids():
    """Assistant tool_calls nhận id theo thứ tự; tool result bám đúng id."""
    contents = [
        {"role": "user", "content": "lưu city"},
        {
            "role": "assistant",
            "tool_calls": [{"name": "save_user_preference", "args": {"key": "city"}}],
        },
        {"role": "tool", "name": "save_user_preference", "content": "Đã lưu."},
    ]
    out = llm._build_messages("sys", contents)
    assistant = out[2]
    tool = out[3]
    assert assistant["role"] == "assistant"
    call_id = assistant["tool_calls"][0]["id"]
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"key": "city"}
    assert tool == {"role": "tool", "tool_call_id": call_id, "content": "Đã lưu."}


def test_build_messages_multiple_calls_unique_ids():
    contents = [
        {"role": "assistant", "tool_calls": [{"name": "a", "args": {}}, {"name": "b", "args": {}}]},
        {"role": "tool", "name": "a", "content": "1"},
        {"role": "tool", "name": "b", "content": "2"},
    ]
    out = llm._build_messages("sys", contents)
    ids = [c["id"] for c in out[1]["tool_calls"]]
    assert ids[0] != ids[1]
    assert out[2]["tool_call_id"] == ids[0]
    assert out[3]["tool_call_id"] == ids[1]
