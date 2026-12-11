import asyncio
import base64
import json
import socket
import threading
import time
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pymupdf as fitz
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

from web.backend import palette, palette_mcp
from web.backend.app import app
from web.backend.providers.base import ProviderResult, ToolCall


@pytest.fixture(autouse=True)
def clear_sessions():
    palette.sessions.clear()
    yield
    palette.sessions.clear()


def test_pdf_text_and_visual_pages():
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Width 120 mm")
    data = pdf.tobytes()
    pdf.close()
    attachment = palette.Attachment(name="spec.pdf", data_base64=base64.b64encode(data).decode())
    text, images = asyncio.run(palette.prepare_attachments([attachment]))
    assert "Width 120 mm" in text
    assert len(images) == 1 and images[0][0] == "image/png"
    message = palette.build_message("anthropic", text, images)
    assert message["content"][1]["type"] == "image"
    message = palette.build_message("openai", text, images)
    assert message["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_invalid_and_unsupported_attachments_are_rejected():
    with pytest.raises(ValueError, match="invalid file data"):
        asyncio.run(palette.prepare_attachments([palette.Attachment(name="bad.pdf", data_base64="!")]))
    with pytest.raises(ValueError, match="unsupported"):
        asyncio.run(palette.prepare_attachments([
            palette.Attachment(name="bad.docx", data_base64=base64.b64encode(b"data").decode())
        ]))


def test_pdf_page_limit_is_explicit():
    pdf = fitz.open()
    for _ in range(palette.MAX_PAGES + 1):
        pdf.new_page()
    data = base64.b64encode(pdf.tobytes()).decode()
    pdf.close()
    with pytest.raises(ValueError, match="exceeds 10 pages"):
        asyncio.run(palette.prepare_attachments([palette.Attachment(name="large.pdf", data_base64=data)]))


def test_dwg_summary_is_included_as_reference_data():
    summary = '{"total_entity_count":1,"entities":[]}'
    text, images = asyncio.run(palette.prepare_attachments([
        palette.Attachment(name="input.dwg", data_base64=base64.b64encode(summary.encode()).decode())
    ]))
    assert "DWG model-space summary" in text and "total_entity_count" in text and not images


def test_approval_is_required_and_cannot_be_replayed(monkeypatch):
    calls = []

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            messages.append({"role": "assistant", "content": "tool requested"})
            if not any(item.get("role") == "tool" for item in messages):
                return ProviderResult(None, [ToolCall("call1", "draw_line", {"x": 1})])
            return ProviderResult("Done", [])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="draw_line")]

    async def call_tool(name, arguments):
        calls.append((name, arguments))
        return "ok"

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    client = TestClient(app)
    session_id = "a" * 32
    turn = client.post("/api/palette/turn", json={
        "session_id": session_id, "provider": "openai", "message": "Draw a line"
    }).json()
    assert turn["type"] == "approval" and calls == []
    decision = {"session_id": session_id, "approval_id": turn["approval_id"], "approved": True}
    result = client.post("/api/palette/decision", json=decision)
    assert result.json() == {"type": "reply", "text": "Done"}
    assert calls == [("draw_line", {"x": 1})]
    assert client.post("/api/palette/decision", json=decision).status_code == 409
    assert calls == [("draw_line", {"x": 1})]


def test_declined_call_is_not_dispatched(monkeypatch):
    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            if not any(item.get("role") == "tool" for item in messages):
                return ProviderResult(None, [ToolCall("call1", "draw_line", {})])
            return ProviderResult("Declined", [])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="draw_line")]

    async def never_call(*args):
        pytest.fail("Declined tool was dispatched")

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", never_call)
    client = TestClient(app)
    session_id = "b" * 32
    turn = client.post("/api/palette/turn", json={
        "session_id": session_id, "provider": "openai", "message": "Draw"
    }).json()
    result = client.post("/api/palette/decision", json={
        "session_id": session_id, "approval_id": turn["approval_id"], "approved": False
    })
    assert result.json() == {"type": "reply", "text": "Declined"}


def test_chat_approval_runs_following_tools_and_is_reset(monkeypatch):
    calls = []

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            results = sum(item.get("role") == "tool" for item in messages)
            if results < 2:
                return ProviderResult(None, [ToolCall(str(results), "draw_line", {"n": results})])
            if results == 2 and sum(item.get("role") == "user" for item in messages) > 1:
                return ProviderResult(None, [ToolCall("2", "draw_line", {"n": 2})])
            return ProviderResult("Done", [])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="draw_line")]

    async def call_tool(name, arguments):
        calls.append(arguments["n"])
        return "ok"

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        session_id = "g" * 32
        turn = {"session_id": session_id, "provider": "openai", "message": "Draw"}
        proposal = client.post("/api/palette/turn", json=turn).json()
        assert proposal["type"] == "approval" and calls == []
        decision = {"session_id": session_id, "approval_id": proposal["approval_id"],
                    "approved": True, "approve_session": True}
        assert client.post("/api/palette/decision", json=decision).json()["type"] == "reply"
        assert calls == [0, 1]
        assert client.post("/api/palette/decision", json=decision).status_code == 409
        assert client.post("/api/palette/turn", json=turn).json()["type"] == "reply"
        assert calls == [0, 1, 2]
        assert client.post("/api/palette/reset", json={"session_id": session_id}).status_code == 200
        assert client.post("/api/palette/turn", json=turn).json()["type"] == "approval"
        assert calls == [0, 1, 2]


def test_decline_does_not_grant_chat_approval(monkeypatch):
    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            n = sum(item.get("role") == "tool" for item in messages)
            return ProviderResult(None, [ToolCall(str(n), "draw_line", {"n": n})])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="draw_line")]

    async def never_call(*args):
        pytest.fail("Declined tool was dispatched")

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", never_call)
    with TestClient(app) as client:
        session_id = "h" * 32
        proposal = client.post("/api/palette/turn", json={
            "session_id": session_id, "provider": "openai", "message": "Draw"
        }).json()
        response = client.post("/api/palette/decision", json={
            "session_id": session_id, "approval_id": proposal["approval_id"],
            "approved": False, "approve_session": True
        })
        assert response.json()["type"] == "approval"
        assert not palette.sessions[session_id].auto_approved


