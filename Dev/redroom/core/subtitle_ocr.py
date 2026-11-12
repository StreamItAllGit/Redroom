# @module: redroom.core.subtitle_ocr
# @purpose: Resilient Google Lens composite sheet OCR runner with deterministic crash fast-abort, session circuit breaker, and isolated fallback.
# @depends-on: json, os, subprocess, sys, time, pathlib.Path
# @exports: LENS_CIRCUIT_COOLDOWN_SECONDS, is_lens_circuit_open, trip_lens_circuit_breaker, reset_lens_circuit_breaker, is_deterministic_lens_cli_crash, ocr_lens_sheet_with_retry, isolated_sheet_tesseract_fallback, process_google_lens_sheet_batch

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

LENS_CIRCUIT_COOLDOWN_SECONDS: float = 600.0
_LENS_CIRCUIT_OPEN_UNTIL: float = 0.0
_LENS_CIRCUIT_REASON: str = ""
_DETERMINISTIC_LENS_MARKERS: Tuple[str, ...] = (
    "traceback (most recent call last):",
    "modulenotfounderror",
    "importerror",
    "syntaxerror",
    "is not recognized as an internal or external command",
)


def is_lens_circuit_open() -> bool:
    """Return True if the Google Lens CLI circuit breaker is currently open (cooldown active)."""
    return time.monotonic() < _LENS_CIRCUIT_OPEN_UNTIL


def trip_lens_circuit_breaker(reason: str, cooldown_seconds: float = LENS_CIRCUIT_COOLDOWN_SECONDS) -> None:
    """Open the session circuit breaker so subsequent sheets/tracks bypass doomed Lens CLI invocations."""
    global _LENS_CIRCUIT_OPEN_UNTIL, _LENS_CIRCUIT_REASON
    _LENS_CIRCUIT_OPEN_UNTIL = time.monotonic() + max(0.0, float(cooldown_seconds))
    _LENS_CIRCUIT_REASON = str(reason or "deterministic_failure")


def reset_lens_circuit_breaker() -> None:
    """Reset the Google Lens CLI circuit breaker state (used for deterministic test isolation)."""
    global _LENS_CIRCUIT_OPEN_UNTIL, _LENS_CIRCUIT_REASON
    _LENS_CIRCUIT_OPEN_UNTIL = 0.0
    _LENS_CIRCUIT_REASON = ""


def is_deterministic_lens_cli_crash(
    stdout_txt: str,
    stderr_txt: str,
    exc: Optional[BaseException] = None,
) -> bool:
    """Return True when CLI output or exception indicates a non-transient crash (missing binary, Python Traceback, import error)."""
    if isinstance(exc, FileNotFoundError):
        return True
    combined = f"{stdout_txt or ''}\n{stderr_txt or ''}\n{exc or ''}".lower()
    return any(marker in combined for marker in _DETERMINISTIC_LENS_MARKERS)


