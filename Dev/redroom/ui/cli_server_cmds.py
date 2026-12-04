# @module: redroom.ui.cli_server_cmds
# @purpose: Web dashboard, daemon lifecycle, tray, shortcut, and GUI CLI commands.
# @depends-on: signal, typing, typer, foundation_core.automation, redroom.core, cli_io, cli_security
# @exports: install_shortcuts, serve, open_dashboard, stop, restart, status, gui, register_server_commands
"""Web server, daemon lifecycle, shortcut, and GUI commands for the Redroom CLI."""

from __future__ import annotations

import signal
from typing import Any

import typer

from foundation_core.automation import AutomationLoopbackServer, AutomationServerOptions
from redroom import __version__
from redroom.core.config import RedroomConfig
from redroom.core.shortcuts import ensure_windows_shortcuts, set_console_window_visibility
from redroom.ui.cli_io import _cli_echo, _load_cli_config, cli_symbol
from redroom.ui.cli_security import _apply_suite_env, _resolve_automation_options


def _load_server_config(port: int | None = None) -> RedroomConfig:
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    if port is not None:
        cfg.web_port = int(port)
    return cfg


def install_shortcuts() -> None:
    """Creates or updates Windows Start Menu and launcher shortcuts with Redroom's custom icon."""
    cfg = _load_server_config()
    res = cli_symbol("ensure_windows_shortcuts", ensure_windows_shortcuts)()
    if res.get("ok"):
        for lnk in res.get("created", []):
            _cli_echo(cfg, f"✅ Shortcut updated with custom Redroom icon: {lnk}")
    else:
        _cli_echo(cfg, "⚠️ Could not create or update Windows shortcuts.")


def _run_foreground_serve(
    cfg: RedroomConfig,
    *,
    auto_opts: AutomationServerOptions | None,
    suite_mode: bool,
    suite_id: str | None,
    eff_tray: bool,
    eff_open: bool,
    run_foreground_server: Any,
) -> None:
    auto_srv: AutomationLoopbackServer | None = None
    if auto_opts is not None:
        srv_cls = cli_symbol("AutomationLoopbackServer", AutomationLoopbackServer)
        auto_srv = srv_cls(
            auto_opts,
            state_provider=lambda: {
                "appId": "redroom",
                "version": __version__,
                "host": cfg.web_host,
                "port": cfg.web_port,
                "managedBySuite": suite_mode,
                "suiteId": suite_id,
                "dataDir": str(cfg.data_dir),
            },
            shutdown_callback=lambda: signal.raise_signal(signal.SIGINT),
        )
        auto_srv.start()
    _cli_echo(
        cfg,
        f"[Redroom Web] Serving Sister-App Dashboard on http://{cfg.web_host}:{cfg.web_port} "
        f"(Tray={'On' if eff_tray else 'Off'} • Auto Watcher=OFF)...",
    )
    try:
        run_foreground_server(
            config=cfg, host=cfg.web_host, port=cfg.web_port, with_tray=eff_tray, open_window=eff_open
        )
    finally:
        if auto_srv is not None:
            auto_srv.stop()


