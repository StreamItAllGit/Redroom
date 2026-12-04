# @module: redroom.core.shortcuts
# @purpose: Windows branding, AppUserModelID, console visibility, and shortcut installer.
# @depends-on: ctypes, os, pathlib, subprocess, sys
# @exports: APP_USER_MODEL_ID, apply_app_user_model_id, set_console_window_visible, install_shortcuts
"""Windows branding, AppUserModelID, and shortcut installer for Redroom."""

import ctypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

APP_USER_MODEL_ID = "Redroom.MediaEngine"
SW_HIDE = 0
SW_SHOW = 5


def _is_truthy_env(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def is_isolated_test_environment() -> bool:
    """Returns True when running under unit tests or isolated runtime containment."""
    if "unittest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if _is_truthy_env("APP_ISOLATED_TEST") or _is_truthy_env("REDROOM_TRAY_ONLY"):
        return True
    for env_key in ("REDROOM_DATA_DIR", "DATA_DIR", "APP_HOME"):
        if (os.environ.get(env_key) or "").strip():
            return True
    return False


def get_assets_dir() -> Path:
    """Returns the canonical redroom/assets directory."""
    return Path(__file__).resolve().parents[1] / "assets"


def get_logo_png_path() -> Path:
    """Returns the path to redroom_logo.png."""
    return get_assets_dir() / "redroom_logo.png"


def get_icon_ico_path() -> Path:
    """Returns the path to redroom.ico."""
    return get_assets_dir() / "redroom.ico"


def apply_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Sets the Windows Explicit AppUserModelID so taskbar & Start Menu use Redroom's icon instead of python.exe."""
    if os.name != "nt":
        return False
    try:
        shell32 = ctypes.windll.shell32
        res = shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return res == 0
    except Exception:
        return False


def set_console_window_visibility(hide: bool) -> bool:
    """Dynamically hides or shows the background console/terminal window attached to this process."""
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        cmd_show = SW_HIDE if hide else SW_SHOW
        user32.ShowWindow(hwnd, cmd_show)
        return True
    except Exception:
        return False


def _resolve_default_install_root() -> Path:
    pkg_parent = Path(__file__).resolve().parents[2]
    if (
        pkg_parent.name.lower() == "app"
        and pkg_parent.parent != pkg_parent
        and ((pkg_parent.parent / "Redroom.exe").exists() or (pkg_parent.parent / "Launch.bat").exists())
    ):
        return pkg_parent.parent
    return pkg_parent


def ensure_windows_shortcuts(
    install_root: Path | None = None, create_start_menu: bool = True, create_launcher_lnk: bool | None = None
) -> dict[str, Any]:
    """Creates or updates Windows .lnk shortcuts with Redroom's custom .ico icon."""
    if os.name != "nt":
        return {"created": [], "ok": False}
    if install_root is None and is_isolated_test_environment():
        return {"created": [], "ok": False, "skipped": "isolated_test"}

    repo_root = Path(install_root) if install_root else _resolve_default_install_root()
    run_exe = repo_root / "Redroom.exe"
    run_bat = repo_root / "Launch.bat"
    target_bin = run_exe if run_exe.exists() else run_bat
    if not target_bin.exists():
        return {"created": [], "ok": False}

    is_standard12_release = (repo_root / "app" / "redroom").exists() and target_bin.exists()
    ico_path = repo_root / "app" / "redroom" / "assets" / "redroom.ico"
    if not ico_path.exists():
        ico_path = repo_root / "redroom" / "assets" / "redroom.ico"
    if not ico_path.exists():
        ico_path = get_icon_ico_path()

    # Clean release root has Redroom.exe as sole root binary; do not drop a root .lnk unless explicitly requested
    eff_create_root_lnk = (not is_standard12_release) if create_launcher_lnk is None else bool(create_launcher_lnk)

    targets = []
    if eff_create_root_lnk and repo_root.exists():
        targets.append(repo_root / "Redroom Media Engine.lnk")

    if create_start_menu:
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            start_programs = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if start_programs.exists():
                targets.append(start_programs / "Redroom Media Engine.lnk")

    if not targets or not ico_path.exists():
        return {"created": [], "ok": False}

    created = []
    ps_lines = ["$ws = New-Object -ComObject WScript.Shell"]
    ps_target = str(target_bin).replace("'", "''")
    ps_work = str(repo_root).replace("'", "''")
    ps_icon = f"{str(ico_path).replace(chr(39), chr(39) * 2)},0"
    ps_args = "" if target_bin.suffix.lower() == ".exe" else "--no-pause"
    win_style = 1 if target_bin.suffix.lower() == ".exe" else 7

    for lnk in targets:
        ps_lnk = str(lnk).replace("'", "''")
        ps_lines.append(
            f"$s = $ws.CreateShortcut('{ps_lnk}'); "
            f"$s.TargetPath = '{ps_target}'; "
            f"$s.Arguments = '{ps_args}'; "
            f"$s.WorkingDirectory = '{ps_work}'; "
            f"$s.IconLocation = '{ps_icon}'; "
            f"$s.WindowStyle = {win_style}; "
            f"$s.Description = 'Redroom Autonomous Media Processing & Matching Engine (:5180)'; "
            f"$s.Save()"
        )
        created.append(str(lnk))

    ps_script = "; ".join(ps_lines)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            timeout=15,
            creationflags=0x08000000,
        )
        return {"created": created, "ok": res.returncode == 0}
    except Exception:
        return {"created": [], "ok": False}
