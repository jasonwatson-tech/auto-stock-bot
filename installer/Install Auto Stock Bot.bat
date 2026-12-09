@echo off
setlocal
title Install Auto Stock Bot
color 0F
cd /d "%~dp0"
set "SRC=%~dp0app"
set "DEST=%LOCALAPPDATA%\Auto Stock Bot"
set "PYDIR=%DEST%\python"
cls
echo.
echo   ==========================================================
echo                  Installing Auto Stock Bot
echo   ==========================================================
echo.
echo   This takes about a minute. You don't need to do anything
echo   until it says Done. It uses practice money only.
echo.
if not exist "%SRC%\app.py" (
  echo   Oops: the app files are missing.
  echo   Right-click the downloaded zip, choose "Extract All", then
  echo   double-click "Install Auto Stock Bot" inside the new folder.
  echo.
  pause
  exit /b 1
)

rem ---- an older copy that is running must be shut down first
:waitclosed
curl -s -o nul http://127.0.0.1:8765/api/state >nul 2>&1
if not errorlevel 1 (
  echo   Auto Stock Bot is open right now. Please close it first:
  echo   in its dashboard, click Settings, then "Shut down".
  echo   Then come back to this window and press any key.
  pause >nul
  goto waitclosed
)

echo   [1/6] Copying the app...
robocopy "%SRC%" "%DEST%" /E /R:2 /W:1 /NFL /NDL /NJH /NJS /NP /XF .env settings.json "trade_log*.csv" /XD logs python >nul
if errorlevel 8 (
  echo   Copying failed. Restart the computer and try again.
  pause
  exit /b 1
)

echo   [2/6] Getting Python ^(free, official, kept inside the app folder^)...
if exist "%PYDIR%\python.exe" "%PYDIR%\python.exe" -c "import ssl" >nul 2>&1 && goto python_ready
if exist "%PYDIR%" rmdir /s /q "%PYDIR%"
mkdir "%PYDIR%" >nul 2>&1
set "PYZIP=%TEMP%\asb-python-embed.zip"
del "%PYZIP%" >nul 2>&1
for %%u in (https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip https://www.python.org/ftp/python/3.13.1/python-3.13.1-embed-amd64.zip) do (
  if not exist "%PYZIP%" (
    curl -s -f -L --retry 2 -o "%PYZIP%" %%u >nul 2>&1
    if not exist "%PYZIP%" powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%%u' -OutFile $env:PYZIP } catch {}" >nul 2>&1
  )
)
if not exist "%PYZIP%" goto python_fallback
tar -xf "%PYZIP%" -C "%PYDIR%" >nul 2>&1
del "%PYZIP%" >nul 2>&1
if not exist "%PYDIR%\python.exe" goto python_fallback
rem let this private Python find the app's own files (one folder up)
set "ZIPNAME="
for %%z in ("%PYDIR%\python3*.zip") do set "ZIPNAME=%%~nxz"
for %%f in ("%PYDIR%\python3*._pth") do (
  > "%%~f" echo %ZIPNAME%
  >> "%%~f" echo .
  >> "%%~f" echo ..
)
"%PYDIR%\python.exe" -c "import ssl, json, ctypes, winreg, http.server, features" >nul 2>&1
if errorlevel 1 goto python_fallback
goto python_ready

:python_fallback
rem the download didn't work: use a Python that is already installed, or install one
if exist "%PYDIR%" rmdir /s /q "%PYDIR%"
call "%DEST%\setup.bat" >nul 2>&1
if defined PY goto python_found
echo         Downloading didn't work, so installing Python with Windows instead...
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements --silent >nul 2>&1
call "%DEST%\setup.bat" >nul 2>&1
if defined PY goto python_found
echo.
echo   Python couldn't be set up. Check that the computer is connected
echo   to the internet, then run this installer again.
pause
exit /b 1

:python_ready
call "%DEST%\setup.bat" >nul 2>&1
:python_found
cd /d "%~dp0"

echo   [3/6] Telling Windows these files are safe...
powershell -NoProfile -Command "Get-ChildItem -LiteralPath $env:DEST -Recurse -File | Unblock-File" >nul 2>&1

echo   [4/6] Adding the Auto Stock Bot icon to your desktop and Start menu...
%PY% "%DEST%\install_helper.py" install
if errorlevel 1 echo         ^(Shortcuts couldn't be made. You can still open it from "%DEST%".^)

echo   [5/6] Connecting your Alpaca practice account...
%PY% "%DEST%\install_helper.py" keys
echo.
echo   [6/6] Opening Auto Stock Bot...
start "" "%DEST%\Start Auto Stock Bot.bat"
echo.
echo   ==========================================================
echo     Done! Auto Stock Bot opens in your web browser shortly.
echo.
if not exist "%DEST%\.env" echo     Next: paste your Alpaca paper keys when it asks.
if exist "%DEST%\.env" echo     Next: press Start in the app to let the bot watch the market.
echo     Later: open it with the Auto Stock Bot icon on your desktop.
echo   ==========================================================
echo.
echo   This window closes by itself in 30 seconds.
timeout /t 30 >nul
