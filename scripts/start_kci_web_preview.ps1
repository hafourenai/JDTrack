param(
  [Parameter(Mandatory=$true)][string]$Snapshot,
  [Parameter(Mandatory=$true)][string]$Date,
  [string]$At = '10:30'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$snapshotPath = (Resolve-Path -LiteralPath $Snapshot).Path
if ($snapshotPath -notlike "$root\data\openkrl\manual_snapshots\*.json") {
  throw 'Choose a local sanitized snapshot under data\openkrl\manual_snapshots'
}
foreach ($port in @(8011,3011)) {
  if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $port is already in use; stop the existing preview or service first."
  }
}
$logDir = Join-Path $root '.tmp\kci-web-preview'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$python = Join-Path $root '.venv\Scripts\python.exe'
$api = Start-Process -FilePath $python -ArgumentList @('-B','-m','scripts.kci_web_preview',('"'+$snapshotPath+'"'),'--date',$Date,'--at',$At) -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'api.log') -RedirectStandardError (Join-Path $logDir 'api-error.log')
try {
  $ready = $false
  for ($i=0; $i -lt 40; $i++) {
    if ($api.HasExited) { throw 'Preview API stopped; inspect api-error.log' }
    try {
      $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8011/health' -TimeoutSec 1
      if ($health.mode -eq 'kci-preview') { $ready=$true; break }
    } catch {}
    Start-Sleep -Milliseconds 500
  }
  if (-not $ready) { throw 'Preview API did not become ready' }
  $env:NEXT_PUBLIC_KCI_PREVIEW = '1'
  $env:NEXT_PUBLIC_API_URL = 'http://127.0.0.1:8011'
  $env:NEXT_PUBLIC_WS_URL = 'ws://127.0.0.1:8011/api/live'
  $env:NEXT_TELEMETRY_DISABLED = '1'
  $front = Start-Process -FilePath (Get-Command node.exe).Source -ArgumentList @('node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port','3011') -WorkingDirectory (Join-Path $root 'frontend') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'web.log') -RedirectStandardError (Join-Path $logDir 'web-error.log')
  Write-Output "Preview: http://127.0.0.1:3011"
  Write-Output "API PID: $($api.Id); frontend PID: $($front.Id)"
  Write-Output "Logs: $logDir"
  Write-Output "Stop preview: taskkill /PID $($api.Id) /T; taskkill /PID $($front.Id) /T"
} catch {
  if (-not $api.HasExited) { Stop-Process -Id $api.Id }
  throw
}
