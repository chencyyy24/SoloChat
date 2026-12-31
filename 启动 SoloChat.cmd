@echo off
cd /d "%~dp0"
echo SoloChat - http://127.0.0.1:8765/
echo To stop the server, press Ctrl+C.
call npm.cmd run serve
if errorlevel 1 pause
