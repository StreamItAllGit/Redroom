"""Background Daemon, Chromeless App-Window Launcher & Windows Autostart Manager for Redroom (:5180)."""
import argparse
import json
import atexit
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from redroom import __version__
from redroom.core.config import (
    CREATE_NO_WINDOW,
    RedroomConfig,
    configure_runtime_environment,
    is_pid_alive,
    safe_unlink,
)
from redroom.core.shortcuts import apply_app_user_model_id, is_sandbox_or_test_environment
from redroom.web import DEFAULT_WEB_HOST, DEFAULT_WEB_PORT

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
AUTOSTART_VBS_NAME = "RedroomEngine.vbs"
_DEVNULL_HANDLES: List[Any] = []


def _close_devnull_handles() -> None:
    while _DEVNULL_HANDLES:
        handle = _DEVNULL_HANDLES.pop()
        try:
            handle.close()
        except OSError:
            continue


atexit.register(_close_devnull_handles)


def ensure_windowless_stdio() -> None:
    """Binds `sys.stdout` / `sys.stderr` to `os.devnull` under `pythonw.exe` where stdio streams are `None`."""
    for attr in ("stdout", "stderr"):
        if getattr(sys, attr, None) is None:
            fd = os.open(os.devnull, os.O_WRONLY)
            handle = os.fdopen(fd, "w", encoding="utf-8", errors="replace")
            _DEVNULL_HANDLES.append(handle)
            setattr(sys, attr, handle)


def get_pid_file(config: Optional[RedroomConfig] = None, port: Optional[int] = None) -> Path:
    cfg = config or RedroomConfig.load()
    eff_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    if eff_port != DEFAULT_WEB_PORT:
        return Path(cfg.cache_dir) / f"redroom_web_{eff_port}.pid"
    return Path(cfg.cache_dir) / "redroom_web.pid"


