@echo off
rem Starts Auto Stock Bot in the background (no black window).
cd /d "%~dp0"
call setup.bat || (pause & exit /b 1)
if "%~1"=="" if exist STOP del STOP
if not defined PYW goto with_window
start "" "%PYW%" app.py %*
rem wait up to 20 seconds for the dashboard to answer
for /l %%i in (1,1,20) do (
  timeout /t 1 /nobreak >nul
  curl -s -o nul http://127.0.0.1:8765/api/state && exit /b 0
)
echo Auto Stock Bot didn't start in the background. Starting it here so you can see why...
:with_window
%PY% app.py %*
pause
