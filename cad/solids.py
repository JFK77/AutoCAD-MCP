"""3D primitive creation for primtech components (COM layer).

Creates AutoCAD 3D solids / lines and applies the central CAD standards
(layer, color, linetype) from ``cad/standards.py`` to every entity.

Conventions:
- All coordinates and dimensions are in drawing units (mm).
- ``position`` is the center of the *bottom face* for boxes and cylinders
  (easier to place foundations/structures); the COM API wants the volume
  center, the conversion happens here.
- Boxes can be rotated around the Z axis through their position point.
"""
from __future__ import annotations

import math
from contextlib import contextmanager

from autocad_mcp.cad.geometry import to_variant_point

Vec3 = tuple[float, float, float]


@contextmanager
def active_document():
    """Attach to the running AutoCAD and yield the connection (never launches).

    ``CoInitialize`` is idempotent per thread and deliberately NOT balanced
    with ``CoUninitialize``: tearing the apartment down would invalidate COM
    proxies other callers in the same thread still hold (verified live).
    The apartment lives for the thread's lifetime, like upstream's STA worker.
    """
    import pythoncom
    from autocad_mcp.cad.connection import CADConnection, CADConnectionError

    pythoncom.CoInitialize()
    conn = CADConnection()
    try:
        conn.connect(allow_launch=False)
        if conn.document is None:
            raise CADConnectionError(
                "AutoCAD is running but no drawing is open; open or create a drawing first"
            )
        yield conn
    finally:
        conn.disconnect()


def _summary(entity, kind: str, category: str, name: str | None) -> dict:
    return {
        "name": name,
        "kind": kind,
        "category": category,
        "object_id": entity.ObjectID,
        "handle": entity.Handle,
        "layer": entity.Layer,
    }


def create_box(
    doc,
    category: str,
    position: Vec3,
    length: float,
    width: float,
    height: float,
    rotation_deg: float = 0.0,
    name: str | None = None,
    space=None,
) -> dict:
    """Create a 3D box; ``position`` is the center of the bottom face."""
    from cad.standards import apply_standard_to_entity

    x, y, z = position
    target = doc.ModelSpace if space is None else space
    box = target.AddBox(
        to_variant_point(x, y, z + height / 2.0), length, width, height
    )
    if rotation_deg:
        box.Rotate(to_variant_point(x, y, z), math.radians(rotation_deg))
    apply_standard_to_entity(doc, box, category)
    return _summary(box, "box", category, name)


def create_cylinder(
    doc,
    category: str,
    position: Vec3,
    radius: float,
    height: float,
    name: str | None = None,
    space=None,
) -> dict:
    """Create a 3D cylinder; ``position`` is the center of the bottom face."""
    from cad.standards import apply_standard_to_entity

    x, y, z = position
    target = doc.ModelSpace if space is None else space
    cylinder = target.AddCylinder(
        to_variant_point(x, y, z + height / 2.0), radius, height
    )
    apply_standard_to_entity(doc, cylinder, category)
    return _summary(cylinder, "cylinder", category, name)


def create_line(
    doc,
    category: str,
    start: Vec3,
    end: Vec3,
    name: str | None = None,
) -> dict:
    """Create a (helper/reference) line from ``start`` to ``end``."""
    from cad.standards import apply_standard_to_entity

    line = doc.ModelSpace.AddLine(to_variant_point(*start), to_variant_point(*end))
    apply_standard_to_entity(doc, line, category)
    return _summary(line, "line", category, name)
