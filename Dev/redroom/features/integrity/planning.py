# @module: redroom.features.integrity.planning
# @purpose: Collision gating, subtitle pre-muxing, and target path planning for transactional promotions.
# @depends-on: contextlib, dataclasses, os, re, uuid, pathlib, redroom.core.coexistence, redroom.core.config
# @exports: PromotionPlan, build_promotion_plan
"""Collision gating, subtitle pre-muxing, and operation planning for transactional promotions."""

import contextlib
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.coexistence import has_active_foreign_hklock
from redroom.core.config import RedroomConfig, safe_unlink
from redroom.features.integrity.checks import validate_media_file_header
from redroom.features.integrity.models import PromotionIntegrityError


@dataclass
class PromotionPlan:
    """Resolved target paths, collision state, and staged transfer operations for a promotion run."""

    eff_resolution: str
    collision_type: str
    existing_masters: list[dict[str, Any]]
    canonical_raw: Path | None
    has_valid_canonical_raw: bool
    staged_dirs: list[Path]
    planned_ops: list[tuple[Path, Path, Path, Path, bool]] = field(default_factory=list)
    created_dirs: list[Path] = field(default_factory=list)
    target_final_dirs: list[Path] = field(default_factory=list)
    mux_failures_seen: list[str] = field(default_factory=list)


