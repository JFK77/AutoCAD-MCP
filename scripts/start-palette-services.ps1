param(
    [string]$PythonPath = '',
    [string]$LogDirectory = (Join-Path $env:LOCALAPPDATA 'Primtech\SymbolModeller\logs')
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
if (-not $PythonPath) { $PythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe' }
$PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
foreach ($port in @(8000, 8931)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Leave the existing service untouched; check its terminal before starting another copy."
    }
}
& $PythonPath -c 'import uvicorn, fastapi, anthropic, openai, pymupdf, mcp'
if ($LASTEXITCODE -ne 0) {
    throw 'Missing palette dependencies. Install them with: .\.venv\Scripts\python.exe -m pip install -e ".[web]"'
}

New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null
$run = Get-Date -Format 'yyyyMMdd-HHmmss-ffff'
$children = @()
try {
    foreach ($service in @(
        @{ Name = 'mcp'; Arguments = 'primtech_server.py --http'; Port = 8931 },
        @{ Name = 'web'; Arguments = '-m uvicorn web.backend.app:app --host 127.0.0.1 --port 8000'; Port = 8000 }
    )) {
        $stdout = Join-Path $LogDirectory "$run-$($service.Name).out.log"
        $stderr = Join-Path $LogDirectory "$run-$($service.Name).err.log"
        $process = Start-Process -FilePath $PythonPath -ArgumentList $service.Arguments `
            -WorkingDirectory $projectRoot -NoNewWindow -PassThru `
            -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        $children += $process
        $deadline = (Get-Date).AddSeconds(45)
        do {
            $process.Refresh()
            if ($process.HasExited) {
                throw "$($service.Name) exited during startup. Inspect $stderr"
            }
            $listener = Get-NetTCPConnection -LocalPort $service.Port -State Listen -ErrorAction SilentlyContinue
            if ($listener) { break }
            Start-Sleep -Milliseconds 250
        } while ((Get-Date) -lt $deadline)
        if (-not $listener) { throw "$($service.Name) did not start within 45 seconds. Inspect $stderr" }
    }

    $schema = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 10
    if (-not $schema.paths.'/api/palette/turn' -or -not $schema.paths.'/api/palette/decision') {
        throw 'Port 8000 is not serving the expected Primtech palette API.'
    }
    Push-Location $projectRoot
    try {
        @'
import asyncio
from web.backend import palette_mcp
async def check():
    try:
        tools = await asyncio.wait_for(palette_mcp.list_tools(), timeout=20)
        names = {tool.name for tool in tools}
        required = {"create_3d_components_from_spec", "create_product_variant_blocks"}
        if not required <= names:
            raise RuntimeError("The MCP server is missing Primtech tools")
        print(f"MCP ready: {len(names)} tools; no drawing or model API calls performed.")
    finally:
        await palette_mcp.close()
asyncio.run(check())
'@ | & $PythonPath -
        if ($LASTEXITCODE -ne 0) { throw 'MCP readiness check failed.' }
    } finally {
        Pop-Location
    }
    Write-Output 'Palette services ready on 127.0.0.1:8000 and 127.0.0.1:8931.'
    Write-Output "Logs: $LogDirectory"
    Write-Output 'Keep this launcher running. Press Ctrl+C to stop the services it created.'
    while ($true) {
        foreach ($process in $children) {
            $process.Refresh()
            if ($process.HasExited) {
                throw "Service process $($process.Id) exited. Inspect logs in $LogDirectory"
            }
        }
        Start-Sleep -Seconds 2
    }
} finally {
    foreach ($process in $children) {
        $process.Refresh()
        if (-not $process.HasExited) { Stop-Process -Id $process.Id }
        $process.Dispose()
    }
}
