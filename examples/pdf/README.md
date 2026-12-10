# Example PDFs for the PDF → 3D workflow

Put your input PDFs (sketches, datasheets, specifications) in this folder,
e.g. `examples/pdf/my-spec.pdf`.

The PDF is **not** read by the MCP server. The workflow is:

1. Attach/open the PDF in the MCP client (chat agent). The client extracts
   the text and, for drawings, the page images.
2. Together with your instructions, the client derives a structured
   component spec (see `../specs/substation_bay_example.json`).
3. The client calls the `create_3d_components_from_spec` tool with
   `dry_run=true` first (plan preview) and, after your confirmation,
   with `dry_run=false` (creates the geometry in one undo group).

The `get_pdf_to_spec_guide` tool returns these instructions to the client.
