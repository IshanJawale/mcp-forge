<#
.SYNOPSIS
  Launch the whole FORGE demo: images, LLM servers, Control API and both frontends.

.DESCRIPTION
  Architecture (HANDOFF.md):
    Docker images   factorysim, sandbox, harness, broker  (built if missing)
    LLM servers     llama.cpp builder :8080 + decider :8081 (compose profile "inference", GPU)
    Control API     experiments.control :8765, starts an isolated plant + agent container per session
    Frontends       FORGE Mission Control :3100 (agent)  and  FactorySim Plant Operations :3200 (factory)

  Run from anywhere:   pwsh scripts/launch-demo.ps1            (real sessions, 4B model, GPU)
                       pwsh scripts/launch-demo.ps1 -Replay    (recordings, no Docker or GPU)
                       pwsh scripts/launch-demo.ps1 -Stop      (stop everything this script started)

.PARAMETER Model     small (0.8B) | medium (4B, default, primary) | large (9B): picks config/gpu-<size>.env
.PARAMETER Rebuild   rebuild the Docker images even if they exist
.PARAMETER NoLlm     do not start the LLM containers (already running, or serving the models elsewhere)
.PARAMETER Replay    Control API with --replay-demo: recorded runs and a fake env manager; skips Docker and the GPU
.PARAMETER Stop      stop the Control API, both frontends and the LLM containers
#>
[CmdletBinding()]
param(
  [ValidateSet("small", "medium", "large")][string]$Model = "medium",
  [switch]$Rebuild,
  [switch]$NoLlm,
  [switch]$Replay,
  [switch]$Stop
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root
$Logs = Join-Path $Root "data/demo-logs"
$PidFile = Join-Path $Logs "pids.json"
New-Item -ItemType Directory -Force $Logs | Out-Null

$Ports = @{ control = 8765; mission = 3100; plant = 3200; builder = 8080; decider = 8081 }
$Compose = @("-f", "docker-compose.yml", "-f", "docker-compose.gpu.yml", "--env-file", "config/gpu-$Model.env", "--profile", "inference")

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

function Stop-Port([int]$port) {
  Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
}

function Wait-Http([string]$url, [string]$what, [int]$seconds = 120) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $deadline) {
    try { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 | Out-Null; Write-Host "    $what ready" -ForegroundColor Green; return }
    catch { Start-Sleep -Seconds 2 }
  }
  Fail "$what did not come up at $url within ${seconds}s. See $Logs"
}

function Start-Bg([string]$name, [string]$file, [string[]]$arguments, [hashtable]$env = @{}) {
  foreach ($k in $env.Keys) { Set-Item -Path "Env:$k" -Value $env[$k] }
  $p = Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $Logs "$name.out.log") -RedirectStandardError (Join-Path $Logs "$name.err.log")
  foreach ($k in $env.Keys) { Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue }
  return $p.Id
}

# ---------------------------------------------------------------- stop
if ($Stop) {
  Step "Stopping the demo"
  foreach ($p in $Ports.control, $Ports.mission, $Ports.plant) { Stop-Port $p }
  if (Test-Path $PidFile) { Remove-Item $PidFile }
  if (-not $NoLlm -and (Get-Command docker -ErrorAction SilentlyContinue)) {
    docker compose @Compose stop 2>$null | Out-Null
    Write-Host "    LLM containers stopped (per-session plant and agent containers are removed by 'Tear down' in the UI)"
  }
  Write-Host "Done." -ForegroundColor Green
  exit 0
}

# ---------------------------------------------------------------- prerequisites
Step "Checking prerequisites"
foreach ($tool in "uv", "node", "npm.cmd") { if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool not found on PATH" } }
if (-not $Replay) {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "docker not found. Start Docker Desktop, or use -Replay for recordings." }
  docker info *> $null
  if ($LASTEXITCODE -ne 0) { Fail "Docker daemon is not running. Start Docker Desktop (WSL2 backend)." }
}
foreach ($p in $Ports.control, $Ports.mission, $Ports.plant) {
  if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) { Fail "Port $p is already in use. Run '$($MyInvocation.MyCommand.Name) -Stop' first." }
}

