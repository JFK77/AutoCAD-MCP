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

## AutoCAD palette

The **Primtech Symbol Modeller AI** palette is an AutoCAD 2026 .NET plugin.
Install the project's web dependencies and build the plugin with a .NET 8 SDK
or later and the AutoCAD managed assemblies:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[web]"
.\scripts\install-palette.ps1 -AutoCADDir "C:\Program Files\Autodesk\AutoCAD 2026"
```

The installer configures CAD-MCP at `C:\prMCP\CAD-MCP` by default on this
machine; use `-CadMcpDir "C:\path\to\CAD-MCP"` for a different checkout.
That checkout needs its own `.venv` and dependencies installed separately.

In AutoCAD, use **APPLOAD** to load the `PrimtechPalette.lsp` path printed by
the installer. Follow AutoCAD's trusted-path and security prompts. Run
`PRIMTECH_PALETTE` to reopen the palette. The loader does not start the
experimental HTTP bridge. If an older AutoCADBridge DLL is already loaded,
save your work and use a fresh AutoCAD session before loading this version;
AutoCAD cannot replace an already-loaded assembly in place.

The palette title and an always-visible **Loaded palette: v...** banner show
the version embedded in the loaded assembly, including its UTC build timestamp.
The installer prints **Installed palette: v...** and the DLL path. These
identifiers must match; reinstalling does not replace code already loaded by
AutoCAD. Hover over the banner to see the loaded DLL path. Every build gets a
new timestamp, so an older DLL can be distinguished even before committing.

The right-hand **Chat** and **Settings** tabs switch between the conversation
and provider settings. Check the reference files to include with the next
message; **Remove selected** removes checked files. Files not checked stay in
the list, and submitted files are removed after the server accepts the turn.
Use **Show/Hide** in Settings to reveal or conceal the session-only API key.

### Choosing the MCP server

In **Settings > MCP server**, choose the default **Primtech MCP** or
**CAD-MCP (daobataotie)**. The choice is independent of the AI provider.
Start a new chat after changing it: approvals and tool calls remain bound to
the server selected when the chat started.

CAD-MCP is a separate third-party project and must be installed independently.
Follow its [installation instructions](https://github.com/daobataotie/CAD-MCP).
The palette starts the wrapper automatically. To start it manually instead:

```powershell
C:\prMCP\CAD-MCP\.venv\Scripts\python.exe C:\prMCP_ACAD\scripts\run_cad_mcp.py --cad-mcp-dir C:\prMCP\CAD-MCP --transport streamable-http --host 127.0.0.1 --port 8932
```

Stop an old CAD-MCP server before starting the wrapper on the same port.
The wrapper registers `connect_existing_cad_drawing`, `get_primtech_layer_standards` and
`apply_primtech_layers` without modifying the CAD-MCP checkout. The latter
accepts explicitly categorized model-space entity handles, previews by default,
and requires the preview's document path for execution. It uses the same
central standards and ByLayer styling as Primtech. If the execution omits or
mismatches that path, the tool reports that no layers were changed and requests
a fresh preview; failures during a write still require inspection and must not
be automatically retried. Layer preflight waits up to about ten seconds for
AutoCAD to become idle and retries only rejected read-only checks. If AutoCAD
stays busy, finish any active command or close modal dialogs before trying again.
Busy errors during writes still have an uncertain outcome. The selected CAD-MCP
drawing must also be active.
A layer correction can affect other entities already on
that layer; review the preview. Commands such as `send_command` can still
bypass the standards: verify the tool result rather than assuming compliance.
Existing entities are not automatically changed. After a server restart,
`connect_existing_cad_drawing` attaches to a running CAD instance without
starting CAD or creating a drawing; confirm its reported document before editing.

The palette connects to `http://127.0.0.1:8932/mcp`. CAD-MCP has its own tool
set and may not support Primtech's 3D-solid creation, previews, or verification.
MCP tool-returned images, including CAD-MCP screenshots, are sent to the
selected model under the chat's CAD-tool approval. Screenshots can contain
the CAD window and its contents. Visual checking requires a vision-capable
model and does not prove exact dimensions or solid entity types.
The model receives a screenshot only when it actually calls the screenshot tool;
screenshots from a different chat are not automatically available.
For Primtech MCP, `capture_current_view_image` returns an image to the model;
the existing `export_current_view` tool still returns a file path for compatibility.
Capture temporarily changes plot settings and verifies restoration; a capture
failure with uncertain restoration stops the chat for inspection.
After the tool-iteration limit, the model gets one final response with the
last tool results and no further tools; additional tool requests are not run.

