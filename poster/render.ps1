# Renders a poster page to an A1 PDF and a PNG preview with headless Edge.
# Usage: render.ps1                          -> forge-poster.html
#        render.ps1 -Page forge-poster-clean -> forge-poster-clean.html
param([string]$Page = "forge-poster")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$url = "file:///" + (Join-Path $here "$Page.html").Replace([char]92, [char]47).Replace(" ", "%20")
$nulls = Select-String -Path (Join-Path $here "results.js") -Pattern ":\s*null" | Where-Object { $_.Line -notmatch "^\s*//" }
if ($nulls) { Write-Warning "results.js still has $($nulls.Count) line(s) with null values; they print as a dash." }
$out = Join-Path $here "out"
New-Item -ItemType Directory -Force $out | Out-Null
$profile = Join-Path $env:TEMP "forge-poster-edge"
& $edge --headless=new --disable-gpu --no-first-run --user-data-dir="$profile" --no-pdf-header-footer --virtual-time-budget=20000 --print-to-pdf="$out\$Page-A1.pdf" $url | Out-Null
& $edge --headless=new --disable-gpu --no-first-run --user-data-dir="$profile" --hide-scrollbars --virtual-time-budget=20000 --window-size=2245,3175 --screenshot="$out\$Page-preview.png" $url | Out-Null
Get-ChildItem $out | Select-Object Name, Length
