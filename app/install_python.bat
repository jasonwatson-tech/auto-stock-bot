@echo off
cd /d "%~dp0"
echo ============================================
echo  Python installer for the ATR bot
echo ============================================

py --version >nul 2>&1 && (echo Python is already installed: & py --version & goto done)

echo Installing Python 3.12 with Windows Package Manager (winget)...
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
if %errorlevel%==0 goto installed

echo winget did not work. Downloading the installer from python.org instead...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe -OutFile \"$env:TEMP\python-installer.exe\""
if not exist "%TEMP%\python-installer.exe" (
  echo Download failed. Please install Python by hand from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" on the first screen.
  goto done
)
echo Running the installer (this takes a minute or two)...
"%TEMP%\python-installer.exe" /passive InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
del "%TEMP%\python-installer.exe"

:installed
echo.
echo Python is installed.
echo NEXT: close this window, then double-click status.bat
echo (a fresh window is needed so Windows can find Python).

:done
pause
