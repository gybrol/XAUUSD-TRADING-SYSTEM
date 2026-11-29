<#
.SYNOPSIS
  Install the XAUUSD bot on this Windows machine (VPS or PC). Safe to run again to update.
.DESCRIPTION
  * creates .venv in the project folder and installs the bot with the web and desktop dashboards
  * creates data\ and logs\
  * creates xls.env from xls.env.example (only if it does not exist) and limits it to this
    Windows account, SYSTEM and Administrators, because it can hold the MT5 password
  Nothing is started and no scheduled task is created: run register_tasks.ps1 for that.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
#>
param(
    [string]$Python = "py",
    [switch]$NoDashboards
)
. "$PSScriptRoot\common.ps1"
Set-Location $Root

Write-Host "Project folder: $Root"
if (-not (Test-Path $Venv)) {
    Write-Host "Creating virtual environment (.venv) ..."
    if ($Python -eq "py") { & py -3 -m venv $Venv } else { & $Python -m venv $Venv }
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment. Install Python 3.11+ (64-bit) first." }
}
$Pip = Join-Path $Venv "Scripts\python.exe"
& $Pip -m pip install --upgrade pip | Out-Null
$Extras = if ($NoDashboards) { "" } else { "[web,desktop]" }
Write-Host "Installing the bot$Extras ..."
& $Pip -m pip install -e ".$Extras"
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

New-Item -ItemType Directory -Force -Path (Join-Path $Root "data"), (Join-Path $Root "logs") | Out-Null

$EnvFile = Join-Path $Root "xls.env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $Root "xls.env.example") $EnvFile
    Write-Host "Created xls.env from the example. Edit it before starting the bot."
} else {
    Write-Host "xls.env already exists: left unchanged."
}
# Only this account, SYSTEM and Administrators may read xls.env.
& icacls $EnvFile /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(M)" "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Warning "Could not restrict access to xls.env. Check its permissions by hand." }

& $Bot --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw "The bot does not start: see the messages above." }
Write-Host ""
Write-Host "Installed. Next steps:"
Write-Host "  1. notepad $EnvFile          (MT5 path, demo account, settings)"
Write-Host "  2. $Bot check                 (one-shot connection check; must report pass)"
Write-Host "  3. deploy\windows\register_tasks.ps1   (start automatically at logon)"
