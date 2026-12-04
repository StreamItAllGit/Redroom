# @module: redroom.features.integrity.ledger
# @purpose: Thread-safe JSON CRC32 integrity ledger, sidecar bridge, and on-demand verification.
# @depends-on: contextlib, json, os, threading, datetime, pathlib, redroom.core.coexistence, redroom.core.config
# @exports: IntegrityLedger
"""Thread-safe JSON integrity ledger storing verified CRC32 checksums and performing on-demand checks."""

import contextlib
import json
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from redroom.core.coexistence import try_read_mkv_hash_sidecar, write_mkv_hash_sidecar
from redroom.core.config import RedroomConfig
from redroom.features.integrity.checks import compute_file_crc32, validate_media_file_header
from redroom.features.integrity.models import PromotionReport, VerifiedFileRecord


def _verify_sibling_srts(
    mkv_path: Path,
    prev_sidecars: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Validates sibling `.srt` sidecars alongside `mkv_path` and checks stored CRC32 values."""
    sidecar_results: dict[str, dict[str, Any]] = {}
    sidecar_mismatches: list[str] = []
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
    return sidecar_results, sidecar_mismatches


class IntegrityLedger:
    """Thread-safe JSON ledger storing verified CRC32 checksums for promoted library items in `cache_dir`."""

    _lock = threading.Lock()
    _mem_cache: ClassVar[dict[str, tuple[int, int, dict[str, dict[str, Any]]]]] = {}

    def __init__(self, config: RedroomConfig):
        self.config = config

    @classmethod
    def clear_cache(cls) -> None:
        """Clears the in-memory parsed ledger cache."""
        with cls._lock:
            cls._mem_cache.clear()

    @property
    def ledger_path(self) -> Path:
        """Returns the path to `promoted_integrity.json`, ensuring its parent directory exists."""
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

    def _read_raw_locked(self) -> dict[str, dict[str, Any]]:
        p = self.ledger_path
        if not p.exists():
            return {}
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return {str(k): dict(v) for k, v in loaded.items() if isinstance(v, dict)} if isinstance(loaded, dict) else {}

    def load_all(self) -> dict[str, dict[str, Any]]:
        """Loads all integrity ledger records, serving from an mtime/size-keyed memory cache when unchanged."""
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
                parsed: dict[str, dict[str, Any]] = (
                    {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
                )
                self._mem_cache[norm_p] = (sig[0], sig[1], parsed)
                return {k: dict(v) for k, v in parsed.items()}
            except (OSError, json.JSONDecodeError):
                self._mem_cache.pop(norm_p, None)
                return {}

    def _save_all_locked(self, data: dict[str, dict[str, Any]]) -> None:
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

    def get_record(self, mkv_path: Path) -> dict[str, Any] | None:
        """Returns the ledger record for `mkv_path`, bridging valid `.mkv.hash` sidecars when missing."""
        data = self.load_all()
        key = self._norm_key(mkv_path)
        rec = data.get(key)
        if rec and rec.get("crc32"):
            return rec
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
                with self._lock, contextlib.suppress(OSError):
                    loaded = self._read_raw_locked()
                    loaded[key] = bridged
                    self._save_all_locked(loaded)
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
        """Persists verified MKV and sidecar records from `report` and writes `.hash` sidecars."""
        by_dir: dict[Path, list[VerifiedFileRecord]] = {}
        for rec in report.files:
            by_dir.setdefault(rec.target_path.parent, []).append(rec)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            data = self._read_raw_locked()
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
            with contextlib.suppress(OSError):
                self._save_all_locked(data)

    def verify_promoted_mkv_on_demand(
        self,
        mkv_path: Path,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> dict[str, Any]:
        """Verifies a promoted MKV and its sibling `.srt` sidecars against the ledger or records a baseline."""
        ok_hdr, hdr_msg = validate_media_file_header(mkv_path)
        if not ok_hdr:
            return {"ok": False, "status": "corrupt", "error": f"Header check failed: {hdr_msg}"}

        def _prog(done_b: int, tot_b: int, mbps: float) -> None:
            if progress_callback:
                pct = (done_b / max(tot_b, 1)) * 100.0
                progress_callback(f"🛡️ Verifying CRC32 {mkv_path.name}: {pct:.0f}% • {mbps:.1f} MB/s", pct)

        crc_hex, sz_b = compute_file_crc32(mkv_path, progress_callback=_prog)
        existing = self.get_record(mkv_path)
        prev_sidecars = (existing or {}).get("sidecars") or {}
        sidecar_results, sidecar_mismatches = _verify_sibling_srts(mkv_path, prev_sidecars)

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

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            data = self._read_raw_locked()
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
            with contextlib.suppress(OSError):
                self._save_all_locked(data)

        return {
            "ok": True,
            "status": "verified" if (existing and existing.get("crc32")) else "baseline_recorded",
            "crc32": crc_hex,
            "size_bytes": sz_b,
            "verified_at": now_str,
            "sidecars": sidecar_results,
        }