def test_copilot_chat_approval_runs_multiple_calls_and_expires(monkeypatch):
    executed = []

    class FakeCopilot:
        def __init__(self):
            self.remaining = 0

        async def start(self, model, tools, guidance):
            assert "do not ask conversational permission" in guidance

        async def send(self, text, images):
            self.remaining = 2
            return {"type": "approval", "name": "draw_line", "input": {}}

        async def decide(self, approved):
            assert approved
            executed.append("draw_line")
            self.remaining -= 1
            if self.remaining:
                return {"type": "approval", "name": "draw_line", "input": {}}
            return {"type": "reply", "text": "Done"}

        async def close(self):
            pass

    async def list_tools():
        return []

    monkeypatch.setattr(palette.palette_copilot, "CopilotChat", FakeCopilot)
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    with TestClient(app) as client:
        session_id = "i" * 32
        turn = {"session_id": session_id, "provider": "github_copilot", "message": "Draw"}
        proposal = client.post("/api/palette/turn", json=turn).json()
        assert proposal["type"] == "approval" and not executed
        response = client.post("/api/palette/decision", json={
            "session_id": session_id, "approval_id": proposal["approval_id"],
            "approved": True, "approve_session": True
        })
        assert response.json() == {"type": "reply", "text": "Done"}
        assert len(executed) == 2
        assert client.post("/api/palette/turn", json=turn).json()["type"] == "reply"
        assert len(executed) == 4
        client.post("/api/palette/reset", json={"session_id": session_id})
        assert client.post("/api/palette/turn", json=turn).json()["type"] == "approval"
        assert len(executed) == 4


def test_automatic_tool_failure_stops_chat_without_retry(monkeypatch):
    calls = []

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            n = sum(item.get("role") == "tool" for item in messages)
            return ProviderResult(None, [ToolCall(str(n), "draw_line", {"n": n})])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="draw_line")]

    async def call_tool(name, arguments):
        calls.append(arguments["n"])
        if arguments["n"] == 1:
            raise RuntimeError("drawing outcome unknown")
        return "ok"

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        session_id = "j" * 32
        proposal = client.post("/api/palette/turn", json={
            "session_id": session_id, "provider": "openai", "message": "Draw"
        }).json()
        response = client.post("/api/palette/decision", json={
            "session_id": session_id, "approval_id": proposal["approval_id"],
            "approved": True, "approve_session": True
        })
        assert response.status_code == 400
        assert "do not retry an uncertain write" in response.json()["detail"]
        assert calls == [0, 1]
        assert session_id not in palette.sessions


def test_invalid_variant_proposal_is_corrected_before_approval(monkeypatch):
    from tools import variant_tools

    schema = variant_tools.VariantToolSpec.model_json_schema()
    schema = {"$defs": schema["$defs"], "type": "object", "properties": {
        "variants": {"type": "array", "items": {k: v for k, v in schema.items() if k != "$defs"}}
    }, "required": ["variants"]}
    bad = {"name": "EOF", "insertion_point": [0, 0, 0], "components": [
        {"type": "box", "center": [0, 0, 0], "size": [1, 2, 3]}
    ]}
    good = {"name": "EOF", "insertion_point": [0, 0, 0], "components": [
        {"kind": "box", "category": "metal_parts", "position": [0, 0, 0],
         "length": 1, "width": 2, "height": 3}
    ]}
    calls = []

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            result = next((m["content"] for m in messages if m.get("role") == "tool"), None)
            if result is None:
                return ProviderResult(None, [ToolCall("bad", "create_product_variant_blocks", {"variants": [bad]})])
            assert "'kind'" in result and "no drawing was changed" in result
            return ProviderResult(None, [ToolCall("good", "create_product_variant_blocks", {"variants": [good]})])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="create_product_variant_blocks", inputSchema=schema)]

    async def call_tool(name, arguments):
        calls.append((name, arguments))
        return "ok"

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        response = client.post("/api/palette/turn", json={
            "session_id": "c" * 32, "provider": "openai", "message": "Preview variants"
        })
        assert response.status_code == 200, response.text
        assert response.json()["input"] == {"variants": [good]}
        assert response.json()["type"] == "approval"
        assert calls == []


def test_invalid_component_proposal_is_corrected_before_approval(monkeypatch):
    from tools import primtech_3d

    server = FastMCP("test")
    primtech_3d.register(server)
    schema = asyncio.run(server.list_tools())[0].inputSchema
    bad = {"components": [{"type": "box", "center": [0, 0, 0], "size": [1, 2, 3]}]}
    good = {"components": [{"kind": "box", "category": "metal_parts", "position": [0, 0, 0],
                             "length": 1, "width": 2, "height": 3}]}

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            feedback = next((m["content"] for m in messages if m.get("role") == "tool"), None)
            if feedback:
                assert "'kind'" in feedback and "no drawing was changed" in feedback
            return ProviderResult(None, [ToolCall("call", "create_3d_components_from_spec",
                                                  good if feedback else bad)])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools():
        return [SimpleNamespace(name="create_3d_components_from_spec", inputSchema=schema)]

    async def never_call(*args):
        pytest.fail("Tool dispatched before approval")

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", never_call)
    with TestClient(app) as client:
        result = client.post("/api/palette/turn", json={
            "session_id": "d" * 32, "provider": "openai", "message": "Preview"
        })
        assert result.status_code == 200, result.text
        assert result.json()["type"] == "approval"
        assert result.json()["input"] == good