def probe_health(port: int = DEFAULT_WEB_PORT, timeout: float = 0.85) -> Optional[Dict[str, Any]]:
    """Probes `GET http://127.0.0.1:<port>/api/health` and returns JSON payload if healthy."""
    try:
        resp = requests.get(f"http://127.0.0.1:{int(port)}/api/health", timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and data.get("app") == "redroom":
                return data
    except Exception:
        return None
    return None


def get_daemon_status(config: Optional[RedroomConfig] = None, port: Optional[int] = None) -> Dict[str, Any]:
    cfg = config or RedroomConfig.load()
    eff_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    health = probe_health(port=eff_port)
    pid_file = get_pid_file(cfg, port=eff_port)
    recorded_pid = 0
    if pid_file.exists():
        try:
            recorded_pid = int(json.loads(pid_file.read_text(encoding="utf-8")).get("pid", 0) or 0)
        except Exception:
            recorded_pid = 0

    if health is not None:
        return {
            "running": True,
            "pid": int(health.get("pid") or recorded_pid or 0),
            "port": eff_port,
            "version": health.get("version", __version__),
            "url": f"http://127.0.0.1:{eff_port}",
            "watcher_active": bool(health.get("watcher_active", False)),
            "autostart": get_windows_autostart_status(),
        }

    return {
        "running": False,
        "pid": recorded_pid if (recorded_pid and is_pid_alive(recorded_pid)) else 0,
        "port": eff_port,
        "version": __version__,
        "url": f"http://127.0.0.1:{eff_port}",
        "watcher_active": False,
        "autostart": get_windows_autostart_status(),
    }


def _find_chromeless_browser_exe() -> Optional[str]:
    """Finds Edge or Chrome on Windows so Redroom opens as a native-feeling chromeless `--app=` window."""
    if os.name == "nt":
        candidates = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        for c in candidates:
            if c and Path(c).exists():
                return c
    for name in ("msedge", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def launch_browser_window(url: str, app_mode: bool = True) -> bool:
    """Opens `url` in a chromeless `--app=` desktop window (0 MB UI RAM once closed) or default browser."""
    if app_mode:
        exe = _find_chromeless_browser_exe()
        if exe:
            flags = CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--new-window"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
                return True
            except OSError:
                pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _resolve_background_python_exe() -> str:
    """Prefers `pythonw.exe` next to `sys.executable` on Windows so daemon runs with zero console window."""
    cur = Path(sys.executable)
    if os.name == "nt" and cur.name.lower() == "python.exe":
        pyw = cur.with_name("pythonw.exe")
        if pyw.exists():
            return str(pyw)
    return str(cur)


def start_daemon(
    config: Optional[RedroomConfig] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    with_tray: bool = True,
    wait_ready: bool = True,
) -> Dict[str, Any]:
    """Starts the Redroom background web daemon + system tray if not already running."""
    cfg = config or RedroomConfig.load()
    bind_host = host or getattr(cfg, "web_host", DEFAULT_WEB_HOST) or DEFAULT_WEB_HOST
    bind_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)

    existing = probe_health(port=bind_port)
    if existing is not None:
        return {
            "ok": True,
            "already_running": True,
            "pid": existing.get("pid"),
            "port": bind_port,
            "url": f"http://127.0.0.1:{bind_port}",
        }

    # Clean up any portless zombie PID recorded in pid_file before spawning a fresh daemon
    stale_pid_file = get_pid_file(cfg, port=bind_port)
    if stale_pid_file.exists():
        try:
            stale_pid = int(json.loads(stale_pid_file.read_text(encoding="utf-8")).get("pid", 0) or 0)
            if stale_pid and stale_pid != os.getpid() and is_pid_alive(stale_pid):
                try:
                    import psutil
                    p_stale = psutil.Process(stale_pid)
                    p_stale.kill()
                    p_stale.wait(timeout=2.0)
                except Exception:
                    pass
        except Exception:
            pass
        safe_unlink(stale_pid_file)

    repo_root = Path(__file__).resolve().parents[2]
    py_exe = _resolve_background_python_exe()
    eff_tray = bool(with_tray and not getattr(cfg, "headless", False))
    cmd: List[str] = [
        py_exe,
        "-m",
        "redroom.web.daemon",
        "--run-foreground",
        "--host",
        bind_host,
        "--port",
        str(bind_port),
    ]
    if not eff_tray:
        cmd.append("--no-tray")
    if getattr(cfg, "data_dir", None) is not None:
        cmd.extend(["--data-dir", str(cfg.data_dir)])
    if getattr(cfg, "config_file", None) is not None and (
        os.environ.get("REDROOM_CONFIG_FILE") or os.environ.get("CONFIG_FILE") or getattr(cfg, "data_dir", None) is not None
    ):
        cmd.extend(["--config", str(cfg.config_file)])
    if getattr(cfg, "_log_dir_explicit", False) and getattr(cfg, "log_dir", None) is not None:
        cmd.extend(["--log-dir", str(cfg.log_dir)])
    if getattr(cfg, "test_mode", False):
        cmd.append("--test-mode")
    if getattr(cfg, "headless", False):
        cmd.append("--headless")

    child_env = os.environ.copy()
    existing_pypath = (child_env.get("PYTHONPATH") or "").strip()
    child_env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pypath}" if existing_pypath else str(repo_root)
    if getattr(cfg, "data_dir", None) is not None:
        child_env["REDROOM_DATA_DIR"] = str(cfg.data_dir)
        child_env["DATA_DIR"] = str(cfg.data_dir)
    if getattr(cfg, "_log_dir_explicit", False) and getattr(cfg, "log_dir", None) is not None:
        child_env["REDROOM_LOG_DIR"] = str(cfg.log_dir)
        child_env["LOG_DIR"] = str(cfg.log_dir)
    if getattr(cfg, "test_mode", False):
        child_env["REDROOM_TEST_MODE"] = "1"
    if getattr(cfg, "headless", False):
        child_env["REDROOM_HEADLESS"] = "1"

    is_pythonw = Path(py_exe).name.lower() == "pythonw.exe"
    base_flags = 0
    if os.name == "nt":
        base_flags = CREATE_NEW_PROCESS_GROUP | (0 if is_pythonw else CREATE_NO_WINDOW)

    proc = None
    if os.name == "nt":
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(repo_root),
                env=child_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=base_flags | CREATE_BREAKAWAY_FROM_JOB,
                close_fds=True,
            )
        except OSError:
            proc = None
    if proc is None:
        proc = subprocess.Popen(
            cmd,
            cwd=str(repo_root),
            env=child_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=base_flags,
            close_fds=True,
        )

    if wait_ready:
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            h = probe_health(port=bind_port, timeout=0.5)
            if h is not None:
                return {
                    "ok": True,
                    "already_running": False,
                    "pid": h.get("pid", proc.pid),
                    "port": bind_port,
                    "url": f"http://127.0.0.1:{bind_port}",
                }
            rc = proc.poll()
            if rc is not None and rc != 0:
                break
            time.sleep(0.2)

        final_h = probe_health(port=bind_port, timeout=0.5)
        if final_h is not None:
            return {
                "ok": True,
                "already_running": False,
                "pid": final_h.get("pid", proc.pid),
                "port": bind_port,
                "url": f"http://127.0.0.1:{bind_port}",
            }

        # Timed out or exited before binding: terminate child process so zero orphan pythonw.exe processes leak
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2.0)
        except Exception:
            pass
        safe_unlink(get_pid_file(cfg, port=bind_port))
        return {
            "ok": False,
            "already_running": False,
            "pid": proc.pid,
            "port": bind_port,
            "url": f"http://127.0.0.1:{bind_port}",
            "error": f"Timed out waiting for Redroom daemon on 127.0.0.1:{bind_port}",
        }

    return {
        "ok": probe_health(port=bind_port) is not None,
        "already_running": False,
        "pid": proc.pid,
        "port": bind_port,
        "url": f"http://127.0.0.1:{bind_port}",
    }


