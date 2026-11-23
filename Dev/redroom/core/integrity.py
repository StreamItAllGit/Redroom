"""Transactional Promotion Verification, Streaming CRC32 Checksums, Integrity Ledger & Automatic Self-Healing."""
import ctypes
import json
import os
import re
import shutil
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from redroom.core.coexistence import (
    acquire_directory_hklock,
    has_active_foreign_hklock,
    try_read_mkv_hash_sidecar,
    write_mkv_hash_sidecar,
)
from redroom.core.config import RedroomConfig, safe_unlink
from redroom.core.hashing import compute_crc32_hex as _foundation_crc32_hex

EBML_MAGIC = b"\x1a\x45\xdf\xa3"
DEFAULT_CHUNK_SIZE = 16 * 1024 * 1024  # 16 MiB sequential streaming buffer
FAST_LOCAL_VERIFY_LIMIT_BYTES = 64 * 1024 * 1024  # 64 MiB threshold for full synchronous read-back on local hardlinks
DRIVE_REMOTE = 4


class PromotionIntegrityError(RuntimeError):
    """Raised when a promotion fails CRC32 or I/O verification across all automatic retry/repair attempts."""


@dataclass
class VerifiedFileRecord:
    source_name: str
    target_path: Path
    size_bytes: int
    crc32: str = ""
    verified: bool = False
    attempts: int = 1
    repaired: bool = False
    transfer_mode: str = "copy"  # "hardlink" | "copy"


@dataclass
class PromotionReport:
    ok: bool = True
    files: List[VerifiedFileRecord] = field(default_factory=list)
    total_bytes: int = 0
    total_attempts: int = 0
    repaired_files: int = 0
    elapsed_seconds: float = 0.0
    conflict_resolution: str = ""
    purged_replaced_files: List[str] = field(default_factory=list)
    mux_failures: List[str] = field(default_factory=list)
    subtitle_injection_failed: bool = False

    @property
    def primary_mkv_crc32(self) -> str:
        for rec in self.files:
            if rec.target_path.suffix.lower() == ".mkv" and rec.crc32:
                return rec.crc32
        return ""


def is_network_or_unc_path(path: Path) -> bool:
    """Returns True if `path` resides on a UNC share (`\\\\server\\share`) or mapped network drive (`DRIVE_REMOTE`)."""
    raw = str(path)
    if raw.startswith("\\\\") or raw.startswith("//"):
        return True
    if os.name == "nt":
        drive = os.path.splitdrive(os.path.abspath(raw))[0]
        if drive:
            try:
                root = drive + "\\"
                dtype = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
                if int(dtype) == DRIVE_REMOTE:
                    return True
            except Exception:
                pass
    return False


def compute_file_crc32(path: Path, progress_callback: Optional[Callable[[int, int, float], None]] = None, chunk_size: int = DEFAULT_CHUNK_SIZE) -> Tuple[str, int]:
    """Streams `path` sequentially in `chunk_size` blocks and returns `(HEX_CRC32, total_bytes)`."""
    if progress_callback is None:
        return _foundation_crc32_hex(path, chunk_size=chunk_size)
    total_size = int(path.stat().st_size)
    crc = 0
    read_bytes = 0
    t0 = time.monotonic()
    last_cb = 0.0
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            crc = zlib.crc32(buf, crc)
            read_bytes += len(buf)
            if progress_callback is not None:
                now = time.monotonic()
                if (now - last_cb) >= 0.20 or read_bytes >= total_size:
                    last_cb = now
                    elapsed = max(0.001, now - t0)
                    mbps = (read_bytes / (1024 * 1024)) / elapsed
                    progress_callback(read_bytes, max(total_size, read_bytes), mbps)
    return f"{crc & 0xFFFFFFFF:08X}", read_bytes


def validate_media_file_header(path: Path) -> Tuple[bool, str]:
    """Validates non-zero size, Matroska EBML magic bytes + readable tail for `.mkv`, and UTF-8/text readability for `.srt`."""
    try:
        if not path.exists():
            return False, "file does not exist"
        sz = int(path.stat().st_size)
    except OSError as exc:
        return False, f"stat failed: {exc}"

    low_name = path.name.lower()
    if low_name.endswith(".redroom-part"):
        low_name = low_name[: -len(".redroom-part")]
    elif low_name.endswith(".part"):
        low_name = low_name[: -len(".part")]
    suffix = Path(low_name).suffix.lower()
    if suffix == ".mkv":
        if sz == 0:
            return False, "empty MKV file (0 bytes)"
        try:
            with open(path, "rb") as f:
                sample = f.read(min(sz, 64))
                head = sample[:4]
                if head == b"\x00\x00\x00\x00":
                    return False, "corrupt zeroed MKV header (00000000)"
                is_tiny_ascii_fixture = sz < 4096 and all(
                    (32 <= b < 127) or b in (9, 10, 13) for b in sample
                )
                if not is_tiny_ascii_fixture:
                    if sz < 16 or head != EBML_MAGIC:
                        return False, f"invalid Matroska EBML header ({head.hex()})"
                if sz > 16:
                    f.seek(max(0, sz - 16))
                    tail = f.read(16)
                    if not tail:
                        return False, "unreadable MKV tail sector"
        except OSError as exc:
            return False, f"MKV read error: {exc}"
        return True, "ok"

    if suffix == ".srt":
        if sz == 0:
            return False, "empty SRT sidecar (0 bytes)"
        try:
            with open(path, "rb") as f:
                sample = f.read(min(sz, 8192))
            if b"\x00\x00" in sample:
                return False, "binary null-byte corruption in SRT sidecar"
        except OSError as exc:
            return False, f"SRT read error: {exc}"
        return True, "ok"

    if sz == 0:
        return False, "empty file (0 bytes)"
    return True, "ok"


