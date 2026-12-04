# @module: redroom.features.integrity.promote
# @purpose: Transactional promotion execution, transfer/link verification, auto-healing, and retry loop.
# @depends-on: contextlib, os, time, uuid, pathlib, redroom.core.coexistence, redroom.core.config, checks, cleanup
# @exports: transactional_promote_item
"""Transactional promotion execution with CRC32 verification, retries, and self-healing."""

import contextlib
import os
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from redroom.core.coexistence import acquire_directory_hklock, try_read_mkv_hash_sidecar
from redroom.core.config import RedroomConfig, safe_unlink
from redroom.features.integrity.checks import (
    _can_use_local_hardlink,
    _stream_copy_with_crc32,
    compute_file_crc32,
    is_network_or_unc_path,
    validate_media_file_header,
    verify_mkv_ebml_header,
)
from redroom.features.integrity.cleanup import commit_staged_parts, finalize_promotion, rollback_temp_artifacts
from redroom.features.integrity.models import (
    FAST_LOCAL_VERIFY_LIMIT_BYTES,
    PromotionIntegrityError,
    PromotionReport,
    VerifiedFileRecord,
)
from redroom.features.integrity.planning import build_promotion_plan


def _make_byte_progress_cb(
    emit_prog: Callable[[str, int, float], None],
    op_idx: int,
    total_ops: int,
    target_name: str,
    label: str,
    base_pct: float,
    span_pct: float,
) -> Callable[[int, int, float], None]:
    """Builds a typed byte-level progress callback for copy and CRC32 operations."""

    def _callback(done_b: int, tot_b: int, mbps: float) -> None:
        frac = done_b / max(tot_b, 1)
        emit_prog(
            f"{label} {op_idx + 1}/{total_ops}] {target_name}: {frac * 100:.0f}% • {mbps:.1f} MB/s",
            op_idx,
            base_pct + frac * span_pct,
        )

    return _callback


def _verify_or_self_heal_source(
    src_file: Path,
    is_primary_dir: bool,
    staged_dirs_count: int,
    has_valid_canonical_raw: bool,
    canonical_raw: Path | None,
    log_fn: Callable[[str], None],
) -> tuple[Path, bool, bool]:
    """Checks pre-flight source integrity and switches to canonical raw rip when staged header is damaged."""
    is_mkv = src_file.suffix.lower() == ".mkv"
    can_self_heal = bool(
        is_mkv and is_primary_dir and staged_dirs_count == 1 and has_valid_canonical_raw and canonical_raw is not None
    )
    src_ok, src_reason = verify_mkv_ebml_header(src_file)
    if src_ok:
        return src_file, False, can_self_heal
    if can_self_heal and canonical_raw is not None:
        log_fn(
            f"[Integrity Self-Heal] Staged MKV '{src_file.name}' failed pre-flight check ({src_reason}); "
            f"automatically repairing from canonical raw rip '{canonical_raw.name}'..."
        )
        return canonical_raw, True, can_self_heal
    raise PromotionIntegrityError(f"Staged file '{src_file.name}' failed pre-flight integrity check ({src_reason}).")


def _resolve_verified_crc32(
    part_path: Path,
    active_src: Path,
    canonical_raw: Path | None,
    config: RedroomConfig,
    expected_sz: int,
    is_mkv: bool,
    transfer_mode: str,
    src_crc: str,
    attempt: int,
    repaired: bool,
    fault_injector: Callable[[int, Path], None] | None,
    op_idx: int,
    total_ops: int,
    target_name: str,
    emit_prog: Callable[[str, int, float], None],
) -> str:
    """Computes or resolves destination CRC32 using hardlink/local-copy fast paths when eligible."""
    if is_mkv and transfer_mode == "hardlink" and attempt == 1 and not repaired and fault_injector is None:
        existing_sidecar_crc = try_read_mkv_hash_sidecar(active_src, expected_sz)
        if not existing_sidecar_crc and canonical_raw is not None:
            existing_sidecar_crc = try_read_mkv_hash_sidecar(canonical_raw, expected_sz)
        if existing_sidecar_crc:
            return existing_sidecar_crc
        if expected_sz > FAST_LOCAL_VERIFY_LIMIT_BYTES and not getattr(config, "force_hardlink_crc32", False):
            return "HARDLINK"

    if (
        is_mkv
        and transfer_mode == "copy"
        and src_crc
        and attempt == 1
        and not repaired
        and fault_injector is None
        and expected_sz > FAST_LOCAL_VERIFY_LIMIT_BYTES
        and not is_network_or_unc_path(part_path)
    ):
        return src_crc

    emit_prog(f"🛡️ [Promote • CRC32 {op_idx + 1}/{total_ops}] {target_name}", op_idx, 55.0)
    dst_crc, read_sz = compute_file_crc32(
        part_path,
        progress_callback=_make_byte_progress_cb(
            emit_prog, op_idx, total_ops, target_name, "🛡️ [Promote • CRC32", 50.0, 50.0
        ),
    )
    if read_sz != expected_sz:
        raise OSError(f"CRC32 read-back byte count mismatch ({read_sz} != {expected_sz})")
    if transfer_mode == "copy" and src_crc and dst_crc != src_crc:
        raise OSError(f"CRC32 checksum mismatch (source {src_crc} != destination {dst_crc})")
    return dst_crc


