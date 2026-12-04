# @module: redroom.features.subtitles.suite_extractor
# @purpose: Multi-role subtitle suite orchestration, batch demux preloading, and SDH/Regular promotion.
# @depends-on: shutil, collections.abc, pathlib, typing, redroom.core.config, redroom.core.prober
# @exports: extract_full_suite
"""Orchestrates full 8-role subtitle extraction and SDH/Regular role reconciliation."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import safe_unlink, unregister_active_scratch
from redroom.core.prober import MediaProbeResult, TrackInfo


def _filter_primary_role_map(mgr: Any, role_map: dict[str, TrackInfo], sub_mode: str) -> dict[str, TrackInfo]:
    """Keep only the highest-priority primary role when ``subtitle_mode == 'primary'``."""
    if sub_mode != "primary" or not role_map:
        return role_map
    for cand_primary in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt", "Forced.srt"):
        if cand_primary in role_map:
            mgr.log(f"  [Subtitles] Subtitle Mode is 'Primary Only' — extracting only '{cand_primary}'.")
            return {cand_primary: role_map[cand_primary]}
    return role_map


def _collect_batch_demux_candidates(
    role_map: dict[str, TrackInfo],
    dest_folder: Path,
    failed_ids: set[int],
    pre_map: dict[int, Path],
) -> tuple[list[TrackInfo], list[str]]:
    """Collect unique unextracted tracks eligible for single-pass batch demuxing."""
    unextracted_tracks: list[TrackInfo] = []
    unextracted_role_names: list[str] = []
    seen_batch_ids: set[int] = set()
    for r_name, trk in role_map.items():
        t_path = dest_folder / r_name
        if t_path.exists() and t_path.stat().st_size > 0:
            continue
        if trk.id in failed_ids or trk.id in seen_batch_ids:
            continue
        cached_p = pre_map.get(trk.id)
        if cached_p is not None and cached_p.exists() and cached_p.stat().st_size > 0:
            continue
        seen_batch_ids.add(trk.id)
        unextracted_tracks.append(trk)
        unextracted_role_names.append(r_name)
    return unextracted_tracks, unextracted_role_names


def _preload_batch_demux(
    mgr: Any,
    mkv_path: Path,
    role_map: dict[str, TrackInfo],
    dest_folder: Path,
    pre_map: dict[int, Path],
    progress_callback: Callable[[str, float], None] | None,
    base_pct: float,
    max_pct: float,
) -> None:
    """Pre-demux 2+ unextracted tracks in one sequential mkvextract pass when track extraction is unpatched."""
    if "extract_track_to_srt" in mgr.__dict__:
        return
    unextracted_tracks, unextracted_role_names = _collect_batch_demux_candidates(
        role_map, dest_folder, mgr.last_failed_track_ids, pre_map
    )
    if len(unextracted_tracks) < 2:
        return
    demuxed_batch = mgr.batch_demux_tracks(
        mkv_path=mkv_path,
        tracks=unextracted_tracks,
        progress_callback=progress_callback,
        current_pct=base_pct,
        progress_span=min(5.0, (max_pct - base_pct) * 0.4),
        role_summary=", ".join(unextracted_role_names[:3]),
    )
    for tid, raw_p in demuxed_batch.items():
        mgr._pre_demuxed_raw[(str(mkv_path), tid)] = raw_p


def _obtain_track_srt(
    mgr: Any,
    mkv_path: Path,
    pre_map: dict[int, Path],
    trk: TrackInfo,
    out_path: Path,
    label: str,
    idx_num: int,
    tot_num: int,
    pct_val: float,
    progress_callback: Callable[[str, float], None] | None,
) -> bool:
    """Reuse a pre-extracted Step 2 SRT when available, otherwise extract and OCR the track."""
    step_prefix = f"[Step 4/5 • Sidecar {label} ({idx_num}/{tot_num})]"
    cached_srt = pre_map.get(trk.id)
    if cached_srt is not None and cached_srt.exists() and cached_srt.stat().st_size > 0:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(cached_srt), str(out_path))
        mgr.log(f"  [Subtitles] Reusing pre-extracted track #{trk.id} ({trk.codec}) for role '{label}'.")
        if progress_callback and callable(progress_callback):
            progress_callback(f"{step_prefix} Reusing pre-extracted {label}", pct_val)
        return True

    mgr.log(
        f"  [Subtitles] Extracting sidecar role '{label}' from track #{trk.id} "
        f"({trk.codec}, {trk.language}) [{idx_num}/{tot_num}]"
    )
    if progress_callback and callable(progress_callback):
        progress_callback(f"{step_prefix} Extracting & OCR'ing {label}", pct_val)

    def _role_progress_cb(sub_msg: str, sub_pct: float) -> None:
        if progress_callback and callable(progress_callback):
            msg = sub_msg if sub_msg.startswith("[Step ") else f"{step_prefix} {sub_msg}"
            progress_callback(msg, sub_pct)

    return bool(
        mgr.extract_track_to_srt(mkv_path, trk, out_path, progress_callback=_role_progress_cb, current_pct=pct_val)
    )


def _record_failed_track(mgr: Any, role_name: str, track: TrackInfo) -> None:
    """Record a failed subtitle track ID and role description on ``mgr`` without duplicates."""
    mgr.last_failed_track_ids.add(track.id)
    fail_desc = f"{role_name} (track #{track.id}, {track.codec})"
    if fail_desc not in mgr.last_failed_roles:
        mgr.last_failed_roles.append(fail_desc)


def _fallback_regular_from_master(mgr: Any, dest_folder: Path, target_path: Path, written_roles: list[str]) -> None:
    """Derive ``Regular.srt`` from an already-verified ``Master.srt`` when Regular extraction fails."""
    master_path = dest_folder / "Master.srt"
    if master_path.exists() and mgr.generate_regular_from_sdh(master_path, target_path):
        if "Regular.srt" not in written_roles:
            written_roles.append("Regular.srt")
        mgr.log("  [Subtitles] Fallback: generated Regular.srt from verified Master.srt.")


def _handle_reclassified_regular_candidate(
    mgr: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    dest_folder: Path,
    pre_map: dict[int, Path],
    track: TrackInfo,
    role_name: str,
    idx: int,
    total_tracks: int,
    sub_pct: float,
    written_roles: list[str],
    progress_callback: Callable[[str, float], None] | None,
) -> None:
    """Evaluate a second untitled English disc track as a candidate ``Master.srt`` when track 1 lacked SDH."""
    if track.id in mgr.last_failed_track_ids:
        _record_failed_track(mgr, role_name, track)
        return
    cand_master = dest_folder / "_candidate_master.srt"
    try:
        if _obtain_track_srt(
            mgr,
            mkv_path,
            pre_map,
            track,
            cand_master,
            "Master.srt (candidate)",
            idx,
            total_tracks,
            sub_pct,
            progress_callback,
        ):
            if mgr.verify_sdh_compliance(cand_master, probe.duration_seconds):
                shutil.move(str(cand_master), str(dest_folder / "Master.srt"))
                if "Master.srt" not in written_roles:
                    written_roles.insert(0, "Master.srt")
                mgr.log(
                    f"  [Subtitles] Track #{track.id} verified as SDH-compliant; "
                    "promoted to Master.srt alongside Regular.srt."
                )
        else:
            _record_failed_track(mgr, role_name, track)
    finally:
        safe_unlink(cand_master)


def _process_extracted_role(
    mgr: Any,
    role_name: str,
    track: TrackInfo,
    target_path: Path,
    dest_folder: Path,
    role_map: dict[str, TrackInfo],
    probe: MediaProbeResult,
    written_roles: list[str],
) -> bool:
    """Verify SDH compliance for ``Master.srt``, derive ``Regular.srt`` if needed, and return reclassification flag."""
    if role_name == "Master.srt":
        if not mgr.verify_sdh_compliance(target_path, probe.duration_seconds):
            mgr.log(
                f"  [Subtitles] Track #{track.id} did not pass verified SDH criteria; "
                "reclassifying as Regular.srt (Master.srt absent)."
            )
            reg_file = dest_folder / "Regular.srt"
            if target_path.exists():
                safe_unlink(reg_file)
                shutil.move(str(target_path), str(reg_file))
                if "Regular.srt" not in written_roles:
                    written_roles.append("Regular.srt")
                return True
            return False

        if "Master.srt" not in written_roles:
            written_roles.append("Master.srt")
        reg_file = dest_folder / "Regular.srt"
        if not reg_file.exists() and "Regular.srt" not in role_map:
            if mgr.generate_regular_from_sdh(target_path, reg_file):
                if "Regular.srt" not in written_roles:
                    written_roles.append("Regular.srt")
                mgr.log("  [Subtitles] Generated Regular.srt by stripping sound/music cues from Master.srt.")
        return False

    if role_name == "Regular.srt" and (dest_folder / "Master.srt").exists():
        if mgr.verify_sdh_compliance(target_path, probe.duration_seconds):
            mgr.generate_regular_from_sdh(target_path, target_path)
    if role_name not in written_roles:
        written_roles.append(role_name)
    return False


def _extract_single_role_step(
    mgr: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    dest_folder: Path,
    pre_map: dict[int, Path],
    role_map: dict[str, TrackInfo],
    role_name: str,
    track: TrackInfo,
    idx: int,
    total_tracks: int,
    sub_pct: float,
    master_reclassified_to_regular: bool,
    written_roles: list[str],
    progress_callback: Callable[[str, float], None] | None,
) -> bool:
    """Process one classified role entry and return updated ``master_reclassified_to_regular`` state."""
    target_path = dest_folder / role_name

    if role_name == "Regular.srt" and master_reclassified_to_regular and not (dest_folder / "Master.srt").exists():
        _handle_reclassified_regular_candidate(
            mgr,
            mkv_path,
            probe,
            dest_folder,
            pre_map,
            track,
            role_name,
            idx,
            total_tracks,
            sub_pct,
            written_roles,
            progress_callback,
        )
        return master_reclassified_to_regular

    if target_path.exists() and target_path.stat().st_size > 0:
        if role_name not in written_roles:
            written_roles.append(role_name)
        mgr.log(f"  [Subtitles] Role '{role_name}' already exists in target; skipping re-extraction.")
        if progress_callback and callable(progress_callback):
            progress_callback(
                f"[Step 4/5 • Sidecar {role_name} ({idx}/{total_tracks})] Reusing cached {role_name}",
                sub_pct,
            )
        return master_reclassified_to_regular

    if track.id in mgr.last_failed_track_ids:
        _record_failed_track(mgr, role_name, track)
        mgr.log(
            f"  [Subtitles] Skipping '{role_name}' because track #{track.id} ({track.codec}) "
            "already failed earlier in this run."
        )
        if role_name == "Regular.srt":
            _fallback_regular_from_master(mgr, dest_folder, target_path, written_roles)
        return master_reclassified_to_regular

    if _obtain_track_srt(
        mgr, mkv_path, pre_map, track, target_path, role_name, idx, total_tracks, sub_pct, progress_callback
    ):
        if _process_extracted_role(mgr, role_name, track, target_path, dest_folder, role_map, probe, written_roles):
            return True
        return master_reclassified_to_regular

    _record_failed_track(mgr, role_name, track)
    mgr.log(
        f"  ⚠️ [Subtitle Warning] Failed to generate '{role_name}' from track #{track.id} "
        f"({track.codec}, {track.language}). Manual subtitle extraction or replacement may be needed."
    )
    if role_name == "Regular.srt":
        _fallback_regular_from_master(mgr, dest_folder, target_path, written_roles)
    return master_reclassified_to_regular


def _cleanup_stale_pre_demuxed(mgr: Any, mkv_path: Path) -> None:
    """Unlink and unregister any leftover pre-demuxed scratch streams for ``mkv_path``."""
    stale_keys = [k for k in list(mgr._pre_demuxed_raw.keys()) if k[0] == str(mkv_path)]
    for key in stale_keys:
        leftover = mgr._pre_demuxed_raw.pop(key, None)
        if leftover is not None:
            idx_p = leftover.with_suffix(".idx") if leftover.suffix.lower() == ".sub" else None
            unregister_active_scratch(leftover, idx_p)
            safe_unlink(leftover)
            safe_unlink(idx_p)


def extract_full_suite(
    mgr: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    dest_folder: Path,
    progress_callback: Callable[[str, float], None] | None = None,
    base_pct: float = 75.0,
    max_pct: float = 88.0,
    skip_track_ids: set[int] | None = None,
    preextracted_tracks: dict[int, Path] | None = None,
) -> list[str]:
    """Extract and write all classified subtitle roles into ``dest_folder``."""
    dest_folder.mkdir(parents=True, exist_ok=True)
    mgr.last_failed_roles = []
    mgr.last_failed_track_ids = set(skip_track_ids or set())
    pre_map = preextracted_tracks or {}
    sub_mode = str(getattr(mgr.config, "subtitle_mode", "full") or "full").strip().lower()
    if sub_mode == "off":
        mgr.log("  [Subtitles] Subtitle Mode is set to 'Off' — skipping subtitle suite generation.")
        if progress_callback and callable(progress_callback):
            progress_callback("Subtitles skipped (Mode: Off)", max_pct)
        return []

    primary_audio_lang = probe.audio_tracks[0].language if probe.audio_tracks else None
    role_map = mgr.classify_subtitle_tracks(probe.subtitle_tracks, primary_audio_lang=primary_audio_lang)
    role_map = _filter_primary_role_map(mgr, role_map, sub_mode)
    written_roles: list[str] = []
    master_reclassified_to_regular = False

    try:
        _preload_batch_demux(mgr, mkv_path, role_map, dest_folder, pre_map, progress_callback, base_pct, max_pct)
        total_tracks = max(1, len(role_map))
        for idx, (role_name, track) in enumerate(role_map.items(), start=1):
            sub_pct = base_pct + ((idx - 1) / total_tracks) * (max_pct - base_pct)
            master_reclassified_to_regular = _extract_single_role_step(
                mgr,
                mkv_path,
                probe,
                dest_folder,
                pre_map,
                role_map,
                role_name,
                track,
                idx,
                total_tracks,
                sub_pct,
                master_reclassified_to_regular,
                written_roles,
                progress_callback,
            )

        for canonical_role in mgr.config.suite_roles:
            role_file = dest_folder / canonical_role
            if role_file.exists() and role_file.stat().st_size > 0 and canonical_role not in written_roles:
                written_roles.append(canonical_role)

        if progress_callback and callable(progress_callback):
            progress_callback(
                f"[Step 4/5 • Sidecar Subtitles] Subtitle Suite complete ({len(written_roles)} roles)",
                max_pct,
            )
        return written_roles
    finally:
        _cleanup_stale_pre_demuxed(mgr, mkv_path)
