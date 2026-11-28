# Push code from this Windows PC to the Pi and Mac, install new dependencies,
# restart, and verify. Stops with an error at the first failed step.
# Usage (PowerShell, from the jarvis folder):  .\deploy.ps1   or   .\deploy.ps1 -Target pi
param([ValidateSet("both", "pi", "mac")] [string]$Target = "both")

# Hosts come from deploy.config.ps1 (git-ignored; copy deploy.config.example.ps1)
# or from the JARVIS_PI_HOST / JARVIS_MAC_HOST environment variables.
$PiHost = $env:JARVIS_PI_HOST; $MacHost = $env:JARVIS_MAC_HOST
$Config = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "deploy.config.ps1"
if (Test-Path $Config) { . $Config }
if (-not $PiHost -or -not $MacHost) {
    Write-Host "Set `$PiHost and `$MacHost in deploy.config.ps1 (see deploy.config.example.ps1)." -ForegroundColor Red; exit 1
}

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Run($what, [scriptblock]$cmd) {
    Write-Host "  $what"
    & $cmd
    if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $what" -ForegroundColor Red; exit 1 }
}

if ($Target -in "both", "pi") {
    Write-Host "==> Pi ($PiHost)" -ForegroundColor Cyan
    Run "copy files" { scp "$Here\pi\client.py" "$Here\pi\requirements.txt" "$Here\pi\install.sh" "$Here\pi\test_audio.sh" "${PiHost}:~/jarvis/pi/" }
    Run "copy dashboard" { scp -r "$Here\pi\dashboard" "${PiHost}:~/jarvis/pi/" }
    Run "install dependencies" { ssh $PiHost "cd ~/jarvis/pi && .venv/bin/pip install -q -r requirements.txt" }
    Run "restart" { ssh $PiHost "systemctl --user restart jarvis-voice && if systemctl --user cat jarvis-dashboard >/dev/null 2>&1; then systemctl --user restart jarvis-dashboard; fi" }
    Start-Sleep -Seconds 5
    Run "check running" { ssh $PiHost "systemctl --user is-active jarvis-voice || (sudo journalctl _SYSTEMD_USER_UNIT=jarvis-voice.service -n 30 --no-pager; exit 1)" }
}

if ($Target -in "both", "mac") {
    Write-Host "==> Mac ($MacHost)" -ForegroundColor Cyan
    # Every .py/.sh in mac\ plus requirements.txt, so new files can't be forgotten
    $MacFiles = @(Get-ChildItem "$Here\mac" -File | Where-Object { $_.Extension -in ".py", ".sh" -or $_.Name -eq "requirements.txt" } | ForEach-Object { $_.FullName })
    Run "copy files" { scp @MacFiles "${MacHost}:~/jarvis/mac/" }
    Run "install dependencies" { ssh $MacHost "cd ~/jarvis/mac && .venv/bin/pip install -q -r requirements.txt" }
    # The server runs as your user under launchd with KeepAlive, so killing it makes launchd restart it. No sudo needed.
    Run "restart" { ssh $MacHost "pkill -f 'uvicorn server:app'; sleep 2; true" }
    Run "wait for healthy" { ssh $MacHost "for i in `$(seq 1 30); do curl -fs http://127.0.0.1:8765/health | grep -q '^{.ok.:true' && exit 0; sleep 2; done; tail -30 ~/jarvis/mac/data/com.jarvis.server.log; exit 1" }
}

Write-Host "Deployed and verified." -ForegroundColor Green
