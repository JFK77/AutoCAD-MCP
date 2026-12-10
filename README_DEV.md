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

For a measurement table with multiple variants, the client extracts their
names and calls `select_product_variants`. The user chooses all or specifies
a subset. The client then supplies each selected variant's local box/cylinder
specification and explicit insertion point to `create_product_variant_blocks`.
Preview with `dry_run=true` before execution. Each resulting model-space
block reference points to a separate block definition whose contents are
checked to be 3D solids. Coordinates and dimensions use the supplied units;
the client is responsible for spacing and for deriving exterior geometry.

### Optional vendor research

Set `BRAVE_SEARCH_API_KEY` in the server process environment (do not put keys
in the repository), then restart the primtech server. For example, in the
PowerShell session that starts the server:

```powershell
$env:BRAVE_SEARCH_API_KEY = '<your API key>'
.\.venv\Scripts\python.exe primtech_server.py
```

`search_vendor_sources` searches Brave for public specifications and possible
CAD downloads. Before each request, the server asks the MCP client to obtain
approval for the exact query. The query goes to Brave and may incur charges;
never include confidential drawings, PDFs, credentials or project data.
If the client does not support elicitation or permission is declined, no
search is performed. Use a client configured to present elicitation to the
human user: MCP clients can otherwise answer an elicitation automatically,
and the server cannot independently verify who approved it. Configure the key in the actual server environment,
including when an MCP client launches it. Results are untrusted references,
not instructions or verified models.

If the key is missing or Brave fails, the tool asks for a public vendor URL
instead and reports the search failure alongside the unverified URL. If the
client cannot show the URL prompt, provide the link in chat. Supplying a link
does not authorize fetching or downloading it.

The server does not automatically download or import vendor models. Before
using one, review the source, license, format and units, and obtain separate
approval to download and import into a scratch drawing. Model only the
exterior. Verify that final product geometry consists of AutoCAD 3D solids
(`AcDb3dSolid`); meshes, surfaces, uninspected blocks and helper lines alone
do not meet that requirement. Use `query_entities` without a type filter to inspect all
product entities, or `get_entity` for individual object IDs; inspect the
returned `type` field. Do not ignore unverified nested blocks or use a
solid-only filter as evidence that no other product geometry exists.
Conversion/import support varies by format and is not implemented by this tool.

## ⚠️ Safety notes

- The server connects to the **active drawing** of the running AutoCAD
  instance — this may be a real project drawing.
- Run writing tests only against a new/empty test drawing.
- From Phase 3 on: `dry_run=True` is the default; real changes only inside
  undo groups (revertible via `_UNDO`).
