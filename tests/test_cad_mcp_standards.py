import asyncio
import json
import time
from types import SimpleNamespace

import pytest
import pythoncom
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from cad.cad_mcp_standards import apply_layers, connect_existing_drawing
from tools.cad_mcp_standards import register


class Entity:
    def __init__(self, handle, owner=42):
        self.Handle = handle
        self.OwnerID = owner
        self.ObjectName = "AcDb3dSolid"
        self.Layer = "0"
        self.color = 1
        self.Linetype = "Continuous"

    @property
    def Color(self):
        return self.color


class Layer:
    def __init__(self):
        self.color = 7
        self.Linetype = "Continuous"

    @property
    def Color(self):
        return self.color


class Layers:
    def __init__(self):
        self.items = {}

    def Add(self, name):
        return self.items.setdefault(name, Layer())

    def Item(self, name):
        return self.items[name]


class Drawing:
    def __init__(self):
        self.FullName = r"C:\drawings\example.dwg"
        self.ModelSpace = SimpleNamespace(ObjectID=42)
        self.Layers = Layers()
        self.Linetypes = SimpleNamespace(Item=lambda _: None)
        self.entities = {"A": Entity("A"), "B": Entity("B", owner=99)}
        self.marks = []

    def HandleToObject(self, handle):
        return self.entities[handle]

    def StartUndoMark(self):
        self.marks.append("start")

    def EndUndoMark(self):
        self.marks.append("end")


@pytest.fixture
def controller():
    doc = Drawing()
    return SimpleNamespace(doc=doc, app=SimpleNamespace(
        ActiveDocument=doc, GetAcadState=lambda: SimpleNamespace(IsQuiescent=True)),
                           is_running=lambda: True)


def test_preview_then_apply_reuses_standards_and_undo(controller):
    assignments = [{"handle": "a", "category": "metal_parts"}]
    preview = apply_layers(controller, assignments, None, True)
    assert preview["document"] == controller.doc.FullName
    assert preview["plan"][0]["layer_name"] == "PT-METAL"
    assert controller.doc.entities["A"].Layer == "0"
    assert not controller.doc.Layers.items and not controller.doc.marks

    result = apply_layers(controller, assignments, preview["document"], False)
    entity = controller.doc.entities["A"]
    assert result["executed"] and (entity.Layer, entity.Color, entity.Linetype) == (
        "PT-METAL", 256, "ByLayer",
    )
    assert controller.doc.Layers.Item("PT-METAL").Color == 4
    assert controller.doc.marks == ["start", "end"]


@pytest.mark.parametrize("assignments", [
    [{"handle": "B", "category": "metal_parts"}],
    [{"handle": "A", "category": "unknown"}],
    [{"handle": "A", "category": "metal_parts"}, {"handle": "0a", "category": "insulators"}],
    [{"handle": "A", "category": "metal_parts", "extra": True}],
])
def test_invalid_assignments_never_write(controller, assignments):
    with pytest.raises(ValueError):
        apply_layers(controller, assignments, controller.doc.FullName, False)
    assert not controller.doc.marks and not controller.doc.Layers.items


def test_wrong_or_inactive_document_never_writes(controller):
    assignments = [{"handle": "A", "category": "metal_parts"}]
    with pytest.raises(ValueError, match="exact document"):
        apply_layers(controller, assignments, "different.dwg", False)
    controller.app.ActiveDocument = SimpleNamespace(FullName=r"C:\drawings\other.dwg")
    with pytest.raises(ValueError, match="not the active drawing"):
        apply_layers(controller, assignments, None, True)
    assert not controller.doc.marks and not controller.doc.Layers.items


def test_registered_tools_use_cad_mcp_executor(controller):
    class Executor:
        async def run(self, fn):
            return fn()

    controller.executor = Executor()
    server = FastMCP("standards-test")
    register(server, controller, {})

    async def exercise():
        names = {tool.name for tool in await server.list_tools()}
        assert {"get_primtech_layer_standards", "apply_primtech_layers"} <= names
        content = await server.call_tool("apply_primtech_layers", {
            "assignments": [{"handle": "A", "category": "metal_parts"}],
        })
        result = json.loads(content[0].text)
        assert result["dry_run"] and not result["executed"]
        content = await server.call_tool("apply_primtech_layers", {
            "assignments": [{"handle": "A", "category": "metal_parts"}],
            "dry_run": False, "expected_document": controller.doc.FullName,
        })
        result = json.loads(content[0].text)
        assert result["executed"]

    asyncio.run(exercise())


@pytest.mark.parametrize("expected_document", [None, "Drawing1.dwg"])
def test_wrong_document_is_recoverable_before_writing(controller, expected_document):
    class Executor:
        async def run(self, fn):
            return fn()

    controller.executor = Executor()
    server = FastMCP("standards-test")
    register(server, controller, {})
    assignments = [{"handle": "A", "category": "metal_parts"}]

    async def exercise():
        content = await server.call_tool("apply_primtech_layers", {
            "assignments": assignments, "dry_run": False, "expected_document": expected_document,
        })
        error = json.loads(content[0].text)
        assert error["success"] is False and error["executed"] is False
        assert error["error_code"] == "PREVIEW_REQUIRED"
        assert "dry_run" in error["hint"]
        assert not controller.doc.marks and not controller.doc.Layers.items
        content = await server.call_tool("apply_primtech_layers", {"assignments": assignments})
        preview = json.loads(content[0].text)
        content = await server.call_tool("apply_primtech_layers", {
            "assignments": assignments, "dry_run": False, "expected_document": preview["document"],
        })
        assert json.loads(content[0].text)["executed"]
        assert controller.doc.marks == ["start", "end"]

    asyncio.run(exercise())