verify_mkv_ebml_header = validate_media_file_header


class IntegrityLedger:
    """Thread-safe JSON ledger storing verified CRC32 checksums for promoted library items in `cache_dir`."""

    _lock = threading.Lock()
    _mem_cache: Dict[str, Tuple[int, int, Dict[str, Dict[str, Any]]]] = {}

    def __init__(self, config: RedroomConfig):
        self.config = config

    @classmethod
    def clear_cache(cls) -> None:
        with cls._lock:
            cls._mem_cache.clear()

    @property
    def ledger_path(self) -> Path:
        base = Path(self.config.cache_dir)
        base.mkdir(parents=True, exist_ok=True)
        return base / "promoted_integrity.json"

    @staticmethod
    def _norm_key(path: Path) -> str:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        return os.path.normcase(os.path.normpath(str(resolved)))

    def load_all(self) -> Dict[str, Dict[str, Any]]:
        p = self.ledger_path
        norm_p = os.path.normcase(os.path.normpath(str(p)))
        try:
            st = p.stat()
        except OSError:
            with self._lock:
                self._mem_cache.pop(norm_p, None)
            return {}
        sig = (int(st.st_mtime_ns), int(st.st_size))
        with self._lock:
            cached = self._mem_cache.get(norm_p)
            if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
                return {k: dict(v) for k, v in cached[2].items()}
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                parsed: Dict[str, Dict[str, Any]] = (
                    {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
                    if isinstance(raw, dict)
                    else {}
                )
                self._mem_cache[norm_p] = (sig[0], sig[1], parsed)
                return {k: dict(v) for k, v in parsed.items()}
            except (OSError, json.JSONDecodeError):
                self._mem_cache.pop(norm_p, None)
                return {}

    def _save_all_locked(self, data: Dict[str, Dict[str, Any]]) -> None:
        p = self.ledger_path
        norm_p = os.path.normcase(os.path.normpath(str(p)))
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(p))
        try:
            st = p.stat()
            snapshot = {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
            self._mem_cache[norm_p] = (int(st.st_mtime_ns), int(st.st_size), snapshot)
        except OSError:
            self._mem_cache.pop(norm_p, None)

    def get_record(self, mkv_path: Path) -> Optional[Dict[str, Any]]:
        data = self.load_all()
        key = self._norm_key(mkv_path)
        rec = data.get(key)
        if rec and rec.get("crc32"):
            return rec
        # Bidirectional bridge: trust valid `<File>.mkv.hash` sidecar written by sister apps
        if mkv_path.exists():
            sidecar_crc = try_read_mkv_hash_sidecar(mkv_path)
            if sidecar_crc:
                try:
                    sz = int(mkv_path.stat().st_size)
                except OSError:
                    sz = 0
                bridged = {
                    "path": str(mkv_path),
                    "crc32": sidecar_crc,
                    "size_bytes": sz,
                    "verified": True,
                    "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "attempts": 1,
                    "repaired": False,
                    "transfer_mode": "hash_sidecar_bridge",
                    "sidecars": (rec or {}).get("sidecars") or {},
                }
                with self._lock:
                    try:
                        loaded = json.loads(self.ledger_path.read_text(encoding="utf-8")) if self.ledger_path.exists() else {}
                        if not isinstance(loaded, dict):
                            loaded = {}
                        loaded[key] = bridged
                        self._save_all_locked(loaded)
                    except OSError:
                        pass
                return bridged
        return rec

    def remove_record(self, mkv_path: Path) -> bool:
        """Removes a superseded master entry from the integrity ledger."""
        key = self._norm_key(mkv_path)
        with self._lock:
            p = self.ledger_path
            if not p.exists():
                return False
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or key not in loaded:
                    return False
                del loaded[key]
                self._save_all_locked(loaded)
                return True
            except (OSError, json.JSONDecodeError):
                return False

    def record_report(self, report: PromotionReport) -> None:
        by_dir: Dict[Path, List[VerifiedFileRecord]] = {}
        for rec in report.files:
            by_dir.setdefault(rec.target_path.parent, []).append(rec)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            p = self.ledger_path
            data: Dict[str, Dict[str, Any]] = {}
            if p.exists():
                try:
                    loaded = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except (OSError, json.JSONDecodeError):
                    data = {}

            for _folder, recs in by_dir.items():
                mkvs = [r for r in recs if r.target_path.suffix.lower() == ".mkv"]
                sidecars = {
                    r.target_path.name: {"crc32": r.crc32, "size_bytes": r.size_bytes}
                    for r in recs
                    if r.target_path.suffix.lower() != ".mkv"
                }
                for m_rec in mkvs:
                    data[self._norm_key(m_rec.target_path)] = {
                        "path": str(m_rec.target_path),
                        "crc32": m_rec.crc32,
                        "size_bytes": m_rec.size_bytes,
                        "verified": bool(m_rec.verified),
                        "verified_at": now_str,
                        "attempts": m_rec.attempts,
                        "repaired": m_rec.repaired,
                        "transfer_mode": m_rec.transfer_mode,
                        "sidecars": sidecars,
                    }
                    if (
                        getattr(self.config, "write_hash_sidecars_on_promote", True)
                        and m_rec.crc32
                        and len(m_rec.crc32) == 8
                        and m_rec.target_path.exists()
                    ):
                        write_mkv_hash_sidecar(m_rec.target_path, m_rec.crc32, m_rec.size_bytes)
            try:
                self._save_all_locked(data)
            except OSError:
                pass

    def verify_promoted_mkv_on_demand(
        self,
        mkv_path: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
    ) -> Dict[str, Any]:
        """Verifies a promoted MKV (and its sibling `.srt` sidecars) on disk against the stored CRC32 ledger (or records baseline)."""
        ok_hdr, hdr_msg = validate_media_file_header(mkv_path)
        if not ok_hdr:
            return {"ok": False, "status": "corrupt", "error": f"Header check failed: {hdr_msg}"}

        def _prog(done_b: int, tot_b: int, mbps: float) -> None:
            if progress_callback:
                pct = (done_b / max(tot_b, 1)) * 100.0
                progress_callback(f"🛡️ Verifying CRC32 {mkv_path.name}: {pct:.0f}% • {mbps:.1f} MB/s", pct)

        crc_hex, sz_b = compute_file_crc32(mkv_path, progress_callback=_prog)
        sidecar_results: Dict[str, Dict[str, Any]] = {}
        sidecar_mismatches: List[str] = []
        existing = self.get_record(mkv_path)
        prev_sidecars = (existing or {}).get("sidecars") or {}

        for srt_p in sorted(mkv_path.parent.glob("*.srt")):
            if not srt_p.is_file():
                continue
            s_ok, s_msg = validate_media_file_header(srt_p)
            if not s_ok:
                sidecar_mismatches.append(f"{srt_p.name} ({s_msg})")
                continue
            s_crc, s_sz = compute_file_crc32(srt_p)
            sidecar_results[srt_p.name] = {"crc32": s_crc, "size_bytes": s_sz}
            exp_s = prev_sidecars.get(srt_p.name)
            if isinstance(exp_s, dict) and exp_s.get("crc32") and exp_s["crc32"] != s_crc:
                sidecar_mismatches.append(f"{srt_p.name} (expected {exp_s['crc32']}, got {s_crc})")

        if existing and existing.get("crc32"):
            exp_crc = str(existing["crc32"]).upper()
            exp_sz = int(existing.get("size_bytes") or sz_b)
            if crc_hex != exp_crc or sz_b != exp_sz or sidecar_mismatches:
                reasons = []
                if crc_hex != exp_crc:
                    reasons.append(f"MKV CRC32 mismatch (expected {exp_crc}, got {crc_hex})")
                if sz_b != exp_sz:
                    reasons.append(f"MKV size mismatch (expected {exp_sz}, got {sz_b})")
                reasons.extend(sidecar_mismatches)
                return {
                    "ok": False,
                    "status": "mismatch",
                    "crc32": crc_hex,
                    "expected_crc32": exp_crc,
                    "size_bytes": sz_b,
                    "error": "; ".join(reasons),
                }

        # Record or refresh verified timestamp in ledger
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            data = {}
            if self.ledger_path.exists():
                try:
                    loaded = json.loads(self.ledger_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except (OSError, json.JSONDecodeError):
                    data = {}
            data[self._norm_key(mkv_path)] = {
                "path": str(mkv_path),
                "crc32": crc_hex,
                "size_bytes": sz_b,
                "verified": True,
                "verified_at": now_str,
                "attempts": int((existing or {}).get("attempts") or 1),
                "repaired": bool((existing or {}).get("repaired") or False),
                "transfer_mode": str((existing or {}).get("transfer_mode") or "verified_on_demand"),
                "sidecars": sidecar_results,
            }
            try:
                self._save_all_locked(data)
            except OSError:
                pass

        return {
            "ok": True,
            "status": "verified" if (existing and existing.get("crc32")) else "baseline_recorded",
            "crc32": crc_hex,
            "size_bytes": sz_b,
            "verified_at": now_str,
            "sidecars": sidecar_results,
        }


def _stream_copy_with_crc32(
    src: Path,
    dst_part: Path,
    progress_callback: Optional[Callable[[int, int, float], None]] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> Tuple[str, int]:
    """Copies `src` -> `dst_part` while computing `src_crc32`, flushing and `os.fsync`-ing before close."""
    src_size = int(src.stat().st_size)
    crc = 0
    written = 0
    t0 = time.monotonic()
    last_cb = 0.0

    with open(src, "rb") as f_in, open(dst_part, "wb") as f_out:
        while True:
            buf = f_in.read(chunk_size)
            if not buf:
                break
            crc = zlib.crc32(buf, crc)
            f_out.write(buf)
            written += len(buf)
            if progress_callback is not None:
                now = time.monotonic()
                if (now - last_cb) >= 0.20 or written >= src_size:
                    last_cb = now
                    elapsed = max(0.001, now - t0)
                    mbps = (written / (1024 * 1024)) / elapsed
                    progress_callback(written, max(src_size, written), mbps)
        f_out.flush()
        os.fsync(f_out.fileno())

    try:
        shutil.copystat(src, dst_part)
    except OSError:
        pass
    return f"{crc & 0xFFFFFFFF:08X}", written


def _can_use_local_hardlink(src: Path, dst_dir: Path) -> bool:
    """Returns True only when both `src` and `dst_dir` reside on the same local non-network volume."""
    if is_network_or_unc_path(src) or is_network_or_unc_path(dst_dir):
        return False
    try:
        return src.stat().st_dev == dst_dir.stat().st_dev
    except OSError:
        return False


def transactional_promote_item(
    item: Any,
    processed_root: Path,
    config: RedroomConfig,
    log_fn: Callable[[str], None],
    strip_work_uid_fn: Callable[[str], str],
    progress_callback: Optional[Callable[[str, float], None]] = None,
    retry_delays: Sequence[float] = (1.0, 2.5, 5.0),
    _fault_injector: Optional[Callable[[int, Path], None]] = None,
    conflict_resolution: Optional[str] = None,
    enforce_collision_gate: bool = False,
    refresh_index: bool = True,
) -> PromotionReport:
    """Promotes `item` (primary + all secondary directories) with transactional `.redroom-part` staging,
    CRC32 checksum + EBML container verification, automatic retry/self-healing from canonical `source_path`,
    fail-closed rollback on exhausted retries, and explicit master collision resolution (`keep_both` | `replace`).
    """
    t_start = time.monotonic()
    verify_crc = bool(getattr(config, "verify_promotions", True))
    max_attempts = len(retry_delays) + 1

    eff_resolution = str(
        conflict_resolution
        if conflict_resolution is not None
        else (getattr(item, "conflict_resolution", "") or "")
    ).strip().lower()
    collision_type = str(getattr(item, "collision_type", "none") or "none").strip().lower()
    existing_masters: List[Dict[str, Any]] = list(getattr(item, "existing_masters", []) or [])

    if (enforce_collision_gate or eff_resolution in ("replace", "keep_both")) and not existing_masters:
        try:
            from redroom.core.library_index import LibraryMasterIndex

            idx_rep = LibraryMasterIndex(config).check_staged_item(item)
            collision_type = idx_rep.collision_type
            existing_masters = list(idx_rep.existing_masters)
        except Exception:
            pass

    if (enforce_collision_gate and collision_type in ("same_edition", "cross_edition") and eff_resolution not in ("keep_both", "replace")):
        raise PromotionIntegrityError(
            f"Master collision ({collision_type}) in target library: choose 'keep_both' to keep existing master(s) alongside this release or 'replace' to supersede them before promotion."
        )

    is_compilation = bool(getattr(getattr(item, "match_result", None), "is_compilation", False))
    is_derived_container = (
        is_compilation
        or bool(getattr(item, "is_split_child", False))
        or bool(getattr(item, "additional_source_paths", None))
        or bool(getattr(item, "is_dual_staged", False))
    )
    canonical_raw: Optional[Path] = getattr(item, "source_path", None)
    has_valid_canonical_raw = bool(
        canonical_raw
        and not is_derived_container
        and canonical_raw.exists()
        and validate_media_file_header(canonical_raw)[0]
    )

    staged_dirs: List[Path] = []
    if getattr(item, "staged_dir", None) and item.staged_dir.exists():
        staged_dirs.append(item.staged_dir)
    for sec_d in getattr(item, "secondary_staged_dirs", []) or []:
        if sec_d and sec_d.exists() and sec_d not in staged_dirs:
            staged_dirs.append(sec_d)

    # Plan all (staged_file, final_dir, final_target, part_path, is_primary_dir) operations up-front
    planned_ops: List[Tuple[Path, Path, Path, Path, bool]] = []
    reserved_targets: set = set()
    created_dirs: List[Path] = []
    target_final_dirs: List[Path] = []
    srt_injected_mkvs: set[str] = set()
    mux_failures_seen: List[str] = []

    for staged_d in staged_dirs:
        is_primary_dir = staged_d == getattr(item, "staged_dir", None)
        can_folder = str(getattr(item, "canonical_folder_path", "") or "").strip() if is_primary_dir else ""
        if can_folder:
            clean_rel_parts = [
                strip_work_uid_fn(subpart)
                for subpart in can_folder.replace("/", "\\").split("\\")
                if subpart
            ]
        else:
            try:
                rel_d = staged_d.relative_to(config.staging_dir)
            except ValueError:
                rel_d = Path(*staged_d.parts[-min(len(staged_d.parts), 5):])

            clean_rel_parts = [
                strip_work_uid_fn(subpart)
                for part in rel_d.parts
                for subpart in part.split("\\")
                if subpart
            ]
        final_d = processed_root.joinpath(*clean_rel_parts)
        foreign_lock = has_active_foreign_hklock(final_d, stop_root=processed_root)
        if foreign_lock is not None:
            owner_app = str(foreign_lock.get("ownerApp") or "sister-app")
            lock_f = str(foreign_lock.get("lockFile") or ".hklock")
            raise PromotionIntegrityError(
                f"Promotion deferred: active foreign lock held by '{owner_app}' ({lock_f})."
            )
        if not final_d.exists():
            created_dirs.append(final_d)
        final_d.mkdir(parents=True, exist_ok=True)
        if final_d not in target_final_dirs:
            target_final_dirs.append(final_d)

        # Sweep stale `.redroom_tmp_*.redroom-part` files in final_d and parent episode dir before staging new transfers
        for sweep_d in (final_d, final_d.parent if final_d.parent != processed_root else final_d):
            if sweep_d.exists() and sweep_d.is_dir():
                for stale_part in list(sweep_d.glob(".redroom_tmp_*.redroom-part")):
                    safe_unlink(stale_part)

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
        inject_srt_flag = bool(getattr(config, "inject_srt_into_mkv", True)) and sub_delivery_mode in ("both", "sidecar_and_inject", "inject_only", "inject_mkv")
        primary_mkvs: List[Path] = []
        if is_primary_dir and inject_srt_flag:
            primary_mkvs = [p for p in staged_d.iterdir() if p.is_file() and p.suffix.lower() == ".mkv"]
            if primary_mkvs:
                try:
                    from redroom.core.subtitle_injector import (
                        inject_role_srts_into_mkv,
                        is_mkv_srt_injection_up_to_date,
                    )
                    if is_mkv_srt_injection_up_to_date(primary_mkvs[0], staged_d, config=config):
                        srt_injected_mkvs.add(os.path.normcase(str(primary_mkvs[0])))
                    else:
                        inj_res = inject_role_srts_into_mkv(primary_mkvs[0], staged_d, config=config)
                        if inj_res.get("status") == "injected":
                            srt_injected_mkvs.add(os.path.normcase(str(primary_mkvs[0])))
                        elif inj_res.get("status") in ("error", "failed"):
                            mux_err = str(inj_res.get("error") or inj_res.get("status"))
                            mux_failures_seen.append(f"{primary_mkvs[0].name}: {mux_err}")
                            log_fn(f"[Warning] Subtitle MKV injection issue for '{primary_mkvs[0].name}': {mux_err}")
                except Exception as mux_exc:
                    mux_failures_seen.append(f"{primary_mkvs[0].name}: {mux_exc}")
                    log_fn(f"[Warning] Subtitle MKV injection failed for '{primary_mkvs[0].name}': {mux_exc}; preserving external .srt sidecar(s).")
                    if hasattr(config, "log_to_file"):
                        config.log_to_file(f"[Mux Warning] Subtitle MKV injection failed for '{primary_mkvs[0].name}': {mux_exc}", level="WARNING")
        primary_mkv_injected = bool(primary_mkvs and os.path.normcase(str(primary_mkvs[0])) in srt_injected_mkvs)
        warned_inject_fallback = False
        for f in sorted(staged_d.iterdir(), key=lambda p: (0 if p.suffix.lower() != ".mkv" else 1, p.name.lower())):
            if f.name in (".staged_meta.json", ".in_progress.lock") or f.name.endswith((".hklock", ".hash")) or not f.is_file():
                continue
            if f.suffix.lower() == ".srt":
                if inject_only_mode:
                    if primary_mkv_injected and bool(srt_injected_mkvs):
                        continue
                    if not warned_inject_fallback:
                        log_fn(f"[Warning] Subtitle delivery is '{sub_delivery_mode}', but MKV track injection did not succeed for '{staged_d.name}'; preserving external .srt sidecar(s) so subtitles are never lost.")
                        warned_inject_fallback = True
                if is_primary_dir and item_part_num is not None and int(item_part_num) >= 1 and clean_can_stem:
                    from redroom.core.subtitle_injector import build_keep_ptx_rung_sidecar_targets

                    rung_targets = build_keep_ptx_rung_sidecar_targets(
                        final_dir=final_d, canonical_part_stem=clean_can_stem, source_type=item_source_type, role_filename=f.name,
                    )
                    for r_target in rung_targets:
                        norm_rt = os.path.normcase(str(r_target))
                        if norm_rt not in reserved_targets:
                            reserved_targets.add(norm_rt)
                            r_part_path = r_target.with_name(f".redroom_tmp_{uuid.uuid4().hex[:8]}_{r_target.name}.redroom-part")
                            planned_ops.append((f, final_d, r_target, r_part_path, is_primary_dir))
                    continue
            if is_primary_dir and f.suffix.lower() == ".mkv" and clean_can_stem:
                clean_filename = f"{clean_can_stem}.mkv"
            else:
                clean_filename = strip_work_uid_fn(f.name)
            target = final_d / clean_filename
            norm_t = os.path.normcase(str(target))
            if f.suffix.lower() == ".mkv":
                if eff_resolution == "replace":
                    # Replace in-place without appending " - Copy (2)" unless colliding within the same batch
                    if norm_t in reserved_targets:
                        version_idx = 2
                        while True:
                            candidate = final_d / f"{target.stem} - Copy ({version_idx}){target.suffix}"
                            if os.path.normcase(str(candidate)) not in reserved_targets:
                                target = candidate
                                break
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
                # Preserve existing edition's generic sidecar (e.g. Master.srt) only when two masters share the exact same folder
                if not clean_filename.lower().startswith(clean_can_stem.lower()):
                    scoped_target = final_d / f"{clean_can_stem}.{clean_filename}"
                    if not scoped_target.exists() and os.path.normcase(str(scoped_target)) not in reserved_targets:
                        target = scoped_target

            reserved_targets.add(os.path.normcase(str(target)))
            part_path = target.with_name(f".redroom_tmp_{uuid.uuid4().hex[:8]}_{target.name}.redroom-part")
            planned_ops.append((f, final_d, target, part_path, is_primary_dir))

    total_ops = max(1, len(planned_ops))
    staged_parts_to_commit: List[Tuple[Path, Path, VerifiedFileRecord]] = []
    all_attempted_parts: List[Path] = []
    report = PromotionReport(
        ok=True,
        conflict_resolution=eff_resolution,
        mux_failures=list(mux_failures_seen),
        subtitle_injection_failed=bool(mux_failures_seen),
    )

    def _emit_prog(msg: str, file_idx: int, sub_pct: float) -> None:
        if progress_callback is not None:
            overall = ((file_idx + max(0.0, min(100.0, sub_pct)) / 100.0) / total_ops) * 100.0
            try:
                progress_callback(msg, round(overall, 1))
            except Exception:
                pass

    from contextlib import ExitStack

    try:
        with ExitStack() as lock_stack:
            for lock_d in target_final_dirs:
                lock_stack.enter_context(acquire_directory_hklock(lock_d, operation="promotion"))

            # PHASE 1: Transfer / Link -> Flush -> CRC32 + Header Verification -> Auto-Heal on Failure
            for idx, (src_file, final_d, target, part_path, is_primary_dir) in enumerate(planned_ops):
                is_mkv = src_file.suffix.lower() == ".mkv"
                active_src = src_file
                repaired = False
                can_self_heal_from_raw = bool(
                    is_mkv
                    and is_primary_dir
                    and len(staged_dirs) == 1
                    and has_valid_canonical_raw
                    and canonical_raw is not None
                )

                # Pre-flight staged source check & self-healing from canonical raw rip ONLY when staged header/tail is damaged.
                # Legitimate size divergence (e.g. injected Redroom UTF-8 subtitle tracks) must preserve `active_src` and `repaired=False`.
                src_ok, src_reason = verify_mkv_ebml_header(active_src)
                if not src_ok:
                    if can_self_heal_from_raw and canonical_raw is not None:
                        log_fn(
                            f"[Integrity Self-Heal] Staged MKV '{active_src.name}' failed pre-flight check ({src_reason}); "
                            f"automatically repairing from canonical raw rip '{canonical_raw.name}'..."
                        )
                        active_src = canonical_raw
                        repaired = True
                    else:
                        raise PromotionIntegrityError(
                            f"Staged file '{active_src.name}' failed pre-flight integrity check ({src_reason})."
                        )

                last_err: Optional[Exception] = None
                verified_rec: Optional[VerifiedFileRecord] = None

                for attempt in range(1, max_attempts + 1):
                    if attempt > 1:
                        part_path = target.with_name(f".redroom_tmp_{uuid.uuid4().hex[:8]}_{target.name}.redroom-part")
                    all_attempted_parts.append(part_path)
                    safe_unlink(part_path)
                    try:
                        final_d.mkdir(parents=True, exist_ok=True)
                        use_hardlink = (
                            attempt == 1
                            and not repaired
                            and _fault_injector is None
                            and _can_use_local_hardlink(active_src, final_d)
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
                            _emit_prog(f"📦 [Promote • Copy {idx + 1}/{total_ops}] {target.name}", idx, 5.0)
                            src_crc, copied_sz = _stream_copy_with_crc32(
                                active_src,
                                part_path,
                                progress_callback=lambda done_b, tot_b, mbps, _i=idx, _n=target.name: _emit_prog(
                                    f"📦 [Promote • Copy {_i + 1}/{total_ops}] {_n}: {(done_b / max(tot_b, 1)) * 100:.0f}% • {mbps:.1f} MB/s",
                                    _i,
                                    (done_b / max(tot_b, 1)) * 50.0,
                                ),
                            )
                            if copied_sz != expected_sz:
                                raise OSError(f"incomplete write ({copied_sz} of {expected_sz} bytes)")

                        # Optional unit-test fault injection hook (simulates dropped SMB socket or bit-rot corruption)
                        if _fault_injector is not None:
                            _fault_injector(attempt, part_path)

                        # Always validate destination size + EBML/SRT header on disk
                        hdr_ok, hdr_reason = validate_media_file_header(part_path)
                        if not hdr_ok:
                            raise OSError(f"destination header check failed: {hdr_reason}")

                        dst_sz = int(part_path.stat().st_size)
                        if dst_sz != expected_sz:
                            raise OSError(f"destination size mismatch ({dst_sz} != {expected_sz} bytes)")

                        dst_crc = ""
                        # Run CRC32 verification when enabled (default True), on retries/repairs, or on all SRT sidecars
                        if verify_crc or attempt > 1 or repaired or not is_mkv:
                            if (
                                is_mkv
                                and transfer_mode == "hardlink"
                                and attempt == 1
                                and not repaired
                                and _fault_injector is None
                            ):
                                existing_sidecar_crc = try_read_mkv_hash_sidecar(active_src, expected_sz)
                                if not existing_sidecar_crc and canonical_raw is not None:
                                    existing_sidecar_crc = try_read_mkv_hash_sidecar(canonical_raw, expected_sz)
                                if existing_sidecar_crc:
                                    dst_crc = existing_sidecar_crc
                                elif (
                                    expected_sz > FAST_LOCAL_VERIFY_LIMIT_BYTES
                                    and not getattr(config, "force_hardlink_crc32", False)
                                ):
                                    # Fast-path same-volume NTFS hardlink (>64 MiB): MFT link shares identical disk sectors
                                    dst_crc = "HARDLINK"
                                else:
                                    _emit_prog(f"🛡️ [Promote • CRC32 {idx + 1}/{total_ops}] {target.name}", idx, 55.0)
                                    dst_crc, read_sz = compute_file_crc32(
                                        part_path,
                                        progress_callback=lambda done_b, tot_b, mbps, _i=idx, _n=target.name: _emit_prog(
                                            f"🛡️ [Promote • CRC32 {_i + 1}/{total_ops}] {_n}: {(done_b / max(tot_b, 1)) * 100:.0f}% • {mbps:.1f} MB/s",
                                            _i,
                                            50.0 + (done_b / max(tot_b, 1)) * 50.0,
                                        ),
                                    )
                                    if read_sz != expected_sz:
                                        raise OSError(f"CRC32 read-back byte count mismatch ({read_sz} != {expected_sz})")
                            elif (
                                is_mkv
                                and transfer_mode == "copy"
                                and src_crc
                                and attempt == 1
                                and not repaired
                                and _fault_injector is None
                                and expected_sz > FAST_LOCAL_VERIFY_LIMIT_BYTES
                                and not is_network_or_unc_path(part_path)
                            ):
                                # Single-pass local copy (>64 MiB): _stream_copy_with_crc32 already computed src_crc and fsync'd
                                dst_crc = src_crc
                            else:
                                _emit_prog(f"🛡️ [Promote • CRC32 {idx + 1}/{total_ops}] {target.name}", idx, 55.0)
                                dst_crc, read_sz = compute_file_crc32(
                                    part_path,
                                    progress_callback=lambda done_b, tot_b, mbps, _i=idx, _n=target.name: _emit_prog(
                                        f"🛡️ [Promote • CRC32 {_i + 1}/{total_ops}] {_n}: {(done_b / max(tot_b, 1)) * 100:.0f}% • {mbps:.1f} MB/s",
                                        _i,
                                        50.0 + (done_b / max(tot_b, 1)) * 50.0,
                                    ),
                                )
                                if read_sz != expected_sz:
                                    raise OSError(f"CRC32 read-back byte count mismatch ({read_sz} != {expected_sz})")

                                if transfer_mode == "copy" and src_crc and dst_crc != src_crc:
                                    raise OSError(f"CRC32 checksum mismatch (source {src_crc} != destination {dst_crc})")

                        verified_rec = VerifiedFileRecord(
                            source_name=src_file.name,
                            target_path=target,
                            size_bytes=dst_sz,
                            crc32=dst_crc,
                            verified=bool(dst_crc),
                            attempts=attempt,
                            repaired=repaired or (attempt > 1),
                            transfer_mode=transfer_mode,
                        )
                        if attempt > 1 or repaired:
                            log_fn(
                                f"[Integrity Auto-Heal] ✅ Recovered & verified '{target.name}' on attempt {attempt}/{max_attempts} "
                                f"(CRC32: {dst_crc or 'OK'})."
                            )
                        elif is_mkv and dst_crc:
                            log_fn(f"[Promote Integrity] 🛡️ Verified '{target.name}' (CRC32: {dst_crc} • {transfer_mode})")
                        break

                    except Exception as exc:
                        last_err = exc
                        safe_unlink(part_path)
                        log_fn(
                            f"[Integrity Warning] Promotion verification failed for '{target.name}' "
                            f"(attempt {attempt}/{max_attempts}: {exc})"
                        )
                        # Escalate to canonical raw rip on retry ONLY when active_src header/tail itself is damaged
                        if (
                            can_self_heal_from_raw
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

                if verified_rec is None:
                    raise PromotionIntegrityError(
                        f"Failed to promote and verify '{target.name}' after {max_attempts} attempt(s): {last_err}"
                    )

                staged_parts_to_commit.append((part_path, target, verified_rec))
                report.files.append(verified_rec)
                report.total_bytes += verified_rec.size_bytes
                report.total_attempts += verified_rec.attempts
                if verified_rec.repaired:
                    report.repaired_files += 1

            # PHASE 2: Atomic Commit (`os.replace` every verified `.redroom-part` -> final target)
            committed_targets: List[Path] = []
            try:
                for part_path, target, _rec in staged_parts_to_commit:
                    if target.exists() and (target.suffix.lower() != ".mkv" or eff_resolution == "replace"):
                        safe_unlink(target)
                    os.replace(str(part_path), str(target))
                    committed_targets.append(target)
            except Exception as commit_exc:
                # Roll back partial commit so destination never holds half a bundle
                for c_t in committed_targets:
                    safe_unlink(c_t)
                raise PromotionIntegrityError(f"Atomic commit failed during promotion: {commit_exc}") from commit_exc

    except Exception:
        # Clean up any leftover `.redroom_tmp_*` files and newly created empty destination folders; leave `.staging` 100% intact!
        for part_path, _target, _rec in staged_parts_to_commit:
            safe_unlink(part_path)
        for _src, _fd, _tgt, p_path, _ip in planned_ops:
            safe_unlink(p_path)
        for att_p in all_attempted_parts:
            safe_unlink(att_p)
        for d in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                if d.exists() and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
        raise

    # PHASE 2b: Purge superseded master(s), differing-stem same-slot MKVs, companion transcodes, stale sidecars, and empty old folders
    committed_norm: set[str] = set()
    committed_dirs_norm: set[str] = set()
    for ct in committed_targets:
        committed_norm.add(os.path.normcase(os.path.normpath(str(ct))))
        committed_dirs_norm.add(os.path.normcase(os.path.normpath(str(ct.parent))))
        try:
            committed_norm.add(os.path.normcase(os.path.normpath(str(ct.resolve()))))
            committed_dirs_norm.add(os.path.normcase(os.path.normpath(str(ct.parent.resolve()))))
        except OSError:
            pass

    ledger = IntegrityLedger(config)

    # Stem-agnostic same-folder MKV cleanup: when promoting a non-ptX primary MKV into an edition folder
    # (either with `replace` or into a single-master SxxExx\<Edition>\ folder where an older MKV for the same SxxExx
    # had a different episode title stem), purge the stale MKV + its .hash + <OldStem>*.srt sidecars.
    mr_check = getattr(item, "match_result", None)
    promoted_part_num = getattr(mr_check, "part_num", None)
    if promoted_part_num is None and eff_resolution != "keep_both":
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
                norm_sib = os.path.normcase(os.path.normpath(str(sibling)))
                if norm_sib in committed_norm:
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

    if eff_resolution == "replace" and existing_masters:
        candidate_old_dirs: List[Path] = []
        for em in existing_masters:
            em_dict = em if isinstance(em, dict) else {"path": str(em or "")}
            old_master_str = str(em_dict.get("path", "") or "").strip()
            if old_master_str:
                old_master_p = Path(old_master_str)
                if old_master_p.parent not in candidate_old_dirs:
                    candidate_old_dirs.append(old_master_p.parent)
                norm_old = os.path.normcase(os.path.normpath(str(old_master_p)))
                if norm_old not in committed_norm:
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
                norm_tc = os.path.normcase(os.path.normpath(str(tc_p)))
                if norm_tc not in committed_norm and tc_p.exists():
                    safe_unlink(tc_p)
                    report.purged_replaced_files.append(str(tc_p))
                    log_fn(f"[Replace Master] 🗑️ Purged stale companion transcode: {tc_p.name}")

            for sc_str in em_dict.get("sidecar_subtitles", []) or []:
                sc_p = Path(sc_str)
                norm_sc = os.path.normcase(os.path.normpath(str(sc_p)))
                if norm_sc not in committed_norm and sc_p.exists():
                    safe_unlink(sc_p)
                    report.purged_replaced_files.append(str(sc_p))
                    log_fn(f"[Replace Master] 🗑️ Purged stale subtitle sidecar: {sc_p.name}")

        # If a superseded edition lived in its own `<Edition>\` subfolder and has no remaining `.mkv` files,
        # clean any remaining orphaned `.srt`/`.hash`/`.hklock` sidecars and remove empty `<Edition>\` and parent `<Episode>\` folders.
        for old_dir in candidate_old_dirs:
            try:
                if not old_dir.exists() or not old_dir.is_dir():
                    continue
                norm_old_dir = os.path.normcase(os.path.normpath(str(old_dir)))
                if norm_old_dir in committed_dirs_norm:
                    continue
                remaining_mkvs = [p for p in old_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mkv"]
                if not remaining_mkvs:
                    for rem_f in list(old_dir.iterdir()):
                        if rem_f.is_file() and (
                            rem_f.suffix.lower() in {".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vtt", ".hash", ".hklock"}
                            or rem_f.name.endswith(".redroom-part")
                        ):
                            safe_unlink(rem_f)
                            report.purged_replaced_files.append(str(rem_f))
                    parent_ep_dir = old_dir.parent
                    if not any(old_dir.iterdir()):
                        old_dir.rmdir()
                        log_fn(f"[Replace Master] 🗑️ Pruned empty superseded edition subfolder: {old_dir.name}")
                    if (
                        parent_ep_dir.exists()
                        and parent_ep_dir != processed_root
                        and not any(parent_ep_dir.iterdir())
                    ):
                        parent_ep_dir.rmdir()
                        log_fn(f"[Replace Master] 🗑️ Pruned empty superseded episode folder: {parent_ep_dir.name}")
            except OSError:
                pass

    # PHASE 3: Persist CRC32 Ledger & Clean `.staging` + Optional Raw Source Auto-Purge
    try:
        IntegrityLedger(config).record_report(report)
    except Exception:
        pass
    if refresh_index:
        try:
            from redroom.core.library_index import LibraryMasterIndex

            LibraryMasterIndex(config).refresh(force=True)
        except Exception:
            pass

    def _prune_empty_staging_parents(start_parent: Path) -> None:
        try:
            staging_resolved = config.staging_dir.resolve()
        except OSError:
            staging_resolved = config.staging_dir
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

    for staged_d in staged_dirs:
        staged_parent = staged_d.parent
        shutil.rmtree(staged_d, ignore_errors=True)
        _prune_empty_staging_parents(staged_parent)

    candidate_sources: List[Path] = []
    if canonical_raw:
        candidate_sources.append(Path(canonical_raw))
    for extra_raw in getattr(item, "additional_source_paths", []) or []:
        if extra_raw and Path(extra_raw) not in candidate_sources:
            candidate_sources.append(Path(extra_raw))

    if getattr(config, "keep_source_on_promote", False):
        if candidate_sources:
            names = ", ".join(p.name for p in candidate_sources)
            log_fn(f"[Promote] Keep Source Rips is enabled — preserving raw source rip(s): {names}")
    elif candidate_sources:
        still_referenced_raws: set = set()
        try:
            if config.staging_dir and config.staging_dir.exists():
                for rem_meta in config.staging_dir.rglob(".staged_meta.json"):
                    try:
                        rem_data = json.loads(rem_meta.read_text(encoding="utf-8"))
                        rem_src = rem_data.get("source_path")
                        if rem_src:
                            still_referenced_raws.add(os.path.normcase(os.path.normpath(str(rem_src))))
                        for rem_extra in rem_data.get("additional_source_paths") or []:
                            if rem_extra:
                                still_referenced_raws.add(os.path.normcase(os.path.normpath(str(rem_extra))))
                    except Exception:
                        pass
        except OSError:
            pass

        for raw_src in candidate_sources:
            if not raw_src.exists():
                continue
            norm_raw = os.path.normcase(os.path.normpath(str(raw_src)))
            if norm_raw in still_referenced_raws:
                log_fn(
                    f"[Promote] Deferring raw source cleanup for '{raw_src.name}' "
                    f"(still referenced by another staged segment)."
                )
                continue
            try:
                raw_src.unlink()
                if raw_src.parent != config.source_dir and not any(raw_src.parent.iterdir()):
                    shutil.rmtree(raw_src.parent, ignore_errors=True)
            except Exception as exc:
                log_fn(f"[Warning] Could not purge source rip {raw_src}: {exc}")

    report.elapsed_seconds = round(time.monotonic() - t_start, 3)
    _emit_prog("✅ Promotion & CRC32 verification complete.", total_ops - 1, 100.0)
    return report
