# @module: redroom.ui.cli_security
# @purpose: Sandbox path containment, test-automation gating, and suite environment helpers for the CLI.
# @depends-on: json, os, pathlib, sys, typing, typer, foundation_core, redroom.core.config, cli_io
# @exports: _TRUTHY_FLAGS, _enforce_sandbox_paths, _is_test_automation_authorized, _resolve_automation_options
"""Sandbox path containment, test-automation gating, and suite runtime setup for the Redroom CLI."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import typer

from foundation_core.automation import (
    AUTOMATION_DISABLED_EXIT_CODE,
    AutomationDisabledError,
    AutomationServerOptions,
    parse_automation_cli_args,
)
from foundation_core.sandbox_seam import assert_sandbox_path_if_active
from redroom.core.config import configure_runtime_environment
from redroom.ui.cli_io import _safe_echo, cli_symbol, raise_if_containment

_TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})


def _enforce_sandbox_paths(*paths: Any) -> None:
    """Fails closed (ExitCode=3) if any explicit CLI path escapes an active sandbox."""
    checker = cli_symbol("assert_sandbox_path_if_active", assert_sandbox_path_if_active)
    for raw in paths:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        try:
            checker(raw)
        except Exception as exc:
            raise_if_containment(exc)


def _is_test_automation_authorized() -> bool:
    """Checks build meta or dev env gating; release builds without `testAutomation=true` fail closed."""
    pkg_root = Path(__file__).resolve().parents[2]
    candidates: list[Path] = []
    if env_root := os.environ.get("REDROOM_INSTALL_ROOT", "").strip():
        candidates.extend([Path(env_root) / "app" / "_build_meta.json", Path(env_root) / "_build_meta.json"])
    candidates.extend(
        [
            Path(sys.executable).resolve().parent / "_build_meta.json",
            pkg_root / "_build_meta.json",
            pkg_root.parent / "_build_meta.json",
        ]
    )
    for meta_path in candidates:
        if meta_path.is_file():
            try:
                parsed = json.loads(meta_path.read_text(encoding="utf-8"))
                return isinstance(parsed, dict) and parsed.get("testAutomation") is True
            except Exception:
                return False
    if pkg_root.name.lower() == "app" and (pkg_root.parent / "Redroom.exe").exists():
        return False
    return any(
        os.environ.get(k, "").strip().lower() in _TRUTHY_FLAGS
        for k in ("REDROOM_TEST_AUTOMATION", "FOUNDATION_TEST_AUTOMATION")
    )


def _resolve_automation_options(
    automation_port: int | None,
    automation_token: str | None,
    *,
    data_dir: Path | None = None,
) -> AutomationServerOptions | None:
    """Parses and authorizes opt-in loopback test-automation server options."""
    if automation_port is None:
        return None
    argv = ["--automation-port", str(automation_port)]
    if automation_token:
        argv.extend(["--automation-token", automation_token])
    is_auth = cli_symbol("_is_test_automation_authorized", _is_test_automation_authorized)
    parser = cli_symbol("parse_automation_cli_args", parse_automation_cli_args)
    try:
        return parser(
            "redroom",
            argv,
            allow_automation=is_auth(),
            allowed_snapshot_root=Path(data_dir).resolve() if data_dir is not None else None,
        )
    except (AutomationDisabledError, ValueError) as exc:
        cli_symbol("_safe_echo", _safe_echo)(f"[Redroom Automation] {exc}")
        raise typer.Exit(code=AUTOMATION_DISABLED_EXIT_CODE) from exc


def _apply_suite_env(suite_mode: bool, suite_id: str | None, bind: str | None) -> None:
    """Propagates parent-suite supervisor flags and bind host into process environment."""
    if suite_mode:
        os.environ["REDROOM_MANAGED_BY_SUITE"] = "1"
        os.environ["REDROOM_MANAGED_BY_MOTHER"] = "1"
    if suite_id:
        os.environ["REDROOM_SUITE_ID"] = suite_id
    if bind:
        os.environ["REDROOM_BIND_HOST"] = bind


def _configure_runtime_safe(
    *,
    data_dir: Path | None,
    config_file: Path | None,
    log_dir: Path | None,
    tray_only: bool,
    migrate_legacy: bool,
) -> None:
    """Configures runtime paths with fail-closed sandbox containment handling."""
    if not any((data_dir is not None, config_file is not None, log_dir is not None, tray_only, migrate_legacy)):
        return
    cfg_runtime = cli_symbol("configure_runtime_environment", configure_runtime_environment)
    try:
        cfg_runtime(
            data_dir=data_dir,
            config_file=config_file,
            log_dir=log_dir,
            tray_only=True if tray_only else None,
            migrate_legacy=True if migrate_legacy else None,
        )
    except Exception as exc:
        raise_if_containment(exc)
