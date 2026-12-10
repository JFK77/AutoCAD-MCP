"""primtech extensions: central CAD rules and safety patterns.

This package is intentionally separate from ``autocad_mcp.cad`` (the upstream
COM layer). It contains project-specific rules (layers/colors) and the
dry-run/undo guard, which use the upstream layer but do not modify it.
"""
