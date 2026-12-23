# Registers the "Fantasy Role Alert" scheduled task: hourly, as the current user (no
# elevation), it runs
#   python role_alert.py --apply --log ops\windows\logs\role_alert.log
# through hidden_run.vbs (no console flash; cwd = repo root). It pushes (Pharos,
# source fantasy) when an absence raised a free agent's minutes and he now projects
# as a starter: .claude\docs\role-alert.md. Re-run this script to change the interval.
param(
    [int]$Minutes = 60,
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'

if (-not $Python) { $Python = (Get-Command python).Source }
$vbs = Join-Path $PSScriptRoot 'hidden_run.vbs'
$tr = "wscript.exe //B //Nologo `"$vbs`" `"$Python`" role_alert.py --apply --log ops\windows\logs\role_alert.log"

schtasks /create /tn "Fantasy Role Alert" /sc minute /mo $Minutes /tr $tr /f
if ($LASTEXITCODE -ne 0) { throw "schtasks failed with exit code $LASTEXITCODE" }
Write-Host "Registered task: Fantasy Role Alert (every $Minutes min, current user)"

# Allow battery, kill a hung run after 10 min. No catch-up: the next run reads the same games.
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew
Set-ScheduledTask -TaskName "Fantasy Role Alert" -Settings $set | Out-Null
