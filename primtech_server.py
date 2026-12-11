"""primtech MCP server: all upstream autocad-mcp tools plus primtech 3D tools.

The upstream ``autocad_mcp.server`` stays untouched (its tool contract is
pinned by tests); this entry point reuses its FastMCP instance and adds the
primtech extensions on top.

Run from the repository root:
    python primtech_server.py            # stdio transport
    python primtech_server.py --http     # streamable HTTP on port 8931
"""
from autocad_mcp.server import mcp

from tools import primtech_3d, variant_tools, vendor_search, visual_tools

primtech_3d.register(mcp)
vendor_search.register(mcp)
variant_tools.register(mcp)
visual_tools.register(mcp)

if __name__ == "__main__":
    import sys

    if "--http" in sys.argv:
        mcp.run(transport="streamable-http")
    else:
        mcp.run()