def test_stream_progress_uses_provider_token_usage(monkeypatch):
    class FakeProvider:
        async def chat_stream(self, messages, tools, api_key, base_url, *, report_progress):
            assert report_progress
            yield {"type": "progress"}
            yield {"type": "text_delta", "text": "Ready"}
            yield {"type": "usage", "completion_tokens": 12}
            yield {"type": "done", "tool_calls": []}

    async def list_tools():
        return []

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    with TestClient(app) as client:
        session_id = "e" * 32
        response = client.post("/api/palette/turn", json={
            "session_id": session_id, "provider": "openai_compatible",
            "model": "local", "base_url": "http://localhost:11434/v1",
            "message": "Hi", "stream_progress": True
        })
        assert response.json() == {"type": "reply", "text": "Ready"}
        status = client.get(f"/api/palette/status/{session_id}").json()
        assert status["phase"] == "Receiving model events"
        assert status["completion_tokens"] == 12
        assert status["tokens_per_second"] is not None
        assert status["output_chunks"] == 1
        assert status["live_text"] == "Ready"
        palette.sessions[session_id].completion_tokens = None
        assert client.get(f"/api/palette/status/{session_id}").json()["tokens_per_second"] is None


def test_status_is_observable_while_model_is_waiting(monkeypatch):
    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()

        class FakeProvider:
            async def chat_stream(self, messages, tools, api_key, base_url, *, report_progress):
                entered.set()
                await release.wait()
                yield {"type": "done", "tool_calls": []}

        async def list_tools():
            return []

        monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
        monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
        request = SimpleNamespace(headers={})
        turn = palette.Turn(session_id="w" * 32, provider="openai_compatible",
                            model="local", base_url="http://localhost:11434/v1",
                            message="Hi", stream_progress=True)
        pending = asyncio.create_task(palette.turn(turn, request))
        await entered.wait()
        status = await palette.status(turn.session_id, request)
        assert status["phase"] == "Waiting for model"
        assert status["last_activity_seconds"] is None
        assert status["tokens_per_second"] is None
        release.set()
        assert (await pending)["type"] == "reply"

    asyncio.run(exercise())


def test_copilot_live_events_and_tool_phase():
    pytest.importorskip("copilot")
    from copilot.session_events import (
        AssistantMessageDeltaData, AssistantMessageStartData, AssistantReasoningDeltaData,
    )
    from web.backend.palette_copilot import CopilotChat

    async def exercise():
        session_id = "v" * 32
        session = palette.Session("github_copilot", None, None)
        palette.sessions[session_id] = session
        chat = CopilotChat()
        chat.on_progress = lambda kind, text: palette.copilot_progress(session, kind, text)
        request = SimpleNamespace(headers={})
        chat._on_event(SimpleNamespace(data=AssistantMessageStartData(message_id="1")))
        chat._on_event(SimpleNamespace(data=AssistantReasoningDeltaData(
            delta_content="private reasoning", reasoning_id="r")))
        status = await palette.status(session_id, request)
        assert status["phase"] == "GitHub Copilot is processing the request"
        assert "private reasoning" not in str(status)
        chat._on_event(SimpleNamespace(data=AssistantMessageDeltaData(
            delta_content="I will model the base.", message_id="1")))
        status = await palette.status(session_id, request)
        assert status["live_text"] == "I will model the base."
        assert status["activity_kind"] == "model"
        palette.set_phase(session, "Running CAD tool: draw_rectangle", "tool")
        session.live_text = ""
        chat._on_event(SimpleNamespace(data=AssistantMessageDeltaData(
            delta_content="late text", message_id="1")))
        status = await palette.status(session_id, request)
        assert status["phase"] == "Running CAD tool: draw_rectangle"
        assert status["activity_kind"] == "tool" and status["live_text"] == ""
        chat.on_progress("waiting", "")
        status = await palette.status(session_id, request)
        assert status["phase"] == "CAD tool finished; waiting for GitHub Copilot"
        assert status["activity_kind"] == "model"
        chat._on_event(SimpleNamespace(data=AssistantMessageStartData(message_id="2")))
        chat._on_event(SimpleNamespace(data=AssistantMessageDeltaData(
            delta_content="x" * 5000, message_id="2")))
        assert len((await palette.status(session_id, request))["live_text"]) == 4000

    asyncio.run(exercise())


def test_streamed_text_is_observable_before_response_finishes(monkeypatch):
    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()

        class FakeProvider:
            async def chat_stream(self, messages, tools, api_key, base_url, *, report_progress):
                yield {"type": "text_delta", "text": "Preparing the base"}
                entered.set()
                await release.wait()
                yield {"type": "done", "tool_calls": []}

        async def list_tools():
            return []

        monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
        monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
        request = SimpleNamespace(headers={})
        turn = palette.Turn(session_id="u" * 32, provider="openai_compatible",
                            model="local", base_url="http://localhost:11434/v1",
                            message="Draw", stream_progress=True)
        pending = asyncio.create_task(palette.turn(turn, request))
        try:
            await entered.wait()
            status = await palette.status(turn.session_id, request)
            assert status["live_text"] == "Preparing the base"
            assert not pending.done()
        finally:
            release.set()
            await pending

    asyncio.run(exercise())


def test_kimi_preset_uses_official_endpoint_and_requires_key(monkeypatch):
    seen = {}

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            seen.update(key=api_key, url=base_url)
            return ProviderResult("Ready", [])

    async def list_tools():
        return []

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    with TestClient(app) as client:
        data = {"session_id": "k" * 32, "provider": "kimi", "message": "Hi"}
        assert client.post("/api/palette/turn", json=data).status_code == 400
        data["api_key"] = "test-key"
        assert client.post("/api/palette/turn", json=data).json()["text"] == "Ready"
        assert seen == {"key": "test-key", "url": "https://api.moonshot.ai/v1"}


