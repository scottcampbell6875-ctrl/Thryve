# Sets up the environment on first use, then starts the app. Settings come from .env if it exists
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.venv\Scripts\python.exe'
$installed = Get-Item '.venv\installed' -ErrorAction SilentlyContinue
if (-not $installed -or (Get-Item 'requirements*.txt').LastWriteTime -gt $installed.LastWriteTime) {
    if (-not (Test-Path $python)) { python -m venv .venv }
    & $python -m pip install -q -r requirements-dev.txt -r requirements-ai.txt
    if ($LASTEXITCODE -ne 0) { Write-Error 'Installing dependencies failed.' }
    New-Item -ItemType File -Force '.venv\installed' | Out-Null
}
& $python -m app
