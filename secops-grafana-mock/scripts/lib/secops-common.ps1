# =============================================================
# Funcoes compartilhadas pelo coletor SecOps (Vision One & XSIAM)
# Requisitos: PowerShell 5.1+ / PowerShell 7+
# =============================================================

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Write-Log {
    param(
        [string]$Message,
        [ValidateSet("INFO","WARN","ERRO")] [string]$Level = "INFO"
    )
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Write-Host "$ts [$Level] $Message"
}

function Import-DotEnv {
    param([string]$Caminho)
    if (-not (Test-Path $Caminho)) { return 0 }
    $lidas = 0
    foreach ($linha in (Get-Content $Caminho)) {
        $texto = $linha.Trim()
        if (-not $texto -or $texto.StartsWith("#")) { continue }
        $corte = $texto.IndexOf("=")
        if ($corte -lt 1) { continue }
        $nome  = $texto.Substring(0, $corte).Trim()
        $valor = $texto.Substring($corte + 1).Trim().Trim('"').Trim("'")
        if ($valor -match '^<.*>$') { continue }
        if ([Environment]::GetEnvironmentVariable($nome)) { continue }
        Set-Item -Path "env:$nome" -Value $valor
        $lidas++
    }
    return $lidas
}

function Invoke-SecOpsRequest {
    param(
        [string]$Uri,
        [string]$Method = "Get",
        [hashtable]$Headers = @{},
        $Body = $null,
        [int]$MaxAttempts = 4
    )
    $delay = 2
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        try {
            $reqArgs = @{
                Uri        = $Uri
                Method     = $Method
                Headers    = $Headers
                TimeoutSec = 60
            }
            if ($null -ne $Body) {
                $reqArgs["Body"] = $Body
                $reqArgs["ContentType"] = "application/json"
            }
            return Invoke-RestMethod @reqArgs
        } catch {
            $status = $null
            if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
            if (($status -eq 429 -or $status -ge 500) -and $attempt -lt $MaxAttempts) {
                Write-Log "HTTP $status em $Uri - nova tentativa em ${delay}s ($attempt/$MaxAttempts)" "WARN"
                Start-Sleep -Seconds $delay
                $delay *= 2
                continue
            }
            throw
        }
    }
}

function Write-PromFile {
    param(
        [Parameter(Mandatory)] [string]$Path,
        [Parameter(Mandatory)] [string[]]$Lines
    )
    $dir = Split-Path $Path
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $tmp = "$Path.tmp"
    $content = ($Lines -join "`n") + "`n"
    [System.IO.File]::WriteAllText($tmp, $content, (New-Object System.Text.UTF8Encoding $false))
    Move-Item -Path $tmp -Destination $Path -Force
}

function Get-UnixSeconds {
    return [int64](((Get-Date).ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds)
}
