<#
.SYNOPSIS
  Stop the bot cleanly: the engine finishes its current cycle, then the service exits.
  Use this before Windows updates, VPS maintenance or upgrading the bot.
#>
. "$PSScriptRoot\common.ps1"
Assert-Installed
Set-Location $Root
& $Bot stop --wait 60
$web = Get-ScheduledTask -TaskPath $TaskFolder -TaskName $WebTask -ErrorAction SilentlyContinue
if ($web -and $web.State -eq "Running") { Stop-ScheduledTask -TaskPath $TaskFolder -TaskName $WebTask }
$engine = Get-ScheduledTask -TaskPath $TaskFolder -TaskName $EngineTask -ErrorAction SilentlyContinue
if ($engine -and $engine.State -eq "Running") {
    Write-Warning "The engine task is still running after 60 s; ending it."
    Stop-ScheduledTask -TaskPath $TaskFolder -TaskName $EngineTask
}
