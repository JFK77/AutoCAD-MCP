"""3D creation and verification tools for primtech components (Phase 4).

``create_3d_components_from_spec`` receives a *structured* list of 3D
components (derived by the MCP client from a PDF specification and user
instructions - the server does no natural-language parsing) and creates the
geometry in the active AutoCAD drawing:

- primitives: box, cylinder, line (``helper`` is an alias for line),
- every component is bound to a category from ``config/cad_standards.json``
  (metal_parts, insulators, foundations, support_structures, helper_lines)
  which determines layer, color and linetype,
- units are checked explicitly (mm/m) and converted to drawing units (mm),
- the dry-run/undo guard from ``cad/transaction_guard.py`` is mandatory:
  ``dry_run=True`` (default) returns the plan, ``dry_run=False`` executes
  inside one undo group.

See ``PDF_WORKFLOW_GUIDE`` for how PDF content is turned into a spec.
"""
from __future__ import annotations

import json
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from cad.transaction_guard import PlannedComponent, guarded_write, plan_component

#: Supported source units and their factor to drawing units (mm).
UNIT_SCALE = {"mm": 1.0, "m": 1000.0}

#: Plausibility window for linear values in mm; outside -> warning (not error).
MAX_PLAUSIBLE_MM = 1_000_000.0  # 1 km
MIN_PLAUSIBLE_MM = 0.1

PDF_WORKFLOW_GUIDE = """\
How to turn a PDF specification into 3D geometry (primtech workflow):

1. Read the PDF on the client side (the chat agent): extract the text and,
   for drawings/sketches, attach the page images. The MCP server does NOT
   parse PDFs or natural language - that is the client's job.
   If more public information or a vendor CAD model is needed, use
   search_vendor_sources. Each query requires user approval. Do not send
   private drawing contents, PDFs or credentials in a search query.
   If search is unavailable, ask the user for a public vendor URL; the
   returned URL is unverified and is not fetched automatically.
   When a measurement table contains variants, call select_product_variants
   with all extracted names and let the user choose all or a subset.
   For selected variants, provide explicit insertion points and local solid
   component specifications to create_product_variant_blocks. Preview first.
2. Derive a structured component list. For every part decide:
   - kind: "box", "cylinder" or "line"/"helper"
   - category: one of metal_parts, insulators, foundations,
     support_structures, helper_lines (drives layer/color/linetype)
   - geometry: position = center of the bottom face (boxes/cylinders),
     box: length/width/height (+ optional rotation_deg around Z),
     cylinder: radius/height, line: start/end
   - units: "mm" or "m" (applies to the whole spec)
3. Call create_3d_components_from_spec with dry_run=true (default) and
   review the returned plan: layers, colors, converted dimensions, warnings.
4. Only after the plan looks right, call again with dry_run=false.
   All geometry is created inside one undo group - a single UNDO in
   AutoCAD reverts the whole batch.

Model the exterior only. The final product geometry must be AutoCAD 3D solids;
helper lines are construction aids, not final product solids. If a vendor
model is available, review its format, license, source and units before a
separately approved download and import into a scratch drawing. Verify the
imported product geometry consists of AcDb3dSolid entities, including inside
block definitions; meshes, surfaces and 2D geometry are not proof of solids.
Import/conversion is not automated
by this server: if it cannot be verified, report that rather than claiming
the result meets the requirement. Inspect all product entities using
query_entities or get_entity and check each type; a solid-only filter does
not prove that other product geometry is absent.

Example spec: see examples/specs/substation_bay_example.json.
Example input PDFs live in examples/pdf/.
"""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BoxSpec(_Strict):
    kind: Literal["box"]
    category: str
    position: tuple[float, float, float] = Field(
        description="Center of the bottom face [x, y, z]"
    )
    length: float = Field(gt=0, description="Size along X")
    width: float = Field(gt=0, description="Size along Y")
    height: float = Field(gt=0, description="Size along Z")
    rotation_deg: float = Field(0.0, description="Rotation around Z through position")
    name: str | None = None


class CylinderSpec(_Strict):
    kind: Literal["cylinder"]
    category: str
    position: tuple[float, float, float] = Field(
        description="Center of the bottom face [x, y, z]"
    )
    radius: float = Field(gt=0)
    height: float = Field(gt=0, description="Extrusion along Z")
    name: str | None = None


class LineSpec(_Strict):
    kind: Literal["line", "helper"]
    category: str = "helper_lines"
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    name: str | None = None


ComponentSpec = Annotated[Union[BoxSpec, CylinderSpec, LineSpec], Field(discriminator="kind")]
_SPEC_LIST = TypeAdapter(list[ComponentSpec])


def _plausibility_warnings(label: str, values_mm: dict[str, float]) -> list[str]:
    warnings = []
    for field_name, value in values_mm.items():
        if value > MAX_PLAUSIBLE_MM:
            warnings.append(
                f"{label}: {field_name}={value:g} mm looks implausibly large - check the units"
            )
        elif value < MIN_PLAUSIBLE_MM:
            warnings.append(
                f"{label}: {field_name}={value:g} mm looks implausibly small - check the units"
            )
    return warnings


