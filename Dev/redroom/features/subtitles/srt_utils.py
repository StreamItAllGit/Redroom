# @module: redroom.features.subtitles.srt_utils
# @purpose: SRT/ASS/WebVTT timestamp math, styled-text conversion, slicing, and dialogue sampling.
# @depends-on: re, subprocess, collections.abc, pathlib, typing
# @exports: ms_to_timestamp, timestamp_to_ms, ass_time_to_ms, convert_styled_text_to_srt, slice_srt
"""SRT/ASS/WebVTT timestamp conversion, styled-text parsing, slicing, and dialogue window sampling."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

_SRT_TS_RE = re.compile(r"(\d+):(\d+):(\d+),(\d+)")
_ASS_TS_RE = re.compile(r"(\d+):(\d+):(\d+)[\.,](\d+)")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_BLANK_LINE_RE = re.compile(r"\r?\n\s*\r?\n")
_VTT_SPAN_RE = re.compile(r"(?:(\d+):)?(\d+:\d+[\.,]\d+)\s*-->\s*(?:(\d+):)?(\d+:\d+[\.,]\d+)")
_SRT_SPAN_RE = re.compile(r"(\d+:\d+:\d+[,\.]\d+)\s*-->\s*(\d+:\d+:\d+[,\.]\d+)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BRACKET_CUE_RE = re.compile(r"\[[^\]]+\]")
_PAREN_CUE_RE = re.compile(r"\([^\)]+\)")
_WS_RE = re.compile(r"\s+")


def ms_to_timestamp(ms: int) -> str:
    """Convert milliseconds to SRT timestamp ``HH:MM:SS,mmm``."""
    ms = max(0, ms)
    total_seconds = ms // 1000
    millis = ms % 1000
    seconds = total_seconds % 60
    minutes = (total_seconds // 60) % 60
    hours = total_seconds // 3600
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def timestamp_to_ms(ts: str) -> int:
    """Convert SRT timestamp ``HH:MM:SS,mmm`` or ``HH:MM:SS.mmm`` to milliseconds."""
    ts = ts.replace(".", ",").strip()
    match = _SRT_TS_RE.match(ts)
    if not match:
        return 0
    h, m, s, ms = map(int, match.groups())
    frac = match.group(4)
    if len(frac) == 1:
        ms *= 100
    elif len(frac) == 2:
        ms *= 10
    return (h * 3600 + m * 60 + s) * 1000 + ms


def ass_time_to_ms(ts: str) -> int:
    """Convert ASS/SSA timestamp ``H:MM:SS.cc`` to milliseconds."""
    match = _ASS_TS_RE.match(ts.strip())
    if not match:
        return 0
    h, mins, secs, frac = match.groups()
    if len(frac) == 1:
        ms = int(frac) * 100
    elif len(frac) == 2:
        ms = int(frac) * 10
    else:
        ms = int(frac[:3])
    return (int(h) * 3600 + int(mins) * 60 + int(secs)) * 1000 + ms


def _try_ffmpeg_to_srt(config: Any, raw_path: Path, output_srt: Path, log_fn: Callable[[str], None] | None) -> bool:
    """Attempt fast subtitle conversion via ffmpeg before falling back to pure Python."""
    try:
        cmd = [config.ffmpeg_path, "-y", "-i", str(raw_path), str(output_srt)]
        res = config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        return bool(res.returncode == 0 and output_srt.exists() and output_srt.stat().st_size > 10)
    except (OSError, subprocess.SubprocessError) as exc:
        if log_fn is not None:
            log_fn(f"  [Subtitles] ffmpeg styled-text conversion unavailable ({exc}); using pure-Python parser.")
        return False


def _parse_ass_dialogue_blocks(content: str) -> list[str]:
    """Parse ASS/SSA ``Dialogue:`` events into numbered SRT block strings."""
    srt_blocks: list[str] = []
    idx = 1
    for line in content.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line[len("Dialogue:") :].split(",", 9)
        if len(parts) < 10:
            continue
        start_ms = ass_time_to_ms(parts[1])
        end_ms = ass_time_to_ms(parts[2])
        text = _ASS_TAG_RE.sub("", parts[9])
        text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ").strip()
        if text:
            srt_blocks.append(f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n{text}")
            idx += 1
    return srt_blocks


def _parse_vtt_blocks(content: str) -> list[str]:
    """Parse WebVTT cue blocks into numbered SRT block strings."""
    srt_blocks: list[str] = []
    idx = 1
    for block in _BLANK_LINE_RE.split(content.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines or lines[0].upper().startswith("WEBVTT"):
            continue
        t_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if t_idx == -1:
            continue
        tm = _VTT_SPAN_RE.search(lines[t_idx])
        if not tm:
            continue
        s_str = f"{tm.group(1) or '00'}:{tm.group(2)}"
        e_str = f"{tm.group(3) or '00'}:{tm.group(4)}"
        start_ms = timestamp_to_ms(s_str)
        end_ms = timestamp_to_ms(e_str)
        text_lines = lines[t_idx + 1 :]
        if text_lines:
            srt_blocks.append(
                f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n" + "\n".join(text_lines)
            )
            idx += 1
    return srt_blocks


def convert_styled_text_to_srt(
    config: Any,
    raw_path: Path,
    output_srt: Path,
    log_fn: Callable[[str], None] | None = None,
) -> bool:
    """Convert ASS/SSA or WebVTT subtitle file to SRT via ffmpeg or pure-Python parser fallback."""
    output_srt.parent.mkdir(parents=True, exist_ok=True)
    if _try_ffmpeg_to_srt(config, raw_path, output_srt, log_fn):
        return True

    if not raw_path.exists():
        return False
    try:
        content = raw_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    if "Dialogue:" in content:
        srt_blocks = _parse_ass_dialogue_blocks(content)
    elif "-->" in content:
        srt_blocks = _parse_vtt_blocks(content)
    else:
        srt_blocks = []

    if not srt_blocks:
        return False

    output_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
    return True


def slice_srt(srt_path: Path, start_ms: int, end_ms: int, output_srt: Path) -> bool:
    """Slice an SRT file between ``start_ms`` and ``end_ms``, resetting timestamps to ``00:00:00,000``."""
    if not srt_path.exists():
        return False

    try:
        content = srt_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    blocks = _BLANK_LINE_RE.split(content.strip())
    new_blocks: list[str] = []
    new_index = 1

    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        time_line_idx = next((idx for idx, ln in enumerate(lines) if "-->" in ln), -1)
        if time_line_idx == -1:
            continue
        time_match = _SRT_SPAN_RE.search(lines[time_line_idx])
        if not time_match:
            continue

        sub_start_ms = timestamp_to_ms(time_match.group(1))
        sub_end_ms = timestamp_to_ms(time_match.group(2))
        if sub_end_ms <= start_ms or sub_start_ms >= end_ms:
            continue

        rel_start = max(0, sub_start_ms - start_ms)
        rel_end = max(0, sub_end_ms - start_ms)
        text_lines = lines[time_line_idx + 1 :]
        new_block = f"{new_index}\n{ms_to_timestamp(rel_start)} --> {ms_to_timestamp(rel_end)}\n" + "\n".join(
            text_lines
        )
        new_blocks.append(new_block)
        new_index += 1

    output_srt.parent.mkdir(parents=True, exist_ok=True)
    output_srt.write_text("\n\n".join(new_blocks) + "\n", encoding="utf-8")
    return True


def extract_dialogue_samples(srt_path: Path) -> dict[str, str]:
    """Extract cleaned dialogue samples partitioned across opening, middle, climax, and full segments."""
    empty = {"opening": "", "middle": "", "climax": "", "all": ""}
    if not srt_path.exists():
        return empty

    try:
        content = srt_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return empty

    timed_dialogue: list[tuple[int, str]] = []
    max_time_ms = 0

    for block in _BLANK_LINE_RE.split(content.strip()):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        time_match = _SRT_SPAN_RE.search(block)
        if not time_match:
            continue
        start_ms = timestamp_to_ms(time_match.group(1))
        if start_ms > max_time_ms:
            max_time_ms = start_ms

        text = " ".join(lines[2:] if lines[0].isdigit() else lines[1:])
        text = _HTML_TAG_RE.sub(" ", text)
        text = _BRACKET_CUE_RE.sub(" ", text)
        text = _PAREN_CUE_RE.sub(" ", text)
        text = _WS_RE.sub(" ", text).strip()
        if text:
            timed_dialogue.append((start_ms, text))

    if not timed_dialogue:
        return empty

    mid_start = max_time_ms * 0.40
    mid_end = max_time_ms * 0.60
    climax_start = max_time_ms * 0.75
    climax_end = max_time_ms * 0.95
    opening_parts: list[str] = []
    middle_parts: list[str] = []
    climax_parts: list[str] = []
    all_parts: list[str] = []
    for ts_ms, line_text in timed_dialogue:
        all_parts.append(line_text)
        if ts_ms <= 180_000:
            opening_parts.append(line_text)
        if mid_start <= ts_ms <= mid_end:
            middle_parts.append(line_text)
        if climax_start <= ts_ms <= climax_end:
            climax_parts.append(line_text)
    return {
        "opening": " ".join(opening_parts),
        "middle": " ".join(middle_parts),
        "climax": " ".join(climax_parts),
        "all": " ".join(all_parts),
    }
