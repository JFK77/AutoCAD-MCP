"""Image-returning Primtech extension; the upstream path tool stays unchanged."""
import base64
import json
import tempfile
from pathlib import Path

from mcp.types import CallToolResult, ImageContent, TextContent

from autocad_mcp.cad.capture import CADCaptureError
from autocad_mcp.state import get_controller

MAX_IMAGE_BYTES = 8 * 1024 * 1024


def register(mcp):
    @mcp.tool()
    def capture_current_view_image() -> CallToolResult:
        """Capture the current model layout as a PNG image for visual inspection.

        Capture temporarily changes plot settings and verifies their restoration.
        It does not prove dimensions or entity types.
        """
        try:
            with tempfile.TemporaryDirectory(prefix="primtech_capture_") as directory:
                path = Path(directory) / "view.png"
                get_controller().export_current_view(str(path))
                with path.open("rb") as image_file:
                    image = image_file.read(MAX_IMAGE_BYTES + 1)
                if not image or len(image) > MAX_IMAGE_BYTES:
                    raise ValueError("Captured image is empty or exceeds 8 MiB.")
                return CallToolResult(content=[
                    TextContent(type="text", text="Current model layout captured as PNG."),
                    ImageContent(type="image", mimeType="image/png",
                                 data=base64.b64encode(image).decode("ascii")),
                ])
        except CADCaptureError as exc:
            return CallToolResult(isError=True, structuredContent=exc.evidence,
                                  content=[TextContent(type="text", text=json.dumps(exc.evidence, ensure_ascii=False))])
