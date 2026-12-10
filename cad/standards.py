"""Loading, validating and applying the central CAD standards.

Phase 2 implements here:
- ``load_standards()``: loads and validates ``config/cad_standards.json``.
- ``get_component_standard(category)``: returns layer/color/linetype for a category.
- ``ensure_layer_for_category(doc, category)``: creates the layer or verifies color & linetype.
- ``apply_standard_to_entity(doc, entity, category)``: assigns the properties.

Invalid or unknown categories must fail hard instead of silently
using wrong layers.
"""
