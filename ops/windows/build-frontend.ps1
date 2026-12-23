# Builds the frontend without taking the site down: the app builds into
# frontend\build-next while Flask keeps serving frontend\build, then two renames
# swap them. A failed build or swap leaves frontend\build as it was.
# Usage: ops\windows\build-frontend.ps1

$frontend = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'frontend'
$live = Join-Path $frontend 'build'
$next = Join-Path $frontend 'build-next'
$old = Join-Path $frontend 'build-old'

function Stop-Build([string]$Message) {
    Write-Host "build-frontend: $Message"
    exit 1
}

# A rename fails while a file inside is being served: retry for a few seconds.
# Directory.Move (not Move-Item) never moves one folder inside the other.
function Rename-Folder([string]$From, [string]$To) {
    for ($try = 1; $try -le 25; $try++) {
        try { [System.IO.Directory]::Move($From, $To); return $true }
        catch { $err = $_.Exception.Message; Start-Sleep -Milliseconds 200 }
    }
    Write-Host "build-frontend: rename $From -> $To failed: $err"
    return $false
}

# Leftovers of an interrupted run. build-old may be the only good copy: restore it first.
if (-not (Test-Path $live) -and (Test-Path $old)) {
    if (-not (Rename-Folder $old $live)) { Stop-Build "could not restore $live from $old" }
}
foreach ($dir in $next, $old) {
    if (Test-Path $dir) {
        try { Remove-Item $dir -Recurse -Force -ErrorAction Stop }
        catch { Stop-Build "could not clear $dir : $($_.Exception.Message)" }
    }
}

$savedBuildPath = $env:BUILD_PATH
$savedSourcemap = $env:GENERATE_SOURCEMAP
$code = 1   # stays 1 if npm cannot be started
try {
    $env:BUILD_PATH = 'build-next'
    $env:GENERATE_SOURCEMAP = 'false'
    npm.cmd --prefix $frontend run build
    $code = $LASTEXITCODE
}
finally {
    $env:BUILD_PATH = $savedBuildPath
    $env:GENERATE_SOURCEMAP = $savedSourcemap
}
if ($code -ne 0) { Stop-Build "build failed (exit $code); the live build is unchanged" }
if (-not (Test-Path (Join-Path $next 'index.html'))) { Stop-Build "no index.html in $next; the live build is unchanged" }

if (Test-Path $live) {
    if (-not (Rename-Folder $live $old)) { Stop-Build "the live build is unchanged" }
}
if (-not (Rename-Folder $next $live)) {
    if (Test-Path $old) {
        if (-not (Rename-Folder $old $live)) { Stop-Build "the previous build is in $old; run again to restore it" }
        Stop-Build "the previous build is back in place"
    }
    Stop-Build "there is no live build; run again"
}
if (Test-Path $old) {
    try { Remove-Item $old -Recurse -Force -ErrorAction Stop }
    catch { Write-Host "build-frontend: $old not deleted (the next run clears it): $($_.Exception.Message)" }
}
Write-Host "build-frontend: $live updated"
