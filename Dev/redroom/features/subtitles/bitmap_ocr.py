# @module: redroom.features.subtitles.bitmap_ocr
# @purpose: Composite PNG sheet unpacking, Google Lens coordinate mapping, and Tesseract OCR fallback.
# @depends-on: json, os, re, shutil, subprocess, collections.abc, pathlib, typing, config, subtitle_ocr, srt_utils
# @exports: clean_ocr_punctuation, map_lens_coords_to_bands, ocr_with_google_lens, ocr_with_tesseract, ocr_bitmap
"""Bitmap subtitle (.sup/.sub) sheet unpacking, Google Lens OCR, and SubtitleEdit Tesseract fallback."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig, register_active_scratch, sanitize_filename, unregister_active_scratch
from redroom.core.subtitle_ocr import is_lens_circuit_open, process_google_lens_sheet_batch
from redroom.features.subtitles.srt_utils import ms_to_timestamp


def clean_ocr_punctuation(text: str) -> str:
    """Normalize token spacing produced by word-level coordinate joining."""
    if not text:
        return ""
    cleaned = re.sub(r"\s+([,.;:?!])", r"\1", text)
    cleaned = re.sub(r"\s+'(m|re|ve|ll|d|s|t)\b", r"'\1", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b([a-zA-Z]+)'\s+(m|re|ve|ll|d|s|t)\b", r"\1'\2", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"([(\[])\s+", r"\1", cleaned)
    cleaned = re.sub(r"\s+([)\]])", r"\1", cleaned)
    cleaned = re.sub(r"\s+-\s+", "-", cleaned)
    cleaned = re.sub(r'"\s+([^"]*?)\s+"', r'"\1"', cleaned)
    return cleaned.strip()


def map_lens_coords_to_bands(
    words: list[dict[str, Any]],
    bands: list[dict[str, Any]],
) -> list[tuple[int, int, str]]:
    """Map Google Lens ``--get-coords`` word bounding boxes into vertical subtitle Y-bands."""
    entries: list[tuple[int, int, str]] = []
    if not isinstance(words, list) or not isinstance(bands, list):
        return entries

    for band in bands:
        y_min = float(band.get("y_min", 0.0))
        y_max = float(band.get("y_max", 1.0))
        start_ms = int(band.get("start_ms", 0))
        end_ms = int(band.get("end_ms", start_ms + 2000))
        b_words: list[tuple[float, float, float, str]] = []

        for w_obj in words:
            if not isinstance(w_obj, dict):
                continue
            for w_text, geom in w_obj.items():
                if not isinstance(geom, dict):
                    continue
                cy = float(geom.get("center_y", -1.0))
                if y_min <= cy <= y_max:
                    cx = float(geom.get("center_x", 0.0))
                    ch = float(geom.get("height", 0.04))
                    b_words.append((cy, cx, ch, str(w_text)))

        if not b_words:
            continue

        b_words.sort(key=lambda x: x[0])
        lines: list[str] = []
        cur_line = [b_words[0]]
        for word in b_words[1:]:
            if abs(word[0] - cur_line[-1][0]) <= max(word[2], cur_line[-1][2], 0.015) * 0.65:
                cur_line.append(word)
            else:
                cur_line.sort(key=lambda x: x[1])
                lines.append(clean_ocr_punctuation(" ".join(x[3] for x in cur_line)))
                cur_line = [word]
        cur_line.sort(key=lambda x: x[1])
        lines.append(clean_ocr_punctuation(" ".join(x[3] for x in cur_line)))

        full_text = "\n".join(ln for ln in lines if ln)
        if full_text:
            entries.append((start_ms, end_ms, full_text))

    return entries


DEFAULT_MANIFEST_WRITE_STMT = (
    "[System.IO.File]::WriteAllText((Join-Path $outDir 'manifest.json'), $manifestJson, $utf8NoBom)"
)


def build_lens_sheet_powershell_script(
    libse_dll: Path,
    bitmap_path: Path,
    idx_path: Path,
    sheets_dir: Path,
    ext: str,
    manifest_write_stmt: str | None = None,
) -> str:
    """Build the PowerShell script that unpacks ``.sup`` or ``.sub/.idx`` cues into composite PNG sheets."""
    ps_dll = str(libse_dll).replace("'", "''")
    ps_bmp = str(bitmap_path).replace("'", "''")
    ps_idx = str(idx_path).replace("'", "''")
    ps_out = str(sheets_dir).replace("'", "''")

    if ext == ".sup":
        loader_block = (
            "\n$log = New-Object System.Text.StringBuilder\n"
            f"$items = [Nikse.SubtitleEdit.Core.BluRaySup.BluRaySupParser]::ParseBluRaySup('{ps_bmp}', $log)\n"
        )
        item_extract_block = (
            "\n$bmp = $p.GetBitmap()\n"
            "$sMs = [int]$p.StartTimeCode.TotalMilliseconds\n"
            "$eMs = [int]$p.EndTimeCode.TotalMilliseconds\n"
        )
    else:
        loader_block = (
            "\n$parser = New-Object Nikse.SubtitleEdit.Core.VobSub.VobSubParser($false)\n"
            f"$parser.OpenSubIdx('{ps_bmp}', '{ps_idx}')\n"
            "$items = $parser.MergeVobSubPacks()\n"
        )
        item_extract_block = (
            "\n$cBlack = [System.Drawing.Color]::Black\n"
            "$cWhite = [System.Drawing.Color]::White\n"
            "$bmp = $p.SubPicture.GetBitmap($parser.IdxPalette, $cBlack, $cWhite, $cBlack, $cBlack, $false)\n"
            "$sMs = [int]$p.StartTime.TotalMilliseconds\n"
            "$eMs = [int]$p.EndTime.TotalMilliseconds\n"
        )

    return f"""
