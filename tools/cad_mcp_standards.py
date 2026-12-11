"""Register Primtech layer tools on an existing CAD-MCP server."""
from __future__ import annotations

from mcp.types import ToolAnnotations

from cad.cad_mcp_standards import (
    CadBusyBeforeWriteError, PreviewRequiredError, apply_layers, connect_existing_drawing, standards_catalog,
)


def register(server, controller, cad_config):
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def get_primtech_layer_standards() -> list[dict]:
        """List the configured Primtech categories and layer/color/linetype rules."""
        return standards_catalog()

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def connect_existing_cad_drawing() -> dict:
        """Attach to an already-running CAD instance and report its active drawing.

        Does not launch CAD or create a drawing. Check the returned document before editing.
        """
        return await controller.executor.run(lambda: connect_existing_drawing(controller, cad_config))

    @server.tool()
    async def apply_primtech_layers(assignments: list[dict], dry_run: bool = True,
                                    expected_document: str | None = None) -> dict:
        """Preview or apply category standards to model-space handles.

        Each assignment has exactly 'handle' and 'category'. Preview first; execute
        only with dry_run=false and expected_document copied from the preview.
        Target layers may already be used by other entities and will be corrected.
        """
        def execute():
            try:
                return apply_layers(controller, assignments, expected_document, dry_run)
            except PreviewRequiredError as exc:
                return {
                    "success": False,
                    "executed": False,
                    "error_code": "PREVIEW_REQUIRED",
                    "error": str(exc),
                    "hint": "No layers were changed. Call this tool with dry_run=true, then execute with "
                            "dry_run=false and expected_document copied exactly from the new preview.",
                }
            except CadBusyBeforeWriteError as exc:
                return {
                    "success": False,
                    "executed": False,
                    "error_code": "CAD_BUSY_BEFORE_WRITE",
                    "error": str(exc),
                    "hint": "Finish the active AutoCAD command or close any modal dialog before trying again. "
                            "Do not automatically retry after this timeout.",
                }
            except Exception as exc:
                # CAD-MCP's executor retries COM exceptions at the whole-operation level.
                raise RuntimeError(f"Layer operation failed: {exc}. Inspect the drawing before retrying.") from exc

        return await controller.executor.run(execute)
