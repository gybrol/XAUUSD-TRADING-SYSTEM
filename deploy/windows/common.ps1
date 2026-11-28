# Shared helpers for the XAUUSD bot scripts. Dot-source it: . "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path
$Venv = Join-Path $Root ".venv"
$Bot = Join-Path $Venv "Scripts\xauusd-bot.exe"
$TaskFolder = "\XAUUSD Bot\"
$EngineTask = "Engine service"
$WebTask = "Web dashboard"

function Assert-Installed {
    if (-not (Test-Path $Bot)) {
        throw "The bot is not installed in $Venv. Run deploy\windows\install.ps1 first."
    }
}
