# @module: redroom.features.ingestion.dialogue
# @purpose: Subtitle track extraction and faster-whisper ASR fallback for dialogue sampling.
# @depends-on: dataclasses, pathlib, typing, redroom.core.config, redroom.core.prober
# @exports: DialogueExtractionResult, extract_dialogue_for_item
"""Subtitle extraction and on-device ASR dialogue sampling for ingested MKV rips."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config import safe_unlink
from redroom.core.prober import MediaProbeResult


@dataclass
class DialogueExtractionResult:
    """Output bundle from embedded subtitle extraction and optional ASR fallback."""

    dialogue_samples: dict[str, str] = field(
        default_factory=lambda: {"opening": "", "middle": "", "climax": "", "all": ""}
    )
    failed_sub_tracks: list[str] = field(default_factory=list)
    failed_sub_track_ids: set[int] = field(default_factory=set)
    preextracted_tracks: dict[int, Path] = field(default_factory=dict)
    asr_fallback_used: bool = False
    cancelled: bool = False


def _has_dialogue_text(samples: dict[str, str]) -> bool:
    return any(bool(v and v.strip()) for v in samples.values())


def _extract_from_embedded_subtitles(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    temp_master_srt: Path,
    result: DialogueExtractionResult,
    report_fn: Callable[[str, float], None],
    check_cancelled_fn: Callable[[], bool],
    progress_callback: Callable[[str, float], None] | None,
) -> None:
    primary_audio_lang = probe.audio_tracks[0].language if probe.audio_tracks else None
    role_map = pipeline.sub_mgr.classify_subtitle_tracks(probe.subtitle_tracks, primary_audio_lang=primary_audio_lang)
    report_fn(f"[2/5] Classified {len(role_map)} subtitle track(s): {', '.join(role_map.keys())}", 25.0)
    candidate_roles = [r for r in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt") if r in role_map]

    for attempt_idx, cand_role in enumerate(candidate_roles):
        cand_trk = role_map[cand_role]
        if cand_trk.id in result.failed_sub_track_ids:
            continue
        pct_start = 30.0 if attempt_idx == 0 else 36.0
        pct_mid = 35.0 if attempt_idx == 0 else 38.0
        prefix_lbl = "Extracting" if attempt_idx == 0 else "Attempting fallback"
        report_fn(
            f"[Step 2/5 • ID Dialogue] {prefix_lbl} {cand_role} track #{cand_trk.id} ({cand_trk.codec})",
            pct_start,
        )
        safe_unlink(temp_master_srt)
        step2_prefix = f"[Step 2/5 • ID Dialogue ({cand_role})]"

        def _step2_progress_cb(sub_msg: str, sub_pct: float, _pfx: str = step2_prefix) -> None:
            if progress_callback and callable(progress_callback):
                if sub_msg.startswith("[Step "):
                    progress_callback(sub_msg, sub_pct)
                else:
                    progress_callback(f"{_pfx} {sub_msg}", sub_pct)

        if pipeline.sub_mgr.extract_track_to_srt(
            mkv_path,
            cand_trk,
            temp_master_srt,
            progress_callback=_step2_progress_cb,
            current_pct=pct_mid,
        ):
            result.dialogue_samples = pipeline.sub_mgr.extract_dialogue_samples(temp_master_srt)
        if check_cancelled_fn():
            result.cancelled = True
            return
        if _has_dialogue_text(result.dialogue_samples):
            if temp_master_srt.exists() and temp_master_srt.stat().st_size > 0:
                result.preextracted_tracks[cand_trk.id] = temp_master_srt
            report_fn(f"[2/5] {cand_role} ready: {temp_master_srt.name}", 45.0)
            report_fn("[2/5] Dialogue samples extracted for progressive matching", 50.0)
            return

        fail_desc = f"{cand_role} (track #{cand_trk.id}, {cand_trk.codec})"
        result.failed_sub_tracks.append(fail_desc)
        result.failed_sub_track_ids.add(cand_trk.id)
        if attempt_idx < len(candidate_roles) - 1:
            pipeline.log(
                f"  ⚠️ [Subtitle Warning] Failed to extract dialogue from {fail_desc}. Checking fallback tracks..."
            )
        else:
            pipeline.log(f"  ⚠️ [Subtitle Warning] {fail_desc} failed to produce dialogue.")


def _run_asr_fallback(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    temp_master_srt: Path,
    result: DialogueExtractionResult,
    report_fn: Callable[[str, float], None],
    progress_callback: Callable[[str, float], None] | None,
) -> None:
    if probe.has_embedded_subtitles:
        result.asr_fallback_used = True
        pipeline.log(
            f"  ⚠️ [Subtitle Warning] Embedded subtitle extraction failed for '{mkv_path.name}'; "
            "falling back to local faster-whisper ASR. You may manually extract or replace subtitles if desired."
        )
        report_fn("[2/5] Embedded subtitle OCR failed; initiating On-Device ASR fallback", 20.0)
    else:
        report_fn("[2/5] No embedded subtitles; initiating local On-Device ASR", 20.0)

    asr_callback = (
        (lambda msg, pct: progress_callback(f"[2/5] {msg}", 20.0 + (pct / 100.0) * 28.0))
        if (progress_callback and callable(progress_callback))
        else None
    )
    try:
        if pipeline.config.asr_full_transcribe_max_seconds is None:
            report_fn("[2/5] Transcribing audio rip with faster-whisper (single-pass)", 25.0)
            transcribed = pipeline.asr.transcribe_rip_to_srt(
                mkv_path, temp_master_srt, duration_limit_seconds=None, progress_callback=asr_callback
            )
            if transcribed and temp_master_srt.exists():
                result.dialogue_samples = pipeline.sub_mgr.extract_dialogue_samples(temp_master_srt)
            if not _has_dialogue_text(result.dialogue_samples):
                result.dialogue_samples = pipeline.asr.extract_multi_window_asr(
                    mkv_path, probe.duration_seconds, progress_callback=asr_callback
                )
        else:
            result.dialogue_samples = pipeline.asr.extract_multi_window_asr(
                mkv_path, probe.duration_seconds, progress_callback=asr_callback
            )
            if _has_dialogue_text(result.dialogue_samples):
                report_fn("[2/5] Transcribing audio rip with faster-whisper", 40.0)
                transcribe_callback = (
                    (lambda msg, pct: progress_callback(f"[2/5] {msg}", 40.0 + (pct / 100.0) * 10.0))
                    if (progress_callback and callable(progress_callback))
                    else None
                )
                pipeline.asr.transcribe_rip_to_srt(
                    mkv_path,
                    temp_master_srt,
                    duration_limit_seconds=pipeline.config.asr_full_transcribe_max_seconds,
                    progress_callback=transcribe_callback,
                )
    except Exception as e:
        pipeline.log(f"  [Warning] Local ASR unavailable or failed for '{mkv_path.name}': {e}")

    report_fn("[2/5] ASR Dialogue extraction complete", 50.0)


def extract_dialogue_for_item(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    temp_master_srt: Path,
    report_fn: Callable[[str, float], None],
    check_cancelled_fn: Callable[[], bool],
    progress_callback: Callable[[str, float], None] | None,
) -> DialogueExtractionResult:
    """Extracts dialogue samples from embedded subtitles or falls back to local Whisper ASR."""
    result = DialogueExtractionResult()
    report_fn("[2/5] Initializing Subtitle & Dialogue Pipeline", 20.0)
    if probe.has_embedded_subtitles:
        _extract_from_embedded_subtitles(
            pipeline,
            mkv_path,
            probe,
            temp_master_srt,
            result,
            report_fn,
            check_cancelled_fn,
            progress_callback,
        )
        if result.cancelled:
            return result

    if not _has_dialogue_text(result.dialogue_samples):
        if getattr(pipeline.config, "enable_asr_fallback", True):
            _run_asr_fallback(pipeline, mkv_path, probe, temp_master_srt, result, report_fn, progress_callback)
        else:
            pipeline.log("  [ASR] Whisper ASR fallback is disabled; proceeding with metadata/runtime matching.")

    return result
