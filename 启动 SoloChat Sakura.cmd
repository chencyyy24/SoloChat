@echo off
setlocal
cd /d "%~dp0"
set "SOLOCHAT_SAKURA_HOST=solo.example.nyat.app:12345"
set "SOLOCHAT_DATA=%~dp0.local\sakura"
set "SOLOCHAT_SAKURA_TRANSLATION=1"
echo SoloChat - https://%SOLOCHAT_SAKURA_HOST%/
echo Keep the SoloChat tunnel online in SakuraFrp. Press Ctrl+C to stop this server.
".venv\Scripts\python.exe" -m uvicorn server:app --host 127.0.0.1 --port 8766 --ws-max-size 32768 --no-proxy-headers --no-access-log
if errorlevel 1 pause
