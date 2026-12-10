"""Laden, Validieren und Anwenden der zentralen CAD-Standards.

Phase 2 implementiert hier:
- ``load_standards()``: lädt und validiert ``config/cad_standards.json``.
- ``get_component_standard(category)``: liefert Layer/Farbe/Linientyp einer Kategorie.
- ``ensure_layer_for_category(doc, category)``: legt Layer an bzw. prüft Farbe & Linientyp.
- ``apply_standard_to_entity(doc, entity, category)``: weist Eigenschaften zu.

Ungültige oder unbekannte Kategorien müssen hart fehlschlagen,
statt stillschweigend falsche Layer zu verwenden.
"""
