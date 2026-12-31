@echo off
setlocal
cd /d "%~dp0"
set "SOLOCHAT_PREVIEW=1"
set "SOLOCHAT_SAKURA_HOST="
set "SOLOCHAT_DATA=%~dp0.local\translation-preview"
echo SoloChat - http://127.0.0.1:8767/
echo To stop this local preview, press Ctrl+C.
".venv\Scripts\python.exe" -m uvicorn server:app --host 127.0.0.1 --port 8767 --ws-max-size 32768 --no-proxy-headers --no-access-log
if errorlevel 1 pause
