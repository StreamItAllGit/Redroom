"""Local On-Device Speech Recognition via faster-whisper or NeMo.

Invoked strictly when a video rip lacks embedded subtitles.
Extracts audio segments to NVMe scratch and transcribes locally
with zero tokens and zero external web requests.
"""
import os
import wave
import threading
import subprocess
from pathlib import Path
from typing import Optional, Dict, List, Tuple, Callable, Any

from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    sanitize_filename,
    safe_unlink,
    register_active_scratch,
    unregister_active_scratch,
)
from redroom.core.subtitles import ms_to_timestamp


def _patch_pyav_metadata_errors():
    """Patches av.open under Python 3.13 / PyAV 14+ where faster_whisper passes deprecated metadata_errors='ignore'."""
    try:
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
    except Exception:
        pass


class LocalASREngine:
    def __init__(self, config: Optional[RedroomConfig] = None, model_size: str = "base.en"):
        self.config = config or CONFIG
        self.model_size = model_size
        self._model = None
        self._device = "cpu"
        self._compute_type = "int8"
        self._cuda_disabled = False

    @staticmethod
    def _is_cuda_runtime_error(exc: BaseException) -> bool:
        """Detects missing CUDA/cuBLAS/cuDNN DLLs or driver runtime load errors."""
        if not isinstance(exc, (RuntimeError, OSError, ValueError)):
            return False
        msg = str(exc or "").lower()
        return any(
            tok in msg
            for tok in ("cublas", "cudnn", "cuda", "curand", "cufft", "nvrtc", "nvcuda", ".dll", ".so")
        )

    def _fallback_to_cpu(self, exc: BaseException) -> None:
        """Disables CUDA for this engine instance and re-initializes faster-whisper on CPU (int8)."""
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

    def _init_model(self):
        _patch_pyav_metadata_errors()
        if self._model is not None:
            return

        from faster_whisper import WhisperModel

        has_cuda = False
        if not self._cuda_disabled:
            try:
                import ctranslate2
                has_cuda = ctranslate2.get_cuda_device_count() > 0
            except Exception:
                try:
                    import torch
                    has_cuda = bool(torch.cuda.is_available())
                except Exception:
                    has_cuda = False

        if has_cuda and not self._cuda_disabled:
            self._device = "cuda"
            self._compute_type = "float16"
        else:
            self._device = "cpu"
            self._compute_type = "int8"

        # Cache models inside ~/.mkv-episode-matcher/cache or scratch
        download_root = str(self.config.cache_dir / "models")
        try:
            self._model = WhisperModel(
                self.model_size,
                device=self._device,
                compute_type=self._compute_type,
                download_root=download_root
            )
        except Exception as exc:
            if self._device == "cuda" and self._is_cuda_runtime_error(exc):
                self._cuda_disabled = True
                self._device = "cpu"
                self._compute_type = "int8"
                if hasattr(self.config, "log_to_file"):
                    self.config.log_to_file(
                        f"[ASR Fallback] CUDA model init failed ({exc}); switching faster-whisper to CPU (int8).",
                        level="WARNING",
                    )
                self._model = WhisperModel(
                    self.model_size,
                    device="cpu",
                    compute_type="int8",
                    download_root=download_root,
                )
            else:
                raise

    def _get_model(self):
        """Initializes (if needed) and returns the underlying faster-whisper WhisperModel instance."""
        self._init_model()
        return self._model

    def transcribe_wav_window(
        self,
        wav_path: Path,
        offset_seconds: float = 0.0,
    ) -> List[Tuple[float, float, str]]:
        """Transcribes a sliced WAV window into `[(abs_start_sec, abs_end_sec, text), ...]` with PyAV & CUDA-to-CPU fallback."""
        model = self._get_model()
        if model is None:
            return []
        base_off = float(offset_seconds or 0.0)

        def _run_window() -> List[Tuple[float, float, str]]:
            cur_model = self._model or model
            try:
                segments, _ = cur_model.transcribe(
                    str(wav_path),
                    beam_size=3,
                    language="en",
                    vad_filter=True,
                )
                seg_list = list(segments)
            except TypeError as te:
                if "metadata_errors" in str(te):
                    audio_np = self._load_wav_to_float32_ndarray(wav_path)
                    segments, _ = cur_model.transcribe(
                        audio_np,
                        beam_size=3,
                        language="en",
                        vad_filter=True,
                    )
                    seg_list = list(segments)
                else:
                    raise

            out: List[Tuple[float, float, str]] = []
            for seg in seg_list:
                s_val = base_off + float(getattr(seg, "start", 0.0) or 0.0)
                e_val = base_off + float(getattr(seg, "end", s_val) or s_val)
                txt = str(getattr(seg, "text", "") or "").strip()
                if txt:
                    out.append((s_val, e_val, txt))
            return out

        try:
            return _run_window()
        except Exception as exc:
            if (self._device == "cuda" or not self._cuda_disabled) and self._is_cuda_runtime_error(exc):
                self._fallback_to_cpu(exc)
                return _run_window()
            raise

    def transcribe_wav_file(
        self,
        wav_path: Path,
        offset_seconds: float = 0.0,
        include_timestamps: bool = False,
    ) -> str:
        """Transcribes a WAV file slice and returns either timestamped lines or joined plain dialogue text."""
        segs = self.transcribe_wav_window(wav_path, offset_seconds=offset_seconds)
        if not segs:
            return ""
        if include_timestamps:
            lines: List[str] = []
            for s_sec, _, txt in segs:
                tot = max(0, int(round(s_sec)))
                hh, rem = divmod(tot, 3600)
                mm, ss = divmod(rem, 60)
                lines.append(f"[{hh:02d}:{mm:02d}:{ss:02d}] {txt}")
            return "\n".join(lines)
        return " ".join(txt for _, _, txt in segs).strip()

    def extract_audio_segment(
        self,
        mkv_path: Path,
        start_seconds: float = 0.0,
        duration_seconds: Optional[float] = None,
        output_wav: Optional[Path] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        base_pct: float = 20.0
    ) -> bool:
        """Extracts a mono 16kHz WAV slice from the video container with Liveness Watchdog."""
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        if output_wav is None:
            output_wav = self.config.scratch_dir / f"temp_{safe_stem}.wav"
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.config.ffmpeg_path,
            "-y",
            "-ss", str(start_seconds),
            "-i", str(mkv_path),
        ]
        if duration_seconds is not None and duration_seconds > 0:
            cmd.extend(["-t", str(duration_seconds)])
        cmd.extend([
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", "16000",
            "-ac", "1",
            str(output_wav)
        ])

        def _ff_hb(elapsed: float):
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"ASR: Extracting 16kHz audio ({int(elapsed)}s elapsed)...",
                    min(base_pct + 14.0, base_pct + elapsed * 0.5)
                )

        def _ff_telem(telem: Dict[str, Any]):
            if not (progress_callback and callable(progress_callback)):
                return
            elapsed = float(telem.get("elapsed", 0.0) or 0.0)
            read_mbps = float(telem.get("read_mbps", 0.0) or 0.0)
            file_bytes = int(telem.get("file_bytes", 0) or 0)
            wav_mb = file_bytes / (1024.0 * 1024.0)
            speed_str = f" | {read_mbps:.1f} MB/s" if read_mbps >= 0.05 else ""
            progress_callback(
                f"ASR: Extracting 16kHz audio ({wav_mb:.1f} MB written{speed_str} | {int(elapsed)}s)...",
                min(base_pct + 14.0, base_pct + elapsed * 0.25)
            )

        try:
            try:
                res = self.config.run_cmd(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stall_timeout=self.config.stall_timeout_seconds,
                    watched_paths=[output_wav],
                    telemetry_callback=_ff_telem,
                    heartbeat_callback=_ff_hb
                )
            except TypeError:
                try:
                    res = self.config.run_cmd(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=180,
                        heartbeat_callback=_ff_hb
                    )
                except TypeError:
                    res = self.config.run_cmd(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ok = res.returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 1000
            if not ok and output_wav.exists():
                output_wav.unlink(missing_ok=True)
            return ok
        except subprocess.TimeoutExpired:
            if output_wav.exists():
                output_wav.unlink(missing_ok=True)
            return False

    def transcribe_audio(
        self,
        wav_path: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        base_pct: float = 35.0,
        target_pct: float = 95.0
    ) -> List[Tuple[int, int, str]]:
        """Transcribes a WAV file into a list of (start_ms, end_ms, text) segments with live duration ratio updates."""
        self._init_model()

        def _run_once() -> List[Tuple[int, int, str]]:
            try:
                segments, info = self._model.transcribe(
                    str(wav_path),
                    beam_size=3,
                    language="en",
                    vad_filter=True
                )
            except TypeError as te:
                if "metadata_errors" in str(te):
                    audio_np = self._load_wav_to_float32_ndarray(wav_path)
                    segments, info = self._model.transcribe(
                        audio_np,
                        beam_size=3,
                        language="en",
                        vad_filter=True
                    )
                else:
                    raise
            total_dur = float(getattr(info, "duration", 0.0) or 0.0)

            out: List[Tuple[int, int, str]] = []
            for seg in segments:
                start_ms = int(seg.start * 1000)
                end_ms = int(seg.end * 1000)
                text = seg.text.strip()
                if text:
                    out.append((start_ms, end_ms, text))
                if progress_callback and callable(progress_callback):
                    seg_end = float(getattr(seg, "end", 0.0) or 0.0)
                    if total_dur > 0:
                        ratio = min(1.0, max(0.0, seg_end / total_dur))
                        pct = base_pct + ratio * (target_pct - base_pct)
                        progress_callback(
                            f"ASR Transcribing: {int(seg_end)}s / {int(total_dur)}s ({int(ratio * 100)}%)",
                            pct
                        )
                    else:
                        progress_callback(f"ASR Transcribing: {int(seg_end)}s processed...", base_pct)
            return out

        try:
            return _run_once()
        except Exception as exc:
            if self._device == "cuda" and self._is_cuda_runtime_error(exc):
                if progress_callback and callable(progress_callback):
                    progress_callback("ASR: CUDA runtime DLL unavailable; retrying on CPU (int8)...", base_pct)
                self._fallback_to_cpu(exc)
                return _run_once()
            raise

    def transcribe_rip_to_srt(
        self,
        mkv_path: Path,
        output_srt: Path,
        duration_limit_seconds: Optional[float] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None
    ) -> bool:
        """Transcribes the media rip locally and saves as an SRT file."""
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        scratch_wav = self.config.scratch_dir / f"asr_{safe_stem}_{scope}.wav"
        register_active_scratch(scratch_wav)
        try:
            if progress_callback and callable(progress_callback):
                progress_callback(f"ASR: Extracting 16kHz audio to {self.config.scratch_dir}", 20.0)

            # Extract audio (if duration_limit_seconds is None, extracts entire rip)
            success = self.extract_audio_segment(
                mkv_path=mkv_path,
                start_seconds=0.0,
                duration_seconds=duration_limit_seconds,
                output_wav=scratch_wav,
                progress_callback=progress_callback,
                base_pct=20.0
            )
            if not success:
                return False

            if progress_callback and callable(progress_callback):
                progress_callback("ASR: Running faster-whisper transcription", 35.0)

            segments = self.transcribe_audio(
                scratch_wav,
                progress_callback=progress_callback,
                base_pct=35.0,
                target_pct=95.0
            )
            if not segments:
                return False

            output_srt.parent.mkdir(parents=True, exist_ok=True)
            srt_blocks = []
            for idx, (start_ms, end_ms, text) in enumerate(segments, start=1):
                block = f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n{text}"
                srt_blocks.append(block)

            with open(output_srt, "w", encoding="utf-8") as f:
                f.write("\n\n".join(srt_blocks) + "\n")

            if progress_callback and callable(progress_callback):
                progress_callback("ASR: Full SRT transcript written", 100.0)

            return True
        finally:
            unregister_active_scratch(scratch_wav)
            safe_unlink(scratch_wav)

    def extract_multi_window_asr(
        self,
        mkv_path: Path,
        total_duration_seconds: float,
        progress_callback: Optional[Callable[[str, float], None]] = None
    ) -> Dict[str, str]:
        """Progressively extracts dialogue samples across opening, middle, and end segments."""
        scratch = self.config.scratch_dir
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        samples = {"opening": "", "middle": "", "climax": "", "all": ""}

        # 1. Opening: 0 - 180s
        if progress_callback and callable(progress_callback):
            progress_callback("ASR: Sampling opening dialogue window (0-180s)", 10.0)
        wav_open = scratch / f"asr_open_{safe_stem}_{scope}.wav"
        register_active_scratch(wav_open)
        try:
            if self.extract_audio_segment(mkv_path, 0.0, min(180.0, total_duration_seconds), wav_open, progress_callback=progress_callback, base_pct=10.0):
                segs = self.transcribe_audio(wav_open, progress_callback=progress_callback, base_pct=15.0, target_pct=33.0)
                samples["opening"] = " ".join([s[2] for s in segs])
        finally:
            unregister_active_scratch(wav_open)
            safe_unlink(wav_open)

        # 2. Middle: approx 50% runtime for 180s
        if progress_callback and callable(progress_callback):
            progress_callback("ASR: Sampling middle dialogue window (50%)", 34.0)
        mid_point = max(0.0, (total_duration_seconds * 0.50) - 90.0)
        wav_mid = scratch / f"asr_mid_{safe_stem}_{scope}.wav"
        register_active_scratch(wav_mid)
        try:
            if self.extract_audio_segment(mkv_path, mid_point, 180.0, wav_mid, progress_callback=progress_callback, base_pct=34.0):
                segs = self.transcribe_audio(wav_mid, progress_callback=progress_callback, base_pct=40.0, target_pct=66.0)
                samples["middle"] = " ".join([s[2] for s in segs])
        finally:
            unregister_active_scratch(wav_mid)
            safe_unlink(wav_mid)

        # 3. Climax / End: approx 80% runtime for 180s
        if progress_callback and callable(progress_callback):
            progress_callback("ASR: Sampling climax dialogue window (80%)", 67.0)
        end_point = max(0.0, (total_duration_seconds * 0.80) - 90.0)
        wav_end = scratch / f"asr_end_{safe_stem}_{scope}.wav"
        register_active_scratch(wav_end)
        try:
            if self.extract_audio_segment(mkv_path, end_point, 180.0, wav_end, progress_callback=progress_callback, base_pct=67.0):
                segs = self.transcribe_audio(wav_end, progress_callback=progress_callback, base_pct=72.0, target_pct=98.0)
                samples["climax"] = " ".join([s[2] for s in segs])
        finally:
            unregister_active_scratch(wav_end)
            safe_unlink(wav_end)

        samples["all"] = f"{samples['opening']} {samples['middle']} {samples['climax']}".strip()
        return samples
