# @module: redroom.ui.cli
# @purpose: Typer-powered command-line interface and daemon entrypoints for Redroom.
# @depends-on: json, os, pathlib, re, signal, sys, time, typer, foundation_core, redroom.core, cli_*
# @exports: app, scan, stage, promote, split, watch, serve, stop, restart, status
"""Typer-powered command-line interface for Redroom."""

from __future__ import annotations

import json as json
import os as os
import re as re
import signal as signal
import sys as sys
import time as time
from pathlib import Path as Path
from typing import Annotated

import typer as typer

from foundation_core.automation import (
    AUTOMATION_DISABLED_EXIT_CODE as AUTOMATION_DISABLED_EXIT_CODE,
    AutomationDisabledError as AutomationDisabledError,
    AutomationLoopbackServer as AutomationLoopbackServer,
    AutomationServerOptions as AutomationServerOptions,
    parse_automation_cli_args as parse_automation_cli_args,
)
from foundation_core.sandbox_seam import (
    CONTAINMENT_EXIT_CODE as CONTAINMENT_EXIT_CODE,
    SandboxContainmentError as SandboxContainmentError,
    assert_sandbox_path_if_active as assert_sandbox_path_if_active,
    is_containment_violation as is_containment_violation,
)
from redroom import __version__ as __version__
from redroom.core.config import (
    CONFIG as CONFIG,
    RedroomConfig as RedroomConfig,
    configure_runtime_environment as configure_runtime_environment,
    format_console_log as format_console_log,
)
from redroom.core.pipeline import MediaPipeline as MediaPipeline, StagedItem as StagedItem
from redroom.core.shortcuts import (
    ensure_windows_shortcuts as ensure_windows_shortcuts,
    set_console_window_visibility as set_console_window_visibility,
)
from redroom.core.terminal import TerminalStatus as TerminalStatus
from redroom.core.watcher import MediaWatcher as MediaWatcher
from redroom.ui.cli_io import (
    _CLI_ACTIVE_CONFIGS as _CLI_ACTIVE_CONFIGS,
    _apply_pipeline_cli_opts as _apply_pipeline_cli_opts,
    _cli_echo as _cli_echo,
    _close_cli_configs as _close_cli_configs,
    _load_cli_config as _load_cli_config,
    _safe_echo as _safe_echo,
    reconfigure_stdio,
)
from redroom.ui.cli_pipeline_cmds import (
    clean as clean,
    multipart_merge_cmd as multipart_merge_cmd,
    multipart_normalize_cmd as multipart_normalize_cmd,
    promote as promote,
    register_pipeline_commands,
    scan as scan,
    split as split,
    watch as watch,
)
from redroom.ui.cli_security import (
    _TRUTHY_FLAGS as _TRUTHY_FLAGS,
    _apply_suite_env,
    _configure_runtime_safe,
    _enforce_sandbox_paths as _enforce_sandbox_paths,
    _is_test_automation_authorized as _is_test_automation_authorized,
    _resolve_automation_options as _resolve_automation_options,
)
from redroom.ui.cli_server_cmds import (
    gui as gui,
    install_shortcuts as install_shortcuts,
    open_dashboard as open_dashboard,
    register_server_commands,
    restart as restart,
    serve as serve,
    status as status,
    stop as stop,
)
from redroom.ui.cli_stage import (
    _apply_ai_match_candidate as _apply_ai_match_candidate,
    stage as stage,
)

reconfigure_stdio()
app = typer.Typer(help="Redroom — Autonomous Media Processing & Episode Matching Engine")


def _version_callback(value: bool | None) -> None:
    if value:
        _safe_echo(f"Redroom v{__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _main_callback(
    ctx: typer.Context,
    version: bool | None = typer.Option(
        None, "--version", "-V", callback=_version_callback, is_eager=True, help="Show the Redroom version and exit."
    ),
    data_dir: Annotated[
        Path | None,
        typer.Option(
            "--data-dir",
            help="Isolated runtime data directory (roots rips, .staging, processed, scratch, cache, config, logs).",
        ),
    ] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", help="Explicit path to config.json (overrides default config path)."),
    ] = None,
    log_dir: Annotated[
        Path | None,
        typer.Option("--log-dir", help="Explicit directory for redroom.log and daily rotated logs."),
    ] = None,
    tray_only: bool = typer.Option(
        False, "--tray-only", help="Run in tray/background mode without auto-opening a browser window."
    ),
    migrate_legacy: bool = typer.Option(
        False, "--migrate-legacy", help="Opt in to importing legacy home-directory state during startup."
    ),
    managed_by_suite: bool = typer.Option(
        False, "--managed-by-suite", help="Run hosted inside a parent suite supervisor without standalone tray."
    ),
    managed_by_mother: bool = typer.Option(
        False, "--managed-by-mother", hidden=True, help="Alias for --managed-by-suite."
    ),
    suite_id: str | None = typer.Option(
        None, "--suite-id", help="Parent suite identifier passed by a supervisor host."
    ),
    bind: str | None = typer.Option(None, "--bind", help="Override bind host address (e.g., 127.0.0.1)."),
    port: int | None = typer.Option(None, "--port", "-p", hidden=True, help="Override web dashboard port."),
    automation_port: int | None = typer.Option(
        None, "--automation-port", help="Opt-in loopback automation server port (test builds only)."
    ),
    automation_token: str | None = typer.Option(
        None, "--automation-token", hidden=True, help="Bearer token for --automation-port."
    ),
) -> None:
    """Redroom CLI entrypoint."""
    ctx.call_on_close(_close_cli_configs)
    _enforce_sandbox_paths(data_dir, config_file, log_dir)
    suite_mode = bool(managed_by_suite or managed_by_mother)
    _apply_suite_env(suite_mode, suite_id, bind)
    auto_opts = _resolve_automation_options(automation_port, automation_token, data_dir=data_dir)
    ctx.obj = {
        "bind": bind,
        "port": port,
        "managed_by_suite": suite_mode,
        "suite_id": suite_id,
        "automation_options": auto_opts,
    }
    _configure_runtime_safe(
        data_dir=data_dir,
        config_file=config_file,
        log_dir=log_dir,
        tray_only=tray_only,
        migrate_legacy=migrate_legacy,
    )
    if ctx.invoked_subcommand is None:
        if any((suite_mode, bind is not None, port is not None, auto_opts is not None, suite_id is not None)):
            serve(
                ctx=ctx,
                host=bind,
                port=port,
                tray=not suite_mode,
                open_browser=False,
                foreground=True,
                dry_run=False,
                managed_by_suite=suite_mode,
                managed_by_mother=False,
                suite_id=suite_id,
                bind=bind,
                automation_port=automation_port,
                automation_token=automation_token,
            )
        else:
            _safe_echo(ctx.get_help())
            raise typer.Exit(0)


register_pipeline_commands(app)
register_server_commands(app)

if __name__ == "__main__":
    app()
