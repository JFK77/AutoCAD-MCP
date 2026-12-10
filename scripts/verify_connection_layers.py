"""Phase 1 verification: check the COM connection to AutoCAD and list layers.

Read-only — no objects are created and no layers are modified.

Usage:
    python scripts/verify_connection_layers.py [--launch]

    --launch  Start AutoCAD if no running instance is found
              (default: only attach to a running instance).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from autocad_mcp.cad.connection import CADConnection, CADConnectionError  # noqa: E402
from autocad_mcp.cad.query import CADQuery  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launch", action="store_true",
                        help="start AutoCAD if no instance is running")
    args = parser.parse_args()

    conn = CADConnection()
    try:
        conn.connect(allow_launch=args.launch)
    except CADConnectionError as exc:
        print(f"ERROR: Could not connect to AutoCAD: {exc}")
        print("Hint: open AutoCAD with a test drawing, or pass --launch.")
        return 1

    print(f"Connected: {conn.is_connected()} (configured ProgID: {conn.config.prog_id})")

    if conn.document is None:
        print("ERROR: AutoCAD is running, but no drawing is open.")
        print("Hint: open a (test) drawing in AutoCAD and run again.")
        return 1

    print(f"Active drawing: {conn.document.Name}")
    layers = CADQuery(conn).list_layers()
    print(f"Layers ({len(layers)}):")
    for name in layers:
        print(f"  - {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
