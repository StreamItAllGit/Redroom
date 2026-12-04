# @module: redroom.features.integrity.cleanup
# @purpose: Atomic commit/rollback, superseded master purging, ledger/index sync, and staging cleanup.
# @depends-on: contextlib, json, os, re, shutil, pathlib, redroom.core.config, ledger, models, planning
# @exports: commit_staged_parts, rollback_temp_artifacts, finalize_promotion
"""Atomic commit, rollback, superseded master purging, and staging cleanup for promotions."""

import contextlib
import json
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig, safe_unlink
from redroom.features.integrity.ledger import IntegrityLedger
from redroom.features.integrity.models import PromotionIntegrityError, PromotionReport, VerifiedFileRecord
from redroom.features.integrity.planning import PromotionPlan


def commit_staged_parts(
    staged_parts_to_commit: list[tuple[Path, Path, VerifiedFileRecord]],
    eff_resolution: str,
) -> list[Path]:
    """Atomically replaces verified `.redroom-part` files into their final targets, rolling back on error."""
    committed_targets: list[Path] = []
    try:
        for part_path, target, _rec in staged_parts_to_commit:
            if target.exists() and (target.suffix.lower() != ".mkv" or eff_resolution == "replace"):
                safe_unlink(target)
            os.replace(str(part_path), str(target))
            committed_targets.append(target)
    except Exception as commit_exc:
        for c_t in committed_targets:
            safe_unlink(c_t)
        raise PromotionIntegrityError(f"Atomic commit failed during promotion: {commit_exc}") from commit_exc
    return committed_targets


def rollback_temp_artifacts(
    staged_parts_to_commit: list[tuple[Path, Path, VerifiedFileRecord]],
    planned_ops: list[tuple[Path, Path, Path, Path, bool]],
    all_attempted_parts: list[Path],
    created_dirs: list[Path],
) -> None:
    """Removes temporary `.redroom-part` artifacts and empty created directories while keeping `.staging` intact."""
    for part_path, _target, _rec in staged_parts_to_commit:
        safe_unlink(part_path)
    for _src, _fd, _tgt, p_path, _ip in planned_ops:
        safe_unlink(p_path)
    for att_p in all_attempted_parts:
        safe_unlink(att_p)
    for d in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
        with contextlib.suppress(OSError):
            if d.exists() and not any(d.iterdir()):
                d.rmdir()


def _build_committed_norms(committed_targets: list[Path]) -> tuple[set[str], set[str]]:
    """Builds normalized path sets for committed files and their parent directories."""
    committed_norm: set[str] = set()
    committed_dirs_norm: set[str] = set()
    for ct in committed_targets:
        committed_norm.add(os.path.normcase(os.path.normpath(str(ct))))
        committed_dirs_norm.add(os.path.normcase(os.path.normpath(str(ct.parent))))
        with contextlib.suppress(OSError):
            committed_norm.add(os.path.normcase(os.path.normpath(str(ct.resolve()))))
            committed_dirs_norm.add(os.path.normcase(os.path.normpath(str(ct.parent.resolve()))))
    return committed_norm, committed_dirs_norm


def _purge_same_slot_mkvs(
    committed_targets: list[Path],
    committed_norm: set[str],
    eff_resolution: str,
    item: Any,
    ledger: IntegrityLedger,
    report: PromotionReport,
    log_fn: Callable[[str], None],
) -> None:
    """Purges stale differing-stem same-slot MKVs and their `.hash`/`.srt` siblings in the target folder."""
    mr_check = getattr(item, "match_result", None)
    if getattr(mr_check, "part_num", None) is not None or eff_resolution == "keep_both":
        return

    sxxexx_re = re.compile(r"\b(S(?:\d{2,4})E\d{2,3}(?:-E?\d{2,3})?)\b", re.IGNORECASE)
    committed_mkvs = [ct for ct in committed_targets if ct.suffix.lower() == ".mkv"]
    for c_mkv in committed_mkvs:
        if re.search(r"\s+pt\d+$", c_mkv.stem, re.IGNORECASE):
            continue
        c_ep_m = sxxexx_re.search(c_mkv.stem)
        c_ep_tok = c_ep_m.group(1).upper() if c_ep_m else ""
        if not (eff_resolution == "replace" or c_ep_tok):
            continue
        parent_d = c_mkv.parent
        if not parent_d.exists():
            continue
        for sibling in list(parent_d.iterdir()):
            if not sibling.is_file() or sibling.suffix.lower() != ".mkv":
                continue
            if re.search(r"\s+pt\d+$", sibling.stem, re.IGNORECASE):
                continue
            if os.path.normcase(os.path.normpath(str(sibling))) in committed_norm:
                continue
            sib_ep_m = sxxexx_re.search(sibling.stem)
            sib_ep_tok = sib_ep_m.group(1).upper() if sib_ep_m else ""
            if eff_resolution == "replace" or (c_ep_tok and sib_ep_tok == c_ep_tok):
                old_stem = sibling.stem
                safe_unlink(sibling)
                report.purged_replaced_files.append(str(sibling))
                log_fn(f"[Replace Master] 🗑️ Purged superseded same-slot MKV: {sibling.name}")
                sib_hash = sibling.with_name(f"{sibling.name}.hash")
                if sib_hash.exists():
                    safe_unlink(sib_hash)
                    report.purged_replaced_files.append(str(sib_hash))
                ledger.remove_record(sibling)
                for srt_sib in list(parent_d.glob(f"{old_stem}*.srt")):
                    norm_srt = os.path.normcase(os.path.normpath(str(srt_sib)))
                    if norm_srt not in committed_norm and srt_sib.exists():
                        safe_unlink(srt_sib)
                        report.purged_replaced_files.append(str(srt_sib))


