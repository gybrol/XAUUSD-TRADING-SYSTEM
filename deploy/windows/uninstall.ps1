<#
.SYNOPSIS
  Stop the bot and remove its scheduled tasks. Keeps .venv, xls.env, data\ (database and
  backups) and logs\ unless -RemoveVenv is given; data\ is never deleted by this script.
#>
param([switch]$RemoveVenv)
. "$PSScriptRoot\common.ps1"
if (Test-Path $Bot) { & "$PSScriptRoot\stop.ps1" }
foreach ($name in @($EngineTask, $WebTask)) {
    if (Get-ScheduledTask -TaskPath $TaskFolder -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskPath $TaskFolder -TaskName $name -Confirm:$false
        Write-Host "Removed task $name."
    }
}
if ($RemoveVenv -and (Test-Path $Venv)) { Remove-Item -Recurse -Force $Venv; Write-Host "Removed .venv." }
Write-Host "Done. data\ (database, backups) and xls.env were kept."
