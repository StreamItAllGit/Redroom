# @module: redroom.core.quarantine_store
# @purpose: Canonical schemaVersion=2 data/quarantine/quarantine.manifest.json soft-delete and corrupt-artifact ledger.
# @depends-on: contextlib, datetime, json, os, pathlib, shutil, threading, typing, uuid, foundation_core.locks, redroom.core.hashing
# @exports: QUARANTINE_SCHEMA_URI, QUARANTINE_MANIFEST_FILENAME, QuarantineStoreV2

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from foundation_core.locks import utc_iso_ms
from redroom.core.hashing import compute_sha256_hex

QUARANTINE_SCHEMA_URI = "https://schemas.local/manifest.v2.json"
QUARANTINE_MANIFEST_FILENAME = "quarantine.manifest.json"
_KNOWN_MANIFEST_KEYS = {
    "$schema",
    "schemaVersion",
    "manifestType",
    "appId",
    "version",
    "updatedAtUtc",
    "entries",
}


class QuarantineStoreV2:
    """Thread-safe schemaVersion=2 quarantine manifest and soft-delete ledger under `data/quarantine/`."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        app_id: str = "redroom",
        version: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.quarantine_dir = self.data_dir / "quarantine"
        self.manifest_path = self.quarantine_dir / QUARANTINE_MANIFEST_FILENAME
        self.app_id = (app_id or "redroom").strip()
        if version:
            self.version = version.strip()
        else:
            from redroom import __version__

            self.version = __version__
        self._lock = threading.RLock()

    def _default_manifest(self) -> dict[str, Any]:
        return {
            "$schema": QUARANTINE_SCHEMA_URI,
            "schemaVersion": 2,
            "manifestType": "quarantine-ledger",
            "appId": self.app_id,
            "version": self.version,
            "updatedAtUtc": utc_iso_ms(),
            "entries": [],
        }

    @staticmethod
    def _normalize_entry(raw: Mapping[str, Any]) -> dict[str, Any]:
        now_utc = utc_iso_ms()
        q_path = str(raw.get("quarantinePath") or raw.get("quarantined_file_path") or "").strip()
        q_name = str(
            raw.get("quarantinedFileName") or (Path(q_path).name if q_path else "")
        ).strip()
        orig = str(raw.get("originalFilePath") or raw.get("orig_path") or "").strip()
        entry: dict[str, Any] = {
            "id": str(raw.get("id") or uuid.uuid4()),
            "originalFilePath": orig,
            "quarantinedFileName": q_name,
            "quarantinePath": q_path,
            "quarantineStorageMode": str(
                raw.get("quarantineStorageMode") or "app-local-fallback"
            ).strip() or "app-local-fallback",
            "reason": str(raw.get("reason") or "corrupt-or-quarantined").strip(),
            "isQuarantined": bool(raw.get("isQuarantined", True)),
            "fileSizeBytes": int(raw.get("fileSizeBytes") or 0),
            "sha256Hex": str(raw.get("sha256Hex") or "").strip().lower(),
            "createdAtUtc": str(raw.get("createdAtUtc") or raw.get("deletedAtUtc") or now_utc),
            "updatedAtUtc": str(raw.get("updatedAtUtc") or now_utc),
        }
        for k, v in raw.items():
            if k not in entry and k not in {"quarantined_file_path", "orig_path", "deletedAtUtc"}:
                entry[str(k)] = v
        return entry

    def load_manifest(self) -> dict[str, Any]:
        """Loads `quarantine.manifest.json`, recovering from `.bak` or initializing defaults if absent."""
        with self._lock:
            self.quarantine_dir.mkdir(parents=True, exist_ok=True)
            bak = self.manifest_path.with_name(f"{self.manifest_path.name}.bak")
            loaded: dict[str, Any] | None = None
            for cand in (self.manifest_path, bak):
                if not cand.exists():
                    continue
                try:
                    raw = json.loads(cand.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        loaded = raw
                        if cand == bak:
                            shutil.copy2(bak, self.manifest_path)
                        break
                except (OSError, json.JSONDecodeError, ValueError):
                    if cand == self.manifest_path:
                        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                        corrupt_dst = self.quarantine_dir / f"quarantine.manifest.corrupt_{stamp}.json"
                        with suppress(OSError):
                            shutil.move(str(cand), str(corrupt_dst))

            if loaded is None:
                return self._default_manifest()

            manifest = self._default_manifest()
            for k, v in loaded.items():
                if k not in _KNOWN_MANIFEST_KEYS:
                    manifest[str(k)] = v
            manifest["updatedAtUtc"] = str(loaded.get("updatedAtUtc") or manifest["updatedAtUtc"])
            raw_entries = loaded.get("entries")
            if isinstance(raw_entries, list):
                manifest["entries"] = [
                    self._normalize_entry(item) for item in raw_entries if isinstance(item, Mapping)
                ]
            return manifest

    def save_manifest(self, manifest: Mapping[str, Any]) -> Path:
        """Atomically writes `quarantine.manifest.json` using `.tmp -> fsync -> .bak -> os.replace`."""
        with self._lock:
            self.quarantine_dir.mkdir(parents=True, exist_ok=True)
            out = dict(manifest)
            out["$schema"] = QUARANTINE_SCHEMA_URI
            out["schemaVersion"] = 2
            out["manifestType"] = "quarantine-ledger"
            out["appId"] = self.app_id
            out["version"] = self.version
            out["updatedAtUtc"] = utc_iso_ms()
            if not isinstance(out.get("entries"), list):
                out["entries"] = []

            serialized = json.dumps(out, indent=2, ensure_ascii=False) + "\n"
            tmp = self.manifest_path.with_name(
                f"{self.manifest_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            bak = self.manifest_path.with_name(f"{self.manifest_path.name}.bak")
            try:
                with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                    fh.write(serialized)
                    fh.flush()
                    os.fsync(fh.fileno())
                if self.manifest_path.exists():
                    with suppress(OSError):
                        shutil.copy2(self.manifest_path, bak)
                os.replace(tmp, self.manifest_path)
            finally:
                tmp.unlink(missing_ok=True)
            return self.manifest_path

    def _unique_quarantine_target(self, target_name: str) -> Path:
        candidate = self.quarantine_dir / target_name
        if not candidate.exists():
            return candidate
        stem = Path(target_name).stem
        suffix = Path(target_name).suffix
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        idx = 1
        while True:
            cand = self.quarantine_dir / f"{stem}_{stamp}_{idx:02d}{suffix}"
            if not cand.exists():
                return cand
            idx += 1

    def register_quarantined_file(
        self,
        original_path: str | Path,
        quarantine_path: str | Path,
        reason: str,
        *,
        storage_mode: str = "app-local-fallback",
    ) -> dict[str, Any]:
        """Records an already-quarantined file in `quarantine.manifest.json`."""
        q_path = Path(quarantine_path).resolve()
        orig_path = Path(original_path)
        sha_hex = ""
        size_bytes = 0
        if q_path.exists() and q_path.is_file():
            with suppress(OSError):
                sha_hex, size_bytes = compute_sha256_hex(q_path)
        now_utc = utc_iso_ms()
        entry: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "originalFilePath": str(orig_path),
            "quarantinedFileName": q_path.name,
            "quarantinePath": str(q_path),
            "quarantineStorageMode": storage_mode,
            "reason": reason,
            "isQuarantined": True,
            "fileSizeBytes": int(size_bytes),
            "sha256Hex": sha_hex,
            "createdAtUtc": now_utc,
            "updatedAtUtc": now_utc,
        }
        with self._lock:
            manifest = self.load_manifest()
            entries: list[dict[str, Any]] = list(manifest.get("entries") or [])
            entries.append(entry)
            manifest["entries"] = entries
            self.save_manifest(manifest)
        return entry

    def quarantine_file(
        self,
        source_path: str | Path,
        reason: str,
        *,
        target_name: str | None = None,
        storage_mode: str = "app-local-fallback",
        copy_instead_of_move: bool = False,
    ) -> dict[str, Any]:
        """Moves (or copies) `source_path` into `data/quarantine/` and records it in `quarantine.manifest.json`."""
        src = Path(source_path).resolve()
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(f"Quarantine source file does not exist: {src}")
        with self._lock:
            self.quarantine_dir.mkdir(parents=True, exist_ok=True)
            dest = self._unique_quarantine_target((target_name or src.name).strip() or src.name)
            if copy_instead_of_move:
                shutil.copy2(str(src), str(dest))
            else:
                shutil.move(str(src), str(dest))
            return self.register_quarantined_file(src, dest, reason, storage_mode=storage_mode)

    def list_entries(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        """Lists quarantine manifest entries (optionally only active `isQuarantined=True` entries)."""
        manifest = self.load_manifest()
        entries = list(manifest.get("entries") or [])
        if active_only:
            return [e for e in entries if bool(e.get("isQuarantined", True))]
        return entries

    def restore_entry(self, entry_id: str, *, overwrite: bool = False) -> dict[str, Any]:
        """Restores a quarantined file back to `originalFilePath` and marks `isQuarantined=False`."""
        with self._lock:
            manifest = self.load_manifest()
            entries: list[dict[str, Any]] = list(manifest.get("entries") or [])
            target_entry = next((e for e in entries if e.get("id") == entry_id), None)
            if target_entry is None:
                raise KeyError(f"Quarantine entry not found: {entry_id}")
            q_path = Path(str(target_entry.get("quarantinePath") or ""))
            orig_path = Path(str(target_entry.get("originalFilePath") or ""))
            if not q_path.exists():
                raise FileNotFoundError(f"Quarantined file missing: {q_path}")
            if orig_path.exists() and not overwrite:
                raise FileExistsError(f"Original path already exists: {orig_path}")
            orig_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(q_path), str(orig_path))
            target_entry["isQuarantined"] = False
            target_entry["updatedAtUtc"] = utc_iso_ms()
            manifest["entries"] = entries
            self.save_manifest(manifest)
            return dict(target_entry)

    def purge_entry(self, entry_id: str) -> bool:
        """Permanently deletes a quarantined file and removes its entry from the manifest."""
        with self._lock:
            manifest = self.load_manifest()
            entries: list[dict[str, Any]] = list(manifest.get("entries") or [])
            kept: list[dict[str, Any]] = []
            removed = False
            for entry in entries:
                if entry.get("id") == entry_id:
                    q_path = Path(str(entry.get("quarantinePath") or ""))
                    with suppress(OSError):
                        q_path.unlink(missing_ok=True)
                    removed = True
                else:
                    kept.append(entry)
            if removed:
                manifest["entries"] = kept
                self.save_manifest(manifest)
            return removed