def _prune_empty_old_edition_dirs(
    candidate_old_dirs: list[Path],
    committed_dirs_norm: set[str],
    processed_root: Path,
    report: PromotionReport,
    log_fn: Callable[[str], None],
) -> None:
    """Cleans orphaned metadata/sidecars and prunes empty superseded edition and episode folders."""
    orphan_suffixes = {".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vtt", ".hash", ".hklock"}
    for old_dir in candidate_old_dirs:
        with contextlib.suppress(OSError):
            if not old_dir.exists() or not old_dir.is_dir():
                continue
            if os.path.normcase(os.path.normpath(str(old_dir))) in committed_dirs_norm:
                continue
            if any(p.is_file() and p.suffix.lower() == ".mkv" for p in old_dir.iterdir()):
                continue
            for rem_f in list(old_dir.iterdir()):
                if rem_f.is_file() and (
                    rem_f.suffix.lower() in orphan_suffixes or rem_f.name.endswith(".redroom-part")
                ):
                    safe_unlink(rem_f)
                    report.purged_replaced_files.append(str(rem_f))
            parent_ep_dir = old_dir.parent
            if not any(old_dir.iterdir()):
                old_dir.rmdir()
                log_fn(f"[Replace Master] 🗑️ Pruned empty superseded edition subfolder: {old_dir.name}")
            if parent_ep_dir.exists() and parent_ep_dir != processed_root and not any(parent_ep_dir.iterdir()):
                parent_ep_dir.rmdir()
                log_fn(f"[Replace Master] 🗑️ Pruned empty superseded episode folder: {parent_ep_dir.name}")


def _purge_superseded_masters(
    existing_masters: list[dict[str, Any]],
    committed_norm: set[str],
    committed_dirs_norm: set[str],
    processed_root: Path,
    ledger: IntegrityLedger,
    report: PromotionReport,
    log_fn: Callable[[str], None],
) -> None:
    """Purges superseded masters, companion transcodes, stale sidecars, and empty edition folders."""
    candidate_old_dirs: list[Path] = []
    for em in existing_masters:
        em_dict = em if isinstance(em, dict) else {"path": str(em or "")}
        old_master_str = str(em_dict.get("path", "") or "").strip()
        if old_master_str:
            old_master_p = Path(old_master_str)
            if old_master_p.parent not in candidate_old_dirs:
                candidate_old_dirs.append(old_master_p.parent)
            if os.path.normcase(os.path.normpath(str(old_master_p))) not in committed_norm:
                if old_master_p.exists():
                    safe_unlink(old_master_p)
                    report.purged_replaced_files.append(str(old_master_p))
                    log_fn(f"[Replace Master] 🗑️ Purged superseded master MKV: {old_master_p.name}")
                old_hash_p = old_master_p.with_name(f"{old_master_p.name}.hash")
                if old_hash_p.exists():
                    safe_unlink(old_hash_p)
                    report.purged_replaced_files.append(str(old_hash_p))
                ledger.remove_record(old_master_p)

        for tc_str in em_dict.get("companion_transcodes", []) or []:
            tc_p = Path(tc_str)
            if os.path.normcase(os.path.normpath(str(tc_p))) not in committed_norm and tc_p.exists():
                safe_unlink(tc_p)
                report.purged_replaced_files.append(str(tc_p))
                log_fn(f"[Replace Master] 🗑️ Purged stale companion transcode: {tc_p.name}")

        for sc_str in em_dict.get("sidecar_subtitles", []) or []:
            sc_p = Path(sc_str)
            if os.path.normcase(os.path.normpath(str(sc_p))) not in committed_norm and sc_p.exists():
                safe_unlink(sc_p)
                report.purged_replaced_files.append(str(sc_p))
                log_fn(f"[Replace Master] 🗑️ Purged stale subtitle sidecar: {sc_p.name}")

    _prune_empty_old_edition_dirs(candidate_old_dirs, committed_dirs_norm, processed_root, report, log_fn)


