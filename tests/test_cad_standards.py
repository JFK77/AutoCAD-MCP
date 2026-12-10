"""Tests for cad/standards.py (central layer/color/component rules).

Offline tests cover config loading/validation and the pure lookup API.
Integration tests (``scratch_doc`` fixture → marked ``cad_integration``)
verify layer creation and entity styling in a real AutoCAD scratch drawing.
"""
import json

import pytest

from cad.standards import (
    ACI_BY_LAYER,
    REQUIRED_CATEGORIES,
    ComponentStandard,
    StandardsValidationError,
    UnknownCategoryError,
    apply_standard_to_entity,
    ensure_layer_for_category,
    get_component_standard,
    get_standards,
    load_standards,
)

VALID_ENTRY = {
    "layer_name": "PT-TEST",
    "color_aci": 3,
    "linetype": "Continuous",
    "description": "test entry",
    "is_helper": False,
}


def write_config(tmp_path, categories):
    path = tmp_path / "cad_standards.json"
    path.write_text(json.dumps({"version": "test", "categories": categories}), encoding="utf-8")
    return path


def full_valid_categories():
    categories = {}
    for index, name in enumerate(sorted(REQUIRED_CATEGORIES), start=1):
        entry = dict(VALID_ENTRY)
        entry["layer_name"] = f"PT-TEST-{index}"
        entry["color_aci"] = index
        entry["is_helper"] = name == "helper_lines"
        categories[name] = entry
    return categories


# ---------------------------------------------------------------------------
# Offline: default configuration
# ---------------------------------------------------------------------------

def test_default_config_loads_and_contains_required_categories():
    standards = load_standards()
    assert REQUIRED_CATEGORIES <= set(standards)
    for standard in standards.values():
        assert isinstance(standard, ComponentStandard)
        assert standard.layer_name
        assert 1 <= standard.color_aci <= 255


def test_default_config_helper_flag():
    standards = load_standards()
    assert standards["helper_lines"].is_helper is True
    assert standards["foundations"].is_helper is False


def test_get_component_standard_returns_category():
    standard = get_component_standard("metal_parts")
    assert standard.category == "metal_parts"
    assert standard.layer_name == "PT-METAL"


def test_get_component_standard_unknown_category_fails_hard():
    with pytest.raises(UnknownCategoryError, match="no_such_category"):
        get_component_standard("no_such_category")


def test_get_standards_is_cached_and_reloadable():
    first = get_standards()
    assert get_standards() is first
    assert get_standards(reload=True) is not first


# ---------------------------------------------------------------------------
# Offline: validation failures
# ---------------------------------------------------------------------------

def test_missing_required_category_fails(tmp_path):
    categories = full_valid_categories()
    del categories["insulators"]
    with pytest.raises(StandardsValidationError, match="missing required categories: insulators"):
        load_standards(write_config(tmp_path, categories))


def test_missing_field_fails(tmp_path):
    categories = full_valid_categories()
    del categories["metal_parts"]["color_aci"]
    with pytest.raises(StandardsValidationError, match="missing required field.*color_aci"):
        load_standards(write_config(tmp_path, categories))


def test_unknown_field_fails(tmp_path):
    categories = full_valid_categories()
    categories["metal_parts"]["colour"] = 1  # typo must not pass silently
    with pytest.raises(StandardsValidationError, match="unknown field.*colour"):
        load_standards(write_config(tmp_path, categories))


@pytest.mark.parametrize("bad_aci", [0, 256, -1, "red", True, 1.5])
def test_color_aci_out_of_range_fails(tmp_path, bad_aci):
    categories = full_valid_categories()
    categories["metal_parts"]["color_aci"] = bad_aci
    with pytest.raises(StandardsValidationError, match="color_aci"):
        load_standards(write_config(tmp_path, categories))


