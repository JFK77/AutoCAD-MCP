"""Tests for tools/primtech_3d.py (PDF+instructions → 3D geometry workflow).

Offline tests cover spec validation, unit conversion, dry-run planning and
MCP registration — none of them needs AutoCAD (dry runs must work without a
connection). Integration tests build the example spec in a real scratch
drawing and verify layers, entity types and undo rollback.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from cad.transaction_guard import GuardedExecutionError
from tools.primtech_3d import PDF_WORKFLOW_GUIDE, create_3d_components_from_spec, register

EXAMPLE_SPEC = json.loads(
    (Path(__file__).resolve().parents[1] / "examples" / "specs" / "substation_bay_example.json")
    .read_text(encoding="utf-8")
)

BOX_MM = {
    "kind": "box",
    "category": "foundations",
    "position": [0, 0, 0],
    "length": 2000,
    "width": 2000,
    "height": 800,
}


# ---------------------------------------------------------------------------
# Offline: spec validation
# ---------------------------------------------------------------------------

def test_unknown_kind_is_rejected():
    with pytest.raises(ValidationError):
        create_3d_components_from_spec([{**BOX_MM, "kind": "sphere"}])


def test_non_positive_dimension_is_rejected():
    with pytest.raises(ValidationError):
        create_3d_components_from_spec([{**BOX_MM, "height": 0}])


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError):
        create_3d_components_from_spec([{**BOX_MM, "colour": 1}])


def test_unsupported_units_are_rejected():
    with pytest.raises(ValueError, match="Unsupported units"):
        create_3d_components_from_spec([BOX_MM], units="ft")


def test_empty_component_list_is_rejected():
    with pytest.raises(ValueError, match="empty"):
        create_3d_components_from_spec([])


# ---------------------------------------------------------------------------
# Offline: dry-run planning (no AutoCAD required)
# ---------------------------------------------------------------------------

def test_dry_run_is_default_and_resolves_standards():
    result = create_3d_components_from_spec([BOX_MM])
    assert result["dry_run"] is True
    assert result["executed"] is False
    entry = result["plan"][0]
    assert entry["layer_name"] == "PT-FOUNDATION"
    assert entry["color_aci"] == 8
    assert entry["parameters"]["length"] == 2000


def test_metre_units_are_converted_to_mm():
    spec = {**BOX_MM, "length": 2.0, "width": 2.0, "height": 0.8, "position": [0, 0, -0.8]}
    result = create_3d_components_from_spec([spec], units="m")
    parameters = result["plan"][0]["parameters"]
    assert parameters["length"] == 2000
    assert parameters["height"] == pytest.approx(800)
    assert parameters["position"] == [0, 0, -800]


def test_helper_alias_maps_to_line():
    spec = {"kind": "helper", "start": [0, 0, 0], "end": [0, 1000, 0]}
    result = create_3d_components_from_spec([spec])
    entry = result["plan"][0]
    assert entry["kind"] == "line"
    assert entry["category"] == "helper_lines"
    assert entry["layer_name"] == "PT-HELPER"
    assert entry["is_helper"] is True


def test_implausible_dimension_produces_warning():
    result = create_3d_components_from_spec([{**BOX_MM, "length": 2_000_000}])
    assert any("implausibly large" in w for w in result["warnings"])


def test_example_spec_plans_cleanly():
    result = create_3d_components_from_spec(
        EXAMPLE_SPEC["components"], units=EXAMPLE_SPEC["units"]
    )
    assert result["dry_run"] is True
    assert len(result["plan"]) == 5
    assert result["errors"] == []
    layers = [entry["layer_name"] for entry in result["plan"]]
    assert layers == ["PT-FOUNDATION", "PT-SUPPORT", "PT-INSULATOR", "PT-METAL", "PT-HELPER"]


def test_unknown_category_is_a_plan_error_and_blocks_execution():
    bad = {**BOX_MM, "category": "turbines"}
    preview = create_3d_components_from_spec([bad])
    assert preview["errors"] and "turbines" in preview["errors"][0]
    # Execution is refused before any AutoCAD connection is attempted,
    # so this must also pass offline.
    with pytest.raises(GuardedExecutionError, match="Refusing to execute"):
        create_3d_components_from_spec([bad], dry_run=False)


# ---------------------------------------------------------------------------
# Offline: MCP registration
# ---------------------------------------------------------------------------

def test_register_exposes_primtech_tools():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("primtech-test")
    register(server)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert {"create_3d_components_from_spec", "get_pdf_to_spec_guide"} <= names


def test_mcp_component_schema_and_dry_run():
    from mcp.server.fastmcp import FastMCP
    from mcp.shared.memory import create_connected_server_and_client_session

    server = FastMCP("test")
    register(server)

    async def run():
        async with create_connected_server_and_client_session(server) as client:
            tool = next(t for t in (await client.list_tools()).tools
                        if t.name == "create_3d_components_from_spec")
            invalid = await client.call_tool(
                tool.name, {"components": [{"type": "box", "center": [0, 0, 0]}], "dry_run": False}
            )
            valid = await client.call_tool(tool.name, {"components": [BOX_MM]})
            return tool.inputSchema, invalid, valid

    schema, invalid, valid = asyncio.run(run())
    assert schema["properties"]["components"]["items"]["discriminator"]["propertyName"] == "kind"
    assert invalid.isError
    assert not valid.isError
    assert json.loads(valid.content[0].text)["executed"] is False


def test_guide_mentions_dry_run_and_examples():
    assert "dry_run" in PDF_WORKFLOW_GUIDE
    assert "examples/specs" in PDF_WORKFLOW_GUIDE


# ---------------------------------------------------------------------------
# Integration: real AutoCAD scratch drawing (requires --cad-integration)
# ---------------------------------------------------------------------------

EXPECTED_ENTITIES = {
    "foundation-F1": ("AcDb3dSolid", "PT-FOUNDATION"),
    "support-column-S1": ("AcDb3dSolid", "PT-SUPPORT"),
    "post-insulator-I1": ("AcDb3dSolid", "PT-INSULATOR"),
    "terminal-pad-M1": ("AcDb3dSolid", "PT-METAL"),
    "axis-A": ("AcDbLine", "PT-HELPER"),
}


def test_example_spec_builds_geometry_on_correct_layers_and_reverts(scratch_doc):
    doc = scratch_doc.document
    entities_before = doc.ModelSpace.Count

    result = create_3d_components_from_spec(
        EXAMPLE_SPEC["components"], units=EXAMPLE_SPEC["units"], dry_run=False
    )

    assert result["executed"] is True
    assert doc.ModelSpace.Count == entities_before + 5
    assert len(result["result"]) == 5

    for created in result["result"]:
        entity = doc.ObjectIdToObject(created["object_id"])
        expected_type, expected_layer = EXPECTED_ENTITIES[created["name"]]
        assert entity.ObjectName == expected_type
        assert entity.Layer == expected_layer

    # The whole batch sits in one undo group: a single UNDO reverts it.
    doc.SendCommand("_.undo\n1\n")
    deadline = time.time() + 10
    while time.time() < deadline and doc.ModelSpace.Count != entities_before:
        time.sleep(0.2)
    assert doc.ModelSpace.Count == entities_before


def test_dry_run_against_real_drawing_changes_nothing(scratch_doc):
    doc = scratch_doc.document
    entities_before = doc.ModelSpace.Count
    layers_before = doc.Layers.Count

    result = create_3d_components_from_spec(
        EXAMPLE_SPEC["components"], units=EXAMPLE_SPEC["units"], dry_run=True
    )

    assert result["dry_run"] is True
    assert doc.ModelSpace.Count == entities_before
    assert doc.Layers.Count == layers_before
