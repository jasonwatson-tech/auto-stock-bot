"""
Used by the installer and uninstaller (not needed day to day).

    python install_helper.py install     shortcuts + an entry in Windows' Apps list
    python install_helper.py keys        asks for the Alpaca paper keys (skipped if they're already saved)
    python install_helper.py uninstall   removes them again
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import features as F

HERE = Path(__file__).resolve().parent
NAME = "Auto Stock Bot"
VERSION = "1.11.0"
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


def ask_keys():
    """Asks for the Alpaca paper keys in the installer window and checks them with Alpaca."""
    env = HERE / ".env"
    if env.exists():
        print("  Your Alpaca keys are already saved. Nothing to do.")
        return
    print()
    try:
        import config
        one_click = bool(config.ALPACA_OAUTH_CLIENT_ID and config.ALPACA_OAUTH_CLIENT_SECRET)
    except Exception:
        one_click = False
    if one_click:
        print("  EASIEST: just press Enter now. When the app opens, click")
        print("  'Connect with Alpaca', sign in on Alpaca's page and click Allow.")
        print("  No keys to copy.")
        print()
        print("  Or, if you already have your API keys, paste them below.")
    print("  Connect your free Alpaca PRACTICE (paper) account.")
    print("  No account yet? Sign up free at https://alpaca.markets (no money needed).")
    print()
    print("  1. Sign in at https://app.alpaca.markets")
    print("  2. In the UPPER-LEFT corner, choose your Paper Trading account")
    print("     (its number starts with PA).")
    print("  3. On the Home page, find the 'API Keys' box on the right and click")
    print("     'Generate New Keys'.")
    print("  4. Copy the API Key ID (starts with PK) and the Secret Key.")
    print("     Alpaca shows the Secret Key only once, so copy it right away.")
    print()
    print("  To paste here: right-click in this window, or press Ctrl+V.")
    print("  To skip and do this later in the app: just press Enter.")
    import broker
    for attempt in range(3):
        print()
        key = input("  API Key (starts with PK): ").strip()
        if not key:
            print("  OK. The app will help you connect when it opens.")
            return
        if not key.startswith("PK"):
            print("  That isn't a paper key. Paper keys start with PK.")
            print("  Check that Alpaca says 'Paper' at the top left, then try again.")
            continue
        secret = input("  Secret Key: ").strip()
        if not secret:
            print("  The secret key is needed too.")
            continue
        import os
        os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"] = key, secret
        print("  Checking with Alpaca...")
        try:
            acct = broker.AlpacaBroker().account()
        except Exception as ex:
            print(f"  Alpaca didn't accept those keys ({ex}).")
            print("  Copy both keys again (the secret is shown only once, so you may need to make new ones).")
            continue
        env.write_text(f"ALPACA_API_KEY={key}\nALPACA_SECRET_KEY={secret}\n", encoding="utf-8")
        print(f"  Connected! Your practice account has ${float(acct['equity']):,.0f}.")
        print("  The keys are saved only on this computer.")
        return
    print()
    print("  Let's leave it for now. The app will ask for your keys when it opens.")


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
    {"install": install, "keys": ask_keys, "uninstall": uninstall}[sys.argv[1] if len(sys.argv) > 1 else "install"]()
