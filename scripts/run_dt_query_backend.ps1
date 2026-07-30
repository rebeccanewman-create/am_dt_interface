param(
    [Parameter(Mandatory = $true)]
    [string]$Package,

    [int]$Port = 8001
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

$resolvedPackage = (Resolve-Path $Package).Path
$env:DT_PACKAGE_DIR = $resolvedPackage

Write-Host "AM Digital Twin query backend"
Write-Host "Project: $projectRoot"
Write-Host "Package: $resolvedPackage"
Write-Host "API: http://127.0.0.1:$Port"
Write-Host ""

& ".\.venv\Scripts\python.exe" -m uvicorn backend.app:app `
    --host 127.0.0.1 `
    --port $Port `
    --reload
