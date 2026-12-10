"""Loading, validating and applying the central CAD standards.

Single source of truth is ``config/cad_standards.json``. This module

- loads and validates the configuration (``load_standards``), failing hard on
  invalid or missing data instead of silently using wrong layers,
- resolves per-category drawing standards (``get_component_standard``),
- creates/verifies AutoCAD layers (``ensure_layer_for_category``), and
- applies a category standard to an entity (``apply_standard_to_entity``).

Only the ``ensure_layer_for_category`` / ``apply_standard_to_entity``
functions talk to AutoCAD (COM); everything else is pure Python so it can be
unit-tested without a running AutoCAD instance.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

#: Default location of the standards configuration (repo root /config).
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "cad_standards.json"

#: Categories that must always be defined (the config may add more).
REQUIRED_CATEGORIES = frozenset(
    {"metal_parts", "insulators", "foundations", "support_structures", "helper_lines"}
)

_ALLOWED_FIELDS = {"layer_name", "color_aci", "color_rgb", "linetype", "description", "is_helper"}
_REQUIRED_FIELDS = _ALLOWED_FIELDS - {"color_rgb"}

#: Characters AutoCAD does not allow in named objects such as layers.
_INVALID_LAYER_CHARS = set('<>/\\":;?*|=`,')

#: AutoCAD "color by layer" constant (acByLayer).
ACI_BY_LAYER = 256

#: Linetype definition file used to load missing linetypes.
LINETYPE_FILE = "acad.lin"


class StandardsError(RuntimeError):
    """Base error for everything related to CAD standards."""


class StandardsValidationError(StandardsError):
    """The standards configuration file is invalid; lists every problem found."""

    def __init__(self, problems: list[str], path: Path | None = None):
        self.problems = problems
        location = f" ({path})" if path else ""
        super().__init__(
            "Invalid cad_standards configuration%s:\n- %s" % (location, "\n- ".join(problems))
        )


class UnknownCategoryError(StandardsError):
    """A component category that is not defined in the configuration."""

    def __init__(self, category: str, known: list[str]):
        super().__init__(
            f"Unknown component category {category!r}. Known categories: {', '.join(sorted(known))}"
        )


@dataclass(frozen=True)
class ComponentStandard:
    """Validated drawing standard for one component category."""

    category: str
    layer_name: str
    color_aci: int
    color_rgb: tuple[int, int, int] | None
    linetype: str
    description: str
    is_helper: bool


def _validate_category(name: str, entry: object, problems: list[str]) -> ComponentStandard | None:
    prefix = f"categories.{name}"
    if not isinstance(entry, dict):
        problems.append(f"{prefix}: must be an object, got {type(entry).__name__}")
        return None

    unknown = set(entry) - _ALLOWED_FIELDS
    if unknown:
        problems.append(f"{prefix}: unknown field(s): {', '.join(sorted(unknown))}")
    missing = _REQUIRED_FIELDS - set(entry)
    if missing:
        problems.append(f"{prefix}: missing required field(s): {', '.join(sorted(missing))}")
    if unknown or missing:
        return None

    ok = True

    layer_name = entry["layer_name"]
    if not isinstance(layer_name, str) or not layer_name.strip():
        problems.append(f"{prefix}.layer_name: must be a non-empty string")
        ok = False
    else:
        bad_chars = set(layer_name) & _INVALID_LAYER_CHARS
        if bad_chars:
            problems.append(
                f"{prefix}.layer_name: contains characters not allowed in AutoCAD "
                f"layer names: {''.join(sorted(bad_chars))}"
            )
            ok = False

    color_aci = entry["color_aci"]
    if not isinstance(color_aci, int) or isinstance(color_aci, bool) or not 1 <= color_aci <= 255:
        problems.append(f"{prefix}.color_aci: must be an integer in range 1..255")
        ok = False

    color_rgb = entry.get("color_rgb")
    if color_rgb is not None:
        valid_rgb = (
            isinstance(color_rgb, (list, tuple))
            and len(color_rgb) == 3
            and all(isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in color_rgb)
        )
        if not valid_rgb:
            problems.append(f"{prefix}.color_rgb: must be a list of three integers in range 0..255")
            ok = False

    linetype = entry["linetype"]
    if not isinstance(linetype, str) or not linetype.strip():
        problems.append(f"{prefix}.linetype: must be a non-empty string")
        ok = False

    description = entry["description"]
    if not isinstance(description, str):
        problems.append(f"{prefix}.description: must be a string")
        ok = False

    is_helper = entry["is_helper"]
    if not isinstance(is_helper, bool):
        problems.append(f"{prefix}.is_helper: must be a boolean")
        ok = False

    if not ok:
        return None
    return ComponentStandard(
        category=name,
        layer_name=layer_name,
        color_aci=color_aci,
        color_rgb=tuple(color_rgb) if color_rgb is not None else None,
        linetype=linetype,
        description=description,
        is_helper=is_helper,
    )


def load_standards(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, ComponentStandard]:
    """Load and validate the standards configuration.

    Raises :class:`StandardsValidationError` listing *all* problems found,
    so a broken configuration never results in partially applied standards.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise StandardsValidationError([f"configuration file not found: {path}"], path) from None
    except json.JSONDecodeError as exc:
        raise StandardsValidationError([f"not valid JSON: {exc}"], path) from None

    problems: list[str] = []
    if not isinstance(raw, dict) or not isinstance(raw.get("categories"), dict):
        raise StandardsValidationError(["top level must be an object with a 'categories' object"], path)

    categories: dict[str, ComponentStandard] = {}
    for name, entry in raw["categories"].items():
        standard = _validate_category(name, entry, problems)
        if standard is not None:
            categories[name] = standard

    missing = REQUIRED_CATEGORIES - set(raw["categories"])
    if missing:
        problems.append(f"missing required categories: {', '.join(sorted(missing))}")

    layers_seen: dict[str, str] = {}
    for name, standard in categories.items():
        key = standard.layer_name.upper()
        if key in layers_seen:
            problems.append(
                f"categories.{name}.layer_name: duplicate layer {standard.layer_name!r} "
                f"(already used by {layers_seen[key]!r})"
            )
        else:
            layers_seen[key] = name

    if problems:
        raise StandardsValidationError(problems, path)
    return categories


