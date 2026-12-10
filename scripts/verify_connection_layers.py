"""Phase-1-Verifikation: COM-Verbindung zu AutoCAD prüfen und Layer auflisten.

Nur lesend — es werden keine Objekte erzeugt und keine Layer geändert.

Verwendung:
    python scripts/verify_connection_layers.py [--launch]

    --launch  Startet AutoCAD, falls keine laufende Instanz gefunden wird
              (Standard: nur an laufende Instanz anhängen).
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
                        help="AutoCAD starten, falls keine Instanz läuft")
    args = parser.parse_args()

    conn = CADConnection()
    try:
        conn.connect(allow_launch=args.launch)
    except CADConnectionError as exc:
        print(f"FEHLER: Keine Verbindung zu AutoCAD: {exc}")
        print("Hinweis: AutoCAD mit einer Testzeichnung öffnen oder --launch verwenden.")
        return 1

    print(f"Verbunden: {conn.is_connected()} (ProgID-Konfiguration: {conn.config.prog_id})")

    if conn.document is None:
        print("FEHLER: AutoCAD läuft, aber es ist keine Zeichnung geöffnet.")
        print("Hinweis: Eine (Test-)Zeichnung in AutoCAD öffnen und erneut ausführen.")
        return 1

    print(f"Aktive Zeichnung: {conn.document.Name}")
    layers = CADQuery(conn).list_layers()
    print(f"Layer ({len(layers)}):")
    for name in layers:
        print(f"  - {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