def stop_daemon(config: Optional[RedroomConfig] = None, port: Optional[int] = None) -> Dict[str, Any]:
    """Gracefully stops a running Redroom background daemon."""
    cfg = config or RedroomConfig.load()
    eff_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    pid_file = get_pid_file(cfg, port=eff_port)

    health = probe_health(port=eff_port)
    target_pid = int(health.get("pid", 0)) if health else 0
    if not target_pid and pid_file.exists():
        try:
            target_pid = int(json.loads(pid_file.read_text(encoding="utf-8")).get("pid", 0) or 0)
        except Exception:
            target_pid = 0

    if health is not None:
        try:
            requests.post(f"http://127.0.0.1:{eff_port}/api/v1/system/shutdown", timeout=2.0)
        except Exception:
            pass

    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if probe_health(port=eff_port, timeout=0.35) is None and (not target_pid or not is_pid_alive(target_pid)):
            safe_unlink(pid_file)
            return {"ok": True, "stopped": True, "pid": target_pid, "port": eff_port}
        time.sleep(0.2)

    try:
        import psutil
        self_pid = os.getpid()
        pids_to_stop = []
        if target_pid and target_pid != self_pid and is_pid_alive(target_pid):
            pids_to_stop.append(target_pid)
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                p_pid = int(proc.info.get("pid") or 0)
                if p_pid in (0, self_pid) or p_pid in pids_to_stop:
                    continue
                cmdline_str = " ".join(proc.info.get("cmdline") or []).lower()
                if "redroom.web.daemon" in cmdline_str:
                    if f"--port {eff_port}" in cmdline_str or (eff_port == DEFAULT_WEB_PORT and "--port " not in cmdline_str):
                        pids_to_stop.append(p_pid)
                        if not target_pid:
                            target_pid = p_pid
            except Exception:
                continue
        for p_pid in pids_to_stop:
            try:
                p = psutil.Process(p_pid)
                p.terminate()
                try:
                    p.wait(timeout=2.0)
                except Exception:
                    p.kill()
                    p.wait(timeout=2.0)
            except Exception:
                pass
    except Exception:
        pass

    safe_unlink(pid_file)
    return {"ok": True, "stopped": True, "pid": target_pid, "port": eff_port}


