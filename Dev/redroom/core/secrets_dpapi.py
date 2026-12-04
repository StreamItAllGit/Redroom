# @module: redroom.core.secrets_dpapi
# @purpose: Pure-stdlib Windows DPAPI CurrentUser encrypted secrets store (data/secrets.dpapi).
# @depends-on: contextlib, ctypes, datetime, json, logging, os, pathlib, shutil, threading, typing
# @exports: DPAPI_ENTROPY, SECRET_KEY_ALIASES, DpapiDecryptError, DpapiSecretsStore, mask_secret_hint

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DPAPI_ENTROPY: bytes = b"Foundation.Core.DpapiSecretStore.v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

SECRET_KEY_ALIASES: dict[str, str] = {
    "tmdbapikey": "tmdbApiKey",
    "tmdb_api_key": "tmdbApiKey",
    "opensubtitlesapikey": "openSubtitlesApiKey",
    "open_subtitles_api_key": "openSubtitlesApiKey",
    "geminiapikey": "geminiApiKey",
    "gemini_api_key": "geminiApiKey",
    "google_api_key": "geminiApiKey",
    "adminpinhash": "adminPinHash",
    "admin_pin_hash": "adminPinHash",
    "apitoken": "apiToken",
    "api_token": "apiToken",
    "discordwebhookurl": "discordWebhookUrl",
    "discord_webhook_url": "discordWebhookUrl",
}

_NON_SECRET_BOOL_OR_HINT_KEYS: frozenset[str] = frozenset(
    {
        "hastmdbapikey",
        "hasopensubtitlesapikey",
        "hasgeminiapikey",
        "hasadminpin",
        "hasapitoken",
        "maskedkeyhint",
        "maskedhints",
        "cleargeminiapikey",
        "clear_gemini_api_key",
        "secretvaultpath",
        "secret_vault_path",
    }
)


class DpapiDecryptError(RuntimeError):
    """Raised when DPAPI unprotect fails (wrong user account, machine mismatch, or corrupt ciphertext)."""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _canonical_secret_key(key: str) -> str:
    raw = (key or "").strip()
    compact = raw.replace("-", "").replace("_", "").lower()
    if raw.lower() in SECRET_KEY_ALIASES:
        return SECRET_KEY_ALIASES[raw.lower()]
    if compact in SECRET_KEY_ALIASES:
        return SECRET_KEY_ALIASES[compact]
    return raw


def _is_secret_key(key: str) -> bool:
    low = (key or "").strip().lower()
    compact = low.replace("-", "").replace("_", "")
    if low in _NON_SECRET_BOOL_OR_HINT_KEYS or compact in _NON_SECRET_BOOL_OR_HINT_KEYS:
        return False
    if low in SECRET_KEY_ALIASES or compact in SECRET_KEY_ALIASES:
        return True
    return compact.endswith(("apikey", "pinhash", "apitoken", "webhookurl"))


def mask_secret_hint(value: str | None) -> str:
    """Returns a non-sensitive masked display hint (e.g. 'AIza••••9xKp') or empty string."""
    clean = (value or "").strip()
    if not clean:
        return ""
    if len(clean) >= 12:
        return f"{clean[:4]}••••{clean[-4:]}"
    return "••••"


def extract_secrets_from_mapping(payload: Mapping[str, Any]) -> dict[str, str]:
    """Extracts non-empty recognized secret entries mapped to canonical camelCase keys."""
    extracted: dict[str, str] = {}
    for k, v in payload.items():
        key_str = str(k)
        if not _is_secret_key(key_str) or not isinstance(v, str):
            continue
        clean_val = v.strip()
        if clean_val:
            extracted[_canonical_secret_key(key_str)] = clean_val
    return extracted


def scrub_plaintext_secrets(
    payload: Mapping[str, Any],
    *,
    remove_keys: bool = True,
    redaction: str = "[REDACTED]",
) -> dict[str, Any]:
    """Recursively strips or redacts plaintext secret keys from dicts/lists before disk save or export."""

    def _scrub_val(val: Any) -> Any:
        if isinstance(val, Mapping):
            out: dict[str, Any] = {}
            for k, item in val.items():
                ks = str(k)
                if _is_secret_key(ks):
                    if not remove_keys and isinstance(item, str) and item.strip():
                        out[ks] = redaction
                    continue
                out[ks] = _scrub_val(item)
            return out
        if isinstance(val, list):
            return [_scrub_val(elem) for elem in val]
        return val

    result = _scrub_val(payload)
    return dict(result) if isinstance(result, Mapping) else {}


