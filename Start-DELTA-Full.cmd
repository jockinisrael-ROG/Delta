@echo off
setlocal
cd /d "%~dp0"

rem Ensure Node.js 24 and npm global bin (%APPDATA%\npm) are on PATH
if exist "%LOCALAPPDATA%\Programs\nodejs\node-v24.22.3-win-x64\node.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\nodejs\node-v24.22.3-win-x64;%APPDATA%\npm;%PATH%"
) else (
    set "PATH=%APPDATA%\npm;%PATH%"
)

rem Configure loopback-only OmniRoute and low-latency 100%% GPU local Ollama defaults
set "OMNIROUTE_SERVER_HOST=127.0.0.1"
set "OMNIROUTE_LOCAL_FALLBACK=qwen3.5:4b"
set "ULTRON_PLANNER_MODEL=qwen3.5:4b"
set "ULTRON_VISION_MODEL=qwen3.5:4b"
set "ULTRON_LOCAL_ONLY=1"
set "ULTRON_LOCAL_TOOLS=auto"
set "ULTRON_VOICE_BACKEND=fast"
set "ULTRON_NUM_CTX=4096"
set "ULTRON_NUM_PREDICT=220"
set "OLLAMA_HOST=http://127.0.0.1:11434"
set "OLLAMA_CONTEXT_LENGTH=4096"
set "OLLAMA_KEEP_ALIVE=-1"
set "OLLAMA_NUM_PARALLEL=2"
set "OLLAMA_FLASH_ATTENTION=1"
set "OLLAMA_MAX_LOADED_MODELS=1"

rem Ensure Ollama is listening on 127.0.0.1:11434 (start headless if not running) and warm-load qwen3.5:4b on GPU
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$up = $false; try { $c = [Net.Sockets.TcpClient]::new(); $ar = $c.BeginConnect('127.0.0.1', 11434, $null, $null); if ($ar.AsyncWaitHandle.WaitOne(400) -and $c.Connected) { $up = $true }; $c.Dispose() } catch {};" ^
  "if (-not $up) { $exe = (Get-Command ollama -ErrorAction SilentlyContinue).Source; if (-not $exe) { $exe = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }; if (Test-Path $exe) { Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden; for ($i=0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 500; try { $c2 = [Net.Sockets.TcpClient]::new(); $ar2 = $c2.BeginConnect('127.0.0.1', 11434, $null, $null); if ($ar2.AsyncWaitHandle.WaitOne(300) -and $c2.Connected) { $c2.Dispose(); break }; $c2.Dispose() } catch {} } } };" ^
  "try { $b = @{ model='qwen3.5:4b'; messages=@(); keep_alive=-1; options=@{ num_ctx=4096 } } | ConvertTo-Json -Compress -Depth 3; Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/chat' -Method Post -ContentType 'application/json' -Body $b -TimeoutSec 30 | Out-Null } catch {}"

rem Launch the DELTA desktop app (tray + floating orb + OmniRoute + API + HUD)
call "%~dp0Start DELTA.cmd"
