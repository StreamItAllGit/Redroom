# @module: redroom.core.asr_audio
# @purpose: FFmpeg audio extraction, WAV numpy fallback, CUDA error matching, and SRT output helpers for ASR
# @depends-on: contextlib, pathlib, subprocess, wave, typing, redroom.core.config, redroom.core.subtitles
# @exports: patch_pyav_metadata_errors, is_cuda_runtime_error, extract_audio_segment_ffmpeg, write_srt_segments
"""Low-level WAV extraction, PyAV compatibility patching, and SRT serialization for `LocalASREngine`."""

from __future__ import annotations

import contextlib
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import sanitize_filename
from redroom.core.subtitles import ms_to_timestamp


def patch_pyav_metadata_errors() -> None:
    """Patches `av.open` under Python 3.13 / PyAV 14+ when `metadata_errors='ignore'` is rejected."""
    with contextlib.suppress(Exception):
        import av

        orig_open = getattr(av, "open", None)
        if orig_open is not None and not getattr(orig_open, "_redroom_patched", False):

            def _safe_av_open(*args, **kwargs):
                try:
                    return orig_open(*args, **kwargs)
                except TypeError as te:
                    if "metadata_errors" in str(te) and "metadata_errors" in kwargs:
                        cleaned_kw = {k: v for k, v in kwargs.items() if k != "metadata_errors"}
                        return orig_open(*args, **cleaned_kw)
                    raise

            _safe_av_open._redroom_patched = True
            av.open = _safe_av_open


def is_cuda_runtime_error(exc: BaseException) -> bool:
    """Detects missing CUDA/cuBLAS/cuDNN DLLs or driver runtime load errors."""
    if not isinstance(exc, (RuntimeError, OSError, ValueError)):
        return False
    msg = str(exc or "").lower()
    return any(tok in msg for tok in ("cublas", "cudnn", "cuda", "curand", "cufft", "nvrtc", "nvcuda", ".dll", ".so"))


def load_wav_to_float32_ndarray(wav_path: Path):
    """Loads a 16-bit PCM mono WAV directly into a 1D float32 numpy array without relying on PyAV."""
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        n_channels = max(1, wf.getnchannels())
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)
    audio_i16 = np.frombuffer(raw_bytes, dtype=np.int16)
    if n_channels > 1:
        audio_i16 = audio_i16.reshape(-1, n_channels).mean(axis=1).astype(np.int16)
    return audio_i16.astype(np.float32) / 32768.0


def extract_audio_segment_ffmpeg(
    config: Any,
    mkv_path: Path,
    start_seconds: float = 0.0,
    duration_seconds: float | None = None,
    output_wav: Path | None = None,
    progress_callback: Callable[[str, float], None] | None = None,
    base_pct: float = 20.0,
) -> bool:
    """Extracts a mono 16kHz WAV slice from the video container with Liveness Watchdog."""
    safe_stem = sanitize_filename(mkv_path.stem) or "rip"
    if output_wav is None:
        output_wav = config.scratch_dir / f"temp_{safe_stem}.wav"
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [config.ffmpeg_path, "-y", "-ss", str(start_seconds), "-i", str(mkv_path)]
    if duration_seconds is not None and duration_seconds > 0:
        cmd.extend(["-t", str(duration_seconds)])
    cmd.extend(["-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", str(output_wav)])

    def _ff_hb(elapsed: float):
        if progress_callback and callable(progress_callback):
            progress_callback(
                f"ASR: Extracting 16kHz audio ({int(elapsed)}s elapsed)...",
                min(base_pct + 14.0, base_pct + elapsed * 0.5),
            )

    def _ff_telem(telem: dict[str, Any]):
        if not (progress_callback and callable(progress_callback)):
            return
        elapsed = float(telem.get("elapsed", 0.0) or 0.0)
        read_mbps = float(telem.get("read_mbps", 0.0) or 0.0)
        wav_mb = int(telem.get("file_bytes", 0) or 0) / (1024.0 * 1024.0)
        speed_str = f" | {read_mbps:.1f} MB/s" if read_mbps >= 0.05 else ""
        progress_callback(
            f"ASR: Extracting 16kHz audio ({wav_mb:.1f} MB written{speed_str} | {int(elapsed)}s)...",
            min(base_pct + 14.0, base_pct + elapsed * 0.25),
        )

    try:
        try:
            res = config.run_cmd(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stall_timeout=config.stall_timeout_seconds,
                watched_paths=[output_wav],
                telemetry_callback=_ff_telem,
                heartbeat_callback=_ff_hb,
            )
        except TypeError:
            try:
                res = config.run_cmd(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, heartbeat_callback=_ff_hb
                )
            except TypeError:
                res = config.run_cmd(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ok = res.returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 1000
        if not ok and output_wav.exists():
            output_wav.unlink(missing_ok=True)
        return ok
    except subprocess.TimeoutExpired:
        if output_wav.exists():
            output_wav.unlink(missing_ok=True)
        return False


def write_srt_segments(segments: list[tuple[int, int, str]], output_srt: Path) -> None:
    """Formats `(start_ms, end_ms, text)` cues into UTF-8 `.srt` format and writes `output_srt`."""
    output_srt.parent.mkdir(parents=True, exist_ok=True)
    srt_blocks = [
        f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n{text}"
        for idx, (start_ms, end_ms, text) in enumerate(segments, start=1)
    ]
    output_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