def test_write_failure_is_not_reported_as_recoverable(controller, monkeypatch):
    class Executor:
        async def run(self, fn):
            return fn()

    def fail_after_write(doc, entity, category):
        entity.Layer = "partially changed"
        raise ValueError("write failed")

    monkeypatch.setattr("cad.cad_mcp_standards.apply_standard_to_entity", fail_after_write)
    controller.executor = Executor()
    server = FastMCP("standards-test")
    register(server, controller, {})

    async def exercise():
        with pytest.raises(ToolError, match="Inspect the drawing before retrying"):
            await server.call_tool("apply_primtech_layers", {
                "assignments": [{"handle": "A", "category": "metal_parts"}],
                "dry_run": False, "expected_document": controller.doc.FullName,
            })
        assert controller.doc.entities["A"].Layer == "partially changed"
        assert controller.doc.marks == ["start", "end"]

    asyncio.run(exercise())


def test_busy_preflight_waits_without_writing(controller, monkeypatch):
    states = iter(["rejected", "busy", "ready"])
    calls = []

    def get_state():
        state = next(states)
        calls.append(state)
        if state == "rejected":
            raise pythoncom.com_error(-2147418111, "busy", None, None)
        return SimpleNamespace(IsQuiescent=state == "ready")

    controller.app.GetAcadState = get_state
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(pythoncom, "PumpWaitingMessages", lambda: None)
    result = apply_layers(controller, [{"handle": "A", "category": "metal_parts"}], None, True)
    assert result["dry_run"] and calls == ["rejected", "busy", "ready"]
    assert not controller.doc.marks and not controller.doc.Layers.items


def test_busy_document_read_is_retried_before_any_write(controller, monkeypatch):
    base = controller.doc
    reads = []

    class BusyDocument:
        @property
        def FullName(self):
            reads.append(1)
            if len(reads) == 1:
                raise pythoncom.com_error(-2147418111, "busy", None, None)
            return base.FullName

        def __getattr__(self, name):
            return getattr(base, name)

    controller.doc = BusyDocument()
    controller.app.ActiveDocument = controller.doc
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(pythoncom, "PumpWaitingMessages", lambda: None)
    preview = apply_layers(controller, [{"handle": "A", "category": "metal_parts"}], None, True)
    assert preview["document"] == base.FullName and len(reads) >= 2
    assert not base.marks and not base.Layers.items


def test_document_switch_during_busy_wait_prevents_writes(controller, monkeypatch):
    def get_state():
        controller.app.ActiveDocument = SimpleNamespace(FullName=r"C:\drawings\other.dwg")
        return SimpleNamespace(IsQuiescent=True)

    controller.app.GetAcadState = get_state
    with pytest.raises(ValueError, match="not the active drawing"):
        apply_layers(controller, [{"handle": "A", "category": "metal_parts"}], controller.doc.FullName, False)
    assert not controller.doc.marks and not controller.doc.Layers.items


def test_nonbusy_preflight_error_is_not_retried(controller):
    calls = []

    def get_state():
        calls.append(1)
        raise pythoncom.com_error(-2147024891, "access denied", None, None)

    controller.app.GetAcadState = get_state
    with pytest.raises(pythoncom.com_error):
        apply_layers(controller, [{"handle": "A", "category": "metal_parts"}], None, True)
    assert len(calls) == 1


def test_busy_preflight_exhaustion_is_explicit_and_never_writes(controller, monkeypatch):
    class Executor:
        async def run(self, fn):
            return fn()

    controller.executor = Executor()
    controller.app.GetAcadState = lambda: SimpleNamespace(IsQuiescent=False)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(pythoncom, "PumpWaitingMessages", lambda: None)
    server = FastMCP("standards-test")
    register(server, controller, {})

    async def exercise():
        content = await server.call_tool("apply_primtech_layers", {
            "assignments": [{"handle": "A", "category": "metal_parts"}],
            "dry_run": False, "expected_document": controller.doc.FullName,
        })
        result = json.loads(content[0].text)
        assert result["error_code"] == "CAD_BUSY_BEFORE_WRITE"
        assert result["success"] is False and result["executed"] is False
        assert not controller.doc.marks and not controller.doc.Layers.items

    asyncio.run(exercise())


def test_busy_write_is_not_replayed(controller, monkeypatch):
    calls = []

    def fail_after_write(doc, entity, category):
        calls.append(entity.Handle)
        entity.Layer = "partially changed"
        raise pythoncom.com_error(-2147418111, "busy", None, None)

    monkeypatch.setattr("cad.cad_mcp_standards.apply_standard_to_entity", fail_after_write)
    with pytest.raises(pythoncom.com_error):
        apply_layers(controller, [{"handle": "A", "category": "metal_parts"}], controller.doc.FullName, False)
    assert calls == ["A"] and controller.doc.entities["A"].Layer == "partially changed"


def test_attach_existing_document_without_launch(monkeypatch):
    import win32com.client

    doc = Drawing()
    app = SimpleNamespace(ActiveDocument=doc)
    calls = []

    def get_active(progid):
        calls.append(progid)
        return app

    monkeypatch.setattr(win32com.client, "GetActiveObject", get_active)
    controller = SimpleNamespace(app=None, doc=None, is_running=lambda: False,
                                 _get_app_info=lambda: (["Configured.ProgID"], "CAD"))
    assert connect_existing_drawing(controller, {})["document"] == doc.FullName
    assert calls == ["Configured.ProgID"] and controller.doc is doc and controller.app is app
