"""Start an existing CAD-MCP checkout with the Primtech layer tools registered."""
import argparse
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tools.cad_mcp_standards import register


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--cad-mcp-dir", required=True)
    args, upstream_args = parser.parse_known_args()
    server_path = Path(args.cad_mcp_dir).resolve() / "src" / "server.py"
    if not server_path.is_file():
        raise FileNotFoundError(f"CAD-MCP server not found: {server_path}")
    spec = importlib.util.spec_from_file_location("external_cad_mcp_server", server_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load CAD-MCP server: {server_path}")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    register(server.mcp, server.cad_service.controller, server.config.get("cad", {}))
    sys.argv = [str(server_path), *upstream_args]
    server.main()


if __name__ == "__main__":
    main()
