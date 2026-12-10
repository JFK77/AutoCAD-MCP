"""3D creation and verification tools for primtech components (Phase 4).

Planned:
- ``create_3d_components_from_spec(spec, dry_run=True)``:
  creates primitives (box, cylinder, line/helper) with position, dimensions,
  orientation and unit check (mm/m).
- Must use ``cad.standards`` for layer/color/linetype per category
  (metal_parts, insulators, foundations, support_structures, helper_lines)
  and ``cad.transaction_guard`` for dry-run & undo groups.
"""
