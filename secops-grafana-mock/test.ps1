# =============================================================
# Executa um ciclo do coletor SecOps (Vision One & XSIAM) contra o mock.
#
# Uso:
#   .\test.ps1                          ciclo normal
#   .\test.ps1 -Cenario ataque          simula pico de risco ZTSA e XSIAM
#   .\test.ps1 -Cenario vazio           simula retorno vazio
# =============================================================

param(
    [string]$Cenario = "",
    [ValidateSet("", "alloy", "loki-direto", "mock")]
    [string]$Destino = "",
    [string]$MockUrl = ""
)

$ErrorActionPreference = "Stop"

. "$PSScriptRoot\scripts\lib\secops-common.ps1"
$ _ = Import-DotEnv (Join-Path $PSScriptRoot ".env")

if (-not $MockUrl) { $MockUrl = if ($env:MOCK_URL) { $env:MOCK_URL } else { "http://127.0.0.1:8081" } }
$env:V1_BASE_URL    = $MockUrl
$env:XSIAM_BASE_URL = $MockUrl

$base = Join-Path $PSScriptRoot ".teste"
$env:SECOPS_TEXTFILE_DIR = Join-Path $base "textfile"

if ($Cenario) {
    Invoke-RestMethod -Uri "$MockUrl/_control/cenario/$Cenario" -Method Post | Out-Null
    Write-Host "Cenario do mock alterado para: $Cenario`n" -ForegroundColor Cyan
}

Write-Host "=== coletor-secops ===" -ForegroundColor Cyan
& "$PSScriptRoot\scripts\coletor-secops.ps1"
Write-Host "codigo de saida: $LASTEXITCODE`n"

$prom = Join-Path $env:SECOPS_TEXTFILE_DIR "*.prom"
if (Test-Path $prom) {
    Write-Host "=== metricas geradas ===" -ForegroundColor Cyan
    Get-Content $prom | Where-Object { $_ -notmatch '^#' }
}
