# README_DEV — Local Development Environment

Development setup for the **primtech MCP server**, based on
[codesknight/AutoCAD-MCP](https://github.com/codesknight/AutoCAD-MCP) (MIT license,
see [LICENSE](./LICENSE) — the upstream copyright notice is preserved).

## Prerequisites

- Windows with **AutoCAD** installed (the COM ProgID is read from
  [src/autocad_mcp/config.json](./src/autocad_mcp/config.json),
  currently `AutoCAD.Application.25.1` with fallbacks).
- **Python ≥ 3.11** (tested with 3.14).
- Git.

## Setup (venv)

```powershell
cd C:\prMCP_ACAD
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

> Alternatively with `uv`: `uv venv && uv pip install -e ".[dev]"`

## Verify the AutoCAD connection (Phase 1)

1. Start AutoCAD and open a (test) drawing.
2. Run the verification script (read-only, lists the layers of the active drawing):

```powershell
.\.venv\Scripts\python.exe scripts\verify_connection_layers.py
```

Optionally pass `--launch` to start AutoCAD automatically if no instance is running.

3. Integration test (skips cleanly when AutoCAD is not running):

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_connection.py -v -s --cad-integration
```

## Start the MCP server

- **stdio** (default, e.g. for Claude Desktop / MCP clients):

  ```powershell
  .\.venv\Scripts\python.exe -m autocad_mcp.server
  ```

- **Streamable HTTP** (port 8931, for the web client under `web/`):

  ```powershell
  .\.venv\Scripts\python.exe -m autocad_mcp.server --http
  ```

## Tests (without AutoCAD)

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Tests marked `cad_integration` require a running AutoCAD instance
and only run with `--cad-integration`.

## Project structure (primtech extensions)

```
├── config/
│   └── cad_standards.json   # Central layer/color/component rules (Phase 2)
├── cad/
│   ├── standards.py         # Load/validate/apply the standards (Phase 2)
│   └── transaction_guard.py # Dry-run & undo groups (Phase 3)
├── tools/
│   └── primtech_3d.py       # 3D creation & verification tools (Phase 4)
├── src/autocad_mcp/         # Upstream core (server.py → tools/ → cad/)
├── tests/
└── ProjectPlan/             # Project plan
```

**Architecture rule (adopted from upstream):** three layers —
`server.py` (MCP entry) → `tools/` (parameter validation) → `cad/`
(COM automation). No COM calls directly inside tool functions.
The primtech extensions (top-level `cad/`, `tools/`) follow the same
pattern and do not modify the upstream core.

## Branch model

- `main` — tracks `upstream/main` (codesknight/AutoCAD-MCP)
- `develop` — integration branch for primtech extensions
- `feat/cad-standards-config` — Phase 2
- `feat/dry-run-undo` — Phase 3
- `feat/pdf-3d-test` — Phase 4

## ⚠️ Safety notes

- The server connects to the **active drawing** of the running AutoCAD
  instance — this may be a real project drawing.
- Run writing tests only against a new/empty test drawing.
- From Phase 3 on: `dry_run=True` is the default; real changes only inside
  undo groups (revertible via `_UNDO`).