def test_kimi_preserves_assistant_reasoning_for_followup_tool_calls(monkeypatch):
    from openai.types.chat import ChatCompletion
    from web.backend.agent_loop import _build_provider

    llm, _ = _build_provider("kimi", None)
    assert llm.model == "kimi-k3.1-pro"
    response = ChatCompletion.model_validate({
        "id": "test", "object": "chat.completion", "created": 1, "model": "kimi-k3.1-pro",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None, "reasoning_content": "reasoning",
            "tool_calls": [{"id": "call", "type": "function",
                            "function": {"name": "preview", "arguments": "{}"}}],
        }}],
    })

    class Client:
        chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: respond()))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def respond():
        return response

    monkeypatch.setattr(llm, "_build_client", lambda *_: Client())
    messages = []
    result = asyncio.run(llm.chat(messages, [], "test-key", palette.KIMI_BASE_URL))
    assert result.tool_calls[0].name == "preview"
    assert messages[-1]["reasoning_content"] == "reasoning"
    assert messages[-1]["tool_calls"][0]["function"]["name"] == "preview"


def test_openai_stream_preserves_reasoning_and_uses_actual_usage(monkeypatch):
    from web.backend.providers.openai_provider import OpenAIProvider

    llm = OpenAIProvider("local")
    chunks = [
        SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(
            reasoning_content="think", content=None, tool_calls=[]))]),
        SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(
            reasoning_content=None, content="answer", tool_calls=[]))]),
        SimpleNamespace(usage=SimpleNamespace(completion_tokens=7), choices=[]),
    ]

    async def stream():
        for chunk in chunks:
            yield chunk

    async def create(**kwargs):
        assert kwargs["stream_options"] == {"include_usage": True}
        assert "tools" not in kwargs
        return stream()

    class Client:
        chat = SimpleNamespace(completions=SimpleNamespace(create=create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(llm, "_build_client", lambda *_: Client())
    messages = []

    async def run():
        return [event async for event in llm.chat_stream(messages, [], "", "http://localhost/v1",
                                                           report_progress=True)]

    events = asyncio.run(run())
    assert {"type": "usage", "completion_tokens": 7} in events
    assert messages[-1]["reasoning_content"] == "think"
    assert messages[-1]["content"] == "answer"


def test_anthropic_omits_empty_tool_list(monkeypatch):
    import anthropic
    from web.backend.providers.anthropic_provider import AnthropicProvider

    calls = []

    class Client:
        messages = SimpleNamespace(create=None)

        def __init__(self, **kwargs):
            self.messages = SimpleNamespace(create=self.create)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="Done")])

    monkeypatch.setattr(anthropic, "AsyncAnthropic", Client)
    asyncio.run(AnthropicProvider().chat([], [], "fake-key"))
    assert "tools" not in calls[0]


def test_palette_rejects_browser_origins():
    client = TestClient(app)
    response = client.post("/api/palette/reset", json={"session_id": "x"},
                           headers={"Origin": "https://example.com"})
    assert response.status_code == 403


@pytest.mark.parametrize("approved", [True, False])
def test_github_copilot_approval_and_images(monkeypatch, approved):
    copilot = pytest.importorskip("copilot")

    calls = []
    seen = {}

    class FakeSession:
        session_id = "sdk-session"

        def __init__(self, options):
            self.options = options

        def on(self, handler):
            seen["event_handler"] = handler

        async def send_and_wait(self, text, **kwargs):
            seen["text"] = text
            seen["attachments"] = kwargs["attachments"]
            handler = self.options["tools"]["definitions"][0].handler
            result = await handler(SimpleNamespace(tool_name="draw_line", arguments={"x": 1}))
            seen["tool_result"] = result
            return SimpleNamespace(data=SimpleNamespace(content="Finished"))

    class FakeClient:
        def __init__(self, **kwargs):
            seen["client_options"] = kwargs

        async def get_auth_status(self):
            return SimpleNamespace(is_authenticated=True, login="tester")

        async def list_models(self):
            return [SimpleNamespace(id="auto", name="Auto")]

        async def start(self):
            pass

        async def create_session(self, **kwargs):
            seen["session_options"] = kwargs
            return FakeSession(kwargs)

        async def delete_session(self, session_id):
            seen["deleted"] = session_id

        async def stop(self):
            seen["stopped"] = True

    async def list_tools():
        return [SimpleNamespace(name="draw_line", description="Draw", inputSchema={"type": "object"})]

    async def call_tool(name, arguments):
        calls.append((name, arguments))
        return "ok"

    monkeypatch.setattr(copilot, "CopilotClient", FakeClient)
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        session_id = "f" * 32
        image = base64.b64encode(b"example image").decode()
        response = client.post("/api/palette/turn", json={
            "session_id": session_id, "provider": "github_copilot", "message": "Draw",
            "attachments": [{"name": "reference.png", "data_base64": image}],
        })
        assert response.status_code == 200, response.text
        proposal = response.json()
        assert proposal["type"] == "approval" and proposal["name"] == "draw_line"
        assert calls == []
        assert seen["client_options"]["mode"] == "coding-agent"
        assert seen["session_options"]["enable_config_discovery"] is False
        assert seen["session_options"]["events"] == {"streaming": True}
        assert seen["session_options"]["tools"]["available_tools"] == ["custom:draw_line"]
        assert seen["attachments"] == [{
            "type": "blob", "data": image, "mimeType": "image/png", "displayName": "page-1"
        }]
        decision = {"session_id": session_id, "approval_id": proposal["approval_id"], "approved": approved}
        response = client.post("/api/palette/decision", json=decision)
        assert response.json() == {"type": "reply", "text": "Finished"}
        assert calls == ([("draw_line", {"x": 1})] if approved else [])
        assert seen["tool_result"].result_type == ("success" if approved else "rejected")
        assert client.post("/api/palette/decision", json=decision).status_code == 409
        assert client.post("/api/palette/reset", json={"session_id": session_id}).status_code == 200
        assert seen["deleted"] == "sdk-session" and seen["stopped"]


