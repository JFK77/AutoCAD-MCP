"""Own one MCP session in a dedicated task across palette HTTP requests."""
import asyncio
import logging

from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from web.backend.mcp_client import AUTOCAD_MCP_URL, TOOL_CALL_TIMEOUT

_queue: asyncio.Queue | None = None
_worker: asyncio.Task | None = None
_logger = logging.getLogger(__name__)


def variant_input_error(name: str, arguments: dict, schema: dict) -> str | None:
    if name not in {"create_product_variant_blocks", "create_3d_components_from_spec"}:
        return None
    errors = list(Draft202012Validator(schema).iter_errors(arguments))
    if not errors:
        return None
    details = []
    for error in errors[:5]:
        path = ".".join(str(part) for part in error.absolute_path) or "(root)"
        if error.validator == "oneOf":
            message = ("Component must use 'kind' (box, cylinder, line or helper), 'category', "
                       "'position' (center of bottom face), and the required dimensions. "
                       "Box: length, width, height; cylinder: radius, height. "
                       "Lines use start/end; variant blocks only allow box and cylinder. "
                       "Do not use 'type', 'center', or 'size'.")
        else:
            message = error.message
        details.append(f"{path}: {message}")
    return ("Tool arguments failed schema validation before dispatch; no drawing was changed. "
            "Correct the arguments and propose the tool again.\n" + "\n".join(details))


async def _run(queue: asyncio.Queue) -> None:
    failure: Exception | None = None
    try:
        async with streamable_http_client(AUTOCAD_MCP_URL) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                while True:
                    request = await queue.get()
                    if request is None:
                        return
                    method, name, arguments, future = request
                    try:
                        if method == "list":
                            result = (await session.list_tools()).tools
                        else:
                            response = await session.call_tool(
                                name, arguments, read_timeout_seconds=TOOL_CALL_TIMEOUT
                            )
                            result = "\n".join(
                                block.text for block in response.content if block.type == "text"
                            )
                            if response.isError:
                                if not future.done():
                                    future.set_exception(RuntimeError(f"MCP tool {name} failed: {result}"))
                                continue
                    except Exception as exc:
                        if not future.done():
                            future.set_exception(exc)
                        raise
                    if not future.done():
                        future.set_result(result)
    except Exception as exc:
        failure = exc
        _logger.exception("Palette MCP session failed")
    finally:
        while not queue.empty():
            request = queue.get_nowait()
            if request is not None:
                future = request[3]
                if not future.done():
                    future.set_exception(RuntimeError(f"MCP session stopped: {failure}"))


async def _request(method: str, name: str = "", arguments: dict | None = None):
    global _queue, _worker
    if _worker is None or _worker.done():
        _queue = asyncio.Queue()
        _worker = asyncio.create_task(_run(_queue))
    assert _queue is not None
    future = asyncio.get_running_loop().create_future()
    await _queue.put((method, name, arguments or {}, future))
    return await future


async def list_tools():
    return await _request("list")


async def call_tool(name: str, arguments: dict) -> str:
    return await _request("call", name, arguments)


async def close() -> None:
    global _queue, _worker
    if _worker is not None and not _worker.done():
        assert _queue is not None
        await _queue.put(None)
        await _worker
    _queue = None
    _worker = None
