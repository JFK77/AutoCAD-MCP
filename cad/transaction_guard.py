"""Safety pattern for writing CAD operations: dry-run preview & undo groups.

Every writing primtech operation defaults to ``dry_run=True``: instead of
touching AutoCAD it returns a structured, JSON-serializable *plan* (planned
components, target layers, colors, parameters, validation warnings). Only an
explicit ``dry_run=False`` executes, and then always inside an AutoCAD undo
group (``StartUndoMark`` / ``EndUndoMark``). When both marks are acknowledged,
the operation can be reverted with a single UNDO step, including after a
mid-operation failure. Failed mark closure leaves undo grouping unconfirmed.

Usage in a tool (see ``tools/primtech_3d.py`` for the real integration)::

    from cad.transaction_guard import guarded_write, plan_component

    def create_parts(doc, specs, dry_run: bool = True):
        components = [
            plan_component(kind=s["kind"], category=s["category"], parameters=s)
            for s in specs
        ]

        def execute():
            return [draw_one(doc, s) for s in specs]  # real COM calls

        return guarded_write(doc, components, execute, dry_run=dry_run)

This module is deliberately COM-agnostic: ``doc`` only needs
``StartUndoMark``/``EndUndoMark``, so the logic is unit-testable offline.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from cad.standards import StandardsError, UnknownCategoryError, get_component_standard

#: Hint returned with every successful real execution.
UNDO_HINT = "All changes were made inside one undo group; a single UNDO step (_U) in AutoCAD reverts them."

#: Hint returned with every dry run.
DRY_RUN_HINT = "Dry run only - nothing was changed in AutoCAD. Re-run with dry_run=False to execute this plan."


class GuardedExecutionError(StandardsError):
    """A guarded write failed or was refused; the message carries a rollback hint."""


@dataclass(frozen=True)
class PlannedComponent:
    """One planned entity of a dry-run plan, resolved against the standards."""

    kind: str
    category: str
    layer_name: str | None
    color_aci: int | None
    linetype: str | None
    is_helper: bool | None
    parameters: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "category": self.category,
            "layer_name": self.layer_name,
            "color_aci": self.color_aci,
            "linetype": self.linetype,
            "is_helper": self.is_helper,
            "parameters": self.parameters,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def plan_component(
    kind: str,
    category: str,
    parameters: dict[str, Any],
    warnings: Sequence[str] = (),
) -> PlannedComponent:
    """Resolve one component against the central standards for a dry-run plan.

    An unknown category does not raise here: in a preview the problem is
    reported inside the plan (``errors``), and execution of a plan with
    errors is refused by :func:`guarded_write`.
    """
    layer_name = color_aci = linetype = is_helper = None
    errors: list[str] = []
    try:
        standard = get_component_standard(category)
        layer_name = standard.layer_name
        color_aci = standard.color_aci
        linetype = standard.linetype
        is_helper = standard.is_helper
    except UnknownCategoryError as exc:
        errors.append(str(exc))
    return PlannedComponent(
        kind=kind,
        category=category,
        layer_name=layer_name,
        color_aci=color_aci,
        linetype=linetype,
        is_helper=is_helper,
        parameters=dict(parameters),
        warnings=list(warnings),
        errors=errors,
    )


@contextmanager
def undo_group(doc, label: str = "primtech-mcp"):
    """Bracket writing COM calls with AutoCAD undo marks.

    Resolve both methods before writing; invoke each exactly once. A failed
    close must not hide a body error or promise that rollback is grouped.
    """
    from autocad_mcp.cad.capture import method

    try:
        start = method(doc, "StartUndoMark")
        end = method(doc, "EndUndoMark")
        start()
    except Exception as exc:
        raise GuardedExecutionError(
            f"Could not start undo group: {exc}. Model creation was not invoked."
        ) from exc
    try:
        yield
    except BaseException as body_error:
        try:
            end()
        except Exception as close_error:
            raise GuardedExecutionError(
                f"Model execution failed: {body_error}. Closing undo group also failed: "
                f"{close_error}. Partial drawing changes may remain; undo grouping is "
                "unconfirmed. Inspect the drawing before undoing or retrying."
            ) from body_error
        raise
    else:
        try:
            end()
        except Exception as exc:
            raise GuardedExecutionError(
                f"Model execution returned, but closing undo group failed: {exc}. "
                "Geometry may already exist; do not repeat creation. Undo grouping is "
                "unconfirmed. Inspect the drawing before undoing or retrying."
            ) from exc


def guarded_write(
    doc,
    components: Sequence[PlannedComponent],
    execute: Callable[[], Any],
    *,
    dry_run: bool = True,
    label: str = "primtech-mcp",
) -> dict[str, Any]:
    """Run a writing CAD operation behind the dry-run / undo-group guard.

    - ``dry_run=True`` (default): returns the plan; ``execute`` is NOT called
      and ``doc`` is never touched.
    - ``dry_run=False``: refuses plans with errors, otherwise calls
      ``execute()`` inside an undo group. On failure a
      :class:`GuardedExecutionError` with a rollback hint is raised.
    """
    plan = [component.to_dict() for component in components]
    warnings = [w for component in components for w in component.warnings]
    errors = [e for component in components for e in component.errors]

    if dry_run:
        return {
            "dry_run": True,
            "executed": False,
            "plan": plan,
            "warnings": warnings,
            "errors": errors,
            "hint": DRY_RUN_HINT,
        }

    if errors:
        raise GuardedExecutionError(
            "Refusing to execute an invalid plan (nothing was changed in AutoCAD):\n- "
            + "\n- ".join(errors)
        )

    try:
        with undo_group(doc, label):
            result = execute()
    except GuardedExecutionError:
        raise
    except Exception as exc:  # noqa: BLE001 - COM raises plain com_error
        raise GuardedExecutionError(
            f"Execution failed: {exc}. Partial changes (if any) are enclosed in "
            f"one undo group - run a single UNDO step (_U) in AutoCAD to roll back."
        ) from exc

    return {
        "dry_run": False,
        "executed": True,
        "plan": plan,
        "warnings": warnings,
        "result": result,
        "hint": UNDO_HINT,
    }
