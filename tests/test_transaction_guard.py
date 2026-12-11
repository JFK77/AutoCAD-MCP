"""Tests for cad/transaction_guard.py (dry-run preview & undo groups).

Offline tests cover the dry-run path, plan building and undo-mark handling
with a fake document. Integration tests (``scratch_doc`` fixture → marked
``cad_integration``) verify that a dry run changes nothing in a real drawing
and that a real guarded write is revertible with a single UNDO step.
"""
import time

import pytest

from cad.transaction_guard import (
    DRY_RUN_HINT,
    GuardedExecutionError,
    guarded_write,
    plan_component,
    undo_group,
)


class FakeDoc:
    """Only what the guard needs: undo-mark bookkeeping."""

    def __init__(self):
        self.calls = []

    def StartUndoMark(self):  # noqa: N802 - COM casing
        self.calls.append("start")

    def EndUndoMark(self):  # noqa: N802 - COM casing
        self.calls.append("end")


# ---------------------------------------------------------------------------
# Offline: plan building
# ---------------------------------------------------------------------------

def test_plan_component_resolves_standard():
    component = plan_component("box", "metal_parts", {"length": 100})
    assert component.layer_name == "PT-METAL"
    assert component.color_aci == 4
    assert component.linetype == "Continuous"
    assert component.is_helper is False
    assert component.parameters == {"length": 100}
    assert component.errors == []


def test_plan_component_unknown_category_collects_error():
    component = plan_component("box", "no_such_category", {})
    assert component.layer_name is None
    assert component.errors and "no_such_category" in component.errors[0]


def test_plan_component_keeps_caller_warnings():
    component = plan_component("box", "foundations", {}, warnings=["height is zero"])
    assert component.warnings == ["height is zero"]


# ---------------------------------------------------------------------------
# Offline: dry-run path
# ---------------------------------------------------------------------------

def test_dry_run_is_default_and_touches_nothing():
    doc = FakeDoc()
    calls = []
    components = [plan_component("box", "foundations", {"length": 2000})]

    result = guarded_write(doc, components, lambda: calls.append("executed"))

    assert result["dry_run"] is True
    assert result["executed"] is False
    assert result["hint"] == DRY_RUN_HINT
    assert result["plan"][0]["layer_name"] == "PT-FOUNDATION"
    assert calls == []          # executor never ran
    assert doc.calls == []      # no undo marks, document untouched


def test_dry_run_reports_warnings_and_errors_in_plan():
    doc = FakeDoc()
    components = [
        plan_component("box", "metal_parts", {}, warnings=["unit guessed as mm"]),
        plan_component("box", "bogus", {}),
    ]
    result = guarded_write(doc, components, lambda: None, dry_run=True)
    assert result["warnings"] == ["unit guessed as mm"]
    assert len(result["errors"]) == 1
    assert doc.calls == []


# ---------------------------------------------------------------------------
# Offline: real-execution path (fake document)
# ---------------------------------------------------------------------------

def test_execute_refuses_invalid_plan_without_touching_doc():
    doc = FakeDoc()
    calls = []
    components = [plan_component("box", "bogus", {})]
    with pytest.raises(GuardedExecutionError, match="Refusing to execute"):
        guarded_write(doc, components, lambda: calls.append("executed"), dry_run=False)
    assert calls == []
    assert doc.calls == []


def test_execute_wraps_in_balanced_undo_marks():
    doc = FakeDoc()
    components = [plan_component("line", "helper_lines", {})]
    result = guarded_write(doc, components, lambda: "oid-1", dry_run=False)
    assert result["executed"] is True
    assert result["result"] == "oid-1"
    assert "UNDO" in result["hint"]
    assert doc.calls == ["start", "end"]


def test_execute_failure_closes_undo_mark_and_hints_rollback():
    doc = FakeDoc()
    components = [plan_component("line", "helper_lines", {})]

    def boom():
        raise RuntimeError("COM exploded")

    with pytest.raises(GuardedExecutionError, match="UNDO") as excinfo:
        guarded_write(doc, components, boom, dry_run=False)
    assert "COM exploded" in str(excinfo.value)
    assert doc.calls == ["start", "end"]  # end mark set despite the failure