@pytest.mark.parametrize("bad_rgb", [[1, 2], [0, 0, 300], "gray", [0, 0, "x"]])
def test_invalid_color_rgb_fails(tmp_path, bad_rgb):
    categories = full_valid_categories()
    categories["foundations"]["color_rgb"] = bad_rgb
    with pytest.raises(StandardsValidationError, match="color_rgb"):
        load_standards(write_config(tmp_path, categories))


def test_invalid_layer_name_fails(tmp_path):
    categories = full_valid_categories()
    categories["metal_parts"]["layer_name"] = "BAD/NAME"
    with pytest.raises(StandardsValidationError, match="layer_name"):
        load_standards(write_config(tmp_path, categories))


def test_duplicate_layer_names_fail(tmp_path):
    categories = full_valid_categories()
    categories["metal_parts"]["layer_name"] = "pt-dup"
    categories["insulators"]["layer_name"] = "PT-DUP"  # case-insensitive clash
    with pytest.raises(StandardsValidationError, match="duplicate layer"):
        load_standards(write_config(tmp_path, categories))


def test_all_problems_reported_at_once(tmp_path):
    categories = full_valid_categories()
    categories["metal_parts"]["color_aci"] = 999
    categories["insulators"]["is_helper"] = "yes"
    del categories["foundations"]
    with pytest.raises(StandardsValidationError) as excinfo:
        load_standards(write_config(tmp_path, categories))
    assert len(excinfo.value.problems) == 3


def test_missing_file_fails(tmp_path):
    with pytest.raises(StandardsValidationError, match="not found"):
        load_standards(tmp_path / "does_not_exist.json")


def test_invalid_json_fails(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StandardsValidationError, match="not valid JSON"):
        load_standards(path)


# ---------------------------------------------------------------------------
# Integration: real AutoCAD scratch drawing (requires --cad-integration)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("category", sorted(REQUIRED_CATEGORIES))
def test_ensure_layer_creates_layer_with_standard(scratch_doc, category):
    doc = scratch_doc.document
    standard = get_component_standard(category)
    ensure_layer_for_category(doc, category)
    layer = doc.Layers.Item(standard.layer_name)
    if standard.color_rgb is None:
        assert layer.Color == standard.color_aci
    else:
        # True color is applied best-effort; the ACI color is the fallback.
        true_color = layer.TrueColor
        rgb = (true_color.Red, true_color.Green, true_color.Blue)
        assert rgb == standard.color_rgb or layer.Color == standard.color_aci
    assert layer.Linetype.upper() == standard.linetype.upper()


def test_ensure_layer_is_idempotent_and_corrects_drift(scratch_doc):
    doc = scratch_doc.document
    standard = get_component_standard("support_structures")
    ensure_layer_for_category(doc, "support_structures")
    layer = doc.Layers.Item(standard.layer_name)
    layer.color = 7  # simulate manual drift
    ensure_layer_for_category(doc, "support_structures")
    assert doc.Layers.Item(standard.layer_name).Color == standard.color_aci


def test_apply_standard_to_entity_moves_entity_to_layer(scratch_doc):
    from autocad_mcp.cad.controller import CADController

    doc = scratch_doc.document
    ctrl = CADController(scratch_doc)
    oid = ctrl.draw_line((0, 0, 0), (100, 0, 0))
    entity = doc.ObjectIdToObject(oid)

    apply_standard_to_entity(doc, entity, "foundations")

    standard = get_component_standard("foundations")
    assert entity.Layer == standard.layer_name
    assert entity.Color == ACI_BY_LAYER
    assert entity.Linetype.upper() == "BYLAYER"


def test_helper_linetype_is_loaded(scratch_doc):
    doc = scratch_doc.document
    ensure_layer_for_category(doc, "helper_lines")
    standard = get_component_standard("helper_lines")
    loaded = {doc.Linetypes.Item(i).Name.upper() for i in range(doc.Linetypes.Count)}
    assert standard.linetype.upper() in loaded
