$ErrorActionPreference = "Stop"
$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) {
    Write-Error "python not found. Install Python 3.9+ and retry."
    exit 1
}
& $python.Source (Join-Path $PSScriptRoot "berreleye.py") @args
exit $LASTEXITCODE
