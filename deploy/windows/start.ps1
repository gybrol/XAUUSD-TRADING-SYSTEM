# Start the bot's scheduled tasks now (they also start by themselves at logon).
. "$PSScriptRoot\common.ps1"
Assert-Installed
foreach ($name in @($EngineTask, $WebTask)) {
    $t = Get-ScheduledTask -TaskPath $TaskFolder -TaskName $name -ErrorAction SilentlyContinue
    if ($t) { Start-ScheduledTask -TaskPath $TaskFolder -TaskName $name; Write-Host "Started $name." }
}
