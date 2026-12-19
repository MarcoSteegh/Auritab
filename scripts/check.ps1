# Draait lint, format-controle en de volledige testsuite in de project-venv.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$ruff = Join-Path $root ".venv\Scripts\ruff.exe"
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $ruff)) {
    Write-Error "Ruff niet gevonden in .venv. Draai: uv pip install --python .venv\Scripts\python.exe -e `".[dev]`""
}

& $ruff check src tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $ruff format --check src tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $python -m pytest -p no:warnings
exit $LASTEXITCODE
