<#
.SYNOPSIS
  Lift the emergency stop set by STOP ALL TRADING. Asks you to type RESUME TRADING.
  Every other safeguard still applies (auto-trading switch, demo-only, daily guard, exposure).
#>
. "$PSScriptRoot\common.ps1"
Assert-Installed
Set-Location $Root
$typed = Read-Host "Type RESUME TRADING to resume trading"
if ($typed.Trim().ToUpper() -ne "RESUME TRADING") {
    Write-Warning "Not confirmed. Trading stays stopped."
    exit 1
}
& $Bot resume-trading --confirm
exit $LASTEXITCODE
