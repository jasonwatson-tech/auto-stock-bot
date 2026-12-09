@echo off
rem Starts Auto Stock Bot with its black window visible, to see messages and errors.
title Auto Stock Bot (with window)
cd /d "%~dp0"
call setup.bat || (pause & exit /b 1)
if exist STOP del STOP
%PY% app.py %*
pause
