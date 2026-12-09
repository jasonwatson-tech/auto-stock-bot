"""Puts an Auto Stock Bot shortcut on the desktop. Run by 'Make Desktop Shortcut.bat'."""
import sys
from pathlib import Path

import features as F

HERE = Path(__file__).resolve().parent
NAME = "Auto Stock Bot"

if not F.IS_WINDOWS:
    sys.exit("This only works on Windows.")
desktop = F.desktop_folder()
launcher = next(iter(sorted(HERE.glob("Start*.bat"))), HERE / f"Start {NAME}.bat")
path = desktop / f"{NAME}.lnk"
if path.exists():
    path.unlink()
how = F.create_shortcut(path, target=str(launcher), workdir=str(HERE), icon=str(HERE / "icon.ico"),
                        description=f"Open {NAME}", show=7)
print(f"Done. Look for '{NAME}' on your desktop.")
print(f"  Saved to: {path}")
print(f"  Opens:    {launcher}")
print(f"  Method:   {how}")
