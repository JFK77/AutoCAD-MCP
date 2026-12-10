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

- **primtech server** (upstream tools + primtech 3D tools — use this one):

  ```powershell
  .\.venv\Scripts\python.exe primtech_server.py           # stdio
  .\.venv\Scripts\python.exe primtech_server.py --http    # streamable HTTP, port 8931
  ```

- **Upstream server only** (without primtech extensions):

  ```powershell
  .\.venv\Scripts\python.exe -m autocad_mcp.server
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
│   ├── transaction_guard.py # Dry-run & undo groups (Phase 3)
│   └── solids.py            # 3D primitives (COM layer, Phase 4)
├── tools/
│   └── primtech_3d.py       # 3D creation tool + PDF workflow guide (Phase 4)
├── primtech_server.py       # MCP entry: upstream tools + primtech tools
├── examples/
│   ├── pdf/                 # Put example input PDFs here
│   └── specs/               # Example component specs (derived from PDFs)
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

## PDF → 3D workflow (Phase 4)

1. Put your input PDF in `examples/pdf/` (e.g. `examples/pdf/my-spec.pdf`).
2. Open/attach the PDF in the MCP client (chat agent) — the client extracts
   text/images and derives a structured component spec
   (see `examples/specs/substation_bay_example.json`).
3. The client calls `create_3d_components_from_spec` with `dry_run=true`
   (plan preview: layers, colors, converted units, warnings).
4. After review, the same call with `dry_run=false` creates the geometry —
   all inside one undo group (a single UNDO reverts the whole batch).

The `get_pdf_to_spec_guide` tool returns these instructions to any client.

## ⚠️ Safety notes

- The server connects to the **active drawing** of the running AutoCAD
  instance — this may be a real project drawing.
- Run writing tests only against a new/empty test drawing.
- From Phase 3 on: `dry_run=True` is the default; real changes only inside
  undo groups (revertible via `_UNDO`).
