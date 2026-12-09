@echo off
setlocal
rem Removes Auto Stock Bot. It copies itself to the temp folder first, so it can delete its own folder.
if /i not "%~1"=="--from-temp" (
  set "ASB_DIR=%~dp0"
  copy /y "%~f0" "%TEMP%\asb_uninstall.bat" >nul
  start "Uninstall Auto Stock Bot" cmd /c "%TEMP%\asb_uninstall.bat" --from-temp
  exit /b
)
title Uninstall Auto Stock Bot
echo.
echo  ================================================
echo   Uninstall Auto Stock Bot
echo  ================================================
echo.
echo  This removes Auto Stock Bot from this computer:
echo  the app, its shortcuts and its entry in Settings ^> Apps.
echo  Your Alpaca practice account is not touched. Any stocks you own
echo  stay there, still protected by their safety stops.
echo.
choice /c YN /m "Remove Auto Stock Bot"
if errorlevel 2 exit /b 0
:waitclosed
curl -s -o nul http://127.0.0.1:8765/api/state
if not errorlevel 1 (
  echo.
  echo  Auto Stock Bot is still running. In its dashboard, open Settings and press "Shut down".
  echo  Then come back here and press any key.
  pause >nul
  goto waitclosed
)
call "%ASB_DIR%setup.bat" >nul 2>&1
if defined PY %PY% "%ASB_DIR%install_helper.py" uninstall
echo.
choice /c YN /m "Keep a copy of your trade history and settings in Documents\Auto Stock Bot backup"
if errorlevel 2 goto remove
set "BK=%USERPROFILE%\Documents\Auto Stock Bot backup"
mkdir "%BK%" >nul 2>&1
copy /y "%ASB_DIR%trade_log*.csv" "%BK%\" >nul 2>&1
copy /y "%ASB_DIR%settings.json" "%BK%\" >nul 2>&1
xcopy /e /i /y /q "%ASB_DIR%logs" "%BK%\logs" >nul 2>&1
echo  Saved to %BK%
echo  (Your Alpaca keys were not copied. If you reinstall, paste them again or make new ones.)
:remove
cd /d "%TEMP%"
rmdir /s /q "%ASB_DIR%"
echo.
if exist "%ASB_DIR%" (
  echo  Some files could not be removed. Restart the computer and run this again,
  echo  or delete this folder yourself: %ASB_DIR%
) else (
  echo  Auto Stock Bot has been removed.
)
echo.
pause
