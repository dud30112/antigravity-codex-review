param(
    [string]$PythonBin = "",
    [string]$TargetDir = "$env:USERPROFILE\.gemini\config\plugins\antigravity-codex-review",
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "Installing antigravity-codex-review -> $TargetDir"

if ($Rebuild -or -not (Test-Path "$RepoRoot\dist\index.html")) {
    Write-Host "Building frontend bundle..."
    Push-Location "$RepoRoot\ui"
    try {
        if (Test-Path "package-lock.json") {
            & npm.cmd ci --no-audit --no-fund
        } else {
            & npm.cmd install --no-audit --no-fund
        }
        if ($LASTEXITCODE -ne 0) { throw "npm install failed with exit code $LASTEXITCODE" }
        & npm.cmd run typecheck
        if ($LASTEXITCODE -ne 0) { throw "typecheck failed with exit code $LASTEXITCODE" }
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw "vite build failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
}

New-Item -ItemType Directory -Force -Path $TargetDir, "$TargetDir\server", "$TargetDir\dist", "$TargetDir\assets", "$TargetDir\skills" | Out-Null
Copy-Item "$RepoRoot\plugin.json" "$TargetDir\plugin.json" -Force
Copy-Item "$RepoRoot\pyproject.toml" "$TargetDir\pyproject.toml" -Force
Copy-Item "$RepoRoot\dist\index.html" "$TargetDir\dist\index.html" -Force
Copy-Item "$RepoRoot\assets\*" "$TargetDir\assets\" -Recurse -Force
Copy-Item "$RepoRoot\server\*.py" "$TargetDir\server\" -Force
Copy-Item "$RepoRoot\skills\*" "$TargetDir\skills\" -Recurse -Force

if (-not $PythonBin) {
    $candidates = @(
        "$env:APPDATA\uv\python\cpython-3.14.10-windows-x86_64-none\python.exe",
        (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { $PythonBin = $c; break }
    }
}
if (-not $PythonBin) {
    throw "Python 3.11+ not found. Pass -PythonBin <path>."
}

if (-not (Test-Path "$TargetDir\.venv\Scripts\python.exe")) {
    & $PythonBin -m venv "$TargetDir\.venv"
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed with exit code $LASTEXITCODE" }
}
& "$TargetDir\.venv\Scripts\pip.exe" install -q "mcp>=2.0,<3" "pydantic>=2.10.0"
if ($LASTEXITCODE -ne 0) { throw "pip install failed with exit code $LASTEXITCODE" }

$venvPy = ("$TargetDir\.venv\Scripts\python.exe") -replace '\\', '/'
$mcpConfig = @{
    mcpServers = @{
        cr = @{
            command = $venvPy
            args = @("-u", '${PLUGIN_ROOT}/server/main.py', '--data-dir=${PLUGIN_DATA}')
            env = @{
                PYTHONUTF8 = "1"
                PYTHONIOENCODING = "utf-8"
                CODEX_REVIEW_APP_HTML = '${PLUGIN_ROOT}/dist/index.html'
            }
        }
    }
} | ConvertTo-Json -Depth 5
[System.IO.File]::WriteAllText("$TargetDir\mcp_config.json", $mcpConfig, [System.Text.UTF8Encoding]::new($false))

# Smoke-check installed server
& "$TargetDir\.venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, r'$TargetDir'); from server.main import create_server; s = create_server(warmup=False); print('Verified:', s.name)"
if ($LASTEXITCODE -ne 0) { throw "Installed server smoke check failed" }

Write-Host "Done! Restart or refresh MCP Servers in Antigravity to activate Codex Review."
