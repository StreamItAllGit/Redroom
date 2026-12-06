# @module: redroom.core.asr
# @purpose: Local on-device speech recognition via faster-whisper or NeMo.
# @depends-on: os, pathlib, threading, redroom.core.asr_audio, redroom.core.config
# @exports: LocalASREngine
"""Local on-device speech recognition via faster-whisper with CPU int8 fallback."""

import os
import threading
from collections.abc import Callable
from pathlib import Path

from redroom.core.asr_audio import (
    extract_audio_segment_ffmpeg,
    is_cuda_runtime_error,
    load_wav_to_float32_ndarray,
    patch_pyav_metadata_errors,
    write_srt_segments,
)
from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    register_active_scratch,
    safe_unlink,
    sanitize_filename,
    unregister_active_scratch,
)

_patch_pyav_metadata_errors = patch_pyav_metadata_errors


class LocalASREngine:
    """Runs local on-device ASR transcription against video slices with CUDA-to-CPU fallback."""

    def __init__(self, config: RedroomConfig | None = None, model_size: str = "base.en"):
        self.config = config or CONFIG
        self.model_size = model_size
        self._model = None
        self._device = "cpu"
        self._compute_type = "int8"
        self._cuda_disabled = False

    @staticmethod
    def _is_cuda_runtime_error(exc: BaseException) -> bool:
        return is_cuda_runtime_error(exc)

    def _fallback_to_cpu(self, exc: BaseException) -> None:
        self._cuda_disabled = True
        self._model = None
        self._device = "cpu"
        self._compute_type = "int8"
        if hasattr(self.config, "log_to_file"):
            self.config.log_to_file(
                f"[ASR Fallback] CUDA runtime library unavailable ({exc}); switching faster-whisper to CPU (int8).",
                level="WARNING",
            )
        self._init_model()

    @staticmethod
    def _load_wav_to_float32_ndarray(wav_path: Path):
        return load_wav_to_float32_ndarray(wav_path)

    def _init_model(self):
        patch_pyav_metadata_errors()
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        has_cuda = False
        if not self._cuda_disabled:
            try:
                import ctranslate2

                has_cuda = ctranslate2.get_cuda_device_count() > 0
            except Exception:
                has_cuda = False

        if has_cuda and not self._cuda_disabled:
            self._device, self._compute_type = "cuda", "float16"
        else:
            self._device, self._compute_type = "cpu", "int8"

        download_root = str(self.config.cache_dir / "models")
        try:
            self._model = WhisperModel(
                self.model_size, device=self._device, compute_type=self._compute_type, download_root=download_root
            )
        except Exception as exc:
            if self._device == "cuda" and is_cuda_runtime_error(exc):
                self._cuda_disabled = True
                self._device, self._compute_type = "cpu", "int8"
                if hasattr(self.config, "log_to_file"):
                    self.config.log_to_file(
                        f"[ASR Fallback] CUDA model init failed ({exc}); switching faster-whisper to CPU (int8).",
                        level="WARNING",
                    )
                self._model = WhisperModel(
                    self.model_size, device="cpu", compute_type="int8", download_root=download_root
                )
            else:
                raise

    def _get_model(self):
        self._init_model()
        return self._model

    def transcribe_wav_window(self, wav_path: Path, offset_seconds: float = 0.0) -> list[tuple[float, float, str]]:
        """Transcribes a sliced WAV window into `[(abs_start_sec, abs_end_sec, text), ...]`."""
        model = self._get_model()
        if model is None:
            return []
        base_off = float(offset_seconds or 0.0)

        def _run_window() -> list[tuple[float, float, str]]:
            cur_model = self._model or model
            try:
                segments, _ = cur_model.transcribe(str(wav_path), beam_size=3, language="en", vad_filter=True)
                seg_list = list(segments)
            except TypeError as te:
                if "metadata_errors" in str(te):
                    audio_np = load_wav_to_float32_ndarray(wav_path)
                    segments, _ = cur_model.transcribe(audio_np, beam_size=3, language="en", vad_filter=True)
                    seg_list = list(segments)
                else:
                    raise

            out: list[tuple[float, float, str]] = []
            for seg in seg_list:
                s_val = base_off + float(getattr(seg, "start", 0.0) or 0.0)
                e_val = base_off + float(getattr(seg, "end", s_val) or s_val)
                if txt := str(getattr(seg, "text", "") or "").strip():
                    out.append((s_val, e_val, txt))
            return out

        try:
            return _run_window()
        except Exception as exc:
            if (self._device == "cuda" or not self._cuda_disabled) and is_cuda_runtime_error(exc):
                self._fallback_to_cpu(exc)
                return _run_window()
            raise

    def transcribe_wav_file(self, wav_path: Path, offset_seconds: float = 0.0, include_timestamps: bool = False) -> str:
        """Transcribes a WAV slice and returns timestamped lines or joined plain dialogue text."""
        segs = self.transcribe_wav_window(wav_path, offset_seconds=offset_seconds)
        if not segs:
            return ""
        if include_timestamps:
            lines: list[str] = []
            for s_sec, _, txt in segs:
                hh, rem = divmod(max(0, round(s_sec)), 3600)
                mm, ss = divmod(rem, 60)
                lines.append(f"[{hh:02d}:{mm:02d}:{ss:02d}] {txt}")
            return "\n".join(lines)
        return " ".join(txt for _, _, txt in segs).strip()

    def extract_audio_segment(
        self,
        mkv_path: Path,
        start_seconds: float = 0.0,
        duration_seconds: float | None = None,
        output_wav: Path | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        base_pct: float = 20.0,
    ) -> bool:
        """Extracts a mono 16kHz WAV slice from `mkv_path` using ffmpeg."""
        return extract_audio_segment_ffmpeg(
            self.config,
            mkv_path,
            start_seconds=start_seconds,
            duration_seconds=duration_seconds,
            output_wav=output_wav,
            progress_callback=progress_callback,
            base_pct=base_pct,
        )

    def transcribe_audio(
        self,
        wav_path: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        base_pct: float = 35.0,
        target_pct: float = 95.0,
    ) -> list[tuple[int, int, str]]:
        """Transcribes a WAV file into `(start_ms, end_ms, text)` segments with duration updates."""
        self._init_model()

        def _run_once() -> list[tuple[int, int, str]]:
            try:
                segments, info = self._model.transcribe(str(wav_path), beam_size=3, language="en", vad_filter=True)
            except TypeError as te:
                if "metadata_errors" in str(te):
                    audio_np = load_wav_to_float32_ndarray(wav_path)
                    segments, info = self._model.transcribe(audio_np, beam_size=3, language="en", vad_filter=True)
                else:
                    raise
            total_dur = float(getattr(info, "duration", 0.0) or 0.0)

            out: list[tuple[int, int, str]] = []
            for seg in segments:
                text = seg.text.strip()
                if text:
                    out.append((int(seg.start * 1000), int(seg.end * 1000), text))
                if progress_callback and callable(progress_callback):
                    seg_end = float(getattr(seg, "end", 0.0) or 0.0)
                    if total_dur > 0:
                        ratio = min(1.0, max(0.0, seg_end / total_dur))
                        pct = base_pct + ratio * (target_pct - base_pct)
                        progress_callback(
                            f"ASR Transcribing: {int(seg_end)}s / {int(total_dur)}s ({int(ratio * 100)}%)", pct
                        )
                    else:
                        progress_callback(f"ASR Transcribing: {int(seg_end)}s processed...", base_pct)
            return out

        try:
            return _run_once()
        except Exception as exc:
            if self._device == "cuda" and is_cuda_runtime_error(exc):
                if progress_callback and callable(progress_callback):
                    progress_callback("ASR: CUDA runtime DLL unavailable; retrying on CPU (int8)...", base_pct)
                self._fallback_to_cpu(exc)
                return _run_once()
            raise

    def transcribe_rip_to_srt(
        self,
        mkv_path: Path,
        output_srt: Path,
        duration_limit_seconds: float | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> bool:
        """Transcribes the media rip locally and saves as an `.srt` file."""
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        scratch_wav = self.config.scratch_dir / f"asr_{safe_stem}_{scope}.wav"
        register_active_scratch(scratch_wav)
        try:
            if progress_callback and callable(progress_callback):
                progress_callback(f"ASR: Extracting 16kHz audio to {self.config.scratch_dir}", 20.0)
            if not self.extract_audio_segment(
                mkv_path=mkv_path,
                start_seconds=0.0,
                duration_seconds=duration_limit_seconds,
                output_wav=scratch_wav,
                progress_callback=progress_callback,
                base_pct=20.0,
            ):
                return False
            if progress_callback and callable(progress_callback):
                progress_callback("ASR: Running faster-whisper transcription", 35.0)
            segments = self.transcribe_audio(
                scratch_wav, progress_callback=progress_callback, base_pct=35.0, target_pct=95.0
            )
            if not segments:
                return False
            write_srt_segments(segments, output_srt)
            if progress_callback and callable(progress_callback):
                progress_callback("ASR: Full SRT transcript written", 100.0)
            return True
        finally:
            unregister_active_scratch(scratch_wav)
            safe_unlink(scratch_wav)

    def _sample_window_text(
        self,
        mkv_path: Path,
        wav_path: Path,
        start_seconds: float,
        duration_seconds: float,
        msg: str,
        extract_pct: float,
        base_pct: float,
        target_pct: float,
        progress_callback: Callable[[str, float], None] | None,
    ) -> str:
        if progress_callback and callable(progress_callback):
            progress_callback(msg, extract_pct)
        register_active_scratch(wav_path)
        try:
            if self.extract_audio_segment(
                mkv_path,
                start_seconds,
                duration_seconds,
                wav_path,
                progress_callback=progress_callback,
                base_pct=extract_pct,
            ):
                segs = self.transcribe_audio(
                    wav_path, progress_callback=progress_callback, base_pct=base_pct, target_pct=target_pct
                )
                return " ".join(s[2] for s in segs)
            return ""
        finally:
            unregister_active_scratch(wav_path)
            safe_unlink(wav_path)

    def extract_multi_window_asr(
        self,
        mkv_path: Path,
        total_duration_seconds: float,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> dict[str, str]:
        """Progressively extracts dialogue samples across opening, middle, and end segments."""
        scratch = self.config.scratch_dir
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        windows = (
            (
                "opening",
                "open",
                0.0,
                min(180.0, total_duration_seconds),
                "ASR: Sampling opening dialogue window (0-180s)",
                10.0,
                15.0,
                33.0,
            ),
            (
                "middle",
                "mid",
                max(0.0, (total_duration_seconds * 0.50) - 90.0),
                180.0,
                "ASR: Sampling middle dialogue window (50%)",
                34.0,
                40.0,
                66.0,
            ),
            (
                "climax",
                "end",
                max(0.0, (total_duration_seconds * 0.80) - 90.0),
                180.0,
                "ASR: Sampling climax dialogue window (80%)",
                67.0,
                72.0,
                98.0,
            ),
        )
        samples: dict[str, str] = {}
        for key, tag, start_s, dur_s, msg, e_pct, b_pct, t_pct in windows:
            wav_p = scratch / f"asr_{tag}_{safe_stem}_{scope}.wav"
            samples[key] = self._sample_window_text(
                mkv_path, wav_p, start_s, dur_s, msg, e_pct, b_pct, t_pct, progress_callback
            )
        samples["all"] = f"{samples['opening']} {samples['middle']} {samples['climax']}".strip()
        return samples