def _transfer_and_verify_once(
    src_file: Path,
    active_src: Path,
    final_d: Path,
    target: Path,
    part_path: Path,
    canonical_raw: Path | None,
    config: RedroomConfig,
    verify_crc: bool,
    attempt: int,
    repaired: bool,
    fault_injector: Callable[[int, Path], None] | None,
    op_idx: int,
    total_ops: int,
    emit_prog: Callable[[str, int, float], None],
) -> VerifiedFileRecord:
    """Executes one hardlink/stream-copy transfer to `part_path` and validates headers, size, and CRC32."""
    is_mkv = src_file.suffix.lower() == ".mkv"
    final_d.mkdir(parents=True, exist_ok=True)
    use_hardlink = (
        attempt == 1 and not repaired and fault_injector is None and _can_use_local_hardlink(active_src, final_d)
    )
    transfer_mode = "copy"
    src_crc = ""
    expected_sz = int(active_src.stat().st_size)

    if use_hardlink:
        try:
            os.link(str(active_src), str(part_path))
            transfer_mode = "hardlink"
        except OSError:
            use_hardlink = False

    if not use_hardlink:
        transfer_mode = "copy"
        emit_prog(f"📦 [Promote • Copy {op_idx + 1}/{total_ops}] {target.name}", op_idx, 5.0)
        src_crc, copied_sz = _stream_copy_with_crc32(
            active_src,
            part_path,
            progress_callback=_make_byte_progress_cb(
                emit_prog, op_idx, total_ops, target.name, "📦 [Promote • Copy", 0.0, 50.0
            ),
        )
        if copied_sz != expected_sz:
            raise OSError(f"incomplete write ({copied_sz} of {expected_sz} bytes)")

    if fault_injector is not None:
        fault_injector(attempt, part_path)

    hdr_ok, hdr_reason = validate_media_file_header(part_path)
    if not hdr_ok:
        raise OSError(f"destination header check failed: {hdr_reason}")

    dst_sz = int(part_path.stat().st_size)
    if dst_sz != expected_sz:
        raise OSError(f"destination size mismatch ({dst_sz} != {expected_sz} bytes)")

    dst_crc = ""
    if verify_crc or attempt > 1 or repaired or not is_mkv:
        dst_crc = _resolve_verified_crc32(
            part_path=part_path,
            active_src=active_src,
            canonical_raw=canonical_raw,
            config=config,
            expected_sz=expected_sz,
            is_mkv=is_mkv,
            transfer_mode=transfer_mode,
            src_crc=src_crc,
            attempt=attempt,
            repaired=repaired,
            fault_injector=fault_injector,
            op_idx=op_idx,
            total_ops=total_ops,
            target_name=target.name,
            emit_prog=emit_prog,
        )

    return VerifiedFileRecord(
        source_name=src_file.name,
        target_path=target,
        size_bytes=dst_sz,
        crc32=dst_crc,
        verified=bool(dst_crc),
        attempts=attempt,
        repaired=repaired or (attempt > 1),
        transfer_mode=transfer_mode,
    )


def _promote_single_op_with_retries(
    op_idx: int,
    total_ops: int,
    op: tuple[Path, Path, Path, Path, bool],
    staged_dirs_count: int,
    has_valid_canonical_raw: bool,
    canonical_raw: Path | None,
    config: RedroomConfig,
    verify_crc: bool,
    retry_delays: Sequence[float],
    fault_injector: Callable[[int, Path], None] | None,
    all_attempted_parts: list[Path],
    log_fn: Callable[[str], None],
    emit_prog: Callable[[str, int, float], None],
) -> tuple[Path, Path, VerifiedFileRecord]:
    """Promotes one planned operation with retry backoff and canonical raw self-healing on failure."""
    src_file, final_d, target, part_path, is_primary_dir = op
    is_mkv = src_file.suffix.lower() == ".mkv"
    max_attempts = len(retry_delays) + 1
    active_src, repaired, can_self_heal = _verify_or_self_heal_source(
        src_file, is_primary_dir, staged_dirs_count, has_valid_canonical_raw, canonical_raw, log_fn
    )

    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            part_path = target.with_name(f".redroom_tmp_{uuid.uuid4().hex[:8]}_{target.name}.redroom-part")
        all_attempted_parts.append(part_path)
        safe_unlink(part_path)
        try:
            verified_rec = _transfer_and_verify_once(
                src_file=src_file,
                active_src=active_src,
                final_d=final_d,
                target=target,
                part_path=part_path,
                canonical_raw=canonical_raw,
                config=config,
                verify_crc=verify_crc,
                attempt=attempt,
                repaired=repaired,
                fault_injector=fault_injector,
                op_idx=op_idx,
                total_ops=total_ops,
                emit_prog=emit_prog,
            )
            if attempt > 1 or repaired:
                log_fn(
                    f"[Integrity Auto-Heal] ✅ Recovered & verified '{target.name}' on attempt "
                    f"{attempt}/{max_attempts} (CRC32: {verified_rec.crc32 or 'OK'})."
                )
            elif is_mkv and verified_rec.crc32:
                log_fn(
                    f"[Promote Integrity] 🛡️ Verified '{target.name}' "
                    f"(CRC32: {verified_rec.crc32} • {verified_rec.transfer_mode})"
                )
            return part_path, target, verified_rec
        except Exception as exc:
            last_err = exc
            safe_unlink(part_path)
            log_fn(
                f"[Integrity Warning] Promotion verification failed for '{target.name}' "
                f"(attempt {attempt}/{max_attempts}: {exc})"
            )
            if (
                can_self_heal
                and canonical_raw is not None
                and active_src != canonical_raw
                and not verify_mkv_ebml_header(active_src)[0]
            ):
                log_fn(f"[Integrity Auto-Heal] Switching retry source to canonical raw rip: {canonical_raw.name}")
                active_src = canonical_raw
                repaired = True
            if attempt < max_attempts:
                delay_s = float(retry_delays[min(attempt - 1, len(retry_delays) - 1)])
                if delay_s > 0:
                    time.sleep(delay_s)

    raise PromotionIntegrityError(
        f"Failed to promote and verify '{target.name}' after {max_attempts} attempt(s): {last_err}"
    )


