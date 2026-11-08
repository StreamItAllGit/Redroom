"""Resilient Google Lens composite sheet OCR runner with per-sheet retry and isolated fallback."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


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
    """Runs `chrome-lens-cli.exe` on a single composite sheet with up to `max_retries` retries (1.5s backoff)."""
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
            if res_lens is not None and res_lens.returncode == 0 and stdout_txt:
                return json.loads(stdout_txt)
        except Exception as exc:
            if log_callback and callable(log_callback):
                log_callback(
                    f"  [OCR] Google Lens sheet {sheet_idx}/{total_sheets} attempt {attempt}/{total_attempts} error: {exc}"
                )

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
    """Processes all composite sheets in `manifest_list` with per-sheet retry and isolated fallback.

    Returns `(all_entries, succeeded_sheets, failed_sheets)`.
    """
    total_sheets = len(manifest_list)
    total_subs = sum(
        len(s.get("bands", []) if isinstance(s.get("bands", []), list) else [s.get("bands")])
        for s in manifest_list
    )
    all_entries: List[Tuple[int, int, str]] = []
    done_subs = 0
    succeeded_sheets = 0
    failed_sheets = 0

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
        else:
            failed_sheets += 1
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
                # Single-sheet failure with no fallback: abort immediately
                return ([], 0, 1)

        done_subs += len(bands)

    return (all_entries, succeeded_sheets, failed_sheets)
