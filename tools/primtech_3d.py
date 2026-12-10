"""3D-Erstellungs- und Prüf-Tools für primtech-Bauteile (Phase 4).

Geplant:
- ``create_3d_components_from_spec(spec, dry_run=True)``:
  erzeugt Grundkörper (box, cylinder, line/helper) mit Position, Maßen,
  Ausrichtung und Einheitencheck (mm/m).
- Nutzt zwingend ``cad.standards`` für Layer/Farbe/Linientyp je Kategorie
  (metal_parts, insulators, foundations, support_structures, helper_lines)
  und ``cad.transaction_guard`` für Dry-Run & Undo-Gruppen.
"""
