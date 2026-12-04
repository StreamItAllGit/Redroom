# @module: redroom.features.ai.tools_transcript_audio
# @purpose: Subtitle transcript reader, disc folder lister, and ffmpeg+ASR audio transcription tools.
# @depends-on: contextlib, json, os, shutil, subprocess, threading, time, pathlib, redroom.core.config, text_utils
# @exports: make_inspect_transcript_tool, make_inspect_disc_directory_tool, make_transcribe_audio_tool
"""Transcript reader, disc directory context probe, and audio-window ASR tool builders."""

import contextlib
import json
import os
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


def make_inspect_transcript_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `inspect_subtitle_transcript` AI tool."""

    def inspect_subtitle_transcript(
        section: str = "opening",
        search_query: str = "",
        track_index: int = 0,
        start_sec: float = -1.0,
        end_sec: float = -1.0,
        target_file: str = "",
    ) -> str:
        """Reads or searches extracted subtitle transcripts (.srt) across all tracks and arbitrary time ranges.

        Use this tool to find spoken episode title cards, character names, credits, or exact mid-file split
        timestamps (`start_sec`..`end_sec`) when multiple episodes are combined or irregularly split!

        Args:
            section: 'opening' (0-20%), 'early' (20-40%), 'middle' (40-60%), 'late' (60-80%), 'credits'
            (80-100%), or 'all'.
            search_query: Optional keyword or case-insensitive phrase to grep across the transcript.
            track_index: 0 for primary SRT (Master/Regular/Auto), 1..N for secondary tracks
            (Commentary/Forced/etc.).
            start_sec: Optional start time in seconds (e.g. 1260 for 00:21:00) to inspect a specific transition window.
            end_sec: Optional end time in seconds (e.g. 1500 for 00:25:00).
            target_file: Optional sibling .mkv filename when inspecting another track in the same folder.
        """
        active_srts = ctx.resolve_srt_list_for_target(target_file)
        active_entries: list[tuple[str, str]] = []
        track_header = ""
        t_idx = 0
        if isinstance(track_index, str) and not track_index.strip().lstrip("-").isdigit():
            wanted = track_index.strip().lower()
            for idx_s, cand_srt in enumerate(active_srts):
                if wanted in cand_srt.name.lower():
                    t_idx = idx_s
                    break
        else:
            try:
                t_idx = max(0, int(track_index or 0))
            except (TypeError, ValueError):
                t_idx = 0

        if active_srts:
            avail_names = [f"{i}:{p.name}" for i, p in enumerate(active_srts)]
            chosen_idx = min(t_idx, len(active_srts) - 1)
            chosen_srt = active_srts[chosen_idx]
            track_header = f"[Track {chosen_idx}: {chosen_srt.name} | Available: {', '.join(avail_names)}]\n"
            if chosen_idx == 0 and not target_file and ctx.srt_entries:
                active_entries = ctx.srt_entries
            else:
                active_entries = ctx.bridge._load_clean_srt_entries([chosen_srt], max_entries=6000)
        elif not target_file and ctx.srt_entries:
            active_entries = ctx.srt_entries

        if not active_entries:
            return (
                f"{track_header}No .srt subtitle transcript is available on disk for this track. Use "
                "transcribe_audio_window() or extract_video_frames_for_vision()!"
            )

        q = str(search_query or "").strip().lower()
        if q:
            hits = [f"[{ts}] {line}" for ts, line in active_entries if q in line.lower()]
            if not hits:
                return (
                    f"{track_header}No subtitle lines matched '{search_query}' across "
                    f"{len(active_entries)} caption lines."
                )
            return (track_header + "\n".join(hits[:90]))[:8000]

        s_bound = float(start_sec if start_sec is not None else -1.0)
        e_bound = float(end_sec if end_sec is not None else -1.0)
        if s_bound >= 0.0 or e_bound > 0.0:
            lo_s = max(0.0, s_bound)
            hi_s = e_bound if e_bound > lo_s else (lo_s + 600.0)
            window_lines = [f"[{ts}] {line}" for ts, line in active_entries if lo_s <= _hms_to_seconds(ts) <= hi_s]
            if not window_lines:
                return (
                    f"{track_header}No subtitle lines found in time window "
                    f"[{_seconds_to_hms(lo_s)} .. {_seconds_to_hms(hi_s)}]."
                )
            return (track_header + "\n".join(window_lines))[:8000]

        n = len(active_entries)
        sec_key = str(section or "opening").strip().lower()
        if sec_key == "all":
            lo, hi = (0, n)
        else:
            bands = {
                "opening": (0, max(1, int(n * 0.20))),
                "early": (int(n * 0.20), max(1, int(n * 0.40))),
                "middle": (int(n * 0.40), max(1, int(n * 0.60))),
                "late": (int(n * 0.60), max(1, int(n * 0.80))),
                "credits": (max(0, int(n * 0.80)), n),
            }
            lo, hi = bands.get(sec_key, bands["opening"])
        sliced = [f"[{ts}] {line}" for ts, line in active_entries[lo:hi]]
        return (track_header + "\n".join(sliced))[:8000] or "Selected transcript section is empty."

    return inspect_subtitle_transcript


def make_inspect_disc_directory_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `inspect_disc_directory_context` AI tool."""

    def inspect_disc_directory_context() -> str:
        """Lists the parent folder hierarchy and sibling .mkv/.nfo files with sizes around the source rip."""
        if not ctx.source_path:
            return "Source file path context unavailable."
        sp = Path(ctx.source_path)
        info: dict[str, Any] = {
            "source_file": sp.name,
            "parent_hierarchy": list(sp.parts[-4:]),
            "siblings": [],
        }
        with contextlib.suppress(OSError):
            if sp.parent and sp.parent.exists():
                for sib in sorted(sp.parent.iterdir())[:50]:
                    if sib.is_file() and sib.suffix.lower() in (".mkv", ".nfo", ".txt", ".srt"):
                        sz_mb = round(sib.stat().st_size / (1024 * 1024), 1)
                        info["siblings"].append({"name": sib.name, "size_mb": sz_mb})
        return json.dumps(info)

    return inspect_disc_directory_context