$ErrorActionPreference = 'Stop'
Add-Type -Path '{ps_dll}'
Add-Type -AssemblyName System.Drawing
{loader_block}
$batchSize = 25
$outDir = '{ps_out}'
$manifest = @()
for ($b = 0; $b -lt $items.Count; $b += $batchSize) {{
    $endIdx = [Math]::Min($b + $batchSize, $items.Count)
    $padY = 40
    $maxWidth = 1000
    $totalHeight = $padY
    $bmps = @()
    $times = @()
    for ($i = $b; $i -lt $endIdx; $i++) {{
        $p = $items[$i]
        {item_extract_block}
        $bmps += $bmp
        $times += @{{ idx = $i; s = $sMs; e = $eMs }}
        if ($bmp.Width + 40 -gt $maxWidth) {{ $maxWidth = $bmp.Width + 40 }}
        $totalHeight += $bmp.Height + $padY
    }}
    $canvas = New-Object System.Drawing.Bitmap($maxWidth, $totalHeight)
    $g = [System.Drawing.Graphics]::FromImage($canvas)
    $g.Clear([System.Drawing.Color]::Black)
    $curY = $padY
    $bands = @()
    for ($j = 0; $j -lt $bmps.Count; $j++) {{
        $bmp = $bmps[$j]
        $t = $times[$j]
        $yEnd = $curY + $bmp.Height
        $g.DrawImage($bmp, 20, $curY, $bmp.Width, $bmp.Height)
        $bands += @{{
            index = $t.idx
            start_ms = $t.s
            end_ms = $t.e
            y_min = [double]($curY - 12) / $totalHeight
            y_max = [double]($yEnd + 12) / $totalHeight
        }}
        $curY = $yEnd + $padY
        $bmp.Dispose()
    }}
    $g.Dispose()
    $sheetPath = Join-Path $outDir ('sheet_{{0:D4}}.png' -f ([int]($b / $batchSize)))
    $canvas.Save($sheetPath, [System.Drawing.Imaging.ImageFormat]::Png)
    $canvas.Dispose()
    $manifest += @{{
        sheet = $sheetPath
        bands = $bands
    }}
}}
$manifestJson = ($manifest | ConvertTo-Json -Depth 6)
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
{manifest_write_stmt or DEFAULT_MANIFEST_WRITE_STMT}
"""


def _unpack_bitmap_sheets(
    config: RedroomConfig,
    libse_dll: Path,
    bitmap_path: Path,
    idx_path: Path,
    sheets_dir: Path,
    ext: str,
    progress_callback: Callable[[str, float], None] | None,
    log_fn: Callable[[str], None],
    current_pct: float,
    manifest_write_stmt: str | None = None,
) -> list[dict[str, Any]] | None:
    """Invoke libse.dll via PowerShell to render composite PNG sheets and return the parsed manifest."""
    ps_script = build_lens_sheet_powershell_script(
        libse_dll, bitmap_path, idx_path, sheets_dir, ext, manifest_write_stmt=manifest_write_stmt
    )
    log_fn(f"  [OCR] Unpacking {bitmap_path.name} into composite sheets for Google Lens...")
    if progress_callback and callable(progress_callback):
        progress_callback(f"Unpacking {bitmap_path.name} into composite sheets for Google Lens...", current_pct + 1.0)

    res_ps = config.run_cmd(
        ["powershell", "-NoProfile", "-Command", ps_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
        heartbeat_callback=lambda el: (
            progress_callback(f"Unpacking {bitmap_path.name} bitmaps ({int(el)}s elapsed)...", current_pct + 1.5)
            if (progress_callback and callable(progress_callback))
            else None
        ),
    )
    manifest_file = sheets_dir / "manifest.json"
    if res_ps.returncode != 0 or not manifest_file.exists():
        return None

    raw_manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
    manifest_list: list[dict[str, Any]] = [raw_manifest] if isinstance(raw_manifest, dict) else (raw_manifest or [])
    total_sheets = len(manifest_list)
    total_subs = sum(len(s.get("bands", [])) for s in manifest_list)
    if total_sheets == 0 or total_subs == 0:
        return None
    return manifest_list


def _write_entries_as_srt(entries: list[tuple[int, int, str]], output_srt: Path) -> bool:
    """Write ``(start_ms, end_ms, text)`` entries to ``output_srt`` and verify non-trivial size."""
    srt_blocks = [
        f"{idx}\n{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}\n{text}"
        for idx, (s_ms, e_ms, text) in enumerate(entries, start=1)
    ]
    output_srt.parent.mkdir(parents=True, exist_ok=True)
    output_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
    return output_srt.exists() and output_srt.stat().st_size > 20


def ocr_with_google_lens(
    config: RedroomConfig,
    bitmap_path: Path,
    output_srt: Path,
    map_coords_fn: Callable[[list[dict[str, Any]], list[dict[str, Any]]], list[tuple[int, int, str]]],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 30.0,
    manifest_write_stmt: str | None = None,
) -> bool:
    """Unpack ``.sup`` or ``.sub/.idx`` into composite PNG sheets and OCR via Google Lens CLI."""
    lens_bin = Path(config.google_lens_path)
    se_bin = Path(config.subtitle_edit_path)
    libse_dll = se_bin.parent / "libse.dll"
    if not lens_bin.exists() or not libse_dll.exists():
        return False

    if is_lens_circuit_open():
        log_fn(f"  [OCR] Google Lens circuit breaker open — bypassing sheet unpacking for {bitmap_path.name}.")
        return False

    ext = bitmap_path.suffix.lower()
    idx_path = bitmap_path.with_suffix(".idx")
    if ext not in (".sup", ".sub") or (ext == ".sub" and not idx_path.exists()):
        return False

    sheets_dir = config.scratch_dir / f"lens_sheets_{sanitize_filename(bitmap_path.stem)}_p{os.getpid()}_s"
    register_active_scratch(sheets_dir)
    try:
        sheets_dir.mkdir(parents=True, exist_ok=True)
        manifest_list = _unpack_bitmap_sheets(
            config,
            libse_dll,
            bitmap_path,
            idx_path,
            sheets_dir,
            ext,
            progress_callback,
            log_fn,
            current_pct,
            manifest_write_stmt=manifest_write_stmt,
        )
        if not manifest_list:
            return False

        all_entries, _ok_sheets, failed_sheets = process_google_lens_sheet_batch(
            config=config,
            lens_bin=lens_bin,
            manifest_list=manifest_list,
            sheets_dir=sheets_dir,
            bitmap_name=bitmap_path.name,
            map_coords_fn=map_coords_fn,
            progress_callback=progress_callback,
            log_callback=log_fn,
            current_pct=current_pct,
            max_retries=2,
        )
        if not all_entries:
            return False

        if _write_entries_as_srt(all_entries, output_srt):
            fallback_note = f" ({failed_sheets} isolated sheet fallback)" if failed_sheets > 0 else ""
            log_fn(
                f"  [OCR] Google Lens OCR completed ({len(all_entries)} subtitles across {len(manifest_list)} "
                f"sheet(s){fallback_note}) -> {output_srt.name}"
            )
            return True
    except subprocess.TimeoutExpired:
        log_fn(f"  [Warning] Google Lens composite OCR timed out for {bitmap_path.name}")
    except Exception as exc:
        log_fn(f"  [Warning] Google Lens composite OCR failed: {exc}")
    finally:
        unregister_active_scratch(sheets_dir)
        shutil.rmtree(sheets_dir, ignore_errors=True)

    return False


def ocr_with_tesseract(
    config: RedroomConfig,
    bitmap_path: Path,
    output_srt: Path,
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 30.0,
) -> bool:
    """Execute local Tesseract OCR on a bitmap subtitle via SubtitleEdit CLI."""
    if not Path(config.subtitle_edit_path).exists():
        return False

    try:
        log_fn(f"  [OCR] Running SubtitleEdit Tesseract OCR on {bitmap_path.name}...")
        if progress_callback and callable(progress_callback):
            progress_callback(f"Running SubtitleEdit Tesseract OCR ({bitmap_path.name})", current_pct + 4.0)

        cmd = [
            config.subtitle_edit_path,
            "/convert",
            str(bitmap_path),
            "srt",
            f"/outputfolder:{output_srt.parent}",
            "/ocrengine:tesseract",
            "/overwrite",
        ]

        def _tess_hb(elapsed: float) -> None:
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"Running Tesseract OCR on {bitmap_path.name} ({int(elapsed)}s elapsed)...",
                    min(current_pct + 8.0, current_pct + 4.0 + elapsed * 0.05),
                )

        expected_out = output_srt.parent / f"{bitmap_path.stem}.srt"
        tess_env = os.environ.copy()
        tess_tmp = Path(config.scratch_dir)
        tess_tmp.mkdir(parents=True, exist_ok=True)
        tess_env["TMP"] = str(tess_tmp)
        tess_env["TEMP"] = str(tess_tmp)
        tess_env["TMPDIR"] = str(tess_tmp)
        try:
            res = config.run_cmd(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                stall_timeout=config.stall_timeout_seconds,
                watched_paths=[expected_out, output_srt],
                heartbeat_callback=_tess_hb,
                env=tess_env,
            )
        except TypeError:
            res = config.run_cmd(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300, heartbeat_callback=_tess_hb
            )
        if expected_out.exists() and expected_out.stat().st_size > 20:
            if expected_out != output_srt:
                shutil.move(str(expected_out), str(output_srt))
            log_fn(f"  [OCR] SubtitleEdit Tesseract OCR completed successfully -> {output_srt.name}")
            return True
        if res.returncode == 0 and output_srt.exists() and output_srt.stat().st_size > 20:
            log_fn(f"  [OCR] SubtitleEdit Tesseract OCR completed successfully -> {output_srt.name}")
            return True
    except subprocess.TimeoutExpired:
        log_fn(
            f"  [Warning] SubtitleEdit Tesseract OCR stalled for {config.stall_timeout_seconds}s on {bitmap_path.name}"
        )
    except Exception as exc:
        log_fn(f"  [Warning] SubtitleEdit Tesseract OCR failed: {exc}")

    return False
