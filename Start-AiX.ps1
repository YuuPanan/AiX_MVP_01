param([ValidateRange(1, 65535)] [int]$Port = 8765)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    uv run --locked python -m aix serve --port $Port
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