def restart_daemon(
    config: Optional[RedroomConfig] = None,
    port: Optional[int] = None,
    with_tray: bool = True,
    open_window: bool = False,
) -> Dict[str, Any]:
    cfg = config or RedroomConfig.load()
    eff_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    stop_daemon(config=cfg, port=eff_port)
    time.sleep(0.3)
    res = start_daemon(config=cfg, port=eff_port, with_tray=with_tray, wait_ready=True)
    if open_window and res.get("ok") and not getattr(cfg, "headless", False):
        url = res.get("url") or f"http://127.0.0.1:{eff_port}"
        res["window_opened"] = launch_browser_window(url, app_mode=True)
    return res


def open_desktop_window(
    config: Optional[RedroomConfig] = None,
    port: Optional[int] = None,
    app_mode: bool = True,
    with_tray: bool = True,
) -> Dict[str, Any]:
    """Ensures the Redroom background daemon is running and opens the chromeless desktop app window."""
    cfg = config or RedroomConfig.load()
    eff_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    res = start_daemon(config=cfg, port=eff_port, with_tray=with_tray, wait_ready=True)
    url = res.get("url") or f"http://127.0.0.1:{eff_port}"
    if not res.get("ok") or getattr(cfg, "headless", False):
        return {**res, "window_opened": False}
    opened = launch_browser_window(url, app_mode=app_mode)
    return {**res, "window_opened": opened}


def _get_startup_vbs_path() -> Optional[Path]:
    if os.name != "nt":
        return None
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return None
    startup_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return startup_dir / AUTOSTART_VBS_NAME


def get_windows_autostart_status() -> Dict[str, Any]:
    vbs = _get_startup_vbs_path()
    enabled = bool(vbs and vbs.exists())
    return {"supported": os.name == "nt", "enabled": enabled, "path": str(vbs) if vbs else ""}


