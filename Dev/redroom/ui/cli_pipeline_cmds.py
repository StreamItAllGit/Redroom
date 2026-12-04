# @module: redroom.ui.cli_pipeline_cmds
# @purpose: Pipeline CLI commands (scan, promote, split, watch, clean, multipart) and Typer registration.
# @depends-on: pathlib, time, typing, typer, redroom.core, cli_io, cli_security, cli_stage
# @exports: scan, promote, split, watch, clean, multipart_normalize_cmd, multipart_merge_cmd, register_pipeline_commands
"""Pipeline CLI commands (`scan`, `stage`, `promote`, `split`, `watch`, `clean`, `multipart-*`)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Annotated

import typer

from redroom.core.pipeline import MediaPipeline
from redroom.core.watcher import MediaWatcher
from redroom.ui.cli_io import (
    _apply_pipeline_cli_opts,
    _clean_stale_scratch,
    _cli_echo,
    _load_cli_config,
    cli_symbol,
)
from redroom.ui.cli_security import _enforce_sandbox_paths
from redroom.ui.cli_stage import stage


def scan(
    source: str | None = typer.Option(None, "--source", "-s", help="Source folder path"),
    scratch: str | None = typer.Option(
        None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"
    ),
    threshold: float | None = typer.Option(
        None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"
    ),
) -> None:
    """Scans the source directory and lists unparsed rip candidates."""
    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(source, scratch)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    pipeline = cli_symbol("MediaPipeline", MediaPipeline)(config=cfg)
    _apply_pipeline_cli_opts(
        pipeline.config,
        persist=bool(threshold is not None or scratch or source),
        source=source,
        scratch=scratch,
        threshold=threshold,
    )
    src_path = Path(source) if source else pipeline.config.source_dir
    files = pipeline.scan_source(src_path)
    _cli_echo(
        pipeline.config,
        f"[Redroom Scan] Found {len(files)} MKV file(s) in {src_path} "
        f"(Scratch: {pipeline.config.scratch_dir}, Threshold: {int(pipeline.config.confidence_threshold * 100)}%):",
    )
    for f in files:
        _cli_echo(pipeline.config, f"  • {f.name} ({round(f.stat().st_size / (1024**3), 2)} GB)")


def promote(
    all_verified: bool = typer.Option(True, "--all", help="Promote all >=90% verified staged items"),
    force: bool = typer.Option(False, "--force", "-f", help="Force promotion regardless of confidence verification"),
    keep_source: bool | None = typer.Option(
        None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview staged items that would be promoted without modifying Processed/ or source rips",
    ),
) -> None:
    """Atomically promotes verified staged items into Processed/ and safely clears raw source rips."""
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    pipeline = cli_symbol("MediaPipeline", MediaPipeline)(config=cfg)
    if keep_source is not None:
        pipeline.config.keep_source_on_promote = bool(keep_source)
        if not dry_run:
            pipeline.config.save()
    staged_items = pipeline.load_staged_items()
    if not staged_items:
        _cli_echo(pipeline.config, f"No staged items found in {pipeline.config.staging_dir}.")
        return
    to_promote = [it for it in staged_items if it.match_result.is_verified or force]
    skipped = [it for it in staged_items if it not in to_promote]
    if not to_promote:
        _cli_echo(
            pipeline.config, f"Found {len(staged_items)} item(s) in staging, but none are verified (>=90% confidence)."
        )
        _cli_echo(pipeline.config, "Pass --force / -f to promote unverified items.")
        return
    if dry_run:
        _cli_echo(
            pipeline.config,
            f"[Dry-Run] Would promote {len(to_promote)} item(s) to {pipeline.config.processed_dir} "
            f"(Skipped: {len(skipped)}):",
        )
        for it in to_promote:
            _cli_echo(
                pipeline.config,
                f"  • {it.staged_mkv.name} -> {it.canonical_stem}.mkv ({int(it.match_result.confidence * 100)}%)",
            )
        return

    _cli_echo(pipeline.config, "\n=======================================================")
    _cli_echo(pipeline.config, f" Promoting {len(to_promote)} item(s) to {pipeline.config.processed_dir}")
    _cli_echo(pipeline.config, "=======================================================\n")
    for idx, it in enumerate(to_promote, start=1):
        _cli_echo(
            pipeline.config, f"• [Promoting {idx}/{len(to_promote)}] {it.staged_mkv.name} -> {it.canonical_stem}.mkv"
        )
        _cli_echo(pipeline.config, f"  Confidence: {int(it.match_result.confidence * 100)}%")
        if it.is_dual_staged:
            _cli_echo(pipeline.config, f"  Dual-Staged Targets: {len(it.secondary_staged_dirs)} additional folder(s)")
        pipeline.promote_staged_item(it)
        msg = (
            "Safely promoted (raw source preserved)"
            if pipeline.config.keep_source_on_promote
            else "Safely promoted & purged source"
        )
        _cli_echo(pipeline.config, f"  ✅ {msg}: {it.source_path.name}")
    if skipped:
        _cli_echo(pipeline.config, f"\n⚠️ Skipped {len(skipped)} unverified item(s). Use --force / -f to promote them.")
    _cli_echo(pipeline.config, "\nPromotion run complete.")


def split(
    file: Annotated[Path, typer.Argument(help="Path to compilation MKV file to split")],
    chapters: str = typer.Option(
        ..., "--chapters", "-c", help="Comma-separated chapter numbers to split at, e.g. '7' or '4,8,12'"
    ),
    output: Annotated[Path | None, typer.Option("--output", "-o", help="Output directory for split segments")] = None,
    scratch: str | None = typer.Option(
        None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"
    ),
) -> None:
    """Manually splits a compilation MKV losslessly at the specified chapter marks."""
    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(file, output, scratch)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    pipeline = cli_symbol("MediaPipeline", MediaPipeline)(config=cfg)
    if scratch:
        pipeline.config.set_scratch_dir(Path(scratch), persist=True)
    if not file.exists():
        _cli_echo(pipeline.config, f"Error: File does not exist: {file}")
        raise typer.Exit(1) from None
    try:
        chapter_nums = [int(c.strip()) for c in chapters.split(",") if c.strip()]
    except ValueError:
        _cli_echo(
            pipeline.config, "Error: --chapters must be a comma-separated list of integers (e.g. '7' or '4,8,12')"
        )
        raise typer.Exit(1) from None

    out_dir = output or (file.parent / f"{file.stem}_splits")
    out_dir.mkdir(parents=True, exist_ok=True)
    _cli_echo(pipeline.config, f"Splitting {file.name} at chapter(s) {chapter_nums} into {out_dir}...")
    parts = pipeline.splitter.split_by_chapters(
        mkv_path=file, split_chapter_numbers=chapter_nums, output_dir=out_dir, output_prefix=file.stem
    )
    _cli_echo(pipeline.config, f"✅ Generated {len(parts)} split segment(s):")
    for p in parts:
        _cli_echo(pipeline.config, f"  • {p.name} ({round(p.stat().st_size / (1024**2), 1)} MB)")


def watch(
    source: str | None = typer.Option(None, "--source", "-s", help="Source folder path to watch"),
    scratch: str | None = typer.Option(
        None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"
    ),
    threshold: float | None = typer.Option(
        None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"
    ),
    auto_promote: bool = typer.Option(False, "--auto-promote", help="Hands-free auto-promotion of verified rips"),
    subtitles: str | None = typer.Option(None, "--subtitles", help="Subtitle generation mode: full | primary | off"),
    no_subtitles: bool = typer.Option(False, "--no-subtitles", help="Shortcut for --subtitles off"),
    deep_scan: bool | None = typer.Option(
        None,
        "--deep-scan/--fast-match",
        help="Force full dialogue/OCR verification instead of Fast-Path Name+Runtime matching",
    ),
    priority: str | None = typer.Option(
        None, "--priority", help="Subprocess CPU & Disk I/O priority: normal | below_normal | high"
    ),
    ai_mode: str | None = typer.Option(
        None,
        "--ai-mode",
        help=(
            "Antigravity AI escalation mode: tiered (Tier 1->2->3/4) | tier4 (Uncapped Tier 4) | micro (Tier 1 "
            "frugal) | manual (off)"
        ),
    ),
    tier4_auto: bool | None = typer.Option(
        None,
        "--tier4-auto/--no-tier4-auto",
        help="Automatically escalate < threshold holdouts into Uncapped Tier 4 non-destructive deep forensics",
    ),
    asr_fallback: bool | None = typer.Option(
        None, "--asr-fallback/--no-asr-fallback", help="Enable or disable local faster-whisper ASR fallback"
    ),
    auto_split: bool | None = typer.Option(
        None,
        "--auto-split/--no-auto-split",
        help="Enable or disable automatic splitting of multi-episode compilation rips",
    ),
    keep_source: bool | None = typer.Option(
        None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Validate watch directory and seeded staging count without starting persistent observer",
    ),
) -> None:
    """Starts the background folder watcher with 30s stability and lock verification."""
    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(source, scratch)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    _apply_pipeline_cli_opts(
        cfg,
        persist=not dry_run,
        source=source,
        scratch=scratch,
        threshold=threshold,
        subtitles=subtitles,
        no_subtitles=no_subtitles,
        deep_scan=deep_scan,
        priority=priority,
        ai_mode=ai_mode,
        tier4_auto=tier4_auto,
        asr_fallback=asr_fallback,
        auto_split=auto_split,
        keep_source=keep_source,
    )
    watcher = cli_symbol("MediaWatcher", MediaWatcher)(config=cfg, auto_promote=auto_promote)
    watch_path = Path(source) if source else watcher.config.source_dir
    if dry_run:
        seeded = watcher.seed_from_staging()
        watcher.handler.stop()
        _cli_echo(cfg, f"[Dry-Run] Watcher pre-flight OK on {watch_path} ({seeded} already-staged item(s) seeded).")
        return
    _clean_stale_scratch(watcher.config, max_age_hours=12.0)
    watcher.start(watch_path)
    _cli_echo(cfg, "Press Ctrl+C to terminate watcher.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        watcher.stop()


def clean(
    max_age_hours: float = typer.Option(
        0.0,
        "--max-age-hours",
        help="Only remove scratch files and orphan staging folders older than this many hours (0 = all)",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report files/folders that would be cleaned without deleting them"
    ),
) -> None:
    """Purges leftover scratch files and orphaned staging folders without `.staged_meta.json`."""
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    stats = cfg.clean_scratch_and_orphans(max_age_hours=max_age_hours, dry_run=dry_run)
    mb_freed = round(stats.get("bytes_freed", 0) / (1024 * 1024), 2)
    mode_prefix = "[Dry-Run] " if dry_run else ""
    _cli_echo(
        cfg,
        f"{mode_prefix}[Cleanup] Removed {stats.get('scratch_files_removed', 0)} scratch file(s) and "
        f"{stats.get('orphan_dirs_removed', 0)} orphan staging folder(s) ({mb_freed} MB reclaimed).",
    )


def multipart_normalize_cmd(
    directory: Annotated[
        Path,
        typer.Argument(
            help="Directory containing multi-part MKV/SRT files to normalize to Plex terminal `* - * ptX.ext` format."
        ),
    ],
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview renames without modifying files on disk."),
) -> None:
    """Normalizes non-standard multi-part filenames in a directory to strict Plex terminal `* - * ptX.ext` format."""
    from redroom.core.multipart import normalize_multipart_directory

    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(directory)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    res = normalize_multipart_directory(directory, dry_run=dry_run)
    _cli_echo(
        cfg,
        f"[Multipart Normalize] {res.get('status')} in {directory} — {len(res.get('renames', []))} rename(s) "
        f"({'dry-run' if dry_run else 'applied'}).",
    )
    for r in res.get("renames", []):
        _cli_echo(cfg, f"  • {Path(r['from']).name} -> {Path(r['to']).name}")


def multipart_merge_cmd(
    parts: Annotated[
        list[Path],
        typer.Argument(help="Ordered list of multi-part MKV files (pt1, pt2, ...) to merge losslessly."),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Optional output MKV path (defaults to consolidated stem without ptX)."),
    ] = None,
    delete_parts: bool = typer.Option(
        False, "--delete-parts", help="Remove source ptX files after verified lossless merge."
    ),
) -> None:
    """Losslessly merges split multi-part MKVs (`pt1`, `pt2`, ...) and shifts/concatenates their `.srt` sidecars."""
    from redroom.core.multipart import merge_multipart_media_group

    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(*parts, output)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    res = merge_multipart_media_group(part_files_or_dir=parts, config=cfg, delete_source_parts=delete_parts)
    merged = res.get("merged") or []
    out_path = merged[0].get("output_mkv") if merged else ""
    if output is not None and out_path and Path(out_path).exists() and Path(out_path) != output:
        output.parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).replace(output)
        out_path = str(output)
    status_lbl = res.get("status") or ("ok" if res.get("ok") else "skipped")
    _cli_echo(cfg, f"[Multipart Merge] {status_lbl}: {out_path or res.get('error', '')}")


def register_pipeline_commands(target_app: typer.Typer) -> None:
    """Registers all pipeline and multipart CLI commands on the given Typer app."""
    target_app.command()(scan)
    target_app.command()(stage)
    target_app.command()(promote)
    target_app.command()(split)
    target_app.command()(watch)
    target_app.command()(clean)
    target_app.command("multipart-normalize")(multipart_normalize_cmd)
    target_app.command("multipart-merge")(multipart_merge_cmd)