The chat displays tool and image-transfer diagnostics without tool arguments,
image contents or API keys. For direct providers, a model response confirms
the image was included in a successful request, not that it was interpreted.
For Copilot, attachment to the tool result alone does not confirm model receipt.
Explicit failures from a small allowlist of known read-only tools are returned
to the model as failures, without automatic replay; unknown or potentially
mutating tool failures still stop the chat and require drawing inspection.
CAD-MCP can change the active CAD drawing; use a blank drawing, check which CAD
instance it connects to, and approve tools only after reviewing the warning.
Use a CAD-MCP version that supports Streamable HTTP and configure its CAD
ProgID as described by that project.

Opening the palette automatically starts or verifies Primtech MCP on 8931,
CAD-MCP on 8932 and the palette backend on 8000. Startup status and errors
appear in the chat; **Settings > Retry local services** retries the check.
Settings also shows the selected MCP server's status and provides Start, Stop
and Refresh buttons; Refresh checks the current state. Stop is available only for processes started and tracked
by the palette; an existing external or previously untracked server must be
stopped separately. Stop only when no clients are modelling: stopping a server
can interrupt their work. Reopening the palette starts both servers again.
After a server restart, tool discovery reconnects; drawing writes are never
automatically replayed.
Existing services are reused only if they expose the expected API/tools;
an incompatible listener is reported and never stopped or replaced. The
palette does not download dependencies or start AutoCAD. Services it starts
remain running after AutoCAD closes so other clients are not interrupted.
Startup logs are in `%LOCALAPPDATA%\Primtech\SymbolModeller\logs`.

Alternatively, start the original Primtech-only launcher from the project root:

```powershell
.\scripts\start-palette-services.ps1
```

Wait for **Palette services ready**, then leave the launcher running. It starts
both services, verifies the palette API and MCP tool discovery without touching
a drawing or calling an AI model, and prints the log directory. Ctrl+C stops
only the processes it created. If a port is already occupied it refuses to
start another copy rather than stopping someone else's process. Use
`-PythonPath` to select a Python environment other than the project's `.venv`.

Alternatively, start these two services separately:

```powershell
.\.venv\Scripts\python.exe primtech_server.py --http
.\.venv\Scripts\python.exe -m uvicorn web.backend.app:app --host 127.0.0.1 --port 8000
```

**Connection refused at 127.0.0.1:8000** means the web backend is not
listening. Check the palette startup message and logs, then retry local
services. No model request or drawing write occurs during readiness checks.

Use the settings button to choose Claude, OpenAI, Kimi, GitHub Copilot or an OpenAI-compatible
endpoint and enter a model and API key. Model suggestions are editable;
availability depends on your provider. Compatible endpoints can include
locally hosted models. Microsoft Copilot and Gemini are not integrated in
this version. API keys are held in memory for the session, not saved by the
palette. Start a new chat when changing provider, model or endpoint.

Settings show explicit labels and help for **AI provider**, **Model name**,
**API base URL**, and **API key**. The base URL is enabled only for compatible
endpoints; for Ollama it is typically `http://localhost:11434/v1`. Enter the
exact installed local model name, and leave the key empty if that server does
not require authentication. Cloud providers require their own API credentials.
The settings area scrolls when the palette is too short to show all fields.
Switching providers clears the API-key field so a key is not accidentally sent
to another provider.

### Kimi

