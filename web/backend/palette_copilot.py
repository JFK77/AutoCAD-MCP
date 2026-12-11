"""GitHub Copilot SDK session with palette-controlled tool approvals."""
import asyncio
import contextlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from web.backend import palette_mcp

_logger = logging.getLogger(__name__)

LOGIN_HELP = ("GitHub Copilot is not signed in. Run: "
              "& \"$env:LOCALAPPDATA\\GitHubCopilotCLI\\copilot.exe\" login "
              "(or `copilot login` if the CLI is on PATH), finish the browser sign-in, "
              "then start a new chat. VS Code's Copilot sign-in is separate.")


def _new_client():
    from copilot import CopilotClient, RuntimeConnection

    # "empty" mode sets COPILOT_DISABLE_KEYTAR, hiding the `copilot login` token stored
    # in the Windows credential store. Tools stay restricted via available_tools.
    return CopilotClient(
        mode="coding-agent",
        runtime=RuntimeConnection.for_spawned_stdio(base_directory=str(Path.home() / ".copilot")),
    )


def _model_list(models) -> list[dict]:
    return [{"id": m.id, "name": getattr(m, "name", None) or m.id} for m in models]


def resolve_model(requested: str | None, models: list[dict]) -> str:
    if not requested:
        return "auto"
    wanted = requested.strip().casefold()
    for model in models:
        if wanted in (model["id"].casefold(), model["name"].casefold()):
            return model["id"]
    available = ", ".join(m["id"] for m in models) or "none"
    raise RuntimeError(f"Model '{requested}' is not available to this GitHub Copilot account. "
                       f"Choose one of: {available}")


async def account_info() -> dict:
    """Read-only sign-in and model-list check; creates no chat session."""
    try:
        client = _new_client()
    except ImportError:
        return {"authenticated": False, "login": None, "models": [],
                "message": 'GitHub Copilot SDK is missing. Install: pip install -e ".[copilot]"'}
    try:
        await client.start()
        auth = await client.get_auth_status()
        if not auth.is_authenticated:
            return {"authenticated": False, "login": None, "models": [], "message": LOGIN_HELP}
        return {"authenticated": True, "login": auth.login, "models": _model_list(await client.list_models()),
                "message": f"Signed in to GitHub Copilot as {auth.login or 'your account'}."}
    except Exception as exc:  # noqa: BLE001
        return {"authenticated": False, "login": None, "models": [],
                "message": f"Could not check GitHub Copilot: {exc}"}
    finally:
        with contextlib.suppress(Exception):
            await client.stop()


@dataclass
class PendingCall:
    name: str
    arguments: dict
    result: asyncio.Future


