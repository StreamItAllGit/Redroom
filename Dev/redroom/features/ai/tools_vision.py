# @module: redroom.features.ai.tools_vision
# @purpose: Video frame extraction, local Lens/Tesseract OCR fallback, and visual contact sheets.
# @depends-on: json, os, re, shutil, subprocess, threading, time, pathlib, redroom.core.config, text_utils
# @exports: make_extract_frames_tool, make_contact_sheet_tool
"""Multimodal video frame OCR and multi-tile visual contact-sheet generators for AI inspection."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import register_active_scratch, unregister_active_scratch
from redroom.features.ai.text_utils import _hms_to_seconds, _seconds_to_hms
from redroom.features.ai.tools_context import ForensicToolContext


def _run_sdk_vision_parts(
    ctx: ForensicToolContext,
    prompt_parts: list[Any],
    *,
    system_instructions: str,
    max_output_chars: int = 6000,
    timeout_sec: float = 45.0,
    budget_limit: bool = True,
) -> str:
    """Executes an isolated SDK vision read and returns trimmed text on success."""
    import google.antigravity as agy
    from google.antigravity.hooks import policy

    async def _vision_read() -> str:
        kw: dict[str, Any] = {
            "system_instructions": system_instructions,
            "capabilities": agy.types.CapabilitiesConfig(
                enable_subagents=False,
                enabled_tools=[agy.types.BuiltinTools.FINISH],
            ),
            "policies": [policy.deny_all(), policy.allow("finish")],
        }
        if budget_limit:
            kw["budget_config"] = agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000)
        v_cfg = ctx.bridge._create_sdk_agent_config(agy, ctx.api_key, **kw)
        async with agy.Agent(v_cfg) as v_agent:
            v_resp = await v_agent.chat(prompt_parts)
            return str((await v_resp.text()).strip())

    if budget_limit:
        txt = ctx.bridge._run_coro_sync(_vision_read(), timeout_sec=timeout_sec)
    else:
        txt = ctx.bridge._run_coro_sync(
            _vision_read(),
            timeout_sec=timeout_sec,
            abort_check=lambda: bool(getattr(ctx.bridge.config, "abort_subprocesses", False)),
        )
    return txt[:max_output_chars] if txt else ""


def _run_local_image_ocr(ctx: ForensicToolContext, jpg_p: Path, ocr_env: dict[str, str]) -> str:
    """Runs configured Google Lens CLI or Tesseract OCR on a single extracted frame."""
    lens_exe = Path(getattr(ctx.bridge.config, "google_lens_path", "") or "")
    tess_exe = ctx.bridge.config.resolve_forensic_tool_binary("tesseract")
    if lens_exe.exists() and lens_exe.is_file():
        try:
            l_res = ctx.bridge.config.run_cmd(
                [str(lens_exe), str(jpg_p)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
                env=ocr_env,
            )
            if l_res.returncode == 0 and (l_res.stdout or "").strip():
                return re.sub(r"\s+", " ", l_res.stdout).strip()[:400]
        except Exception as exc:
            ctx.bridge.log(f"[Debug] Vision Lens OCR fallback skipped: {exc}")
    if tess_exe and tess_exe.exists():
        try:
            out_base = jpg_p.parent / f"{jpg_p.stem}_tess"
            out_txt = jpg_p.parent / f"{jpg_p.stem}_tess.txt"
            t_res = ctx.bridge.config.run_cmd(
                [str(tess_exe), str(jpg_p), str(out_base)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
                cwd=str(jpg_p.parent),
                env=ocr_env,
            )
            raw_tess = ""
            if out_txt.exists():
                raw_tess = out_txt.read_text(encoding="utf-8", errors="replace")
                out_txt.unlink(missing_ok=True)
            elif t_res.returncode == 0 and (t_res.stdout or "").strip():
                raw_tess = t_res.stdout
            if raw_tess.strip():
                return re.sub(r"\s+", " ", raw_tess).strip()[:400]
        except Exception as exc:
            ctx.bridge.log(f"[Debug] Vision Tesseract OCR fallback skipped: {exc}")
    return ""


def make_extract_frames_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `extract_video_frames_for_vision` AI tool."""

    def extract_video_frames_for_vision(timestamps_csv: str = "15,60,120", target_file: str = "") -> str:
        """Extracts up to 4 video frames via ffmpeg and visually reads on-screen title cards, credits, and slates!

        Args:
            timestamps_csv: Comma-separated timestamps in seconds or HH:MM:SS (max 4, e.g. '12, 48, 1325').
            target_file: Optional sibling .mkv filename; leave empty for the current item.
        """
        mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

        raw_tokens = [tok.strip() for tok in str(timestamps_csv or "15,60").split(",") if tok.strip()]
        timestamps_sec = [_hms_to_seconds(tok) for tok in raw_tokens[:4]] or [15.0, 60.0]

        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
        frames_dir = ctx.bridge.config.scratch_dir / f"ai_frames_{scope}"
        frames_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(frames_dir)

        try:
            extracted: list[tuple[float, Path]] = []
            for idx_f, ts_val in enumerate(timestamps_sec):
                jpg_p = frames_dir / f"frame_{idx_f:02d}_{int(ts_val)}s.jpg"
                cmd = [
                    ctx.bridge.config.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{ts_val:.2f}",
                    "-i",
                    str(mkv_p),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale='min(960,iw)':-2",
                    "-q:v",
                    "4",
                    "-y",
                    str(jpg_p),
                ]
                res = ctx.bridge.config.run_cmd(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30
                )
                if res.returncode == 0 and jpg_p.exists() and jpg_p.stat().st_size > 0:
                    extracted.append((ts_val, jpg_p))

            if not extracted:
                return f"Could not extract video frames from '{mkv_p.name}' at {timestamps_csv}."

            if ctx.bridge._has_live_sdk_backend(ctx.api_key):
                try:
                    import google.antigravity as agy

                    prompt_parts: list[Any] = [
                        (
                            f"Inspect these {len(extracted)} video frame(s) from '{mkv_p.name}'. "
                            "For each frame timestamp, transcribe ALL visible on-screen text verbatim "
                            "(episode/movie title cards, 'Written by' / 'Directed by' credits, lower-third "
                            "interviewee names, chapter slates, copyright years) and briefly note whether the frame "
                            "is an opening title sequence, black transition, end credits, or live scene."
                        )
                    ]
                    for ts_val, jpg_p in extracted:
                        prompt_parts.append(f"\nFrame @ {_seconds_to_hms(ts_val)} ({ts_val:.1f}s):")
                        prompt_parts.append(agy.types.Image.from_file(str(jpg_p)))

                    vision_text = _run_sdk_vision_parts(
                        ctx,
                        prompt_parts,
                        system_instructions="You are a precise optical title-card and video-frame OCR analyst.",
                        max_output_chars=6000,
                        timeout_sec=45.0,
                        budget_limit=True,
                    )
                    if vision_text:
                        return vision_text
                except Exception as v_exc:
                    ctx.bridge.log(
                        f"[Warning] Multimodal frame vision pass failed ({v_exc}); checking local OCR fallback."
                    )

            frame_reports = []
            batch_tag = int(time.time() * 1000) % 100000
            ocr_env = os.environ.copy()
            ocr_env["TMP"] = ocr_env["TEMP"] = ocr_env["TMPDIR"] = str(frames_dir)
            for idx_rep, (ts_val, jpg_p) in enumerate(extracted):
                ocr_txt = _run_local_image_ocr(ctx, jpg_p, ocr_env)
                saved_path_str = ""
                if ctx.eff_vision_dir is not None:
                    try:
                        ctx.eff_vision_dir.mkdir(parents=True, exist_ok=True)
                        dest_img = ctx.eff_vision_dir / f"vision_frame_{batch_tag}_{idx_rep:02d}_{int(ts_val)}s.jpg"
                        shutil.copyfile(jpg_p, dest_img)
                        saved_path_str = str(dest_img)
                    except OSError:
                        saved_path_str = ""
                rep_row: dict[str, Any] = {
                    "timestamp_hms": _seconds_to_hms(ts_val),
                    "timestamp_sec": round(ts_val, 2),
                    "frame_bytes": jpg_p.stat().st_size,
                    "ocr_text": ocr_txt or "(inspect saved_image_path directly or check Tesseract OCR)",
                }
                if saved_path_str:
                    rep_row["saved_image_path"] = saved_path_str
                frame_reports.append(rep_row)
            return json.dumps({"file": mkv_p.name, "frames": frame_reports})
        finally:
            unregister_active_scratch(frames_dir)
            shutil.rmtree(frames_dir, ignore_errors=True)

    return extract_video_frames_for_vision


