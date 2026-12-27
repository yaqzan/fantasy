# Registers the "Fantasy Lineup Alert" scheduled task: every 15 minutes, as the
# current user (no elevation), it runs
#   python lineup_alert.py --apply --log ops\windows\logs\lineup_alert.log
# through hidden_run.vbs (no console flash; cwd = repo root). It pushes (Pharos,
# source fantasy) when a player with a game tipping within 90 min sits on the
# bench while a slot he fits is open, or sits in IL without an O/INJ tag.
# Once per finding per day. The same run pushes the pick and backup just before a
# one-pickup league's weekly reset. Re-run this script to change the interval.
param(
    [int]$Minutes = 15,
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'

if (-not $Python) { $Python = (Get-Command python).Source }
$vbs = Join-Path $PSScriptRoot 'hidden_run.vbs'
$tr = "wscript.exe //B //Nologo `"$vbs`" `"$Python`" lineup_alert.py --apply --log ops\windows\logs\lineup_alert.log"

schtasks /create /tn "Fantasy Lineup Alert" /sc minute /mo $Minutes /tr $tr /f
if ($LASTEXITCODE -ne 0) { throw "schtasks failed with exit code $LASTEXITCODE" }
Write-Host "Registered task: Fantasy Lineup Alert (every $Minutes min, current user)"

# Allow battery, kill a hung run after 5 min. No catch-up: a missed check is stale by the next run.
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
Set-ScheduledTask -TaskName "Fantasy Lineup Alert" -Settings $set | Out-Null
