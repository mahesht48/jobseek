# Starts Job Agent for everyday use (no auto-reload), listening only on this PC (127.0.0.1:8000).
# Your phone reaches it through `tailscale serve`, which forwards https://<pc>.<tailnet>.ts.net to this port.
# Started at Windows logon by the "Job Agent server" scheduled task; output goes to logs\server.log.
param([int]$Port = 8000)
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force logs | Out-Null
# cmd does the redirect: Windows PowerShell 5.1 would turn uvicorn's normal stderr logging into errors.
cmd /c "`"$PSScriptRoot\.venv\Scripts\python.exe`" -m uvicorn app.main:app --host 127.0.0.1 --port $Port >> logs\server.log 2>&1"
