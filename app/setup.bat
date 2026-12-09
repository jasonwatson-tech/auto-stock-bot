@echo off
rem Finds Python. The bot uses only Python's built-in parts, so nothing else gets installed
rem (Windows Smart App Control blocks add-on packages).
cd /d "%~dp0"
if exist .venv rmdir /s /q .venv
set "PY="
set "PYW="
rem 1st choice: the private copy of Python that the installer put inside this folder
if exist "%~dp0python\python.exe" (
  set PY="%~dp0python\python.exe"
  set "PYW=%~dp0python\pythonw.exe"
  exit /b 0
)
py -3 -c "import ssl, json" >nul 2>&1
if not errorlevel 1 (set "PY=py -3" & goto found)
python -c "import ssl, json" >nul 2>&1
if not errorlevel 1 (set "PY=python" & goto found)
rem not on PATH yet (e.g. just installed): look in the usual places
if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" (
  "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3 -c "import ssl, json" >nul 2>&1
  if not errorlevel 1 (set PY="%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3& goto found)
)
for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%LOCALAPPDATA%\Python\pythoncore-3*") do (
  if exist "%%~d\python.exe" (
    "%%~d\python.exe" -c "import ssl, json" >nul 2>&1
    if not errorlevel 1 (set PY="%%~d\python.exe"& goto found)
  )
)
echo Could not find Python. Run install_python.bat first, then open a new window.
exit /b 1
:found
rem pythonw.exe runs Python without a black window
rem Python writes the path of pythonw.exe to a temp file. (No "for /f" here: a ")" inside it
rem confuses cmd and stops this script.)
set "PYWRAW="
del "%TEMP%\asb_pyw.txt" >nul 2>&1
%PY% -c "import sys, os; open(os.path.join(os.environ['TEMP'], 'asb_pyw.txt'), 'w').write(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))" >nul 2>&1
if exist "%TEMP%\asb_pyw.txt" set /p PYWRAW=<"%TEMP%\asb_pyw.txt"
del "%TEMP%\asb_pyw.txt" >nul 2>&1
if defined PYWRAW if exist "%PYWRAW%" set "PYW=%PYWRAW%"
exit /b 0
