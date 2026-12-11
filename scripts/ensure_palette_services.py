"""Start or reuse the local palette services without touching any drawing."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import psutil
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

SERVICES = (
    ("Primtech MCP", 8931, {"create_3d_components_from_spec", "create_product_variant_blocks"}),
    ("CAD-MCP", 8932, {"connect_existing_cad_drawing", "apply_primtech_layers", "screenshot"}),
    ("Palette backend", 8000, set()),
)
STARTUP_TIMEOUT = 30


class ServiceBusyError(RuntimeError):
    pass


@contextmanager
def service_lock(log_dir: Path, name: str):
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{name.lower().replace(' ', '-')}.lock"
    with path.open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ServiceBusyError(f"Another {name} service operation is in progress.") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


async def probe_service(port: int, required: set[str]) -> None:
    url = f"http://127.0.0.1:{port}"
    if not required:
        async with httpx.AsyncClient(trust_env=False, timeout=3) as client:
            response = await client.get(url + "/openapi.json")
            response.raise_for_status()
            paths = response.json().get("paths", {})
            if not {"/api/palette/turn", "/api/palette/decision"} <= paths.keys():
                raise RuntimeError("The listener is not the palette backend.")
        return
    async with streamable_http_client(url + "/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
    missing = required - names
    if missing:
        raise RuntimeError(f"Missing expected tools: {', '.join(sorted(missing))}")


def start_service(command: list[str], root: Path, log_dir: Path, name: str):
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.time_ns()}-{name.lower().replace(' ', '-')}"
    stdout_path = log_dir / f"{stamp}.out.log"
    stderr_path = log_dir / f"{stamp}.err.log"
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        process = subprocess.Popen(
            command, cwd=root, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return process, stderr_path


def state_path(log_dir: Path, name: str) -> Path:
    return log_dir / f"{name.lower().replace(' ', '-')}.process.json"


def managed_process(log_dir: Path, name: str) -> psutil.Process | None:
    path = state_path(log_dir, name)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        process = psutil.Process(data["pid"])
        if process.create_time() != data["create_time"] or not process.is_running():
            return None
        return process
    except psutil.NoSuchProcess:
        return None


def record_process(log_dir: Path, name: str, process: subprocess.Popen) -> None:
    identity = psutil.Process(process.pid)
    path = state_path(log_dir, name)
    temporary = path.with_name(f"{path.name}.{process.pid}.tmp")
    try:
        temporary.write_text(json.dumps({"pid": process.pid, "create_time": identity.create_time()}),
                             encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def terminate_managed(process: psutil.Process) -> None:
    children = process.children(recursive=True)
    targets = list(reversed(children)) + [process]
    for target in targets:
        try:
            target.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(targets, timeout=10)
    if alive:
        raise RuntimeError(f"Processes did not exit: {', '.join(str(item.pid) for item in alive)}")


def listener_belongs_to(process: psutil.Process, port: int) -> bool:
    pids = {process.pid, *(child.pid for child in process.children(recursive=True))}
    return any(conn.family == socket.AF_INET and conn.status == psutil.CONN_LISTEN
               and conn.laddr.ip in {"127.0.0.1", "0.0.0.0"}
               and conn.laddr.port == port and conn.pid in pids
               for conn in psutil.net_connections(kind="tcp"))


async def ensure_service(name: str, port: int, required: set[str], command: list[str],
                         root: Path, log_dir: Path) -> dict:
    try:
        with service_lock(log_dir, name):
            return await _ensure_service(name, port, required, command, root, log_dir)
    except ServiceBusyError as exc:
        return {"name": name, "ok": False, "detail": str(exc)}


async def _ensure_service(name: str, port: int, required: set[str], command: list[str],
                          root: Path, log_dir: Path) -> dict:
    process = None
    log = None
    if not port_open(port):
        if managed_process(log_dir, name) is not None:
            return {"name": name, "ok": False,
                    "detail": "A palette-managed process is already running but not listening; stop it first."}
        try:
            process, log = start_service(command, root, log_dir, name)
            record_process(log_dir, name, process)
        except (OSError, psutil.Error) as exc:
            if process is not None and process.poll() is None:
                terminate_managed(psutil.Process(process.pid))
            return {"name": name, "ok": False, "detail": f"Could not start: {exc}"}
    deadline = time.monotonic() + STARTUP_TIMEOUT
    last_error = "Service did not listen."
    while time.monotonic() < deadline:
        if port_open(port):
            try:
                await asyncio.wait_for(probe_service(port, required), timeout=5)
                state = "started" if process is not None and process.poll() is None else "already running"
                return {"name": name, "ok": True, "detail": state}
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
        if process is None:
            break
        if process.poll() is not None:
            last_error += f" Process exited with code {process.returncode}."
            break
        await asyncio.sleep(0.5)
    if log is not None:
        last_error += f" Log: {log}"
    return {"name": name, "ok": False,
            "detail": f"Port {port} is unavailable or not the expected service: {last_error}"}


def service_commands(config: dict) -> list[list[str]]:
    root = Path(config["project_root"])
    python = str(Path(config["python_path"]))
    cad_dir = Path(config["cad_mcp_dir"])
    cad_python = str(cad_dir / ".venv" / "Scripts" / "python.exe")
    return [
        [python, str(root / "primtech_server.py"), "--http"],
        [cad_python, str(root / "scripts" / "run_cad_mcp.py"), "--cad-mcp-dir", str(cad_dir),
         "--transport", "streamable-http", "--host", "127.0.0.1", "--port", "8932"],
        [python, "-m", "uvicorn", "web.backend.app:app", "--host", "127.0.0.1", "--port", "8000"],
    ]


async def ensure_services(config: dict) -> list[dict]:
    root = Path(config["project_root"])
    log_dir = Path(config["log_dir"])
    return list(await asyncio.gather(*(
        ensure_service(name, port, required, command, root, log_dir)
        for (name, port, required), command in zip(SERVICES, service_commands(config))
    )))


async def service_status(name: str, port: int, required: set[str], log_dir: Path) -> dict:
    process = managed_process(log_dir, name)
    listening = port_open(port)
    owned = process is not None and (not listening or listener_belongs_to(process, port))
    if not listening:
        return {"name": name, "ok": False, "can_stop": owned,
                "detail": "Not listening" + ("; managed process still running" if owned else "")}
    try:
        await asyncio.wait_for(probe_service(port, required), timeout=5)
    except Exception as exc:
        return {"name": name, "ok": False, "can_stop": owned,
                "detail": f"Port {port} is not ready: {type(exc).__name__}: {exc}"}
    return {"name": name, "ok": True, "can_stop": owned,
            "detail": "Running (palette-managed)" if owned else
                      "Running (external or untracked; cannot stop from palette)"}


async def manage_mcp(config: dict, action: str, selected: str) -> dict:
    indexes = {"primtech": 0, "cad-mcp": 1}
    index = indexes[selected]
    name, port, required = SERVICES[index]
    log_dir = Path(config["log_dir"])
    if action == "start":
        result = await ensure_service(name, port, required, service_commands(config)[index],
                                      Path(config["project_root"]), log_dir)
        if not result["ok"]:
            status = await service_status(name, port, required, log_dir)
            return {**status, "ok": False, "detail": result["detail"]}
    elif action == "stop":
        with service_lock(log_dir, name):
            process = managed_process(log_dir, name)
            if process is None:
                return {"name": name, "ok": False, "can_stop": False,
                        "detail": "Not stopped: this process was not started and tracked by the palette."}
            if port_open(port) and not listener_belongs_to(process, port):
                return {"name": name, "ok": False, "can_stop": False,
                        "detail": "Not stopped: the listener is not the tracked process."}
            terminate_managed(process)
            state_path(log_dir, name).unlink(missing_ok=True)
    return await service_status(name, port, required, log_dir)


def main() -> None:
    if len(sys.argv) not in (2, 4):
        raise ValueError("Expected the config path, optionally followed by status/start/stop and a server.")
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    if len(sys.argv) == 2:
        result = asyncio.run(ensure_services(config))
    else:
        action, selected = sys.argv[2:]
        if action not in {"status", "start", "stop"} or selected not in {"primtech", "cad-mcp"}:
            raise ValueError("Invalid service action or MCP server.")
        result = asyncio.run(manage_mcp(config, action, selected))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