def make_transcribe_audio_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `transcribe_audio_window` AI tool."""

    def transcribe_audio_window(
        start_seconds: float = 0.0,
        duration_seconds: float = 75.0,
        target_file: str = "",
        audio_track_index: int = 0,
    ) -> str:
        """Transcribes spoken dialogue directly from any MKV audio stream using ffmpeg + local faster-whisper ASR.

        Use when a track lacks subtitle sidecars, to verify speech at split boundaries, or to inspect secondary audio
        streams (`audio_track_index=1..N`, e.g. Commentary tracks).

        Args:
            start_seconds: Start timestamp in seconds (>= 0).
            duration_seconds: Window length in seconds (clamped to 5..300s).
            target_file: Optional sibling .mkv filename; leave empty for the current item.
            audio_track_index: 0-based audio stream index (`0` = primary mix, `1..N` = commentary / alternate).
        """
        from redroom.core.asr import LocalASREngine

        mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

        s_sec = max(0.0, float(start_seconds or 0.0))
        d_sec = max(5.0, min(300.0, float(duration_seconds or 75.0)))
        a_idx = max(0, int(audio_track_index or 0))
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
        asr_dir = ctx.bridge.config.scratch_dir / f"ai_asr_{scope}"
        asr_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(asr_dir)
        wav_slice = asr_dir / "window.wav"

        try:
            cmd = [
                ctx.bridge.config.ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{s_sec:.2f}",
                "-t",
                f"{d_sec:.2f}",
                "-i",
                str(mkv_p),
                "-map",
                f"0:a:{a_idx}",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-y",
                str(wav_slice),
            ]
            res = ctx.bridge.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
            if res.returncode != 0 or not wav_slice.exists() or wav_slice.stat().st_size < 512:
                return f"ffmpeg audio slice (a:{a_idx}) failed for '{mkv_p.name}': {(res.stderr or '').strip()[:240]}"

            if ctx.bridge._lazy_asr_engine is None:
                ctx.bridge._lazy_asr_engine = LocalASREngine(ctx.bridge.config)

            lines: list[str] = []
            asr_cls_mod = str(getattr(type(ctx.bridge._lazy_asr_engine), "__module__", "") or "")
            if "unittest.mock" not in asr_cls_mod and hasattr(ctx.bridge._lazy_asr_engine, "transcribe_wav_window"):
                window_segs = ctx.bridge._lazy_asr_engine.transcribe_wav_window(wav_slice, offset_seconds=s_sec)
                for abs_start_sec, _abs_end_sec, txt in window_segs:
                    if txt:
                        lines.append(f"[{_seconds_to_hms(abs_start_sec)}] {txt}")
            else:
                model = ctx.bridge._lazy_asr_engine._get_model()
                if model is None:
                    return "faster-whisper ASR model is unavailable in this Python environment."
                segments_iter, _ = model.transcribe(str(wav_slice), beam_size=3, vad_filter=True)
                for seg in segments_iter:
                    abs_ts = _seconds_to_hms(s_sec + float(getattr(seg, "start", 0.0) or 0.0))
                    txt = str(getattr(seg, "text", "") or "").strip()
                    if txt:
                        lines.append(f"[{abs_ts}] {txt}")
            if not lines:
                return (
                    f"No speech detected in '{mkv_p.name}' between {_seconds_to_hms(s_sec)} and "
                    f"{_seconds_to_hms(s_sec + d_sec)}."
                )
            return ("\n".join(lines))[:6000]
        except Exception as exc:
            return f"Audio window transcription failed: {exc}"
        finally:
            unregister_active_scratch(asr_dir)
            shutil.rmtree(asr_dir, ignore_errors=True)

    return transcribe_audio_window
