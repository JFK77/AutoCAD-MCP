import asyncio
import json
import socket
import sys
import threading
import time
import uvicorn
import psutil
import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.exceptions import McpError

from scripts import ensure_palette_services as services
from web.backend import palette_mcp


def test_existing_service_is_reused_and_conflict_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "port_open", lambda _: True)
    monkeypatch.setattr(services, "start_service",
                        lambda *_: (_ for _ in ()).throw(AssertionError("Must not start a process")))

    async def probe(port, required):
        if port == 8932:
            raise RuntimeError("Missing expected tools: apply_primtech_layers")

    monkeypatch.setattr(services, "probe_service", probe)

    async def exercise():
        existing = await services.ensure_service("Primtech MCP", 8931, {"tool"}, [], tmp_path, tmp_path)
        conflict = await services.ensure_service("CAD-MCP", 8932, {"tool"}, [], tmp_path, tmp_path)
        assert existing["ok"] and existing["detail"] == "already running"
        assert not conflict["ok"] and "Missing expected tools" in conflict["detail"]

    asyncio.run(exercise())


def test_existing_mcp_is_checked_via_protocol(tmp_path):
    server = FastMCP("startup-test")

    @server.tool()
    def expected_tool() -> str:
        return "ok"

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    host = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), log_level="error"))
    thread = threading.Thread(target=lambda: asyncio.run(host.serve(sockets=[listener])), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not host.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert host.started

        async def exercise():
            good = await services.ensure_service("MCP", port, {"expected_tool"}, [], tmp_path, tmp_path)
            wrong = await services.ensure_service("MCP", port, {"missing_tool"}, [], tmp_path, tmp_path)
            assert good["ok"] and good["detail"] == "already running", good
            assert not wrong["ok"] and "missing_tool" in wrong["detail"], wrong

        asyncio.run(exercise())
    finally:
        host.should_exit = True
        thread.join(timeout=10)
        listener.close()


def test_missing_cad_mcp_does_not_prevent_other_services(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "port_open", lambda port: port != 8932)

    async def probe(port, required):
        pass

    monkeypatch.setattr(services, "probe_service", probe)
    config = {"project_root": str(tmp_path), "python_path": str(tmp_path / "python.exe"),
              "cad_mcp_dir": str(tmp_path / "missing-cad"), "log_dir": str(tmp_path / "logs")}
    results = asyncio.run(services.ensure_services(config))
    assert [item["ok"] for item in results] == [True, False, True]
    assert "Could not start" in results[1]["detail"]


def test_starts_and_reuses_owned_http_process(monkeypatch, tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    program = """
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        data = json.dumps({'paths': {'/api/palette/turn': {}, '/api/palette/decision': {}}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *args):
        pass
ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()
"""
    owned = []
    real_start = services.start_service

    def start(*args):
        process, log = real_start(*args)
        owned.append(process)
        return process, log

    monkeypatch.setattr(services, "start_service", start)

    async def exercise():
        first = await services.ensure_service("Palette backend", port, set(),
                                              [sys.executable, "-c", program, str(port)], tmp_path, tmp_path)
        assert first["ok"] and first["detail"] == "started", first
        second = await services.ensure_service("Palette backend", port, set(),
                                               [sys.executable, "-c", program, str(port)], tmp_path, tmp_path)
        assert second["ok"] and second["detail"] == "already running", second
        assert len(owned) == 1 and owned[0].poll() is None

    try:
        asyncio.run(exercise())
    finally:
        for process in owned:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)


def test_selected_service_can_start_stop_and_restart(monkeypatch, tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    program = """
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        data = json.dumps({'paths': {'/api/palette/turn': {}, '/api/palette/decision': {}}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *args):
        pass
ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()
"""
    monkeypatch.setattr(services, "SERVICES", (("Test MCP", port, set()),))
    monkeypatch.setattr(services, "service_commands", lambda _: [[sys.executable, "-c", program, str(port)]])
    config = {"project_root": str(tmp_path), "log_dir": str(tmp_path)}

    async def exercise():
        assert not (await services.manage_mcp(config, "status", "primtech"))["ok"]
        started = await services.manage_mcp(config, "start", "primtech")
        assert started["ok"] and started["can_stop"], started
        process = services.managed_process(tmp_path, "Test MCP")
        assert process is not None
        stopped = await services.manage_mcp(config, "stop", "primtech")
        assert not stopped["ok"] and not stopped["can_stop"], stopped
        assert not process.is_running() and not services.port_open(port)
        restarted = await services.manage_mcp(config, "start", "primtech")
        assert restarted["ok"] and restarted["can_stop"], restarted
        await services.manage_mcp(config, "stop", "primtech")

    try:
        asyncio.run(exercise())
    finally:
        process = services.managed_process(tmp_path, "Test MCP")
        if process is not None:
            services.terminate_managed(process)


def test_untracked_or_reused_pid_is_never_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "SERVICES", (("Test MCP", 1234, {"tool"}),))
    monkeypatch.setattr(services, "port_open", lambda _: True)
    monkeypatch.setattr(services, "terminate_managed",
                        lambda _: (_ for _ in ()).throw(AssertionError("Must not terminate")))

    async def probe(port, required):
        pass

    monkeypatch.setattr(services, "probe_service", probe)
    path = services.state_path(tmp_path, "Test MCP")
    current = psutil.Process()
    path.write_text(json.dumps({"pid": current.pid, "create_time": current.create_time() - 1}),
                    encoding="utf-8")
    config = {"log_dir": str(tmp_path)}

    async def exercise():
        status = await services.manage_mcp(config, "status", "primtech")
        assert status["ok"] and not status["can_stop"]
        assert "external or untracked" in status["detail"]
        stopped = await services.manage_mcp(config, "stop", "primtech")
        assert not stopped["ok"] and "not started and tracked" in stopped["detail"]

    asyncio.run(exercise())


def test_stop_refuses_a_listener_not_owned_by_the_tracked_process(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "SERVICES", (("Test MCP", 1234, {"tool"}),))
    monkeypatch.setattr(services, "port_open", lambda _: True)
    monkeypatch.setattr(services, "managed_process", lambda *_: psutil.Process())
    monkeypatch.setattr(services, "listener_belongs_to", lambda *_: False)
    monkeypatch.setattr(services, "terminate_managed",
                        lambda _: (_ for _ in ()).throw(AssertionError("Must not terminate")))
    result = asyncio.run(services.manage_mcp({"log_dir": str(tmp_path)}, "stop", "primtech"))
    assert not result["ok"] and "listener is not the tracked process" in result["detail"]


def test_unready_managed_service_is_not_started_twice(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "port_open", lambda _: False)
    monkeypatch.setattr(services, "managed_process", lambda *_: psutil.Process())
    monkeypatch.setattr(services, "start_service",
                        lambda *_: (_ for _ in ()).throw(AssertionError("Must not start twice")))
    result = asyncio.run(services.ensure_service("Test MCP", 1234, {"tool"}, [], tmp_path, tmp_path))
    assert not result["ok"] and "already running" in result["detail"]


def test_concurrent_service_operation_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "start_service",
                        lambda *_: (_ for _ in ()).throw(AssertionError("Must not start")))
    with services.service_lock(tmp_path, "Test MCP"):
        result = asyncio.run(services.ensure_service("Test MCP", 1234, {"tool"}, [], tmp_path, tmp_path))
    assert not result["ok"] and "operation is in progress" in result["detail"]