# ---------------------------------------------------------------- images
if (-not $Replay) {
  $images = @(
    @{ tag = "agentos/factorysim:dev"; file = "docker/factorysim.Dockerfile"; target = $null },
    @{ tag = "agentos/sandbox:dev";    file = "docker/sandbox.Dockerfile";    target = $null },
    @{ tag = "agentos/harness:dev";    file = "docker/agent.Dockerfile";      target = "harness" },
    @{ tag = "agentos/broker:dev";     file = "docker/agent.Dockerfile";      target = "broker" }
  )
  Step "Docker images (factorysim, sandbox, harness, broker)"
  foreach ($img in $images) {
    $exists = (docker image inspect $img.tag 2>$null) -ne $null -and $LASTEXITCODE -eq 0
    if ($exists -and -not $Rebuild) { Write-Host "    $($img.tag) present"; continue }
    Write-Host "    building $($img.tag)"
    $args = @("build", "-f", $img.file, "-t", $img.tag)
    if ($img.target) { $args += @("--target", $img.target) }
    docker @args .
    if ($LASTEXITCODE -ne 0) { Fail "Build failed: $($img.tag)" }
  }

  # ---------------------------------------------------------------- LLM servers
  if (-not $NoLlm) {
    Step "LLM servers (llama.cpp, model size: $Model)"
    docker compose @Compose up -d llm-builder llm-decider
    if ($LASTEXITCODE -ne 0) { Fail "Could not start the LLM containers" }
    Wait-Http "http://127.0.0.1:$($Ports.builder)/health" "builder LLM (:$($Ports.builder))" 300
    Wait-Http "http://127.0.0.1:$($Ports.decider)/health" "decision LLM (:$($Ports.decider))" 300
  }
}

# ---------------------------------------------------------------- Control API
Step "Control API (:$($Ports.control))$(if ($Replay) { ' [replay-demo]' })"
$ctl = @("run", "python", "-m", "experiments.control", "--port", "$($Ports.control)")
if ($Replay) { $ctl += "--replay-demo" }
$controlPid = Start-Bg "control" "uv" $ctl
Wait-Http "http://127.0.0.1:$($Ports.control)/apps/factorysim/objectives" "Control API" 90

# ---------------------------------------------------------------- frontends
Step "Frontends"
$dash = Join-Path $Root "dashboard"
if (-not (Test-Path (Join-Path $dash "node_modules"))) {
  Write-Host "    npm ci (first run)"
  Push-Location $dash; npm.cmd ci; $rc = $LASTEXITCODE; Pop-Location
  if ($rc -ne 0) { Fail "npm ci failed" }
}
$missionPid = Start-Bg "mission" "npm.cmd" @("--prefix", $dash, "run", "dev", "--", "-p", "$($Ports.mission)")
$plantPid   = Start-Bg "plant"   "npm.cmd" @("--prefix", $dash, "run", "dev:plant", "--", "-p", "$($Ports.plant)")
Wait-Http "http://localhost:$($Ports.mission)" "Mission Control (agent)" 120
Wait-Http "http://localhost:$($Ports.plant)"   "Plant Operations (factory)" 120

@{ control = $controlPid; mission = $missionPid; plant = $plantPid; started = (Get-Date).ToString("s") } | ConvertTo-Json | Set-Content $PidFile

Write-Host @"

FORGE demo is up
  Agent dashboard    http://localhost:$($Ports.mission)   (Mission Control: chat, Intelligence, Tool Forge, Presentation)
  Factory dashboard  http://localhost:$($Ports.plant)   (FactorySim Plant Operations, 3D)
  Control API        http://127.0.0.1:$($Ports.control)
  Logs               $Logs

  1. Open Mission Control and launch a scenario: it starts an isolated plant (live + staging) and agent container.
  2. Open the factory dashboard: it attaches to that same plant by itself.
  3. Stop everything with:  pwsh scripts/launch-demo.ps1 -Stop
"@ -ForegroundColor Green
