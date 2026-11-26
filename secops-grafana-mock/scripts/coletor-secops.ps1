# =============================================================
# Coletor SecOps (Trend Micro Vision One & Palo Alto Cortex XSIAM)
# -> arquivo .prom -> Alloy / Prometheus + Logs -> Loki
# =============================================================

. "$PSScriptRoot\lib\secops-common.ps1"

$lidasDoEnv = Import-DotEnv (Join-Path (Split-Path $PSScriptRoot -Parent) ".env")
if ($lidasDoEnv -gt 0) {
    Write-Log "$lidasDoEnv variaveis lidas do .env"
}

$TextfileDir   = if ($env:SECOPS_TEXTFILE_DIR) { $env:SECOPS_TEXTFILE_DIR } else { "C:\ProgramData\secops-grafana-collector\textfile" }
$PromFile      = Join-Path $TextfileDir "secops_metricas.prom"
$V1Base        = if ($env:V1_BASE_URL) { $env:V1_BASE_URL } else { "http://127.0.0.1:8081" }
$V1Token       = if ($env:V1_API_TOKEN) { $env:V1_API_TOKEN } else { "v1-mock-token-de-teste" }
$XsiamBase     = if ($env:XSIAM_BASE_URL) { $env:XSIAM_BASE_URL } else { "http://127.0.0.1:8081" }
$XsiamKey      = if ($env:XSIAM_API_KEY) { $env:XSIAM_API_KEY } else { "xsiam-mock-key-de-teste" }
$XsiamKeyId    = if ($env:XSIAM_API_KEY_ID) { $env:XSIAM_API_KEY_ID } else { "1" }

$linhas = @()
$falhas = 0

function Add-Metric {
    param([string]$Nome, [string]$Ajuda, [string[]]$Amostras)
    $script:linhas += "# HELP $Nome $Ajuda"
    $script:linhas += "# TYPE $Nome gauge"
    $script:linhas += $Amostras
}

# ---------- 1) TREND MICRO VISION ONE: ZTSA & ENDPOINTS ----------
try {
    $v1Headers = @{ Authorization = "Bearer $V1Token" }

    # 1.1 ZTSA - Maquinas com Risk Score alto nos ultimos 30 dias
    $ztsa = Invoke-SecOpsRequest -Uri "$V1Base/v3.0/ztsa/riskAssessments/devices" -Headers $v1Headers
    $highRisk30d = [int64]$ztsa.highRiskCount30d
    $medRisk30d  = [int64]$ztsa.mediumRiskCount30d
    $lowRisk30d  = [int64]$ztsa.lowRiskCount30d

    Add-Metric "visionone_ztsa_high_risk_devices_total" "ZTSA - Numero de maquinas com Risk Score alto nos ultimos 30 dias." `
        @("visionone_ztsa_high_risk_devices_total{window=`"30d`"} $highRisk30d")

    Add-Metric "visionone_ztsa_devices_evaluated_total" "Total de maquinas avaliadas pelo ZTSA nos ultimos 30 dias por nivel de risco." @(
        "visionone_ztsa_devices_evaluated_total{risk_level=`"high`",window=`"30d`"} $highRisk30d",
        "visionone_ztsa_devices_evaluated_total{risk_level=`"medium`",window=`"30d`"} $medRisk30d",
        "visionone_ztsa_devices_evaluated_total{risk_level=`"low`",window=`"30d`"} $lowRisk30d"
    )

    # 1.2 Endpoints Inventory & Health
    $ep = Invoke-SecOpsRequest -Uri "$V1Base/v3.0/eiqs/endpoints" -Headers $v1Headers
    $online   = [int64]$ep.summary.online
    $offline  = [int64]$ep.summary.offline
    $outdated = [int64]$ep.summary.outdated
    $isolated = [int64]$ep.summary.isolated

    Add-Metric "visionone_endpoints_total" "Total de endpoints no Trend Micro Vision One por status." @(
        "visionone_endpoints_total{status=`"online`"} $online",
        "visionone_endpoints_total{status=`"offline`"} $offline"
    )
    Add-Metric "visionone_endpoints_outdated_total" "Endpoints com agente desatualizado." @("visionone_endpoints_outdated_total $outdated")
    Add-Metric "visionone_endpoints_isolated_total" "Endpoints isolados por resposta a incidente." @("visionone_endpoints_isolated_total $isolated")

    # 1.3 Workbench Alerts
    $al = Invoke-SecOpsRequest -Uri "$V1Base/v3.0/workbench/alerts" -Headers $v1Headers
    Add-Metric "visionone_alerts_total" "Alertas XDR nos ultimos 30 dias por severidade." @(
        "visionone_alerts_total{severity=`"critical`"} $([int64]$al.summary.critical)",
        "visionone_alerts_total{severity=`"high`"} $([int64]$al.summary.high)",
        "visionone_alerts_total{severity=`"medium`"} $([int64]$al.summary.medium)",
        "visionone_alerts_total{severity=`"low`"} $([int64]$al.summary.low)"
    )

    Write-Log "[Vision One] ZTSA High Risk (30d): $highRisk30d maquinas | Endpoints Online: $online, Isolados: $isolated"
} catch {
    Write-Log "Falha ao coletar Trend Micro Vision One: $_" "ERRO"
    $falhas++
}