def test_palette_reconnects_to_mcp_after_service_restart(monkeypatch, tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    program = """
import sys
from mcp.server.fastmcp import FastMCP
server = FastMCP('test', host='127.0.0.1', port=int(sys.argv[1]))
@server.tool()
def test_tool() -> str:
    return 'ok'
server.run(transport='streamable-http')
"""
    command = [sys.executable, "-c", program, str(port)]
    monkeypatch.setattr(palette_mcp, "CAD_MCP_URL", f"http://127.0.0.1:{port}/mcp")

    async def start():
        result = await services.ensure_service("Test MCP", port, {"test_tool"}, command, tmp_path, tmp_path)
        assert result["ok"], result

    async def exercise():
        try:
            await start()
            assert [tool.name for tool in await palette_mcp.list_tools("cad-mcp")] == ["test_tool"]
            process = services.managed_process(tmp_path, "Test MCP")
            assert process is not None
            services.terminate_managed(process)
            await start()
            assert [tool.name for tool in await palette_mcp.list_tools("cad-mcp")] == ["test_tool"]
            process = services.managed_process(tmp_path, "Test MCP")
            assert process is not None
            services.terminate_managed(process)
            await start()
            with pytest.raises(McpError, match="Session terminated"):
                await palette_mcp.call_tool("test_tool", {}, "cad-mcp")
        finally:
            await palette_mcp.close()
            process = services.managed_process(tmp_path, "Test MCP")
            if process is not None:
                services.terminate_managed(process)

    asyncio.run(exercise())