def _scale_point(point, factor: float) -> list[float]:
    return [coordinate * factor for coordinate in point]


def _convert(spec: ComponentSpec, factor: float, index: int) -> tuple[dict[str, Any], list[str]]:
    """Convert one spec to drawing units (mm); returns (parameters, warnings)."""
    label = spec.name or f"component[{index}]"
    if isinstance(spec, BoxSpec):
        parameters = {
            "position": _scale_point(spec.position, factor),
            "length": spec.length * factor,
            "width": spec.width * factor,
            "height": spec.height * factor,
            "rotation_deg": spec.rotation_deg,
        }
        warnings = _plausibility_warnings(
            label, {k: parameters[k] for k in ("length", "width", "height")}
        )
    elif isinstance(spec, CylinderSpec):
        parameters = {
            "position": _scale_point(spec.position, factor),
            "radius": spec.radius * factor,
            "height": spec.height * factor,
        }
        warnings = _plausibility_warnings(
            label, {k: parameters[k] for k in ("radius", "height")}
        )
    else:
        parameters = {
            "start": _scale_point(spec.start, factor),
            "end": _scale_point(spec.end, factor),
        }
        length = sum(
            (e - s) ** 2 for s, e in zip(parameters["start"], parameters["end"])
        ) ** 0.5
        warnings = [] if length > 0 else [f"{label}: start and end are identical"]
    if spec.name is not None:
        parameters["name"] = spec.name
    return parameters, warnings


def create_3d_components_from_spec(
    components: list[dict],
    units: str = "mm",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Validate a component spec, preview it (default) or build it in AutoCAD.

    Returns the guard result: with ``dry_run=True`` the structured plan
    (never touches AutoCAD), otherwise the created entities plus undo hint.
    """
    if units not in UNIT_SCALE:
        raise ValueError(
            f"Unsupported units {units!r}; expected one of: {', '.join(sorted(UNIT_SCALE))}"
        )
    specs = _SPEC_LIST.validate_python(components)
    if not specs:
        raise ValueError("The component list is empty - nothing to plan or create")

    factor = UNIT_SCALE[units]
    planned: list[PlannedComponent] = []
    converted: list[dict[str, Any]] = []
    for index, spec in enumerate(specs):
        parameters, warnings = _convert(spec, factor, index)
        kind = "line" if spec.kind == "helper" else spec.kind
        planned.append(plan_component(kind, spec.category, parameters, warnings))
        converted.append(parameters)

    has_errors = any(component.errors for component in planned)
    if dry_run or has_errors:
        # No AutoCAD connection needed: dry runs never touch the document and
        # guarded_write refuses invalid plans before any document access.
        return guarded_write(None, planned, lambda: None, dry_run=dry_run)

    from cad import solids

    with solids.active_document() as connection:
        doc = connection.document

        def execute():
            results = []
            for spec, parameters in zip(specs, converted):
                name = spec.name
                if isinstance(spec, BoxSpec):
                    results.append(
                        solids.create_box(
                            doc, spec.category, tuple(parameters["position"]),
                            parameters["length"], parameters["width"], parameters["height"],
                            rotation_deg=parameters["rotation_deg"], name=name,
                        )
                    )
                elif isinstance(spec, CylinderSpec):
                    results.append(
                        solids.create_cylinder(
                            doc, spec.category, tuple(parameters["position"]),
                            parameters["radius"], parameters["height"], name=name,
                        )
                    )
                else:
                    results.append(
                        solids.create_line(
                            doc, spec.category,
                            tuple(parameters["start"]), tuple(parameters["end"]), name=name,
                        )
                    )
            return results

        result = guarded_write(doc, planned, execute, dry_run=False)
        result["document"] = doc.Name
        return result


def register(mcp) -> None:
    """Register the primtech 3D tools on a FastMCP server instance."""

    @mcp.tool(name="create_3d_components_from_spec")
    def create_3d_components_from_spec_tool(
        components: list[ComponentSpec],
        units: str = "mm",
        dry_run: bool = True,
    ) -> str:
        """Create 3D components (box/cylinder/line) from a structured spec.

        Every component carries a category (metal_parts, insulators,
        foundations, support_structures, helper_lines) that determines layer,
        color and linetype from the central CAD standards. units: "mm" or "m".
        dry_run=true (default) only returns the validated plan; dry_run=false
        creates the geometry inside one undo group (single UNDO reverts all).
        """
        result = create_3d_components_from_spec(
            [component.model_dump() for component in components], units=units, dry_run=dry_run
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool(name="get_pdf_to_spec_guide")
    def get_pdf_to_spec_guide_tool() -> str:
        """Explain how to turn a PDF specification into a component spec for
        create_3d_components_from_spec (client-side workflow, example files)."""
        return PDF_WORKFLOW_GUIDE
