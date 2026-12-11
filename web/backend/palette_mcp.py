"""Own one MCP session in a dedicated task across palette HTTP requests."""
import asyncio
import base64
import binascii
import logging
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from web.backend.mcp_client import AUTOCAD_MCP_URL, TOOL_CALL_TIMEOUT

CAD_MCP_URL = "http://127.0.0.1:8932/mcp"
_workers: dict[str, tuple[asyncio.Queue, asyncio.Task]] = {}
_logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES = 5
IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
READ_ONLY_TOOLS = {
    "primtech": {"list_layers", "query_entities", "get_entity"},
    "cad-mcp": {"connect_existing_cad_drawing", "get_primtech_layer_standards"},
}


@dataclass(frozen=True)
class ImageToolResult:
    text: str
    images: list[tuple[str, str]]


@dataclass(frozen=True)
class ToolFailure:
    text: str


class McpToolError(RuntimeError):
    pass


def _tool_result(content) -> str | ImageToolResult:
    text = []
    images = []
    for block in content:
        if block.type == "text":
            text.append(block.text)
        elif block.type == "image":
            if block.mimeType not in IMAGE_MIME_TYPES:
                raise ValueError(f"Unsupported MCP image type: {block.mimeType}")
            if len(images) >= MAX_IMAGES or len(block.data) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
                raise ValueError("MCP image output exceeds the palette image limit.")
            try:
                data = base64.b64decode(block.data, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("MCP tool returned invalid image data.") from exc
            if not data or len(data) > MAX_IMAGE_BYTES:
                raise ValueError("MCP image output is empty or exceeds 8 MiB.")
            images.append((block.mimeType, block.data))
        else:
            text.append(f"[Unsupported MCP content type: {block.type}; not sent to the model.]")
    result = "\n".join(text)
    return ImageToolResult(result, images) if images else result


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


async def _run(queue: asyncio.Queue, url: str) -> None:
    failure: Exception | None = None
    try:
        async with streamable_http_client(url) as (read, write, _):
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
                            if response.isError:
                                if not future.done():
                                    detail = "\n".join(
                                        block.text for block in response.content if block.type == "text"
                                    )
                                    future.set_exception(McpToolError(f"MCP tool {name} failed: {detail}"))
                                continue
                            result = _tool_result(response.content)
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


async def _request(method: str, name: str = "", arguments: dict | None = None,
                   server: str = "primtech", *, reconnect: bool = True):
    urls = {"primtech": AUTOCAD_MCP_URL, "cad-mcp": CAD_MCP_URL}
    if server not in urls:
        raise ValueError(f"Unsupported MCP server: {server}")
    worker = _workers.get(server)
    if worker is None or worker[1].done():
        queue = asyncio.Queue()
        worker = (queue, asyncio.create_task(_run(queue, urls[server])))
        _workers[server] = worker
    queue, _ = worker
    future = asyncio.get_running_loop().create_future()
    await queue.put((method, name, arguments or {}, future))
    try:
        return await future
    except McpError as exc:
        if (method != "list" or not reconnect or exc.error.code != 32600
                or exc.error.message != "Session terminated"):
            raise
        await worker[1]
        _logger.info("Reconnecting MCP session after server restart: %s", server)
        return await _request(method, name, arguments, server, reconnect=False)


async def list_tools(server: str = "primtech"):
    return await _request("list", server=server)


async def call_tool(name: str, arguments: dict, server: str = "primtech") -> str | ImageToolResult | ToolFailure:
    try:
        return await _request("call", name, arguments, server)
    except McpToolError as exc:
        if name not in READ_ONLY_TOOLS.get(server, set()):
            raise
        return ToolFailure(f"{exc}\nThis read-only call attempted no drawing write. "
                           "Report the failure; do not assume it succeeded.")


async def close() -> None:
    for queue, worker in _workers.values():
        if not worker.done():
            await queue.put(None)
            await worker
    _workers.clear()