def _make_blob(data: bytes) -> tuple[_DataBlob, Any]:
    if not data:
        return _DataBlob(0, ctypes.POINTER(ctypes.c_ubyte)()), None
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    return _DataBlob(len(data), ptr), buf


def _win32_crypt_funcs() -> tuple[Any, Any, Any]:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_ptr = ctypes.POINTER(_DataBlob)
    crypt32.CryptProtectData.argtypes = [
        blob_ptr,
        ctypes.c_wchar_p,
        blob_ptr,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        blob_ptr,
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int
    crypt32.CryptUnprotectData.argtypes = [
        blob_ptr,
        ctypes.POINTER(ctypes.c_wchar_p),
        blob_ptr,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        blob_ptr,
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32, DPAPI_ENTROPY


def protect_dpapi_bytes(plain_bytes: bytes) -> bytes:
    """Encrypts bytes under Windows DPAPI CurrentUser scope with Foundation-compatible entropy."""
    if os.name != "nt":
        return bytes(plain_bytes)
    crypt32, kernel32, entropy = _win32_crypt_funcs()
    in_blob, in_buf = _make_blob(plain_bytes)
    ent_blob, ent_buf = _make_blob(entropy)
    out_blob = _DataBlob()
    _ = (in_buf, ent_buf)
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(err, f"DPAPI CryptProtectData failed (WinError {err}).")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def unprotect_dpapi_bytes(cipher_bytes: bytes) -> bytes:
    """Decrypts DPAPI CurrentUser bytes using Foundation-compatible entropy; raises DpapiDecryptError on failure."""
    if os.name != "nt":
        return bytes(cipher_bytes)
    crypt32, kernel32, entropy = _win32_crypt_funcs()
    in_blob, in_buf = _make_blob(cipher_bytes)
    ent_blob, ent_buf = _make_blob(entropy)
    out_blob = _DataBlob()
    _ = (in_buf, ent_buf)
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise DpapiDecryptError(f"DPAPI CryptUnprotectData failed (WinError {err}).")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


class DpapiSecretsStore:
    """Manages `<dataDir>/secrets.dpapi` encrypted UTF-8 JSON secret storage wire-compatible with Foundation.Core."""

    def __init__(self, data_dir: str | Path, file_name: str = "secrets.dpapi") -> None:
        raw_dir = str(data_dir or "").strip()
        raw_file = str(file_name or "").strip()
        if not raw_dir or not raw_file:
            raise ValueError("data_dir and file_name must be non-empty.")
        self.data_dir = Path(raw_dir).resolve()
        self.secrets_file_path = self.data_dir / raw_file
        self.quarantine_dir = self.data_dir / "quarantine"
        self._sync = threading.RLock()
        self.last_warning: str | None = None
        self.last_quarantined_path: Path | None = None

    def _quarantine_corrupt_vault(self, reason: str) -> Path | None:
        if not self.secrets_file_path.exists():
            return None
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        dest = self.quarantine_dir / f"secrets.corrupt_{stamp}.dpapi"
        if dest.exists():
            dest = self.quarantine_dir / f"secrets.corrupt_{stamp}_{int((time.time() % 1) * 1000):03d}.dpapi"
        try:
            shutil.move(str(self.secrets_file_path), str(dest))
        except OSError as exc:
            msg = f"Failed to quarantine unreadable DPAPI secrets file '{self.secrets_file_path}': {exc}"
            self.last_warning = msg
            logger.warning(msg)
            return None
        self.last_quarantined_path = dest
        self.last_warning = (
            f"Quarantined unreadable DPAPI secrets file to '{dest.name}' ({reason}); initialized empty secret store."
        )
        logger.warning(self.last_warning)
        with suppress(Exception):
            from redroom.core.quarantine_store import QuarantineStoreV2

            QuarantineStoreV2(self.data_dir).register_quarantined_file(
                self.secrets_file_path, dest, reason=reason, storage_mode="app-local-fallback"
            )
        return dest

    def _load_dict_unlocked(self) -> dict[str, str]:
        if not self.secrets_file_path.exists():
            return {}
        try:
            cipher = self.secrets_file_path.read_bytes()
        except OSError as exc:
            self.last_warning = f"Could not read secrets vault '{self.secrets_file_path}': {exc}"
            logger.warning(self.last_warning)
            return {}
        if not cipher:
            return {}
        try:
            plain = unprotect_dpapi_bytes(cipher)
            parsed = json.loads(plain.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("DPAPI secret payload must be a JSON object.")
            return {str(k).strip(): str(v) for k, v in parsed.items() if str(k).strip() and v is not None}
        except (DpapiDecryptError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self._quarantine_corrupt_vault(f"DPAPI decrypt/decode failed: {exc}")
            return {}

    def _save_dict_unlocked(self, secrets_map: Mapping[str, str]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        clean_map = {str(k).strip(): str(v) for k, v in secrets_map.items() if str(k).strip() and str(v).strip()}
        plain = json.dumps(clean_map, ensure_ascii=False).encode("utf-8")
        cipher = protect_dpapi_bytes(plain)
        tmp = self.secrets_file_path.with_name(f"{self.secrets_file_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("wb") as fh:
                fh.write(cipher)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.secrets_file_path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _find_key_ci(secrets_map: Mapping[str, str], key: str) -> str | None:
        canon = _canonical_secret_key(key)
        for existing_k in secrets_map:
            if existing_k.lower() == key.strip().lower() or existing_k.lower() == canon.lower():
                return existing_k
        return None

    def load_all(self) -> dict[str, str]:
        """Loads all decrypted secrets from `<dataDir>/secrets.dpapi` (quarantining corrupt blobs safely)."""
        with self._sync:
            return dict(self._load_dict_unlocked())

    def get_secret(self, key: str) -> str | None:
        """Gets a secret value case-insensitively by canonical key or alias, or None if unset."""
        clean_k = (key or "").strip()
        if not clean_k:
            return None
        with self._sync:
            secrets_map = self._load_dict_unlocked()
            matched = self._find_key_ci(secrets_map, clean_k)
            return secrets_map.get(matched) if matched is not None else None

    def set_secret(self, key: str, secret_value: str | None) -> None:
        """Sets or removes a secret entry atomically in `<dataDir>/secrets.dpapi`."""
        clean_k = _canonical_secret_key(key)
        if not clean_k:
            raise ValueError("Secret key must be non-empty.")
        with self._sync:
            secrets_map = self._load_dict_unlocked()
            matched = self._find_key_ci(secrets_map, clean_k)
            if secret_value is None or not str(secret_value).strip():
                if matched is not None:
                    secrets_map.pop(matched, None)
            else:
                if matched is not None and matched != clean_k:
                    secrets_map.pop(matched, None)
                secrets_map[clean_k] = str(secret_value).strip()
            self._save_dict_unlocked(secrets_map)

    def remove_secret(self, key: str) -> bool:
        """Removes a secret key if present and persists atomically."""
        clean_k = (key or "").strip()
        if not clean_k:
            return False
        with self._sync:
            secrets_map = self._load_dict_unlocked()
            matched = self._find_key_ci(secrets_map, clean_k)
            if matched is None:
                return False
            secrets_map.pop(matched, None)
            self._save_dict_unlocked(secrets_map)
            return True

    def get_secret_keys(self) -> list[str]:
        """Lists stored secret key names."""
        with self._sync:
            return list(self._load_dict_unlocked().keys())

    def get_secret_status(self) -> dict[str, Any]:
        """Returns non-sensitive secret presence booleans and masked hints (never raw secret plaintext)."""
        with self._sync:
            secrets_map = self._load_dict_unlocked() if self.secrets_file_path.exists() else {}

            def _val(canon_key: str) -> str:
                matched = self._find_key_ci(secrets_map, canon_key)
                return secrets_map.get(matched, "") if matched else ""

            tmdb = _val("tmdbApiKey")
            opensub = _val("openSubtitlesApiKey")
            gemini = _val("geminiApiKey")
            pin_hash = _val("adminPinHash")
            api_tok = _val("apiToken")
            return {
                "hasTmdbApiKey": bool(tmdb),
                "hasOpenSubtitlesApiKey": bool(opensub),
                "hasGeminiApiKey": bool(gemini),
                "hasAdminPin": bool(pin_hash),
                "hasApiToken": bool(api_tok),
                "maskedKeyHint": {
                    "tmdbApiKey": mask_secret_hint(tmdb),
                    "openSubtitlesApiKey": mask_secret_hint(opensub),
                    "geminiApiKey": mask_secret_hint(gemini),
                    "adminPinHash": "••••" if pin_hash else "",
                    "apiToken": "••••" if api_tok else "",
                },
                "quarantinedSecretsPath": str(self.last_quarantined_path) if self.last_quarantined_path else None,
                "lastWarning": self.last_warning,
            }
