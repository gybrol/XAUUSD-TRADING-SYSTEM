# Show the scheduled tasks and the bot's own health check.
. "$PSScriptRoot\common.ps1"
Assert-Installed
Set-Location $Root
Get-ScheduledTask -TaskPath $TaskFolder -ErrorAction SilentlyContinue |
    Select-Object TaskName, State, @{n = "LastRun"; e = { ($_ | Get-ScheduledTaskInfo).LastRunTime } },
    @{n = "LastResult"; e = { ($_ | Get-ScheduledTaskInfo).LastTaskResult } } | Format-Table -AutoSize
& $Bot health
exit $LASTEXITCODE
