"""
Used by the installer and uninstaller (not needed day to day).

    python install_helper.py install     shortcuts + an entry in Windows' Apps list
    python install_helper.py uninstall   removes them again
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import features as F

HERE = Path(__file__).resolve().parent
NAME = "Auto Stock Bot"
VERSION = "1.7.0"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoStockBot"
LAUNCHER = HERE / f"Start {NAME}.bat"
UNINSTALLER = HERE / f"Uninstall {NAME}.bat"
ICON = HERE / "icon.ico"


def _link(folder: Path | None, name: str, target: Path, args: str = "", show: int = 7, desc: str = ""):
    if not folder:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.lnk"
    if path.exists():
        path.unlink()
    F.create_shortcut(path, str(target), args, str(HERE), str(ICON), desc or f"Open {NAME}", show)
    return path


def _remove(folder: Path | None, name: str):
    if folder and (folder / f"{name}.lnk").exists():
        (folder / f"{name}.lnk").unlink()


def import_old_copy():
    """If this is a fresh install, bring over keys, settings and history from an older
    Auto Stock Bot folder in Documents (for people who used the zip version before)."""
    if (HERE / ".env").exists():
        return
    docs = Path.home() / "Documents"
    candidates = []
    for depth in ("*", "*/*", "*/*/*"):
        for env in docs.glob(f"{depth}/.env"):
            folder = env.parent
            if (folder / "app.py").exists() and (folder / "strategy.py").exists() and folder != HERE:
                candidates.append(folder)
    if not candidates:
        return
    old = max(candidates, key=lambda f: (f / ".env").stat().st_mtime)
    for name in [".env", "settings.json"] + [p.name for p in old.glob("trade_log*.csv")]:
        if (old / name).exists() and not (HERE / name).exists():
            shutil.copy2(old / name, HERE / name)
    print(f"  Brought over your keys, settings and history from {old}")
    print(f"  (You can delete that old folder once you're happy with the new install.)")


def install():
    import_old_copy()
    desktop = _link(F.desktop_folder(), NAME, LAUNCHER)
    programs = F._known_folder(0x02)  # Start menu > Programs
    _link(programs, NAME, LAUNCHER)
    _link(programs, f"Uninstall {NAME}", UNINSTALLER, show=1, desc=f"Remove {NAME} from this computer")
    startup = F.startup_folder()
    if startup and (startup / f"{NAME}.lnk").exists():   # keep "start with Windows", pointed at this copy
        _link(startup, NAME, LAUNCHER, "--no-browser")
    import winreg
    size_kb = sum(f.stat().st_size for f in HERE.rglob("*") if f.is_file()) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
        for name, value in {
            "DisplayName": NAME,
            "DisplayVersion": VERSION,
            "Publisher": NAME,
            "DisplayIcon": str(ICON),
            "InstallLocation": str(HERE),
            "UninstallString": f'cmd.exe /c ""{UNINSTALLER}""',
        }.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name, value in {"NoModify": 1, "NoRepair": 1, "EstimatedSize": size_kb}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
    print(f"  Desktop shortcut: {desktop}")
    print(f"  Start menu: {NAME}, Uninstall {NAME}")
    print(f"  Listed in Settings > Apps as '{NAME}'")


def uninstall():
    _remove(F.desktop_folder(), NAME)
    programs = F._known_folder(0x02)
    _remove(programs, NAME)
    _remove(programs, f"Uninstall {NAME}")
    _remove(F.startup_folder(), NAME)
    import winreg
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except FileNotFoundError:
        pass
    print("  Shortcuts and the Apps list entry removed.")


if __name__ == "__main__":
    if not F.IS_WINDOWS:
        sys.exit("This only works on Windows.")
    {"install": install, "uninstall": uninstall}[sys.argv[1] if len(sys.argv) > 1 else "install"]()