class CopilotChat:
    def __init__(self) -> None:
        self.mcp_server = "primtech"
        self.client: Any = None
        self.session: Any = None
        self.task: asyncio.Task | None = None
        self.pending: PendingCall | None = None
        self.queue: asyncio.Queue[PendingCall] = asyncio.Queue()
        self.on_progress: Callable[[str, str], None] | None = None
        self.on_diagnostic: Callable[[str, str, int], None] | None = None

    def _diagnostic(self, event: str, name: str, count: int = 0) -> None:
        if self.on_diagnostic is not None:
            self.on_diagnostic(event, name, count)

    def _on_event(self, event) -> None:
        from copilot.session_events import (
            AssistantMessageDeltaData, AssistantMessageStartData,
            AssistantReasoningDeltaData,
        )

        if self.on_progress is None or getattr(event, "agent_id", None):
            return
        data = event.data
        if isinstance(data, AssistantMessageStartData):
            self.on_progress("message_start", "")
        elif isinstance(data, AssistantMessageDeltaData):
            self.on_progress("text", data.delta_content)
        elif isinstance(data, AssistantReasoningDeltaData):
            self.on_progress("reasoning", "")

    async def start(self, model: str | None, tools: list, guidance: str) -> None:
        try:
            from copilot.tools import Tool, ToolResult
        except ImportError as exc:
            raise RuntimeError(
                'GitHub Copilot SDK is missing. Install: pip install -e ".[copilot]"'
            ) from exc

        schemas = {tool.name: tool.inputSchema for tool in tools}

        async def handler(invocation):
            if not isinstance(invocation.arguments, dict):
                return ToolResult(text_result_for_llm="Invalid tool arguments.", result_type="failure")
            schema = schemas.get(invocation.tool_name)
            if schema is None:
                return ToolResult(text_result_for_llm="Unknown tool.", result_type="failure")
            error = (palette_mcp.variant_input_error(invocation.tool_name, invocation.arguments, schema)
                     if self.mcp_server == "primtech" else None)
            if error:
                return ToolResult(text_result_for_llm=error, result_type="failure")
            future = asyncio.get_running_loop().create_future()
            await self.queue.put(PendingCall(invocation.tool_name, invocation.arguments, future))
            return await future

        definitions = [
            Tool(name=tool.name, description=tool.description or "", parameters=tool.inputSchema,
                 handler=handler, skip_permission=True)
            for tool in tools
        ]
        self.client = _new_client()
        await self.client.start()
        if not (await self.client.get_auth_status()).is_authenticated:
            raise RuntimeError(LOGIN_HELP)
        resolved_model = resolve_model(model, _model_list(await self.client.list_models()))
        self.session = await self.client.create_session(
            model=resolved_model,
            system_message={"mode": "append", "content": guidance},
            tools={"definitions": definitions, "available_tools": [f"custom:{t.name}" for t in tools],
                   "programmatic_tool_calling": {"enabled": False}},
            inference={"allow_multiple_tool_calls": False},
            events={"streaming": True},
            enable_config_discovery=False,
        )
        self.session.on(self._on_event)

    async def send(self, text: str, images: list[tuple[str, str]]) -> dict:
        if self.task is not None:
            raise RuntimeError("Copilot is still processing the previous message.")
        attachments = [
            {"type": "blob", "data": data, "mimeType": media, "displayName": f"page-{i + 1}"}
            for i, (media, data) in enumerate(images)
        ]
        self.task = asyncio.create_task(
            self.session.send_and_wait(text, attachments=attachments, max_tool_turns=20, timeout=600)
        )
        return await self.next_result()

    async def next_result(self) -> dict:
        if self.task is None:
            raise RuntimeError("No Copilot request is running.")
        waiting = asyncio.create_task(self.queue.get())
        try:
            await asyncio.wait((waiting, self.task), return_when=asyncio.FIRST_COMPLETED)
            if waiting.done():
                self.pending = waiting.result()
                return {"type": "approval", "name": self.pending.name,
                        "input": self.pending.arguments, "text": None}
            response = self.task.result()
            self.task = None
            if response is None or not getattr(response.data, "content", None):
                raise RuntimeError("Copilot completed without a text response.")
            return {"type": "reply", "text": response.data.content}
        finally:
            if not waiting.done():
                waiting.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await waiting

    async def decide(self, approved: bool) -> dict:
        from copilot.tools import ToolBinaryResult, ToolResult

        call = self.pending
        if call is None:
            raise RuntimeError("No Copilot tool call is awaiting approval.")
        self.pending = None
        if approved:
            self._diagnostic("tool_started", call.name)
            try:
                if self.mcp_server == "primtech":
                    result = await palette_mcp.call_tool(call.name, call.arguments)
                else:
                    result = await palette_mcp.call_tool(call.name, call.arguments, self.mcp_server)
            except Exception:
                self._diagnostic("tool_failed", call.name)
                raise
            if isinstance(result, palette_mcp.ImageToolResult):
                self._diagnostic("tool_completed", call.name, len(result.images))
                binary = [ToolBinaryResult(data=data, mime_type=media) for media, data in result.images]
                call.result.set_result(ToolResult(text_result_for_llm=result.text, binary_results_for_llm=binary))
                self._diagnostic("image_copilot_result", call.name, len(binary))
            elif isinstance(result, palette_mcp.ToolFailure):
                self._diagnostic("tool_failed", call.name)
                call.result.set_result(ToolResult(text_result_for_llm=result.text, result_type="failure"))
            else:
                self._diagnostic("tool_completed", call.name)
                call.result.set_result(ToolResult(text_result_for_llm=result))
        else:
            call.result.set_result(ToolResult(
                text_result_for_llm="The user declined this tool call. Do not execute it.",
                result_type="rejected",
            ))
        if self.on_progress is not None:
            self.on_progress("waiting", "")
        return await self.next_result()

    async def close(self) -> None:
        try:
            if self.task is not None:
                try:
                    if self.session is not None:
                        await self.session.abort()
                finally:
                    if not self.task.done():
                        self.task.cancel()
                    try:
                        await self.task
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        _logger.exception("Copilot request failed during session cleanup")
        finally:
            if self.client is not None:
                try:
                    if self.session is not None:
                        await self.client.delete_session(self.session.session_id)
                finally:
                    await self.client.stop()