@pytest.mark.parametrize("tool_name", ["create_product_variant_blocks", "create_3d_components_from_spec"])
def test_copilot_rejects_bad_component_before_approval(monkeypatch, tool_name):
    copilot = pytest.importorskip("copilot")
    from tools.variant_tools import VariantToolSpec
    from web.backend.palette_copilot import CopilotChat

    variant_schema = VariantToolSpec.model_json_schema()
    schema = {"$defs": variant_schema["$defs"], "type": "object", "properties": {
        "variants": {"type": "array", "items": {k: v for k, v in variant_schema.items() if k != "$defs"}}
    }}
    arguments = {"variants": [{
        "name": "EOF", "insertion_point": [0, 0, 0],
        "components": [{"type": "box", "center": [0, 0, 0]}],
    }]}
    if tool_name == "create_3d_components_from_spec":
        from tools import primtech_3d
        server = FastMCP("test")
        primtech_3d.register(server)
        schema = asyncio.run(server.list_tools())[0].inputSchema
        arguments = {"components": [{"type": "box", "center": [0, 0, 0]}]}
    seen = {}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def get_auth_status(self):
            return SimpleNamespace(is_authenticated=True, login="tester")

        async def list_models(self):
            return [SimpleNamespace(id="auto", name="Auto")]

        async def start(self):
            pass

        async def create_session(self, **kwargs):
            seen["handler"] = kwargs["tools"]["definitions"][0].handler
            return SimpleNamespace(session_id="test", on=lambda handler: None)

        async def delete_session(self, session_id):
            pass

        async def stop(self):
            pass

    monkeypatch.setattr(copilot, "CopilotClient", FakeClient)

    async def exercise():
        chat = CopilotChat()
        await chat.start(None, [SimpleNamespace(name=tool_name,
                         description="", inputSchema=schema)], "guidance")
        try:
            result = await seen["handler"](SimpleNamespace(
                tool_name=tool_name, arguments=arguments,
            ))
            assert result.result_type == "failure"
            assert "'kind'" in result.text_result_for_llm
            assert chat.queue.empty()
        finally:
            await chat.close()

    asyncio.run(exercise())


def test_copilot_signed_out_gives_actionable_error_and_creates_no_session(monkeypatch):
    copilot = pytest.importorskip("copilot")
    from web.backend.palette_copilot import CopilotChat, LOGIN_HELP, account_info

    events = []

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            pass

        async def get_auth_status(self):
            return SimpleNamespace(is_authenticated=False, login=None)

        async def create_session(self, **kwargs):
            events.append("session")

        async def stop(self):
            events.append("stopped")

    monkeypatch.setattr(copilot, "CopilotClient", FakeClient)

    async def exercise():
        chat = CopilotChat()
        with pytest.raises(RuntimeError, match="copilot.exe.*login"):
            await chat.start(None, [], "guidance")
        await chat.close()
        assert (await account_info())["message"] == LOGIN_HELP

    asyncio.run(exercise())
    assert events == ["stopped", "stopped"]


def test_copilot_model_names_resolve_to_ids_and_unknown_models_list_choices():
    from web.backend.palette_copilot import resolve_model

    models = [{"id": "auto", "name": "Auto"}, {"id": "claude-sonnet-4.5", "name": "Claude Sonnet 4.5"}]
    assert resolve_model(None, models) == "auto"
    assert resolve_model("claude sonnet 4.5", models) == "claude-sonnet-4.5"
    assert resolve_model("CLAUDE-SONNET-4.5", models) == "claude-sonnet-4.5"
    with pytest.raises(RuntimeError, match="Claude Sonnet 5.5.*auto, claude-sonnet-4.5"):
        resolve_model("Claude Sonnet 5.5", models)


def test_copilot_account_endpoint_reports_models(monkeypatch):
    async def info():
        return {"authenticated": True, "login": "tester", "models": [{"id": "auto", "name": "Auto"}],
                "message": "Signed in"}

    monkeypatch.setattr(palette.palette_copilot, "account_info", info)
    with TestClient(app) as client:
        assert client.get("/api/palette/copilot/account").json()["models"] == [{"id": "auto", "name": "Auto"}]
        assert client.get("/api/palette/copilot/account", headers={"Origin": "https://example.com"}).status_code == 403


def test_palette_mcp_keeps_one_session_and_reports_tool_errors(monkeypatch):
    events = []

    @asynccontextmanager
    async def transport(_url):
        events.append("open")
        try:
            yield "reader", "writer", None
        finally:
            events.append("close")

    class FakeSession:
        def __init__(self, _read, _write):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            events.append("session closed")

        async def initialize(self):
            events.append("initialized")

        async def list_tools(self):
            return SimpleNamespace(tools=["example"])

        async def call_tool(self, *_args, **_kwargs):
            return SimpleNamespace(isError=True, content=[SimpleNamespace(type="text", text="failed")])

    monkeypatch.setattr(palette_mcp, "streamable_http_client", transport)
    monkeypatch.setattr(palette_mcp, "ClientSession", FakeSession)

    async def exercise():
        try:
            assert await palette_mcp.list_tools() == ["example"]
            with pytest.raises(RuntimeError, match="failed"):
                await palette_mcp.call_tool("draw_line", {})
            assert await palette_mcp.list_tools() == ["example"]
        finally:
            await palette_mcp.close()

    asyncio.run(exercise())
    assert events == ["open", "initialized", "session closed", "close"]