def install_windows_autostart(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Installs a windowless Startup VBS launcher so Redroom's tray daemon starts silently on Windows login."""
    if repo_root is None and is_sandbox_or_test_environment():
        return {"ok": False, "enabled": False, "error": "Autostart installation is disabled in sandbox/test mode."}
    vbs = _get_startup_vbs_path()
    if vbs is None:
        return {"ok": False, "enabled": False, "error": "Windows Startup folder unavailable."}

    target_root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[2]
    if (target_root / "app" / "redroom" / "__init__.py").exists():
        target_root = target_root / "app"

    py_exe = _resolve_background_python_exe()
    vbs_body = (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.CurrentDirectory = "{target_root}"\n'
        f'WshShell.Run """{py_exe}"" -m redroom.web.daemon --run-foreground", 0, False\n'
    )
    try:
        vbs.parent.mkdir(parents=True, exist_ok=True)
        vbs.write_text(vbs_body, encoding="utf-8")
        return {"ok": True, "enabled": True, "path": str(vbs)}
    except OSError as exc:
        return {"ok": False, "enabled": False, "error": str(exc)}


def remove_windows_autostart() -> Dict[str, Any]:
    vbs = _get_startup_vbs_path()
    if vbs and vbs.exists():
        safe_unlink(vbs)
    return {"ok": True, "enabled": False, "path": str(vbs) if vbs else ""}


def run_foreground_server(
    config: Optional[RedroomConfig] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    with_tray: bool = True,
    open_window: bool = False,
) -> None:
    """Runs Uvicorn + optional Win32 System Tray in the current process."""
    ensure_windowless_stdio()
    import uvicorn
    from redroom.web.orchestrator import RedroomWebOrchestrator
    from redroom.web.server import create_web_app
    from redroom.web.tray import RedroomSystemTray

    apply_app_user_model_id()
    cfg = config or RedroomConfig.load()
    bind_host = host or getattr(cfg, "web_host", DEFAULT_WEB_HOST) or DEFAULT_WEB_HOST
    bind_port = int(port or getattr(cfg, "web_port", DEFAULT_WEB_PORT) or DEFAULT_WEB_PORT)
    cfg.web_host = bind_host
    cfg.web_port = bind_port

    orchestrator = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
    app = create_web_app(config=cfg, orchestrator=orchestrator)

    uv_config = uvicorn.Config(
        app=app,
        host=bind_host,
        port=bind_port,
        log_level="warning",
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(uv_config)

    from redroom.web.tray import is_managed_by_mother

    tray: Optional[RedroomSystemTray] = None
    eff_tray = bool(with_tray and not getattr(cfg, "headless", False) and not is_managed_by_mother())
    if eff_tray and os.name == "nt":
        tray = RedroomSystemTray(
            port=bind_port,
            on_open_app=lambda: launch_browser_window(f"http://127.0.0.1:{bind_port}", app_mode=True),
            is_watcher_active=lambda: orchestrator.watcher_active,
            on_toggle_watcher=lambda: orchestrator.set_watcher(not orchestrator.watcher_active),
            on_clean_temp=lambda: orchestrator.clean_temp_files(dry_run=False, max_age_hours=0.0),
            get_log_dir=lambda: Path(cfg.log_dir),
            on_shutdown=lambda: orchestrator.shutdown_engine(),
            get_live_status=lambda: orchestrator.get_tray_status(),
        )
        if hasattr(orchestrator, "set_tray_notifier"):
            orchestrator.set_tray_notifier(tray.show_balloon)
        tray.start()

    def _request_uvicorn_exit() -> None:
        if tray is not None:
            tray.stop()
        server.should_exit = True
        if "unittest" not in sys.modules and not os.environ.get("PYTEST_CURRENT_TEST"):
            watchdog = threading.Timer(2.5, lambda: os._exit(0))
            watchdog.daemon = True
            watchdog.start()

    orchestrator.register_shutdown_callback(_request_uvicorn_exit)

    pid_file = get_pid_file(cfg, port=bind_port)
    try:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": os.getpid(), "port": bind_port, "started_at": time.time()}),
            encoding="utf-8",
        )
    except OSError:
        pass

    if open_window and not getattr(cfg, "headless", False):
        def _delayed_open() -> None:
            for _ in range(80):
                if probe_health(port=bind_port, timeout=0.3) is not None:
                    launch_browser_window(f"http://127.0.0.1:{bind_port}", app_mode=True)
                    return
                time.sleep(0.25)
        threading.Thread(target=_delayed_open, daemon=True).start()

    try:
        server.run()
    finally:
        if tray is not None:
            tray.stop()
        safe_unlink(pid_file)
        if "unittest" not in sys.modules and not os.environ.get("PYTEST_CURRENT_TEST"):
            os._exit(0)


def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="Redroom Background Web Daemon")
    parser.add_argument("--run-foreground", action="store_true")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--managed-by-mother", action="store_true")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--config", default=None)
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--test-mode", action="store_true")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()

    if args.managed_by_mother:
        os.environ["REDROOM_MANAGED_BY_MOTHER"] = "1"

    if any((args.data_dir, args.config, args.log_dir, args.test_mode, args.headless)):
        configure_runtime_environment(
            data_dir=Path(args.data_dir) if args.data_dir else None,
            config_file=Path(args.config) if args.config else None,
            log_dir=Path(args.log_dir) if args.log_dir else None,
            test_mode=True if args.test_mode else None,
            headless=True if args.headless else None,
        )

    with_tray_flag = not (args.no_tray or args.headless or args.managed_by_mother)
    if args.run_foreground:
        run_foreground_server(
            host=args.host,
            port=args.port,
            with_tray=with_tray_flag,
            open_window=args.open and not args.headless,
        )
    else:
        open_desktop_window(port=args.port, with_tray=with_tray_flag)


if __name__ == "__main__":
    _cli_main()