def transactional_promote_item(
    item: Any,
    processed_root: Path,
    config: RedroomConfig,
    log_fn: Callable[[str], None],
    strip_work_uid_fn: Callable[[str], str],
    progress_callback: Callable[[str, float], None] | None = None,
    retry_delays: Sequence[float] = (1.0, 2.5, 5.0),
    _fault_injector: Callable[[int, Path], None] | None = None,
    conflict_resolution: str | None = None,
    enforce_collision_gate: bool = False,
    refresh_index: bool = True,
) -> PromotionReport:
    """Promotes `item` with transactional `.redroom-part` staging, CRC32 + EBML verification, and rollback."""
    t_start = time.monotonic()
    verify_crc = bool(getattr(config, "verify_promotions", True))
    plan = build_promotion_plan(
        item=item,
        processed_root=processed_root,
        config=config,
        log_fn=log_fn,
        strip_work_uid_fn=strip_work_uid_fn,
        conflict_resolution=conflict_resolution,
        enforce_collision_gate=enforce_collision_gate,
    )

    total_ops = max(1, len(plan.planned_ops))
    staged_parts_to_commit: list[tuple[Path, Path, VerifiedFileRecord]] = []
    all_attempted_parts: list[Path] = []
    report = PromotionReport(
        ok=True,
        conflict_resolution=plan.eff_resolution,
        mux_failures=list(plan.mux_failures_seen),
        subtitle_injection_failed=bool(plan.mux_failures_seen),
    )

    def _emit_prog(msg: str, file_idx: int, sub_pct: float) -> None:
        if progress_callback is not None:
            overall = ((file_idx + max(0.0, min(100.0, sub_pct)) / 100.0) / total_ops) * 100.0
            with contextlib.suppress(Exception):
                progress_callback(msg, round(overall, 1))

    try:
        with ExitStack() as lock_stack:
            for lock_d in plan.target_final_dirs:
                lock_stack.enter_context(acquire_directory_hklock(lock_d, operation="promotion"))

            for idx, op in enumerate(plan.planned_ops):
                part_path, target, verified_rec = _promote_single_op_with_retries(
                    op_idx=idx,
                    total_ops=total_ops,
                    op=op,
                    staged_dirs_count=len(plan.staged_dirs),
                    has_valid_canonical_raw=plan.has_valid_canonical_raw,
                    canonical_raw=plan.canonical_raw,
                    config=config,
                    verify_crc=verify_crc,
                    retry_delays=retry_delays,
                    fault_injector=_fault_injector,
                    all_attempted_parts=all_attempted_parts,
                    log_fn=log_fn,
                    emit_prog=_emit_prog,
                )
                staged_parts_to_commit.append((part_path, target, verified_rec))
                report.files.append(verified_rec)
                report.total_bytes += verified_rec.size_bytes
                report.total_attempts += verified_rec.attempts
                if verified_rec.repaired:
                    report.repaired_files += 1

            committed_targets = commit_staged_parts(staged_parts_to_commit, plan.eff_resolution)
    except Exception:
        rollback_temp_artifacts(staged_parts_to_commit, plan.planned_ops, all_attempted_parts, plan.created_dirs)
        raise

    finalize_promotion(item, plan, committed_targets, processed_root, config, report, refresh_index, log_fn)
    report.elapsed_seconds = round(time.monotonic() - t_start, 3)
    _emit_prog("✅ Promotion & CRC32 verification complete.", total_ops - 1, 100.0)
    return report