def test_read_only_mcp_failure_is_returned_to_model_without_replaying(monkeypatch):
    calls = []

    @asynccontextmanager
    async def transport(_url):
        yield "reader", "writer", None

    class FakeSession:
        def __init__(self, *_args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def initialize(self):
            pass

        async def call_tool(self, name, *_args, **_kwargs):
            calls.append(name)
            return SimpleNamespace(isError=True, content=[SimpleNamespace(type="text", text="CAD busy")])

    monkeypatch.setattr(palette_mcp, "streamable_http_client", transport)
    monkeypatch.setattr(palette_mcp, "ClientSession", FakeSession)

    async def exercise():
        try:
            result = await palette_mcp.call_tool("connect_existing_cad_drawing", {}, "cad-mcp")
            assert isinstance(result, palette_mcp.ToolFailure)
            assert "CAD busy" in result.text and "no drawing write" in result.text.lower()
            with pytest.raises(RuntimeError, match="CAD busy"):
                await palette_mcp.call_tool("draw_line", {}, "cad-mcp")
            with pytest.raises(RuntimeError, match="CAD busy"):
                await palette_mcp.call_tool("capture_current_view_image", {}, "primtech")
        finally:
            await palette_mcp.close()

    asyncio.run(exercise())
    assert calls == ["connect_existing_cad_drawing", "draw_line", "capture_current_view_image"]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_read_only_failure_continues_chat_with_an_explicit_failure(monkeypatch, provider):
    from web.backend.providers.anthropic_provider import AnthropicProvider
    from web.backend.providers.openai_provider import OpenAIProvider

    llm = AnthropicProvider() if provider == "anthropic" else OpenAIProvider()
    seen = []

    async def chat(messages, tools, api_key, base_url):
        seen.append(list(messages))
        if len(seen) == 1:
            return ProviderResult(None, [ToolCall("1", "connect_existing_cad_drawing", {})])
        return ProviderResult("AutoCAD is busy.", [])

    async def list_tools(_server):
        return [SimpleNamespace(name="connect_existing_cad_drawing", inputSchema={})]

    async def call_tool(name, arguments, server):
        return palette_mcp.ToolFailure("CAD busy; no drawing write was attempted.")

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(palette, "_build_provider", lambda *_: (llm, lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    session = palette.Session(provider, None, None, "cad-mcp", auto_approved=True)
    result = asyncio.run(palette.advance(session, ""))
    assert result == {"type": "reply", "text": "AutoCAD is busy."}
    if provider == "anthropic":
        block = seen[-1][-1]["content"][0]
        assert block["is_error"] and "CAD busy" in block["content"]
    else:
        assert "CAD busy" in seen[-1][-1]["content"]
    assert session.diagnostics[-1]["event"] == "tool_failed"


def test_palette_mcp_connection_failure_reaches_caller(monkeypatch):
    @asynccontextmanager
    async def unavailable(_url):
        raise OSError("service unavailable")
        yield

    monkeypatch.setattr(palette_mcp, "streamable_http_client", unavailable)

    async def exercise():
        try:
            with pytest.raises(RuntimeError, match="service unavailable"):
                await asyncio.wait_for(palette_mcp.list_tools(), timeout=2)
        finally:
            await palette_mcp.close()

    asyncio.run(exercise())


def test_palette_mcp_separates_servers_and_preserves_images(monkeypatch):
    opened = []

    @asynccontextmanager
    async def transport(url):
        opened.append(url)
        yield url, "writer", None

    class FakeSession:
        def __init__(self, read, _write):
            self.url = read

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def initialize(self):
            pass

        async def list_tools(self):
            return SimpleNamespace(tools=[self.url])

        async def call_tool(self, *_args, **_kwargs):
            return SimpleNamespace(isError=False, content=[
                SimpleNamespace(type="text", text="Screenshot taken"),
                SimpleNamespace(type="image", mimeType="image/png",
                                data=base64.b64encode(b"image data").decode()),
            ])

    monkeypatch.setattr(palette_mcp, "streamable_http_client", transport)
    monkeypatch.setattr(palette_mcp, "ClientSession", FakeSession)

    async def exercise():
        try:
            assert await palette_mcp.list_tools() == [palette_mcp.AUTOCAD_MCP_URL]
            assert await palette_mcp.list_tools("cad-mcp") == [palette_mcp.CAD_MCP_URL]
            assert await palette_mcp.list_tools() == [palette_mcp.AUTOCAD_MCP_URL]
            result = await palette_mcp.call_tool("screenshot", {}, "cad-mcp")
            assert result.text == "Screenshot taken"
            assert result.images == [("image/png", base64.b64encode(b"image data").decode())]
        finally:
            await palette_mcp.close()

    asyncio.run(exercise())
    assert opened == [palette_mcp.AUTOCAD_MCP_URL, palette_mcp.CAD_MCP_URL]


@pytest.mark.parametrize("data,mime", [("!", "image/png"), ("", "image/png"), ("YQ==", "image/svg+xml")])
def test_invalid_mcp_images_fail_explicitly(data, mime):
    with pytest.raises(ValueError):
        palette_mcp._tool_result([SimpleNamespace(type="image", data=data, mimeType=mime)])


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_screenshot_is_forwarded_after_all_tool_results_without_extra_approval(monkeypatch, provider, caplog):
    from web.backend.providers.anthropic_provider import AnthropicProvider
    from web.backend.providers.openai_provider import OpenAIProvider

    image = base64.b64encode(b"test screenshot").decode()
    caplog.set_level("INFO", logger="web.backend.palette")
    llm = AnthropicProvider() if provider == "anthropic" else OpenAIProvider()
    seen = []

    async def chat(messages, tools, api_key, base_url):
        if not seen:
            seen.append("first")
            messages.append({"role": "assistant", "content": "Calling tools"})
            return ProviderResult(None, [
                ToolCall("1", "screenshot", {}), ToolCall("2", "list_entities", {}),
            ])
        seen.append(list(messages))
        return ProviderResult("Compared", [])

    async def list_tools(server):
        return [SimpleNamespace(name=name, inputSchema={}) for name in ("screenshot", "list_entities")]

    async def call_tool(name, arguments, server):
        if name == "screenshot":
            return palette_mcp.ImageToolResult("Screenshot captured", [("image/png", image)])
        return "Entities listed"

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(palette, "_build_provider", lambda *_: (llm, lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        turn = {"session_id": "u" * 32, "provider": provider, "mcp_server": "cad-mcp",
                "message": "Check", "api_key": "fake-key-not-for-logs"}
        proposal = client.post("/api/palette/turn", json=turn).json()
        assert proposal["type"] == "approval"
        result = client.post("/api/palette/decision", json={
            "session_id": turn["session_id"], "approval_id": proposal["approval_id"],
            "approved": True, "approve_session": True,
        })
        assert result.json() == {"type": "reply", "text": "Compared"}
        diagnostics = client.get(f"/api/palette/status/{turn['session_id']}").json()["diagnostics"]
        assert [event["event"] for event in diagnostics] == [
            "tool_started", "tool_completed", "tool_started", "tool_completed",
            "image_model_request", "image_model_response",
        ]
        assert diagnostics[1]["image_count"] == 1
        assert image not in json.dumps(diagnostics)
        assert image not in caplog.text
        assert "fake-key-not-for-logs" not in caplog.text
        assert "event=image_model_response" in caplog.text

    messages = seen[1]
    assert messages[-1]["role"] == "user"
    if provider == "anthropic":
        assert [item["tool_use_id"] for item in messages[-2]["content"]] == ["1", "2"]
        assert messages[-1]["content"][1]["source"]["data"] == image
    else:
        assert [item["tool_call_id"] for item in messages[-3:-1]] == ["1", "2"]
        assert messages[-1]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{image}"


def test_last_allowed_tool_image_reaches_one_final_model_response(monkeypatch):
    from web.backend.providers.openai_provider import OpenAIProvider

    image = base64.b64encode(b"last screenshot").decode()
    llm = OpenAIProvider()
    seen = []
    calls = []
    discoveries = []

    async def chat(messages, tools, api_key, base_url):
        seen.append((list(messages), list(tools)))
        if len(seen) <= 2:
            return ProviderResult(None, [ToolCall(str(len(seen)), "screenshot", {})])
        return ProviderResult("Image reviewed", [])

    async def list_tools(_server):
        discoveries.append(True)
        if len(discoveries) > 2:
            raise RuntimeError("MCP server stopped after delivering the last image")
        return [SimpleNamespace(name="screenshot", inputSchema={})]

    async def call_tool(name, arguments, server):
        calls.append(name)
        return palette_mcp.ImageToolResult("Captured", [("image/png", image)])

    monkeypatch.setattr(palette, "MAX_TOOL_ITERATIONS", 2)
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(palette, "_build_provider", lambda *_: (llm, lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    session = palette.Session("openai", None, None, "cad-mcp", auto_approved=True)
    result = asyncio.run(palette.advance(session, ""))
    assert result == {"type": "reply", "text": "Image reviewed"}
    assert calls == ["screenshot", "screenshot"]
    assert len(seen) == 3
    assert len(discoveries) == 2
    assert seen[-1][1] == []
    assert seen[-1][0][-1]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{image}"


def test_limit_never_executes_tools_requested_after_final_response(monkeypatch):
    from web.backend.providers.openai_provider import OpenAIProvider

    llm = OpenAIProvider()
    calls = []

    async def chat(messages, tools, api_key, base_url):
        name = "read_tool" if not calls else "write_tool"
        messages.append({"role": "assistant", "tool_calls": [{"id": name}]})
        return ProviderResult(None, [ToolCall(name, name, {})])

    async def list_tools(_server):
        return [SimpleNamespace(name=name, inputSchema={}) for name in ("read_tool", "write_tool")]

    async def call_tool(name, arguments, server):
        calls.append(name)
        return "ok"

    monkeypatch.setattr(palette, "MAX_TOOL_ITERATIONS", 1)
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(palette, "_build_provider", lambda *_: (llm, lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    session = palette.Session("openai", None, None, "cad-mcp", auto_approved=True)
    result = asyncio.run(palette.advance(session, ""))
    assert result["type"] == "error"
    assert calls == ["read_tool"]
    assert session.messages[-1]["tool_call_id"] == "write_tool"
    assert "not executed" in session.messages[-1]["content"]


def test_copilot_forwards_screenshot_binary(monkeypatch):
    pytest.importorskip("copilot")
    from web.backend.palette_copilot import CopilotChat, PendingCall

    async def exercise():
        image = base64.b64encode(b"test screenshot").decode()

        async def call_tool(name, arguments, server):
            return palette_mcp.ImageToolResult("Screenshot", [("image/png", image)])

        async def next_result():
            return {"type": "reply", "text": "Done"}

        monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
        chat = CopilotChat()
        chat.mcp_server = "cad-mcp"
        chat.next_result = next_result
        diagnostics = []
        chat.on_diagnostic = lambda event, name, count: diagnostics.append((event, name, count))
        future = asyncio.get_running_loop().create_future()
        chat.pending = PendingCall("screenshot", {}, future)
        await chat.decide(True)
        result = future.result()
        assert result.text_result_for_llm == "Screenshot"
        assert len(result.binary_results_for_llm) == 1
        assert result.binary_results_for_llm[0].data == image
        assert result.binary_results_for_llm[0].mime_type == "image/png"
        assert diagnostics == [
            ("tool_started", "screenshot", 0), ("tool_completed", "screenshot", 1),
            ("image_copilot_result", "screenshot", 1),
        ]

    asyncio.run(exercise())


def test_copilot_receives_read_only_error_as_failure(monkeypatch):
    pytest.importorskip("copilot")
    from web.backend.palette_copilot import CopilotChat, PendingCall

    async def call_tool(name, arguments, server):
        return palette_mcp.ToolFailure("CAD busy; no drawing write was attempted.")

    async def next_result():
        return {"type": "reply", "text": "Reported"}

    async def exercise():
        monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
        chat = CopilotChat()
        chat.mcp_server = "cad-mcp"
        chat.next_result = next_result
        future = asyncio.get_running_loop().create_future()
        chat.pending = PendingCall("connect_existing_cad_drawing", {}, future)
        await chat.decide(True)
        assert future.result().result_type == "failure"
        assert "CAD busy" in future.result().text_result_for_llm

    asyncio.run(exercise())


def test_server_selection_is_bound_to_chat_and_approval(monkeypatch):
    seen = []

    class FakeProvider:
        async def chat(self, messages, tools, api_key, base_url):
            if not any(item.get("role") == "tool" for item in messages):
                return ProviderResult(None, [ToolCall("1", "draw_line", {})])
            return ProviderResult("Done", [])

        def format_tool_result(self, call, result):
            return {"role": "tool", "content": result}

    async def list_tools(server):
        seen.append(("list", server))
        return [SimpleNamespace(name="draw_line", inputSchema={})]

    async def call_tool(name, arguments, server):
        seen.append(("call", server, name))
        return "ok"

    monkeypatch.setattr(palette, "_build_provider", lambda *_: (FakeProvider(), lambda x: x))
    monkeypatch.setattr(palette_mcp, "list_tools", list_tools)
    monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
    with TestClient(app) as client:
        turn = {"session_id": "s" * 32, "provider": "openai", "mcp_server": "cad-mcp", "message": "Draw"}
        proposal = client.post("/api/palette/turn", json=turn).json()
        assert proposal["type"] == "approval"
        assert seen == [("list", "cad-mcp")]
        assert client.post("/api/palette/turn", json={**turn, "mcp_server": "primtech"}).status_code == 409
        result = client.post("/api/palette/decision", json={
            "session_id": turn["session_id"], "approval_id": proposal["approval_id"], "approved": True,
        })
        assert result.json() == {"type": "reply", "text": "Done"}
        assert ("call", "cad-mcp", "draw_line") in seen
        assert client.post("/api/palette/turn", json={**turn, "session_id": "t" * 32,
                                                     "mcp_server": "unknown"}).status_code == 400


def test_copilot_approved_tool_uses_selected_server(monkeypatch):
    pytest.importorskip("copilot")
    from web.backend.palette_copilot import CopilotChat, PendingCall

    async def exercise():
        seen = []

        async def call_tool(name, arguments, server):
            seen.append((name, server))
            return "ok"

        async def next_result():
            return {"type": "reply", "text": "Done"}

        monkeypatch.setattr(palette_mcp, "call_tool", call_tool)
        chat = CopilotChat()
        chat.mcp_server = "cad-mcp"
        chat.next_result = next_result
        result = asyncio.get_running_loop().create_future()
        chat.pending = PendingCall("draw_line", {}, result)
        assert (await chat.decide(True))["type"] == "reply"
        assert seen == [("draw_line", "cad-mcp")]
        assert result.result().text_result_for_llm == "ok"

    asyncio.run(exercise())


@pytest.mark.parametrize("mcp_server,url_name,tool_name", [
    ("primtech", "AUTOCAD_MCP_URL", "get_pdf_to_spec_guide"),
    ("primtech", "AUTOCAD_MCP_URL", "capture_current_view_image"),
    ("cad-mcp", "CAD_MCP_URL", "screenshot"),
])
def test_real_provider_and_mcp_roundtrip(monkeypatch, mcp_server, url_name, tool_name):
    requests = []
    if tool_name != "get_pdf_to_spec_guide":
        monkeypatch.setattr(palette, "MAX_TOOL_ITERATIONS", 1)
    screenshot_data = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAwMCAO+/aXcAAAAASUVORK5CYII="
    )

    class ModelHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            if len(requests) == 1:
                message = {
                    "role": "assistant", "content": "Reviewing the guide",
                    "tool_calls": [{"id": "call_1", "type": "function",
                                    "function": {"name": tool_name, "arguments": "{}"}}],
                }
                reason = "tool_calls"
            else:
                message = {"role": "assistant", "content": "Guide received."}
                reason = "stop"
            payload = json.dumps({
                "id": "chatcmpl-test", "object": "chat.completion", "created": 1,
                "model": "test-model", "choices": [{"index": 0, "message": message,
                                                     "finish_reason": reason}],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    model_server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()

    mcp = FastMCP("palette-test")
    from tools import visual_tools

    class FakeController:
        def export_current_view(self, file_path):
            with open(file_path, "wb") as file:
                file.write(base64.b64decode(screenshot_data))
            return file_path

    monkeypatch.setattr(visual_tools, "get_controller", lambda: FakeController())
    visual_tools.register(mcp)

    @mcp.tool()
    def get_pdf_to_spec_guide() -> str:
        return "Use 3D solids."

    @mcp.tool()
    def screenshot():
        return [ImageContent(type="image", mimeType="image/png", data=screenshot_data),
                TextContent(type="text", text="Screenshot taken")]

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    mcp_port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), log_level="error"))
    mcp_thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=[listener])), daemon=True
    )
    mcp_thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "Local MCP test server did not start"
        monkeypatch.setattr(palette_mcp, url_name, f"http://127.0.0.1:{mcp_port}/mcp")

        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "Width 120 mm")
        encoded = base64.b64encode(pdf.tobytes()).decode()
        pdf.close()
        with TestClient(app) as client:
            session_id = "e" * 32
            result = client.post("/api/palette/turn", json={
                "session_id": session_id, "provider": "openai_compatible", "model": "test-model",
                "mcp_server": mcp_server,
                "base_url": f"http://127.0.0.1:{model_server.server_port}/v1",
                "message": "Review this specification",
                "attachments": [{"name": "spec.pdf", "data_base64": encoded}],
            })
            assert result.status_code == 200, result.text
            approval = result.json()
            assert approval["type"] == "approval"
            assert approval["name"] == tool_name
            assert len(requests) == 1
            result = client.post("/api/palette/decision", json={
                "session_id": session_id, "approval_id": approval["approval_id"], "approved": True,
            })
            assert result.status_code == 200, result.text
            assert result.json() == {"type": "reply", "text": "Guide received."}

        content = requests[0]["messages"][0]["content"]
        assert "Width 120 mm" in content[0]["text"]
        assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        if tool_name in {"screenshot", "capture_current_view_image"}:
            assert "tools" not in requests[1]
            assert requests[1]["messages"][-1]["content"][1]["image_url"]["url"] == (
                f"data:image/png;base64,{screenshot_data}"
            )
        else:
            assert any(message.get("role") == "tool" and "3D solids" in message["content"]
                       for message in requests[1]["messages"])
    finally:
        model_server.shutdown()
        model_server.server_close()
        model_thread.join(timeout=10)
        server.should_exit = True
        mcp_thread.join(timeout=10)
        listener.close()
