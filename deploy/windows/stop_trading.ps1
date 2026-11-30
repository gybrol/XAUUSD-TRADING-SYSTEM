<#
.SYNOPSIS
  EMERGENCY STOP ALL TRADING. Blocks every new order at once, even if the engine,
  the API or the dashboards are not running. The stop survives restarts and reboots.
  Open positions are NOT closed: their stop loss and take profit stay at the broker.
  To lift it: deploy\windows\resume_trading.ps1
.EXAMPLE
  .\stop_trading.ps1 -Reason "news spike"
#>
param([string]$Reason = "stop_trading.ps1")
. "$PSScriptRoot\common.ps1"
Assert-Installed
Set-Location $Root
& $Bot stop-trading --reason $Reason
exit $LASTEXITCODE