Select **Kimi (Moonshot AI)** and paste your Kimi API Platform key into
**API key**. The default model is `kimi-k3.1-pro`; the model name is editable
and account availability and billing depend on Kimi. The palette uses the
official `https://api.moonshot.ai/v1` endpoint automatically. Kimi is a cloud
service: submitted messages and references are sent to it. See the
[Kimi API quickstart](https://platform.kimi.ai/docs/get-your-api-key).

During a request the transcript shows the current phase and elapsed time.
GitHub Copilot and OpenAI-compatible models show streamed response text when
available. Copilot reasoning activity is indicated without displaying private
reasoning; not every model streams text. During a tool call, the palette shows
the tool and how long it has been running; this does not imply it has completed.
When an OpenAI-compatible provider supplies output usage, the palette can show
average tokens per second including waiting time. A running timer does not
guarantee that the provider or AutoCAD is responding. CAD tools require
explicit chat-level approval.

The first proposed CAD tool displays an approval dialog for the entire chat.
Approving it allows subsequent tools to run without individual prompts, including
tools that modify, delete or save data, and screenshots sent to the configured
AI provider. Review the first call and approve only
trusted requests and references. The COM server can target a different active
AutoCAD instance or drawing. A new chat revokes approval; approval cannot be
revoked while a request is executing. A separate confirmation is required before
reference documents are sent to the configured provider. Tool errors stop the
chat; inspect the drawing before retrying an uncertain write.

### GitHub Copilot

GitHub Copilot is separate from Microsoft 365 Copilot. It requires a GitHub
Copilot plan with CLI access (and the applicable organizational policy);
model use may consume plan quota or incur charges.

1. Install the optional SDK and its matching runtime:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[web,copilot]"
   .\.venv\Scripts\python.exe -m copilot download-runtime
   ```

2. Install [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli)
   and sign in with `copilot login` (browser flow). If `copilot` is not on
   PATH, use the installed executable directly:
   `& "$env:LOCALAPPDATA\GitHubCopilotCLI\copilot.exe" login`. VS Code
   sign-in does not authenticate the SDK. A chat without this sign-in fails
   with "not signed in" before any model request.
3. In the palette, choose **GitHub Copilot**. The palette shows the sign-in
   status and, once signed in, fills the Model list from your account
   (use **Check Copilot sign-in / refresh models** after logging in). Leave
   the API key and base URL unused. `auto` is the default; a model's display
   name or ID is accepted, and an unavailable model is rejected with the
   list of valid IDs. Use a vision-capable model for PDFs and images.

The SDK uses the credentials saved by `copilot login` (Windows credential
store). Each session exposes only the palette's registered MCP tools, which
follow the chat-level palette approval described above. The SDK's isolated "empty" mode is not used
because it disables credential-store lookup. The SDK can save prompts, references and results under
`%USERPROFILE%\.copilot` while a session is active. New chat and a graceful
backend shutdown request deletion of the SDK session, but crashes or forced
termination (including the launcher's process cleanup) can leave local session
files. Review your GitHub Copilot data and organization policies before sending
documents.

**Microsoft Copilot (not connected)** remains disabled. Do not enter a Microsoft
password or Copilot subscription details in the API-key field. Microsoft
Copilot, Microsoft 365 Copilot and GitHub Copilot are distinct products:
[Microsoft 365 Copilot Chat API](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/ai-services/chat/overview)
requires a Microsoft 365 Copilot add-on license and has text/action limitations;
the [GitHub Copilot SDK](https://github.com/microsoft/copilot-sdk) is a separate
integration path.

Select up to five PDFs, DWGs, PNG/JPEG images or UTF-8 text/CSV/Markdown/JSON
files per message. Files are limited to 8 MiB each; PDFs to ten pages and
rendered images to 20 MiB in total. PDF text and page images are sent to the
configured model. You can describe your request in the message box, or send
selected files without a message to ask the model to review them and request
any missing details. DWGs are read into a separate AutoCAD database without
opening or switching editor documents; up to 500 model-space entities are
summarized. This is not a full visual render or a complete representation of
a larger drawing or nested blocks. Each file submission
requires confirmation because extracted content leaves the machine when a
cloud model is selected. Respect the provider's confidentiality and license
requirements. PyMuPDF is distributed under AGPL or a commercial license;
review its license before distributing this application. For Claude and OpenAI,
conversation history including reference content is held in backend memory.
For GitHub Copilot, see the local SDK session-storage note above.

The model asks follow-up questions in chat when a modelling decision is needed,
including which product variants to create. The first proposed MCP tool call is
shown with its arguments for chat-level approval. Tools that require MCP-native elicitation (including
vendor search and the dedicated variant-selection tool) are not available in
this palette; variant selection is handled in chat instead. The palette uses
the current MCP schema to reject malformed variant-block proposals before
dispatch and returns the validation details to the model for correction.
The corrected proposal follows the same chat-level approval. This does not automatically
retry failed writes or replace review of model dimensions and dry-run results.
Restart both local services after changing the MCP tool schema. The palette uses
the existing COM backend: **the
COM-connected active drawing can differ from the drawing shown in the
palette**, especially with multiple AutoCAD instances. Use a blank test
drawing and verify the target; this version does not enforce instance binding.
If a request fails after dispatch, its outcome may be unknown: inspect the
drawing before retrying. The web service is unauthenticated and is intended
only for a trusted, single-user local machine.

If AutoCAD rejects `query_entities` with a COM busy error, the COM backend
retries this read-only query up to 20 times with 0.5-second pauses, rechecking
the bound document on every attempt. Other COM errors and drawing writes are
not retried by this mechanism. If AutoCAD remains busy, close any modal dialog
or finish the active command, inspect the drawing, and start a new palette chat.

An `EndUndoMark` error can occur after geometry has already been created. Do
not repeat creation blindly. The undo guard resolves methods using authoritative
COM method IDs and reports separately whether model execution or undo closure
failed. If closure fails, a single-step rollback cannot be guaranteed; inspect
the drawing and undo history first.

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
