"""Apply Primtech standards to explicitly identified CAD-MCP model-space entities."""
from __future__ import annotations

import os
import re
import time
from dataclasses import asdict

import pythoncom

from cad.standards import apply_standard_to_entity, get_standards
from cad.transaction_guard import undo_group
from autocad_mcp.cad.connection import is_com_busy


class PreviewRequiredError(ValueError):
    """The document binding failed before any drawing changes."""


class CadBusyBeforeWriteError(RuntimeError):
    """AutoCAD remained busy during the read-only preflight."""


def standards_catalog() -> list[dict]:
    return [asdict(item) for item in get_standards().values()]


def connect_existing_drawing(controller, cad_config: dict) -> dict:
    """Attach CAD-MCP to an existing active document without launching CAD."""
    import pythoncom
    import win32com.client

    if controller.is_running():
        return {"document": str(controller.doc.FullName), "already_connected": True}
    match = (os.environ.get("CAD_INSTANCE_MATCH") or cad_config.get("instance_match") or "").strip()
    match = cad_config.get("instances", {}).get(match, match)
    if match:
        if not hasattr(controller, "_find_instance"):
            raise RuntimeError("This CAD-MCP version cannot honor the configured instance_match.")
        app = controller._find_instance(match)
        if app is None:
            raise RuntimeError(f"No running CAD instance matches {match!r}.")
    else:
        app = None
        progids, _ = controller._get_app_info()
        for progid in progids:
            try:
                app = win32com.client.GetActiveObject(progid)
                break
            except pythoncom.com_error as exc:
                if exc.hresult not in (-2147221021, -2147221005):
                    raise
        if app is None:
            raise RuntimeError("No matching running CAD instance was found; start AutoCAD and open a drawing.")
    doc = app.ActiveDocument
    drawing = str(doc.FullName)
    controller.app = app
    controller.doc = doc
    return {"document": drawing, "already_connected": False}


def apply_layers(controller, assignments: list[dict], expected_document: str | None,
                 dry_run: bool) -> dict:
    if not controller.is_running():
        raise ValueError("CAD-MCP has no connected drawing; connect to a drawing first.")
    if not assignments or len(assignments) > 200:
        raise ValueError("Specify between 1 and 200 entity assignments.")

    standards = get_standards()
    parsed = []
    seen = set()
    for entry in assignments:
        if not isinstance(entry, dict) or set(entry) != {"handle", "category"}:
            raise ValueError("Each assignment must contain only handle and category.")
        handle, category = entry["handle"], entry["category"]
        if not isinstance(handle, str) or not re.fullmatch(r"[0-9A-Fa-f]+", handle):
            raise ValueError(f"Invalid entity handle: {handle!r}")
        if not isinstance(category, str) or category not in standards:
            raise ValueError(f"Unknown category: {category!r}")
        handle = handle.upper().lstrip("0") or "0"
        if handle in seen:
            raise ValueError(f"Duplicate entity handle: {handle}")
        seen.add(handle)
        parsed.append((handle, standards[category]))

    doc = controller.doc

    def document_name():
        bound = str(doc.FullName)
        active = str(controller.app.ActiveDocument.FullName)
        if os.path.normcase(bound) != os.path.normcase(active):
            raise ValueError("CAD-MCP's connected drawing is not the active drawing; no layers were changed.")
        return bound

    def prepare():
        drawing = document_name()
        if not dry_run and (not expected_document or
                            os.path.normcase(expected_document) != os.path.normcase(drawing)):
            raise PreviewRequiredError("Execution requires the exact document path returned by the preview.")

        model_space_id = doc.ModelSpace.ObjectID
        entities = []
        plan = []
        for handle, standard in parsed:
            entity = doc.HandleToObject(handle)
            if entity is None or entity.OwnerID != model_space_id:
                raise ValueError(f"Handle {handle} is not an entity in the active model space.")
            entities.append((entity, standard))
            plan.append({
                "handle": handle, "entity_type": str(entity.ObjectName),
                "current_layer": str(entity.Layer), "category": standard.category,
                "layer_name": standard.layer_name, "color_aci": standard.color_aci,
                "color_rgb": standard.color_rgb, "linetype": standard.linetype,
            })
        if not dry_run and document_name() != drawing:
            raise ValueError("The active drawing changed after validation; no layers were changed.")
        return drawing, entities, plan

    for attempt in range(21):
        try:
            if controller.app.GetAcadState().IsQuiescent:
                drawing, entities, plan = prepare()
                break
        except pythoncom.com_error as exc:
            if not is_com_busy(exc):
                raise
        if attempt == 20:
            raise CadBusyBeforeWriteError(
                "AutoCAD remained busy during layer preflight; no layer changes were attempted."
            )
        pythoncom.PumpWaitingMessages()
        time.sleep(0.5)

    result = {
        "document": drawing, "dry_run": dry_run, "executed": False, "plan": plan,
        "warning": "Existing target layers are corrected to the standard; this also affects other entities on them.",
    }
    if dry_run:
        return result

    with undo_group(doc):
        for entity, standard in entities:
            if document_name() != drawing:
                raise RuntimeError("The active drawing changed during layer application; inspect the drawing.")
            apply_standard_to_entity(doc, entity, standard.category)
            if (str(entity.Layer).casefold() != standard.layer_name.casefold()
                    or entity.Color != 256 or str(entity.Linetype).casefold() != "bylayer"):
                raise RuntimeError(f"Could not verify the layer settings for handle {entity.Handle}.")
            layer = doc.Layers.Item(standard.layer_name)
            if str(layer.Linetype).casefold() != standard.linetype.casefold():
                raise RuntimeError(f"Could not verify the linetype of layer {standard.layer_name}.")
            if standard.color_rgb is None:
                color_matches = layer.Color == standard.color_aci
            else:
                color = layer.TrueColor
                color_matches = ((color.Red, color.Green, color.Blue) == standard.color_rgb
                                 or layer.Color == standard.color_aci)
            if not color_matches:
                raise RuntimeError(f"Could not verify the color of layer {standard.layer_name}.")
    result["executed"] = True
    return result
