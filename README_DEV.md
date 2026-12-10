# README_DEV — Lokale Entwicklungsumgebung

Entwicklungs-Setup für den **primtech MCP-Server** auf Basis von
[codesknight/AutoCAD-MCP](https://github.com/codesknight/AutoCAD-MCP) (MIT-Lizenz,
siehe [LICENSE](./LICENSE) — Copyright-Hinweis des Upstream-Projekts bleibt erhalten).

## Voraussetzungen

- Windows mit installiertem **AutoCAD** (COM-ProgID wird aus
  [src/autocad_mcp/config.json](./src/autocad_mcp/config.json) gelesen,
  aktuell `AutoCAD.Application.25.1` mit Fallbacks).
- **Python ≥ 3.11** (getestet mit 3.14).
- Git.

## Setup (venv)

```powershell
cd C:\prMCP_ACAD
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

> Alternativ mit `uv`: `uv venv && uv pip install -e ".[dev]"`

## Verbindung zu AutoCAD verifizieren (Phase 1)

1. AutoCAD starten und eine (Test-)Zeichnung öffnen.
2. Verifikationsskript ausführen (nur lesend, listet Layer der aktiven Zeichnung):

```powershell
.\.venv\Scripts\python.exe scripts\verify_connection_layers.py
```

Optional `--launch`, um AutoCAD automatisch zu starten, falls keine Instanz läuft.

3. Integrationstest (überspringt sauber, wenn AutoCAD nicht läuft):

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_connection.py -v -s --cad-integration
```

## MCP-Server starten

- **stdio** (Standard, z. B. für Claude Desktop / MCP-Clients):

  ```powershell
  .\.venv\Scripts\python.exe -m autocad_mcp.server
  ```

- **Streamable HTTP** (Port 8931, für den Web-Client unter `web/`):

  ```powershell
  .\.venv\Scripts\python.exe -m autocad_mcp.server --http
  ```

## Tests (ohne AutoCAD)

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Tests mit Marker `cad_integration` benötigen eine laufende AutoCAD-Instanz
und werden nur mit `--cad-integration` ausgeführt.

## Projektstruktur (primtech-Erweiterungen)

```
├── config/
│   └── cad_standards.json   # Zentrale Layer-/Farb-/Bauteil-Regeln (Phase 2)
├── cad/
│   ├── standards.py         # Laden/Validieren/Anwenden der Standards (Phase 2)
│   └── transaction_guard.py # Dry-Run & Undo-Gruppen (Phase 3)
├── tools/
│   └── primtech_3d.py       # 3D-Erstellungs- & Prüf-Tools (Phase 4)
├── src/autocad_mcp/         # Upstream-Kern (server.py → tools/ → cad/)
├── tests/
└── ProjectPlan/             # Projektplan
```

**Architekturregel (aus Upstream übernommen):** Drei Schichten —
`server.py` (MCP-Einstieg) → `tools/` (Parameter-Validierung) → `cad/`
(COM-Automatisierung). Keine COM-Aufrufe direkt in Tool-Funktionen.
Die primtech-Erweiterungen (`cad/`, `tools/` auf Top-Level) folgen demselben
Muster und verändern den Upstream-Kern nicht.

## Branch-Modell

- `main` — folgt `upstream/main` (codesknight/AutoCAD-MCP)
- `develop` — Integrationsbranch für primtech-Erweiterungen
- `feat/cad-standards-config` — Phase 2
- `feat/dry-run-undo` — Phase 3
- `feat/pdf-3d-test` — Phase 4

## ⚠️ Sicherheitshinweise

- Der Server verbindet sich mit der **aktiven Zeichnung** der laufenden
  AutoCAD-Instanz — das kann eine echte Projektzeichnung sein.
- Schreibende Tests nur gegen eine neue/leere Testzeichnung ausführen.
- Ab Phase 3 gilt: `dry_run=True` als Default, echte Änderungen nur in
  Undo-Gruppen (per `_UNDO` rückgängig machbar).