def serve(
    ctx: typer.Context,
    host: str | None = typer.Option(None, "--host", "-h", help="Bind host (default 0.0.0.0 for LAN/Tailscale access)"),
    port: int | None = typer.Option(None, "--port", "-p", help="Bind port (default 5180)"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Enable or disable the Win32 System Tray icon"),
    open_browser: bool = typer.Option(False, "--open/--no-open", help="Open the Redroom app window once ready"),
    foreground: bool = typer.Option(
        True, "--foreground/--daemon", help="Run in foreground or detach background daemon"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Instantiate FastAPI web app + orchestrator self-check without binding sockets"
    ),
    managed_by_suite: bool = typer.Option(
        False, "--managed-by-suite", help="Run hosted inside a parent suite supervisor without standalone tray"
    ),
    managed_by_mother: bool = typer.Option(
        False, "--managed-by-mother", hidden=True, help="Alias for --managed-by-suite"
    ),
    suite_id: str | None = typer.Option(None, "--suite-id", help="Parent suite identifier passed by a supervisor host"),
    bind: str | None = typer.Option(None, "--bind", help="Override bind host address (e.g., 127.0.0.1)"),
    automation_port: int | None = typer.Option(
        None, "--automation-port", help="Opt-in loopback automation server port (test builds only)"
    ),
    automation_token: str | None = typer.Option(
        None, "--automation-token", hidden=True, help="Bearer token for --automation-port"
    ),
) -> None:
    """Starts the Redroom Sister-App Web Dashboard server & Win32 System Tray (:5180)."""
    from redroom.web.daemon import open_desktop_window, run_foreground_server, start_daemon

    obj = ctx.obj if isinstance(getattr(ctx, "obj", None), dict) else {}
    suite_mode = bool(managed_by_suite or managed_by_mother or obj.get("managed_by_suite"))
    eff_suite_id = suite_id or obj.get("suite_id")
    eff_bind = bind or obj.get("bind")
    eff_host = eff_bind or host
    eff_port = port if port is not None else obj.get("port")
    _apply_suite_env(suite_mode, eff_suite_id, eff_bind)

    cfg = _load_server_config(eff_port)
    auto_opts = (
        cli_symbol("_resolve_automation_options", _resolve_automation_options)(
            automation_port, automation_token, data_dir=cfg.data_dir
        )
        if automation_port is not None
        else obj.get("automation_options")
    )
    if eff_host:
        cfg.web_host = eff_host
    eff_tray = bool(tray and not suite_mode)
    eff_open = bool(open_browser and not cfg.tray_only and not suite_mode)

    if dry_run:
        from redroom.web.orchestrator import RedroomWebOrchestrator
        from redroom.web.server import create_web_app

        orch = RedroomWebOrchestrator(config=cfg)
        web_app = create_web_app(config=cfg, orchestrator=orch)
        _cli_echo(
            cfg,
            f"[Dry-Run] Redroom Web App self-check OK (Routes={len(web_app.routes)}, "
            f"Staged={len(orch.staged_items)}, Auto Watcher={'ON' if orch.watcher_active else 'OFF'}).",
        )
        return

    if foreground:
        _run_foreground_serve(
            cfg,
            auto_opts=auto_opts,
            suite_mode=suite_mode,
            suite_id=eff_suite_id,
            eff_tray=eff_tray,
            eff_open=eff_open,
            run_foreground_server=run_foreground_server,
        )
        return

    if eff_open:
        res = open_desktop_window(config=cfg, port=cfg.web_port, app_mode=True, with_tray=eff_tray)
    else:
        res = start_daemon(config=cfg, host=cfg.web_host, port=cfg.web_port, with_tray=eff_tray, wait_ready=True)
    if not res.get("ok"):
        _cli_echo(cfg, f"❌ Failed to start Redroom Web Daemon on {res.get('url')} (PID: {res.get('pid')})")
        raise typer.Exit(1) from None
    _cli_echo(cfg, f"✅ Redroom Web Daemon ready at {res.get('url')} (PID: {res.get('pid')})")


def open_dashboard(
    port: int | None = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    browser: bool = typer.Option(
        False, "--browser/--app", help="Open in regular browser tab instead of chromeless --app window"
    ),
    browser_tab: bool = typer.Option(False, "--browser-tab", hidden=True, help="Alias for --browser"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Ensure Win32 System Tray icon is active"),
) -> None:
    """Starts the Redroom background daemon (if not running) and opens the chromeless desktop app window."""
    from redroom.web.daemon import open_desktop_window

    cfg = _load_server_config(port)
    cli_symbol("ensure_windows_shortcuts", ensure_windows_shortcuts)()
    res = open_desktop_window(
        config=cfg, port=cfg.web_port, app_mode=not bool(browser or browser_tab), with_tray=bool(tray)
    )
    if not res.get("ok"):
        _cli_echo(cfg, f"❌ Failed to start Redroom Web Dashboard on {res.get('url')}")
        raise typer.Exit(1) from None
    _cli_echo(
        cfg,
        f"✅ Redroom Web Dashboard active at {res.get('url')} (PID: {res.get('pid')} • "
        f"{'Reused' if res.get('already_running') else 'Started'})",
    )


def stop(port: int | None = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)")) -> None:
    """Gracefully stops the background Redroom Web Daemon and System Tray icon."""
    from redroom.web.daemon import stop_daemon

    cfg = _load_server_config(port)
    res = stop_daemon(config=cfg, port=port)
    _cli_echo(
        cfg, f"⏹ Redroom Web Daemon stopped on :{res.get('port', cfg.web_port)} (PID: {res.get('pid') or 'none'})."
    )


def restart(
    port: int | None = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Enable or disable the Win32 System Tray icon"),
    open_browser: bool = typer.Option(False, "--open/--no-open", help="Open the Redroom app window after restart"),
) -> None:
    """Restarts the background Redroom Web Daemon."""
    from redroom.web.daemon import restart_daemon

    cfg = _load_server_config(port)
    res = restart_daemon(
        config=cfg, port=port, with_tray=bool(tray), open_window=bool(open_browser and not cfg.tray_only)
    )
    _cli_echo(cfg, f"🔄 Redroom Web Daemon restarted at {res.get('url')} (PID: {res.get('pid')}).")


def status(port: int | None = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)")) -> None:
    """Checks the health, PID, port, and Auto Watcher status of the Redroom Web Daemon."""
    from redroom.web.auth import detect_network_urls
    from redroom.web.daemon import get_daemon_status

    cfg = _load_server_config(port)
    st = get_daemon_status(config=cfg, port=port)
    if st.get("running"):
        _cli_echo(
            cfg,
            f"✅ Redroom v{st.get('version')} RUNNING on {st.get('url')} (PID: {st.get('pid')} • Auto "
            f"Watcher: {'ON' if st.get('watcher_active') else 'OFF'})",
        )
        net = detect_network_urls(port=int(st.get("port") or 5180))
        if net.get("lan_urls"):
            _cli_echo(cfg, f"   LAN URL: {net['lan_urls'][0]}")
        if net.get("tailscale_urls"):
            _cli_echo(cfg, f"   Tailscale URL: {net['tailscale_urls'][0]}")
        if net.get("tailscale_https_url"):
            _cli_echo(cfg, f"   Tailscale HTTPS PWA: {net['tailscale_https_url']}")
    else:
        _cli_echo(cfg, f"⚪ Redroom Web Daemon is STOPPED (configured port :{st.get('port')}).")


def gui(
    port: int | None = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    hide_console: bool | None = typer.Option(
        None, "--hide-console/--show-console", help="Hide or show the launcher terminal window"
    ),
    ai_mode: str | None = typer.Option(
        None, "--ai-mode", help="Antigravity AI escalation mode: tiered | tier4 | micro | manual"
    ),
    browser: bool = typer.Option(
        False, "--browser/--app", help="Open in default browser tab instead of chromeless --app window"
    ),
) -> None:
    """Launches the Redroom Sister-App Web Dashboard (chromeless desktop window + Win32 System Tray)."""
    if hide_console is not None or ai_mode is not None or port is not None:
        cfg = _load_server_config(port)
        if hide_console is not None:
            cfg.hide_console_window = bool(hide_console)
        if ai_mode is not None:
            cfg.set_ai_escalation_mode(ai_mode, persist=False)
        cfg.save()
        if hide_console is not None:
            cli_symbol("set_console_window_visibility", set_console_window_visibility)(bool(hide_console))
    from redroom.ui.gui import launch_gui

    launch_gui(app_mode=not browser)


def register_server_commands(target_app: typer.Typer) -> None:
    """Registers all web dashboard, daemon lifecycle, shortcut, and GUI CLI commands."""
    target_app.command(name="install-shortcuts")(install_shortcuts)
    target_app.command()(serve)
    target_app.command(name="open")(open_dashboard)
    target_app.command()(stop)
    target_app.command()(restart)
    target_app.command()(status)
    target_app.command()(gui)
