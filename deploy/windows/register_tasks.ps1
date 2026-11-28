<#
.SYNOPSIS
  Start the bot automatically when this Windows account logs on, and keep it running.
.DESCRIPTION
  Registers a Task Scheduler task "\XAUUSD Bot\Engine service" that runs `xauusd-bot service`
  at logon of the current user. The service restarts the engine if it stops or hangs, takes
  daily database backups and sends optional Telegram alerts. Task Scheduler also restarts
  the service itself (every minute, without limit) if it ever ends with an error.

  Why logon and not a Windows service: the MT5 terminal is a desktop program and needs an
  interactive session. Services run in session 0 without a desktop, where the terminal is
  unreliable. On a VPS, turn on automatic logon (Sysinternals Autologon) so the task also
  starts after a reboot; see docs\VPS_SETUP.md.

  -WithWebDashboard also starts the Streamlit dashboard (headless, http://localhost:8501).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\windows\register_tasks.ps1 -WithWebDashboard
#>
param(
    [switch]$WithWebDashboard,
    [switch]$StartNow
)
. "$PSScriptRoot\common.ps1"
Assert-Installed
$User = "$($env:USERDOMAIN)\$($env:USERNAME)"

function Register-BotTask([string]$Name, [string]$Arguments, [string]$Description) {
    $action = New-ScheduledTaskAction -Execute $Bot -Argument $Arguments -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
    $trigger.Delay = "PT30S"  # give the desktop (and the network) a moment after logon
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskPath $TaskFolder -TaskName $Name -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal -Description $Description -Force | Out-Null
    Write-Host "Registered task $TaskFolder$Name ($User, at logon)."
}

Register-BotTask $EngineTask "service" "XAUUSD bot: engine under the supervisor (restart, watchdog, backups, alerts)."
if ($WithWebDashboard) {
    [Environment]::SetEnvironmentVariable("STREAMLIT_SERVER_HEADLESS", "true", "User")
    Register-BotTask $WebTask "web" "XAUUSD bot: Streamlit web dashboard on http://localhost:8501."
}
if ($StartNow) {
    Start-ScheduledTask -TaskPath $TaskFolder -TaskName $EngineTask
    if ($WithWebDashboard) { Start-ScheduledTask -TaskPath $TaskFolder -TaskName $WebTask }
    Write-Host "Started. Check with: deploy\windows\status.ps1"
} else {
    Write-Host "Start now with deploy\windows\start.ps1, or log off and on again."
}