def _resolve_collision_state(
    item: Any,
    config: RedroomConfig,
    conflict_resolution: str | None,
    enforce_collision_gate: bool,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Resolves conflict resolution mode, collision classification, and existing library masters."""
    eff_resolution = (
        str(
            conflict_resolution if conflict_resolution is not None else (getattr(item, "conflict_resolution", "") or "")
        )
        .strip()
        .lower()
    )
    collision_type = str(getattr(item, "collision_type", "none") or "none").strip().lower()
    existing_masters: list[dict[str, Any]] = list(getattr(item, "existing_masters", []) or [])

    if (enforce_collision_gate or eff_resolution in ("replace", "keep_both")) and not existing_masters:
        with contextlib.suppress(Exception):
            from redroom.core.library_index import LibraryMasterIndex

            idx_rep = LibraryMasterIndex(config).check_staged_item(item)
            collision_type = idx_rep.collision_type
            existing_masters = list(idx_rep.existing_masters)

    if (
        enforce_collision_gate
        and collision_type in ("same_edition", "cross_edition")
        and eff_resolution not in ("keep_both", "replace")
    ):
        raise PromotionIntegrityError(
            f"Master collision ({collision_type}) in target library: choose 'keep_both' to keep existing "
            "master(s) alongside this release or 'replace' to supersede them before promotion."
        )
    return eff_resolution, collision_type, existing_masters


def _collect_staged_dirs(item: Any) -> list[Path]:
    """Collects primary and secondary staged directories that exist on disk."""
    staged_dirs: list[Path] = []
    if getattr(item, "staged_dir", None) and item.staged_dir.exists():
        staged_dirs.append(item.staged_dir)
    for sec_d in getattr(item, "secondary_staged_dirs", []) or []:
        if sec_d and sec_d.exists() and sec_d not in staged_dirs:
            staged_dirs.append(sec_d)
    return staged_dirs


def _resolve_final_dir(
    staged_d: Path,
    item: Any,
    is_primary_dir: bool,
    processed_root: Path,
    config: RedroomConfig,
    strip_work_uid_fn: Callable[[str], str],
) -> Path:
    """Computes the clean target library directory under `processed_root` for `staged_d`."""
    can_folder = str(getattr(item, "canonical_folder_path", "") or "").strip() if is_primary_dir else ""
    if can_folder:
        clean_rel_parts = [strip_work_uid_fn(sub) for sub in re.split(r"[\\/]+", can_folder) if sub]
        return processed_root.joinpath(*clean_rel_parts)

    try:
        rel_d = staged_d.relative_to(config.staging_dir)
    except ValueError:
        rel_d = Path(*staged_d.parts[-min(len(staged_d.parts), 5) :])

    clean_rel_parts = [strip_work_uid_fn(sub) for part in rel_d.parts for sub in re.split(r"[\\/]+", part) if sub]
    return processed_root.joinpath(*clean_rel_parts)


def _sweep_stale_part_files(final_d: Path, processed_root: Path) -> None:
    """Removes stale `.redroom_tmp_*.redroom-part` files in `final_d` and its parent folder."""
    for sweep_d in (final_d, final_d.parent if final_d.parent != processed_root else final_d):
        if sweep_d.exists() and sweep_d.is_dir():
            for stale_part in list(sweep_d.glob(".redroom_tmp_*.redroom-part")):
                safe_unlink(stale_part)


def _maybe_inject_primary_subtitles(
    staged_d: Path,
    config: RedroomConfig,
    log_fn: Callable[[str], None],
    srt_injected_mkvs: set[str],
    mux_failures_seen: list[str],
) -> bool:
    """Injects role SRT tracks into the primary staged MKV when configured and returns True if up to date."""
    primary_mkvs = [p for p in staged_d.iterdir() if p.is_file() and p.suffix.lower() == ".mkv"]
    if not primary_mkvs:
        return False
    primary_mkv = primary_mkvs[0]
    try:
        from redroom.core.subtitle_injector import (
            inject_role_srts_into_mkv,
            is_mkv_srt_injection_up_to_date,
        )

        if is_mkv_srt_injection_up_to_date(primary_mkv, staged_d, config=config):
            srt_injected_mkvs.add(os.path.normcase(str(primary_mkv)))
        else:
            inj_res = inject_role_srts_into_mkv(primary_mkv, staged_d, config=config)
            if inj_res.get("status") == "injected":
                srt_injected_mkvs.add(os.path.normcase(str(primary_mkv)))
            elif inj_res.get("status") in ("error", "failed"):
                mux_err = str(inj_res.get("error") or inj_res.get("status"))
                mux_failures_seen.append(f"{primary_mkv.name}: {mux_err}")
                log_fn(f"[Warning] Subtitle MKV injection issue for '{primary_mkv.name}': {mux_err}")
    except Exception as mux_exc:
        mux_failures_seen.append(f"{primary_mkv.name}: {mux_exc}")
        log_fn(
            f"[Warning] Subtitle MKV injection failed for '{primary_mkv.name}': {mux_exc}; "
            "preserving external .srt sidecar(s)."
        )
        if hasattr(config, "log_to_file"):
            config.log_to_file(
                f"[Mux Warning] Subtitle MKV injection failed for '{primary_mkv.name}': {mux_exc}",
                level="WARNING",
            )
    return os.path.normcase(str(primary_mkv)) in srt_injected_mkvs


def _resolve_target_path(
    src_file: Path,
    final_d: Path,
    is_primary_dir: bool,
    clean_can_stem: str,
    eff_resolution: str,
    reserved_targets: set[str],
    strip_work_uid_fn: Callable[[str], str],
    log_fn: Callable[[str], None],
) -> Path:
    """Computes the collision-safe destination path under `final_d` for a single staged file."""
    if is_primary_dir and src_file.suffix.lower() == ".mkv" and clean_can_stem:
        clean_filename = f"{clean_can_stem}.mkv"
    else:
        clean_filename = strip_work_uid_fn(src_file.name)
    target = final_d / clean_filename
    norm_t = os.path.normcase(str(target))

    if src_file.suffix.lower() == ".mkv":
        if eff_resolution == "replace":
            if norm_t in reserved_targets:
                version_idx = 2
                while True:
                    candidate = final_d / f"{target.stem} - Copy ({version_idx}){target.suffix}"
                    if os.path.normcase(str(candidate)) not in reserved_targets:
                        return candidate
                    version_idx += 1
        elif target.exists() or norm_t in reserved_targets:
            version_idx = 2
            while True:
                candidate = final_d / f"{target.stem} - Copy ({version_idx}){target.suffix}"
                if not candidate.exists() and os.path.normcase(str(candidate)) not in reserved_targets:
                    target = candidate
                    break
                version_idx += 1
            log_fn(f"[Warning] Target MKV already exists in Processed; versioning safely as '{target.name}'")
    elif eff_resolution == "keep_both" and target.exists() and clean_can_stem:
        if not clean_filename.lower().startswith(clean_can_stem.lower()):
            scoped_target = final_d / f"{clean_can_stem}.{clean_filename}"
            if not scoped_target.exists() and os.path.normcase(str(scoped_target)) not in reserved_targets:
                return scoped_target

    return target


def _plan_staged_dir_ops(
    staged_d: Path,
    item: Any,
    processed_root: Path,
    config: RedroomConfig,
    eff_resolution: str,
    strip_work_uid_fn: Callable[[str], str],
    log_fn: Callable[[str], None],
    plan: PromotionPlan,
    reserved_targets: set[str],
    srt_injected_mkvs: set[str],
) -> None:
    """Plans all file transfers for a single staged directory and enforces foreign `.hklock` checks."""
    is_primary_dir = staged_d == getattr(item, "staged_dir", None)
    final_d = _resolve_final_dir(staged_d, item, is_primary_dir, processed_root, config, strip_work_uid_fn)

    foreign_lock = has_active_foreign_hklock(final_d, stop_root=processed_root)
    if foreign_lock is not None:
        owner_app = str(foreign_lock.get("ownerApp") or "sister-app")
        lock_f = str(foreign_lock.get("lockFile") or ".hklock")
        raise PromotionIntegrityError(f"Promotion deferred: active foreign lock held by '{owner_app}' ({lock_f}).")

    if not final_d.exists():
        plan.created_dirs.append(final_d)
    final_d.mkdir(parents=True, exist_ok=True)
    if final_d not in plan.target_final_dirs:
        plan.target_final_dirs.append(final_d)
    _sweep_stale_part_files(final_d, processed_root)

    can_stem = str(getattr(item, "canonical_stem", "") or "").strip() if is_primary_dir else ""
    clean_can_stem = strip_work_uid_fn(can_stem) if can_stem else ""
    mr_obj = getattr(item, "match_result", None)
    item_part_num = getattr(mr_obj, "part_num", None)
    if item_part_num is None and clean_can_stem:
        pt_m = re.search(r"\s+pt(\d+)$", clean_can_stem, re.IGNORECASE)
        if pt_m:
            item_part_num = int(pt_m.group(1))
    item_source_type = str(getattr(mr_obj, "source_type", "") or "DVD").strip()

    sub_delivery_mode = str(getattr(config, "subtitle_delivery_mode", "both") or "both").strip().lower()
    inject_only_mode = sub_delivery_mode in ("inject_only", "inject_mkv")
    inject_srt_flag = bool(getattr(config, "inject_srt_into_mkv", True)) and sub_delivery_mode in (
        "both",
        "sidecar_and_inject",
        "inject_only",
        "inject_mkv",
    )

    primary_mkv_injected = False
    if is_primary_dir and inject_srt_flag:
        primary_mkv_injected = _maybe_inject_primary_subtitles(
            staged_d, config, log_fn, srt_injected_mkvs, plan.mux_failures_seen
        )

    warned_inject_fallback = False
    for f in sorted(staged_d.iterdir(), key=lambda p: (0 if p.suffix.lower() != ".mkv" else 1, p.name.lower())):
        if (
            f.name in (".staged_meta.json", ".in_progress.lock")
            or f.name.endswith((".hklock", ".hash"))
            or not f.is_file()
        ):
            continue
        if f.suffix.lower() == ".srt":
            if inject_only_mode:
                if primary_mkv_injected and bool(srt_injected_mkvs):
                    continue
                if not warned_inject_fallback:
                    log_fn(
                        f"[Warning] Subtitle delivery is '{sub_delivery_mode}', but MKV track injection did "
                        f"not succeed for '{staged_d.name}'; preserving external .srt sidecar(s) so "
                        "subtitles are never lost."
                    )
                    warned_inject_fallback = True
            if is_primary_dir and item_part_num is not None and int(item_part_num) >= 1 and clean_can_stem:
                from redroom.core.subtitle_injector import build_keep_ptx_rung_sidecar_targets

                rung_targets = build_keep_ptx_rung_sidecar_targets(
                    final_dir=final_d,
                    canonical_part_stem=clean_can_stem,
                    source_type=item_source_type,
                    role_filename=f.name,
                )
                for r_target in rung_targets:
                    norm_rt = os.path.normcase(str(r_target))
                    if norm_rt not in reserved_targets:
                        reserved_targets.add(norm_rt)
                        r_part_path = r_target.with_name(
                            f".redroom_tmp_{uuid.uuid4().hex[:8]}_{r_target.name}.redroom-part"
                        )
                        plan.planned_ops.append((f, final_d, r_target, r_part_path, is_primary_dir))
                continue

        target = _resolve_target_path(
            f, final_d, is_primary_dir, clean_can_stem, eff_resolution, reserved_targets, strip_work_uid_fn, log_fn
        )
        reserved_targets.add(os.path.normcase(str(target)))
        part_path = target.with_name(f".redroom_tmp_{uuid.uuid4().hex[:8]}_{target.name}.redroom-part")
        plan.planned_ops.append((f, final_d, target, part_path, is_primary_dir))


def build_promotion_plan(
    item: Any,
    processed_root: Path,
    config: RedroomConfig,
    log_fn: Callable[[str], None],
    strip_work_uid_fn: Callable[[str], str],
    conflict_resolution: str | None = None,
    enforce_collision_gate: bool = False,
) -> PromotionPlan:
    """Validates collision policy and builds the ordered transfer plan for `item`."""
    eff_resolution, collision_type, existing_masters = _resolve_collision_state(
        item, config, conflict_resolution, enforce_collision_gate
    )

    is_compilation = bool(getattr(getattr(item, "match_result", None), "is_compilation", False))
    is_derived_container = (
        is_compilation
        or bool(getattr(item, "is_split_child", False))
        or bool(getattr(item, "additional_source_paths", None))
        or bool(getattr(item, "is_dual_staged", False))
    )
    canonical_raw: Path | None = getattr(item, "source_path", None)
    has_valid_canonical_raw = bool(
        canonical_raw
        and not is_derived_container
        and canonical_raw.exists()
        and validate_media_file_header(canonical_raw)[0]
    )

    staged_dirs = _collect_staged_dirs(item)
    plan = PromotionPlan(
        eff_resolution=eff_resolution,
        collision_type=collision_type,
        existing_masters=existing_masters,
        canonical_raw=canonical_raw,
        has_valid_canonical_raw=has_valid_canonical_raw,
        staged_dirs=staged_dirs,
    )
    reserved_targets: set[str] = set()
    srt_injected_mkvs: set[str] = set()

    for staged_d in staged_dirs:
        _plan_staged_dir_ops(
            staged_d,
            item,
            processed_root,
            config,
            eff_resolution,
            strip_work_uid_fn,
            log_fn,
            plan,
            reserved_targets,
            srt_injected_mkvs,
        )
    return plan