def _prune_empty_staging_parents(start_parent: Path, staging_dir: Path) -> None:
    """Removes up to 4 levels of empty parent directories under `staging_dir`."""
    try:
        staging_resolved = staging_dir.resolve()
    except OSError:
        staging_resolved = staging_dir
    cur = start_parent
    for _ in range(4):
        try:
            if not cur.exists() or cur.resolve() == staging_resolved or cur.parent == cur:
                break
            if any(cur.iterdir()):
                break
            cur.rmdir()
            cur = cur.parent
        except OSError:
            break


def _cleanup_staging_and_sources(
    item: Any,
    staged_dirs: list[Path],
    canonical_raw: Path | None,
    config: RedroomConfig,
    log_fn: Callable[[str], None],
) -> None:
    """Removes promoted `.staging` folders and unreferenced raw source files when configured."""
    for staged_d in staged_dirs:
        staged_parent = staged_d.parent
        shutil.rmtree(staged_d, ignore_errors=True)
        _prune_empty_staging_parents(staged_parent, config.staging_dir)

    candidate_sources: list[Path] = []
    if canonical_raw:
        candidate_sources.append(Path(canonical_raw))
    for extra_raw in getattr(item, "additional_source_paths", []) or []:
        if extra_raw and Path(extra_raw) not in candidate_sources:
            candidate_sources.append(Path(extra_raw))

    if getattr(config, "keep_source_on_promote", False):
        if candidate_sources:
            names = ", ".join(p.name for p in candidate_sources)
            log_fn(f"[Promote] Keep Source Rips is enabled — preserving raw source rip(s): {names}")
        return
    if not candidate_sources:
        return

    still_referenced_raws: set[str] = set()
    with contextlib.suppress(OSError):
        if config.staging_dir and config.staging_dir.exists():
            for rem_meta in config.staging_dir.rglob(".staged_meta.json"):
                with contextlib.suppress(OSError, json.JSONDecodeError, TypeError, ValueError):
                    rem_data = json.loads(rem_meta.read_text(encoding="utf-8"))
                    rem_src = rem_data.get("source_path")
                    if rem_src:
                        still_referenced_raws.add(os.path.normcase(os.path.normpath(str(rem_src))))
                    for rem_extra in rem_data.get("additional_source_paths") or []:
                        if rem_extra:
                            still_referenced_raws.add(os.path.normcase(os.path.normpath(str(rem_extra))))

    for raw_src in candidate_sources:
        if not raw_src.exists():
            continue
        if os.path.normcase(os.path.normpath(str(raw_src))) in still_referenced_raws:
            log_fn(
                f"[Promote] Deferring raw source cleanup for '{raw_src.name}' "
                "(still referenced by another staged segment)."
            )
            continue
        try:
            raw_src.unlink()
            if raw_src.parent != config.source_dir and not any(raw_src.parent.iterdir()):
                shutil.rmtree(raw_src.parent, ignore_errors=True)
        except Exception as exc:
            log_fn(f"[Warning] Could not purge source rip {raw_src}: {exc}")


def finalize_promotion(
    item: Any,
    plan: PromotionPlan,
    committed_targets: list[Path],
    processed_root: Path,
    config: RedroomConfig,
    report: PromotionReport,
    refresh_index: bool,
    log_fn: Callable[[str], None],
) -> None:
    """Runs post-commit master purging, integrity ledger recording, library index refresh, and staging cleanup."""
    committed_norm, committed_dirs_norm = _build_committed_norms(committed_targets)
    ledger = IntegrityLedger(config)

    _purge_same_slot_mkvs(committed_targets, committed_norm, plan.eff_resolution, item, ledger, report, log_fn)
    if plan.eff_resolution == "replace" and plan.existing_masters:
        _purge_superseded_masters(
            plan.existing_masters, committed_norm, committed_dirs_norm, processed_root, ledger, report, log_fn
        )

    with contextlib.suppress(Exception):
        IntegrityLedger(config).record_report(report)
    if refresh_index:
        with contextlib.suppress(Exception):
            from redroom.core.library_index import LibraryMasterIndex

            LibraryMasterIndex(config).refresh(force=True)

    _cleanup_staging_and_sources(item, plan.staged_dirs, plan.canonical_raw, config, log_fn)
