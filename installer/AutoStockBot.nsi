; Auto Stock Bot - one-file Windows installer (Setup.exe)
;
; Built automatically by GitHub Actions (.github/workflows/release.yml):
;     makensis /DVERSION=1.7.2 installer\AutoStockBot.nsi
;
; It uses only NSIS's built-in pages (no plugin DLLs), so every file Windows runs
; from it is either this signed Setup.exe or Python itself, which python.org signs.
; The real installing is done by "Install Auto Stock Bot.bat", the same script that
; ships in the zip, so the two downloads behave identically.

Unicode true
!ifndef VERSION
  !define VERSION "0.0.0"
!endif

Name "Auto Stock Bot ${VERSION}"
OutFile "..\AutoStockBot-Setup-${VERSION}.exe"
Icon "..\app\icon.ico"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ShowInstDetails nevershow
AutoCloseWindow true
BrandingText "Auto Stock Bot ${VERSION} - practice money only"
Caption "Install Auto Stock Bot ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Auto Stock Bot"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Auto Stock Bot installer"
VIAddVersionKey "LegalCopyright" "MIT License, jasonwatson-tech"
VIAddVersionKey "CompanyName" "Auto Stock Bot project"

; Page 1: what it does, what it changes, and the privacy policy (shown before installing)
LicenseText "Please read this before installing." "I understand - Install"
LicenseData "SETUP-NOTICE.txt"
Page license
Page instfiles

Section "Install"
  SetOutPath "$TEMP\AutoStockBotSetup"
  File "Install Auto Stock Bot.bat"
  File "README - Start here.txt"
  SetOutPath "$TEMP\AutoStockBotSetup\app"
  File /r /x "__pycache__" /x ".env" /x "logs" /x "*.json" /x "*.csv" "..\app\*.*"
  DetailPrint "Running the installer..."
  ; Opens the installer window, which asks for the Alpaca keys and shows progress.
  ExecWait '"$SYSDIR\cmd.exe" /c ""$TEMP\AutoStockBotSetup\Install Auto Stock Bot.bat""' $0
  SetOutPath "$TEMP"
  RMDir /r "$TEMP\AutoStockBotSetup"
  IntCmp $0 0 done
    MessageBox MB_ICONEXCLAMATION "The installer didn't finish (code $0). Check that you're online, then run Setup again."
  done:
SectionEnd
