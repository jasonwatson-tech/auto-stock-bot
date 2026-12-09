@echo off
cd /d "%~dp0"
call setup.bat || (pause & exit /b 1)
%PY% make_shortcut.py
pause
