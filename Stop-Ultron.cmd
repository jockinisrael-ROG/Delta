@echo off
setlocal
rem Cleanly stops Open Ultron desktop orb, Vite HUD, FastAPI server, and OmniRoute
rem without disturbing unrelated processes on the machine.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$repo = [regex]::Escape((Resolve-Path '%~dp0').Path);" ^
  "$portPids = @(Get-NetTCPConnection -LocalPort 8000,56116 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique);" ^
  "$procs = Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'ultron\.ultron_desktop|ultron\.cli\s+serve|ultron\.exe|omniroute') -or ($_.CommandLine -match $repo -and $_.CommandLine -match 'vite') -or ($_.ProcessId -in $portPids -and $_.Name -match '^pythonw?\.exe$') };" ^
  "foreach ($p in $procs) { if ($p.ProcessId -ne $PID) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue } };" ^
  "Write-Host 'Open Ultron desktop, HUD, API server, and OmniRoute stopped. (Ollama left running; run taskkill /IM ollama.exe /F if you also want to stop Ollama.)'"