# ---------- 2) PALO ALTO CORTEX XSIAM (SOC) ----------
try {
    $xsiamHeaders = @{
        "x-xdr-auth-id" = $XsiamKeyId
        "Authorization" = $XsiamKey
    }
    $bodyReq = (@{ request_data = @{ window_days = 30 } } | ConvertTo-Json)
    $xsiam = Invoke-SecOpsRequest -Uri "$XsiamBase/public_api/v1/incidents/get_incidents" -Method "Post" -Headers $xsiamHeaders -Body $bodyReq

    $totalEventos  = [int64]$xsiam.reply.total_count
    $eventosIA     = [int64]$xsiam.reply.ai_handled_count
    $eventosManual = [int64]$xsiam.reply.manual_handled_count
    $pendentes     = [int64]$xsiam.reply.pending_count

    Add-Metric "xsiam_events_total" "XSIAM Total de eventos detectados nos ultimos 30 dias." `
        @("xsiam_events_total{window=`"30d`"} $totalEventos")

    Add-Metric "xsiam_events_ai_handled_total" "XSIAM Total de eventos tratados pela IA do XSIAM nos ultimos 30 dias." `
        @("xsiam_events_ai_handled_total{window=`"30d`"} $eventosIA")

    Add-Metric "xsiam_events_manual_handled_total" "XSIAM Total de eventos tratados manualmente pelo analista do SOC nos ultimos 30 dias." `
        @("xsiam_events_manual_handled_total{window=`"30d`"} $eventosManual")

    Add-Metric "xsiam_events_by_handler_total" "Eventos do Cortex XSIAM agrupados por responsavel pelo tratamento (IA vs Manual SOC)." @(
        "xsiam_events_by_handler_total{handler=`"ai`",label=`"IA XSIAM`"} $eventosIA",
        "xsiam_events_by_handler_total{handler=`"manual`",label=`"Analista SOC`"} $eventosManual"
    )

    Write-Log "[Cortex XSIAM] Total (30d): $totalEventos | Tratados por IA: $eventosIA | Tratados Manual (SOC): $eventosManual"
} catch {
    Write-Log "Falha ao coletar Palo Alto Cortex XSIAM: $_" "ERRO"
    $falhas++
}

$sucesso = if ($falhas -gt 0) { 0 } else { 1 }
Add-Metric "secops_collector_success" "1 se o ciclo terminou sem erros." @("secops_collector_success{collector=`"secops`"} $sucesso")
Add-Metric "secops_collector_last_run_timestamp_seconds" "Timestamp Unix do ultimo ciclo." @("secops_collector_last_run_timestamp_seconds{collector=`"secops`"} $(Get-UnixSeconds)")

Write-PromFile -Path $PromFile -Lines $linhas
Write-Log "Ciclo concluido. $($linhas.Count) linhas escritas em $PromFile"

if ($falhas -gt 0) { exit 1 }
exit 0
