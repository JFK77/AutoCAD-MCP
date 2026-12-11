param(
    [Parameter(Mandatory=$true)][string]$AutoCADDir,
    [string]$DotnetPath = 'dotnet',
    [string]$CadMcpDir = ''
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$projectFile = Join-Path $projectRoot 'plugin\AutoCADBridge\AutoCADBridge.csproj'
Push-Location $env:TEMP
try {
    & $DotnetPath build $projectFile -c Release "-p:AutoCADDir=$AutoCADDir" --nologo
    if ($LASTEXITCODE -ne 0) { throw 'Palette build failed' }
} finally {
    Pop-Location
}

$destination = Join-Path $env:LOCALAPPDATA 'Primtech\SymbolModeller'
New-Item -ItemType Directory -Force -Path $destination | Out-Null
$buildDir = Join-Path $projectRoot 'plugin\AutoCADBridge\bin\Release\net8.0-windows'
foreach ($artifact in @('AutoCADBridge.dll', 'AutoCADBridge.deps.json', 'AutoCADBridge.runtimeconfig.json')) {
    Copy-Item -LiteralPath (Join-Path $buildDir $artifact) -Destination $destination -Force
}
if (-not $CadMcpDir) {
    $CadMcpDir = Join-Path (Split-Path $projectRoot -Parent) 'prMCP\CAD-MCP'
}
$serviceSettings = @{
    project_root = $projectRoot
    python_path = Join-Path $projectRoot '.venv\Scripts\python.exe'
    cad_mcp_dir = [System.IO.Path]::GetFullPath($CadMcpDir)
    log_dir = Join-Path $destination 'logs'
}
$serviceSettings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $destination 'palette-services.json') -Encoding UTF8
$dllPath = (Join-Path $destination 'AutoCADBridge.dll').Replace('\', '\\').Replace('"', '\"')
$lisp = @"
(defun c:PRIMTECH_LOAD (/ result)
  (setq result (vl-catch-all-apply 'command (list "_.NETLOAD" "$dllPath")))
  (if (vl-catch-all-error-p result)
    (princ (strcat "\nNETLOAD failed: " (vl-catch-all-error-message result)))
  )
  (command "_.PRIMTECH_PALETTE")
  (princ)
)
(c:PRIMTECH_LOAD)
(princ)
"@
$loader = Join-Path $destination 'PrimtechPalette.lsp'
[System.IO.File]::WriteAllText($loader, $lisp, (New-Object System.Text.UTF8Encoding($false)))
$installedDll = Join-Path $destination 'AutoCADBridge.dll'
$installedVersion = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($installedDll).ProductVersion
Write-Output "Installed palette: v$installedVersion"
Write-Output "DLL: $installedDll"
Write-Output 'Compare this version with the Loaded palette banner in AutoCAD. If different, save your work, close AutoCAD, and NETLOAD this DLL in a fresh session.'
Write-Output "Use APPLOAD to load $loader. Run PRIMTECH_PALETTE to reopen the palette."