def test_undo_group_context_manager_is_balanced_on_error():
    doc = FakeDoc()
    with pytest.raises(ValueError):
        with undo_group(doc):
            raise ValueError("inner failure")
    assert doc.calls == ["start", "end"]


def test_undo_methods_bypass_stale_dynamic_dispatch():
    import pythoncom

    calls = []

    class Ole:
        def GetIDsOfNames(self, name):
            return {"StartUndoMark": 1, "EndUndoMark": 2}[name]

        def Invoke(self, dispid, lcid, flags, result, *args):
            assert flags == pythoncom.DISPATCH_METHOD
            calls.append(dispid)

    class StaleDoc:
        _oleobj_ = Ole()

        def __getattr__(self, name):
            raise AttributeError(f"<unknown>.{name}")

    result = guarded_write(StaleDoc(), [], lambda: calls.append("draw"), dry_run=False)
    assert result["executed"] is True
    assert calls == [1, "draw", 2]


def test_end_resolution_failure_does_not_start_or_draw():
    class MissingEnd(FakeDoc):
        @property
        def EndUndoMark(self):
            raise AttributeError("<unknown>.EndUndoMark")

    doc = MissingEnd()
    with pytest.raises(GuardedExecutionError, match="Model creation was not invoked"):
        guarded_write(doc, [], lambda: doc.calls.append("draw"), dry_run=False)
    assert doc.calls == []


@pytest.mark.parametrize("body_fails", [False, True])
def test_failed_undo_close_does_not_mask_body_or_promise_rollback(body_fails):
    class BrokenClose(FakeDoc):
        def EndUndoMark(self):
            self.calls.append("end")
            raise RuntimeError("close rejected")

    doc = BrokenClose()

    def execute():
        doc.calls.append("draw")
        if body_fails:
            raise ValueError("drawing failed")
        return "created"

    with pytest.raises(GuardedExecutionError) as error:
        guarded_write(doc, [], execute, dry_run=False)
    message = str(error.value)
    assert "close rejected" in message and "unconfirmed" in message
    assert "single UNDO" not in message
    if body_fails:
        assert "drawing failed" in message
        assert isinstance(error.value.__cause__, ValueError)
    else:
        assert "do not repeat creation" in message
    assert doc.calls == ["start", "draw", "end"]


# ---------------------------------------------------------------------------
# Integration: real AutoCAD scratch drawing (requires --cad-integration)
# ---------------------------------------------------------------------------

def _model_space_count(doc):
    return doc.ModelSpace.Count


def test_dry_run_changes_nothing_in_real_drawing(scratch_doc):
    from autocad_mcp.cad.controller import CADController

    doc = scratch_doc.document
    entities_before = _model_space_count(doc)
    layers_before = doc.Layers.Count

    ctrl = CADController(scratch_doc)
    components = [plan_component("line", "helper_lines", {"start": [0, 0, 0], "end": [100, 0, 0]})]
    result = guarded_write(
        doc, components, lambda: ctrl.draw_line((0, 0, 0), (100, 0, 0)), dry_run=True
    )

    assert result["dry_run"] is True
    assert _model_space_count(doc) == entities_before
    assert doc.Layers.Count == layers_before


def test_real_write_is_revertible_with_single_undo(scratch_doc):
    from autocad_mcp.cad.controller import CADController

    doc = scratch_doc.document
    ctrl = CADController(scratch_doc)
    entities_before = _model_space_count(doc)

    def draw_two_lines():
        first = ctrl.draw_line((0, 0, 0), (1000, 0, 0))
        second = ctrl.draw_line((0, 500, 0), (1000, 500, 0))
        return [first, second]

    components = [
        plan_component("line", "metal_parts", {"start": [0, 0, 0], "end": [1000, 0, 0]}),
        plan_component("line", "metal_parts", {"start": [0, 500, 0], "end": [1000, 500, 0]}),
    ]
    result = guarded_write(doc, components, draw_two_lines, dry_run=False)

    assert result["executed"] is True
    assert len(result["result"]) == 2
    assert _model_space_count(doc) == entities_before + 2

    # The whole guarded write sits in one undo group: a single UNDO reverts it.
    doc.SendCommand("_.undo\n1\n")
    deadline = time.time() + 10
    while time.time() < deadline and _model_space_count(doc) != entities_before:
        time.sleep(0.2)
    assert _model_space_count(doc) == entities_before
