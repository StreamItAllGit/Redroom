# @module: redroom.ui.cli_io
# @purpose: Console I/O, stdout reconfiguration, CLI config lifecycle, and shared pipeline setup helpers.
# @depends-on: contextlib, pathlib, sys, typing, typer, foundation_core.sandbox_seam, redroom.core
# @exports: cli_symbol, reconfigure_stdio, raise_if_containment, _CLI_ACTIVE_CONFIGS, _safe_echo, _cli_echo
"""Console I/O, config lifecycle, and shared pipeline option helpers for the Redroom CLI."""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import NoReturn, cast

import typer

from foundation_core.sandbox_seam import (
    CONTAINMENT_EXIT_CODE,
    SandboxContainmentError,
    is_containment_violation,
)
from redroom.core.config import CONFIG, RedroomConfig, format_console_log
from redroom.core.terminal import TerminalStatus

_CLI_ACTIVE_CONFIGS: list[RedroomConfig] = []


def cli_symbol[T](name: str, default: T) -> T:
    """Resolves an attribute from loaded `redroom.ui.cli` so mock patches on the entrypoint work."""
    cli_mod = sys.modules.get("redroom.ui.cli")
    if cli_mod is not None and hasattr(cli_mod, name):
        return cast(T, getattr(cli_mod, name))
    return default


def reconfigure_stdio() -> None:
    """Reconfigures stdout for UTF-8 Windows terminal safety without failing on detached handles."""
    with contextlib.suppress(AttributeError, OSError, ValueError):
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")


def _safe_echo(text: str) -> None:
    """Safely writes to stdout when attached; suppresses OSError on detached Windows handles."""
    typer_mod = cli_symbol("typer", typer)
    sys_mod = cli_symbol("sys", sys)
    try:
        typer_mod.echo(text)
    except (OSError, ValueError, UnicodeEncodeError):
        stdout = getattr(sys_mod, "stdout", None)
        if stdout and hasattr(stdout, "write"):
            raw_enc = getattr(stdout, "encoding", None)
            enc = raw_enc if isinstance(raw_enc, str) and raw_enc else "ascii"
            with contextlib.suppress(Exception):
                stdout.write(text.encode(enc, errors="replace").decode(enc, errors="replace") + "\n")
                stdout.flush()


def raise_if_containment(exc: Exception) -> NoReturn:
    """Fails closed with `CONTAINMENT_EXIT_CODE` on sandbox violations, otherwise re-raises."""
    if isinstance(exc, SandboxContainmentError) or is_containment_violation(exc):
        cli_symbol("_safe_echo", _safe_echo)(f"[Redroom Containment] {exc}")
        raise typer.Exit(code=CONTAINMENT_EXIT_CODE) from exc
    raise exc


def _cli_echo(config: RedroomConfig, msg: str) -> None:
    """Prints to stdout via `_safe_echo` with timestamp/level prefix and writes to persistent logs."""
    cli_symbol("TerminalStatus", TerminalStatus).clear()
    level = "INFO"
    if "❌" in msg or "Error" in msg:
        level = "ERROR"
    elif "⚠️" in msg or "Warning" in msg:
        level = "WARNING"
    if hasattr(config, "log_to_file"):
        config.log_to_file(msg, level=level)
    fmt = cli_symbol("format_console_log", format_console_log)
    cli_symbol("_safe_echo", _safe_echo)(fmt(msg, level=level))


def _load_cli_config() -> RedroomConfig:
    """Loads active `RedroomConfig`, failing closed on sandbox containment errors."""
    cfg_cls = cli_symbol("RedroomConfig", RedroomConfig)
    try:
        loaded = cfg_cls.load()
    except Exception as exc:
        raise_if_containment(exc)
    _CLI_ACTIVE_CONFIGS.append(loaded)
    return loaded


def _close_cli_configs() -> None:
    """Closes all CLI-opened config loggers and the shared module `CONFIG` logger."""
    while _CLI_ACTIVE_CONFIGS:
        cfg = _CLI_ACTIVE_CONFIGS.pop()
        with contextlib.suppress(Exception):
            cfg.close_logger()
    with contextlib.suppress(Exception):
        cli_symbol("CONFIG", CONFIG).close_logger()


def _apply_pipeline_cli_opts(
    cfg: RedroomConfig,
    *,
    persist: bool,
    source: str | None = None,
    scratch: str | None = None,
    threshold: float | None = None,
    subtitles: str | None = None,
    no_subtitles: bool = False,
    deep_scan: bool | None = None,
    priority: str | None = None,
    ai_mode: str | None = None,
    tier4_auto: bool | None = None,
    asr_fallback: bool | None = None,
    auto_split: bool | None = None,
    keep_source: bool | None = None,
) -> None:
    """Applies shared stage/watch CLI overrides cleanly to a `RedroomConfig` instance."""
    if threshold is not None:
        cfg.set_confidence_threshold(threshold, persist=persist)
    if scratch:
        cfg.set_scratch_dir(Path(scratch), persist=persist)
    if no_subtitles:
        cfg.set_subtitle_mode("off", persist=persist)
    elif subtitles is not None:
        cfg.set_subtitle_mode(subtitles, persist=persist)
    if deep_scan is not None:
        cfg.deep_scan = bool(deep_scan)
    if priority is not None:
        cfg.set_process_priority(priority, persist=persist)
    if ai_mode is not None:
        cfg.set_ai_escalation_mode(ai_mode, persist=persist)
    if tier4_auto is not None:
        cfg.enable_tier4_auto = bool(tier4_auto)
    if asr_fallback is not None:
        cfg.enable_asr_fallback = bool(asr_fallback)
    if auto_split is not None:
        cfg.enable_auto_split = bool(auto_split)
    if keep_source is not None:
        cfg.keep_source_on_promote = bool(keep_source)
    if source:
        cfg.source_dir = Path(source)
        cfg.staging_dir = cfg.source_dir / ".staging"
    if persist:
        cfg.save()


def _clean_stale_scratch(
    cfg: RedroomConfig,
    *,
    max_age_hours: float = 12.0,
    dry_run: bool = False,
    announce: bool = False,
) -> None:
    """Purges stale scratch files and orphan staging folders if supported by `cfg`."""
    if not hasattr(cfg, "clean_scratch_and_orphans"):
        return
    cleaned = cfg.clean_scratch_and_orphans(max_age_hours=max_age_hours, dry_run=dry_run)
    if announce and (cleaned.get("scratch_files_removed") or cleaned.get("orphan_dirs_removed")):
        prefix = "[Dry-Run] " if dry_run else ""
        _cli_echo(
            cfg,
            (
                f"{prefix}[Cleanup] Purged {cleaned['scratch_files_removed']} stale "
                f"scratch file(s) and {cleaned['orphan_dirs_removed']} orphan staging folder(s)."
            ),
        )
