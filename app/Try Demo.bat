@echo off
title Auto Stock Bot (demo)
cd /d "%~dp0"
call setup.bat || (pause & exit /b 1)
%PY% app.py --demo
pause