def _extract_contact_sheet_tiles(
    ctx: ForensicToolContext,
    mkv_p: Path,
    sheet_dir: Path,
    timestamps: list[float],
    cols: int,
) -> list[dict[str, Any]]:
    """Extracts scaled tile JPGs for each timestamp and returns the tile legend."""
    tile_legend: list[dict[str, Any]] = []
    for idx_t, ts_val in enumerate(timestamps):
        tile_jpg = sheet_dir / f"tile_{idx_t:02d}.jpg"
        cmd = [
            ctx.bridge.config.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{ts_val:.2f}",
            "-i",
            str(mkv_p),
            "-frames:v",
            "1",
            "-vf",
            "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
            "-q:v",
            "4",
            "-y",
            str(tile_jpg),
        ]
        r_tile = ctx.bridge.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25)
        if r_tile.returncode == 0 and tile_jpg.exists() and tile_jpg.stat().st_size > 0:
            tile_legend.append(
                {
                    "tile": idx_t + 1,
                    "row": (idx_t // cols) + 1,
                    "col": (idx_t % cols) + 1,
                    "timestamp_sec": ts_val,
                    "timestamp_hms": _seconds_to_hms(ts_val),
                }
            )
    return tile_legend


def _compose_contact_sheet_image(ctx: ForensicToolContext, sheet_dir: Path, cols: int, rows: int) -> Path:
    """Stitches extracted tile JPGs into a single contact-sheet image via ffmpeg."""
    sheet_jpg = sheet_dir / "contact_sheet.jpg"
    tile_cmd = [
        ctx.bridge.config.ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-framerate",
        "1",
        "-i",
        str(sheet_dir / "tile_%02d.jpg"),
        "-frames:v",
        "1",
        "-vf",
        f"tile={cols}x{rows}:padding=4:margin=4",
        "-q:v",
        "3",
        "-y",
        str(sheet_jpg),
    ]
    r_sheet = ctx.bridge.config.run_cmd(tile_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
    if r_sheet.returncode != 0 or not sheet_jpg.exists():
        first_tiles = sorted(sheet_dir.glob("tile_*.jpg"))
        if first_tiles:
            shutil.copyfile(first_tiles[0], sheet_jpg)
    return sheet_jpg


def _analyze_or_save_contact_sheet(
    ctx: ForensicToolContext,
    mkv_p: Path,
    sheet_jpg: Path,
    tile_legend: list[dict[str, Any]],
    cols: int,
    rows: int,
    s_bound: float,
    e_bound: float,
) -> str:
    """Runs SDK vision analysis on `sheet_jpg`, or saves it and returns the tile manifest JSON."""
    if ctx.bridge._has_live_sdk_backend(ctx.api_key) and sheet_jpg.exists():
        try:
            import google.antigravity as agy

            legend_txt = ", ".join(
                f"Tile {t['tile']} (R{t['row']}C{t['col']})={t['timestamp_hms']}" for t in tile_legend
            )
            prompt_parts: list[Any] = [
                (
                    f"Inspect this {cols}x{rows} visual contact sheet from '{mkv_p.name}' (read "
                    f"left-to-right, top-to-bottom). Tile timestamp map: {legend_txt}. "
                    "Identify every tile that shows an episode/movie title card, opening credits "
                    "('Written by'/'Directed by'), black act-break or mid-file episode split boundary, "
                    "end credits/copyright year, or interviewee lower-third, and transcribe all visible "
                    "text verbatim with its corresponding Tile # and HH:MM:SS timestamp."
                ),
                agy.types.Image.from_file(str(sheet_jpg)),
            ]
            sheet_txt = _run_sdk_vision_parts(
                ctx,
                prompt_parts,
                system_instructions="You are a forensic video contact-sheet analyst and optical title-card reader.",
                max_output_chars=8000,
                timeout_sec=60.0,
                budget_limit=False,
            )
            if sheet_txt:
                return sheet_txt
        except Exception as s_exc:
            ctx.bridge.log(f"[Warning] Contact-sheet vision pass failed ({s_exc}); returning tile manifest.")

    saved_sheet_str = ""
    if ctx.eff_vision_dir is not None and sheet_jpg.exists():
        try:
            ctx.eff_vision_dir.mkdir(parents=True, exist_ok=True)
            dest_sheet = (
                ctx.eff_vision_dir
                / f"contact_sheet_{int(s_bound)}s_{int(e_bound)}s_{int(time.time() * 1000) % 100000}.jpg"
            )
            shutil.copyfile(sheet_jpg, dest_sheet)
            saved_sheet_str = str(dest_sheet)
        except OSError:
            saved_sheet_str = ""

    sheet_out: dict[str, Any] = {
        "file": mkv_p.name,
        "grid": f"{cols}x{rows}",
        "sheet_bytes": sheet_jpg.stat().st_size if sheet_jpg.exists() else 0,
        "tiles": tile_legend,
    }
    if saved_sheet_str:
        sheet_out["saved_image_path"] = saved_sheet_str
    return json.dumps(sheet_out)


def make_contact_sheet_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `generate_visual_contact_sheet` Tier 4 AI tool."""

    def generate_visual_contact_sheet(
        start_sec: float = 0.0,
        end_sec: float = 0.0,
        grid_cols: int = 4,
        grid_rows: int = 4,
        target_file: str = "",
    ) -> str:
        """Generates a multi-frame composite contact-sheet grid (up to 5x4 = 20 timestamps in 1 image!).

        Args:
            start_sec: Start of range in seconds (default 0.0).
            end_sec: End of range in seconds (0.0 = full duration of target MKV).
            grid_cols: Contact-sheet columns (2..5, default 4).
            grid_rows: Contact-sheet rows (2..4, default 4).
            target_file: Optional sibling .mkv filename; leave empty for the current item.
        """
        from redroom.core.prober import Prober

        mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

        cols = max(2, min(5, int(grid_cols or 4)))
        rows = max(2, min(4, int(grid_rows or 4)))
        n_tiles = cols * rows

        try:
            dur = float(Prober(ctx.bridge.config).probe(mkv_p).duration_seconds or 0.0)
        except Exception:
            dur = 0.0
        if dur <= 0.5:
            dur = max(10.0, float(end_sec or 60.0))

        s_bound = max(0.0, min(dur - 0.2, float(start_sec or 0.0)))
        e_bound = float(end_sec) if (end_sec and float(end_sec) > s_bound) else dur
        e_bound = min(dur, max(s_bound + 0.5, e_bound))
        span = max(0.5, e_bound - s_bound)
        timestamps = [round(s_bound + span * ((i + 0.5) / n_tiles), 2) for i in range(n_tiles)]

        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
        sheet_dir = ctx.bridge.config.scratch_dir / f"ai_sheet_{scope}"
        sheet_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(sheet_dir)

        try:
            tile_legend = _extract_contact_sheet_tiles(ctx, mkv_p, sheet_dir, timestamps, cols)
            if not tile_legend:
                return f"Could not extract frames for contact sheet from '{mkv_p.name}'."
            sheet_jpg = _compose_contact_sheet_image(ctx, sheet_dir, cols, rows)
            return _analyze_or_save_contact_sheet(ctx, mkv_p, sheet_jpg, tile_legend, cols, rows, s_bound, e_bound)
        finally:
            unregister_active_scratch(sheet_dir)
            shutil.rmtree(sheet_dir, ignore_errors=True)

    return generate_visual_contact_sheet