_cache: dict[str, ComponentStandard] | None = None


def get_standards(reload: bool = False) -> dict[str, ComponentStandard]:
    """Return the validated standards from the default config (cached)."""
    global _cache
    if _cache is None or reload:
        _cache = load_standards()
    return _cache


def get_component_standard(category: str) -> ComponentStandard:
    """Return the drawing standard for ``category`` or fail hard."""
    standards = get_standards()
    try:
        return standards[category]
    except KeyError:
        raise UnknownCategoryError(category, list(standards)) from None


# --------------------------------------------------------------------------
# AutoCAD (COM) side — the only functions below that touch a live document.
# --------------------------------------------------------------------------

def _ensure_linetype(doc, linetype: str) -> None:
    """Make sure ``linetype`` is loaded in the document (from acad.lin)."""
    try:
        doc.Linetypes.Item(linetype)
        return
    except Exception:  # noqa: BLE001 - COM raises plain com_error
        pass
    try:
        doc.Linetypes.Load(linetype, LINETYPE_FILE)
    except Exception as exc:  # noqa: BLE001
        raise StandardsError(
            f"Linetype {linetype!r} is not loaded and could not be loaded from {LINETYPE_FILE!r}: {exc}"
        ) from exc


def _apply_true_color(doc, layer, rgb: tuple[int, int, int]) -> None:
    """Best effort: set the layer true color; ACI color stays as fallback."""
    app = doc.Application
    version = str(app.Version).split(".")[0]
    for prog_id in (f"AutoCAD.AcCmColor.{version}", "AutoCAD.AcCmColor"):
        try:
            color = app.GetInterfaceObject(prog_id)
            color.SetRGB(*rgb)
            layer.TrueColor = color
            return
        except Exception:  # noqa: BLE001
            continue
    # True color is cosmetic refinement; the validated ACI color already
    # applied below guarantees a deterministic, standard-conforming color.


def ensure_layer_for_category(doc, category: str):
    """Create (or verify/correct) the layer for ``category`` and return it.

    Idempotent: ``Layers.Add`` returns the existing layer if present; color
    and linetype are (re)applied so drifted layers are brought back in line.
    """
    standard = get_component_standard(category)
    _ensure_linetype(doc, standard.linetype)
    layer = doc.Layers.Add(standard.layer_name)
    layer.color = standard.color_aci
    layer.Linetype = standard.linetype
    if standard.color_rgb is not None:
        _apply_true_color(doc, layer, standard.color_rgb)
    return layer


def apply_standard_to_entity(doc, entity, category: str) -> None:
    """Move ``entity`` to the category layer and let the layer drive its style."""
    standard = get_component_standard(category)
    ensure_layer_for_category(doc, category)
    entity.Layer = standard.layer_name
    # ByLayer for color and linetype so the central layer standard governs.
    entity.color = ACI_BY_LAYER
    entity.Linetype = "ByLayer"
