# Arranca o servidor em modo mock por defeito.
# MT5 exige opt-in explícito e DRY_RUN=false definido deliberadamente.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $env:BROKER) { $env:BROKER = "mock" }
if ($env:BROKER -notin @("mock", "mt5")) { throw "BROKER deve ser mt5 ou mock." }

if ($env:BROKER -eq "mt5") {
    if ($env:CONFIRM_REAL_BROKER -cne "I_UNDERSTAND_REAL_TRADING") {
        throw "BROKER=mt5 exige CONFIRM_REAL_BROKER=I_UNDERSTAND_REAL_TRADING."
    }
    if ($env:DRY_RUN -cne "false") {
        throw "BROKER=mt5 exige DRY_RUN=false definido explicitamente."
    }
} elseif (-not $env:DRY_RUN) {
    $env:DRY_RUN = "true"
}

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\Activate.ps1
if ($env:BROKER -eq "mt5") {
    pip install -q -r requirements-windows.txt
    if (-not $env:MT5_ACCOUNT) { $env:MT5_ACCOUNT = Read-Host "Número da conta MT5" }
    if (-not $env:MT5_SERVER)  { $env:MT5_SERVER  = Read-Host "Servidor da corretora" }
    if (-not $env:MT5_PASSWORD) {
        $sec = Read-Host "Password MT5" -AsSecureString
        $env:MT5_PASSWORD = [System.Net.NetworkCredential]::new("", $sec).Password
    }
} else {
    pip install -q -r requirements.txt
}
if (-not $env:ALLOWED_SYMBOLS) { $env:ALLOWED_SYMBOLS = Read-Host "Símbolo(s) permitido(s) (ex: USTEC)" }

if (-not $env:API_TOKEN) {
    if (-not (Test-Path .api_token)) { python -c "import secrets; print(secrets.token_urlsafe(32))" | Set-Content .api_token }
    $env:API_TOKEN = (Get-Content .api_token -Raw).Trim()
}
Write-Host "DRY_RUN = $env:DRY_RUN"

python execution_server.py