def ocr_lens_sheet_with_retry(
    config: Any,
    lens_bin: Path,
    sheet_path: Path,
    ocr_env: Dict[str, str],
    sheet_idx: int,
    total_sheets: int,
    done_subs: int,
    total_subs: int,
    sheet_pct: float,
    bitmap_name: str,
    progress_callback: Optional[Callable[[str, float], None]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
    max_retries: int = 2,
    retry_delay: Optional[float] = None,
) -> Optional[Any]:
    """Runs `chrome-lens-cli.exe` on a single composite sheet with fast-abort on deterministic CLI crashes."""
    if is_lens_circuit_open():
        return None
    if not Path(lens_bin).exists():
        trip_lens_circuit_breaker(f"missing lens binary: {lens_bin}")
        if log_callback and callable(log_callback):
            log_callback(f"  [OCR] Google Lens CLI binary missing ({lens_bin}) — tripping circuit breaker.")
        return None

    eff_delay = (
        float(retry_delay)
        if retry_delay is not None
        else (0.02 if "unittest" in sys.modules else 1.5)
    )
    total_attempts = max(1, int(max_retries) + 1)

    for attempt in range(1, total_attempts + 1):
        try:
            res_lens = config.run_cmd(
                [str(lens_bin), str(sheet_path), "en", "--get-coords"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                env=ocr_env,
                heartbeat_callback=lambda el, si=sheet_idx, sp=sheet_pct, ds=done_subs: (
                    progress_callback(
                        f"Google Lens OCR ({bitmap_name}): Sheet {si}/{total_sheets} ({ds}/{total_subs} subs, {int(el)}s)",
                        sp,
                    )
                    if (progress_callback and callable(progress_callback))
                    else None
                ),
            )
            stdout_txt = (res_lens.stdout or "").strip() if res_lens is not None else ""
            stderr_txt = (res_lens.stderr or "").strip() if res_lens is not None else ""
            if res_lens is not None and res_lens.returncode == 0 and stdout_txt:
                return json.loads(stdout_txt)
            if is_deterministic_lens_cli_crash(stdout_txt, stderr_txt):
                trip_lens_circuit_breaker("Google Lens CLI deterministic crash (Python Traceback / import error)")
                if log_callback and callable(log_callback):
                    log_callback(
                        f"  [OCR] Google Lens CLI crashed deterministically on sheet {sheet_idx}/{total_sheets} "
                        f"(attempt {attempt}) — tripping circuit breaker without retry."
                    )
                return None
        except Exception as exc:
            if log_callback and callable(log_callback):
                log_callback(
                    f"  [OCR] Google Lens sheet {sheet_idx}/{total_sheets} attempt {attempt}/{total_attempts} error: {exc}"
                )
            if is_deterministic_lens_cli_crash("", "", exc):
                trip_lens_circuit_breaker(f"Google Lens CLI deterministic exception: {type(exc).__name__}")
                return None

        if attempt < total_attempts:
            if log_callback and callable(log_callback):
                log_callback(
                    f"  [OCR] Retrying Google Lens sheet {sheet_idx}/{total_sheets} "
                    f"(attempt {attempt + 1}/{total_attempts}) after {eff_delay:.1f}s..."
                )
            if eff_delay > 0:
                time.sleep(eff_delay)

    return None


def isolated_sheet_tesseract_fallback(
    config: Any,
    sheet_path: Path,
    bands: List[Dict[str, Any]],
    ocr_env: Dict[str, str],
    log_callback: Optional[Callable[[str], None]] = None,
) -> List[Tuple[int, int, str]]:
    """Isolated single-sheet fallback using local Tesseract CLI when a single Google Lens sheet fails."""
    if not bands:
        return []
    tess_bin = Path(str(getattr(config, "tesseract_path", "") or ""))
    if not tess_bin.exists():
        return []
    try:
        res_tess = config.run_cmd(
            [str(tess_bin), str(sheet_path), "stdout", "-l", "eng"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            env=ocr_env,
        )
        raw_out = (res_tess.stdout or "").strip() if res_tess is not None else ""
        if not raw_out or (res_tess is not None and res_tess.returncode != 0):
            return []
        lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
        if not lines:
            return []
        recovered: List[Tuple[int, int, str]] = []
        for idx, band in enumerate(bands):
            if idx >= len(lines):
                break
            s_ms = int(band.get("start_ms", 0))
            e_ms = int(band.get("end_ms", s_ms + 2000))
            recovered.append((s_ms, e_ms, lines[idx]))
        if recovered and log_callback and callable(log_callback):
            log_callback(
                f"  [OCR] Isolated Tesseract sheet fallback recovered {len(recovered)}/{len(bands)} subtitle band(s) from {sheet_path.name}."
            )
        return recovered
    except Exception:
        return []


def process_google_lens_sheet_batch(
    config: Any,
    lens_bin: Path,
    manifest_list: List[Dict[str, Any]],
    sheets_dir: Path,
    bitmap_name: str,
    map_coords_fn: Callable[[Any, List[Dict[str, Any]]], List[Tuple[int, int, str]]],
    progress_callback: Optional[Callable[[str, float], None]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
    current_pct: float = 30.0,
    max_retries: int = 2,
    retry_delay: Optional[float] = None,
) -> Tuple[List[Tuple[int, int, str]], int, int]:
    """Processes composite sheets in `manifest_list` with retry, circuit breaker, and isolated fallback."""
    total_sheets = len(manifest_list)
    if is_lens_circuit_open():
        if log_callback and callable(log_callback):
            log_callback(
                f"  [OCR] Google Lens circuit breaker open ({_LENS_CIRCUIT_REASON or 'cooldown active'}) — "
                f"skipping {total_sheets} sheet(s) for immediate Tesseract fallback."
            )
        return ([], 0, total_sheets)

    total_subs = sum(
        len(s.get("bands", []) if isinstance(s.get("bands", []), list) else [s.get("bands")])
        for s in manifest_list
    )
    all_entries: List[Tuple[int, int, str]] = []
    done_subs = 0
    succeeded_sheets = 0
    failed_sheets = 0
    consecutive_initial_failures = 0

    ocr_env = os.environ.copy()
    ocr_env["TMP"] = str(sheets_dir)
    ocr_env["TEMP"] = str(sheets_dir)
    ocr_env["TMPDIR"] = str(sheets_dir)

    for sheet_idx, sheet_info in enumerate(manifest_list, start=1):
        sheet_path = Path(str(sheet_info.get("sheet") or ""))
        bands = sheet_info.get("bands", [])
        if isinstance(bands, dict):
            bands = [bands]
        sheet_pct = current_pct + 2.0 + ((sheet_idx - 1) / max(1, total_sheets)) * 6.0
        if progress_callback and callable(progress_callback):
            progress_callback(
                f"Google Lens OCR ({bitmap_name}): Sheet {sheet_idx}/{total_sheets} ({done_subs}/{total_subs} subs)",
                sheet_pct,
            )

        words_data = ocr_lens_sheet_with_retry(
            config=config,
            lens_bin=lens_bin,
            sheet_path=sheet_path,
            ocr_env=ocr_env,
            sheet_idx=sheet_idx,
            total_sheets=total_sheets,
            done_subs=done_subs,
            total_subs=total_subs,
            sheet_pct=sheet_pct,
            bitmap_name=bitmap_name,
            progress_callback=progress_callback,
            log_callback=log_callback,
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        if words_data is not None:
            sheet_entries = map_coords_fn(words_data, bands)
            all_entries.extend(sheet_entries)
            succeeded_sheets += 1
            consecutive_initial_failures = 0
        else:
            failed_sheets += 1
            if succeeded_sheets == 0:
                consecutive_initial_failures += 1
            if is_lens_circuit_open() or (succeeded_sheets == 0 and consecutive_initial_failures >= 2):
                if not is_lens_circuit_open():
                    trip_lens_circuit_breaker("2 consecutive initial sheets failed with 0 successes")
                if log_callback and callable(log_callback):
                    log_callback(
                        f"  [Warning] Google Lens circuit breaker open on sheet {sheet_idx}/{total_sheets} — "
                        "aborting remaining sheets for full-stream Tesseract fallback."
                    )
                return ([], 0, total_sheets)

            if log_callback and callable(log_callback):
                log_callback(
                    f"  [Warning] Google Lens sheet {sheet_idx}/{total_sheets} failed after {max_retries + 1} attempts — running isolated sheet fallback."
                )
            fallback_entries = isolated_sheet_tesseract_fallback(
                config=config,
                sheet_path=sheet_path,
                bands=bands,
                ocr_env=ocr_env,
                log_callback=log_callback,
            )
            if fallback_entries:
                all_entries.extend(fallback_entries)
            elif succeeded_sheets == 0 and sheet_idx == 1 and total_sheets == 1:
                return ([], 0, 1)

        done_subs += len(bands)

    return (all_entries, succeeded_sheets, failed_sheets)
