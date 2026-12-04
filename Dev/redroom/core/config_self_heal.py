# @module: redroom.core.config_self_heal
# @purpose: Config persistence, v2/DPAPI sync, unittest save guard, and temp-path self-healing.
# @depends-on: json, os, pathlib, sys, tempfile, foundation_core.sandbox_seam, secrets_dpapi, settings_v2
# @exports: is_ephemeral_unittest_temp_path, resolve_safe_save_target, heal_polluted_temp_paths_if_needed
"""Config persistence, unittest save guard, and ephemeral temp-path self-healing for Redroom."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from foundation_core.sandbox_seam import resolve_sandbox_environment
from redroom.core.secrets_dpapi import DpapiSecretsStore
from redroom.core.settings_v2 import SettingsStoreV2


def is_ephemeral_unittest_temp_path(p: Path | None) -> bool:
    """Returns True if `p` points inside the OS temp directory under an ephemeral unittest/pytest folder."""
    if p is None:
        return False
    raw = str(p).strip()
    if not raw:
        return False
    norm_p = os.path.normcase(os.path.normpath(raw))
    tmp_root = os.path.normcase(os.path.normpath(tempfile.gettempdir()))
    if norm_p.startswith(tmp_root + os.sep):
        rel = norm_p[len(tmp_root) + 1 :]
        first_seg = rel.split(os.sep, 1)[0]
        if first_seg.startswith(("tmp", "pytest", "redroom_unittest")):
            return True
    return False


def _is_test_runner_active() -> bool:
    return "unittest" in sys.modules or "pytest" in sys.modules or "_pytest" in sys.modules


def resolve_safe_save_target(config: Any, custom_path: Path | None = None) -> Path:
    """Resolves the target config JSON path, guarding host user-profile config paths during unit tests."""
    json_path = Path(custom_path or config.config_file)
    if custom_path is None and getattr(config, "data_dir", None) is None and _is_test_runner_active():
        with contextlib.suppress(OSError):
            resolved_target = os.path.normcase(str(json_path.resolve()))
            guarded = [(Path.home() / ".mkv-episode-matcher" / "config.json").resolve()]
            local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
            if local_app:
                guarded.append((Path(local_app) / "Redroom" / "data" / "config.json").resolve())
            if any(resolved_target == os.path.normcase(str(g)) for g in guarded):
                fallback_dir = Path(tempfile.gettempdir()) / "redroom_unittest_logs"
                fallback_dir.mkdir(parents=True, exist_ok=True)
                return fallback_dir / "unittest_config.json"
    return json_path


def heal_polluted_temp_paths_if_needed(
    config: Any,
    json_path: Path,
    eff_data_dir: Path | None,
    default_scratch_fn: Callable[[], Path],
    default_cache_fn: Callable[[], Path],
    default_log_dir: Path,
) -> bool:
    """Repairs `scratch_dir`, `cache_dir`, and `log_dir` if polluted with `Temp\\tmp*` unittest paths."""
    if getattr(config, "isolated_test", False) or eff_data_dir is not None or _is_test_runner_active():
        return False
    healed = False
    if is_ephemeral_unittest_temp_path(getattr(config, "scratch_dir", None)):
        config.scratch_dir = default_scratch_fn()
        healed = True
    if is_ephemeral_unittest_temp_path(getattr(config, "cache_dir", None)):
        config.cache_dir = default_cache_fn()
        healed = True
    if is_ephemeral_unittest_temp_path(getattr(config, "log_dir", None)):
        config.log_dir = default_log_dir
        config._log_dir_explicit = False
        healed = True
    if healed and json_path.exists():
        save_config_json(config, custom_path=json_path)
    return healed


def _sync_dpapi_secrets(config: Any, secrets_store: DpapiSecretsStore) -> None:
    if getattr(config, "_clear_gemini_key_pending", False):
        secrets_store.remove_secret("geminiApiKey")
        config._clear_gemini_key_pending = False
    elif str(getattr(config, "gemini_api_key", "") or "").strip():
        secrets_store.set_secret("geminiApiKey", str(config.gemini_api_key).strip())

    if getattr(config, "_clear_admin_pin_pending", False):
        secrets_store.remove_secret("adminPinHash")
        config._clear_admin_pin_pending = False
    elif str(getattr(config, "admin_pin_hash", "") or "").strip():
        secrets_store.set_secret("adminPinHash", str(config.admin_pin_hash).strip())

    for attr, sec_k in (
        ("tmdb_api_key", "tmdbApiKey"),
        ("open_subtitles_api_key", "openSubtitlesApiKey"),
        ("api_token", "apiToken"),
    ):
        val = str(getattr(config, attr, "") or "").strip()
        if val:
            secrets_store.set_secret(sec_k, val)


def save_config_json(config: Any, custom_path: Path | None = None) -> bool:
    """Atomically persists Redroom v2 granular settings (`data/config/settings*.json`) and DPAPI secrets."""
    json_path = resolve_safe_save_target(config, custom_path=custom_path)
    if getattr(config, "data_dir", None) is not None or resolve_sandbox_environment().is_sandbox_active:
        extra_roots: list[Path] = []
        if getattr(config, "_log_dir_explicit", False) and getattr(config, "log_dir", None) is not None:
            extra_roots.append(Path(config.log_dir))
        if custom_path is not None:
            extra_roots.append(json_path.parent)
        config.validate_data_containment(extra_allowed_roots=extra_roots)
    try:
        if getattr(config, "data_dir", None) is not None:
            store_dir = Path(config.data_dir)
        elif json_path.parent.name.lower() == "config":
            store_dir = json_path.parent.parent
        else:
            store_dir = json_path.parent
        store_dir.mkdir(parents=True, exist_ok=True)

        secrets_store = DpapiSecretsStore(store_dir)
        _sync_dpapi_secrets(config, secrets_store)
        SettingsStoreV2(store_dir, secrets_store=secrets_store).save_from_config(config, create_snapshot=True)

        # Keep legacy config.json updated when explicitly targeted or already present for backward compatibility
        should_write_legacy_cfg = json_path.name.lower() == "config.json" and (
            custom_path is not None or json_path.exists() or _is_test_runner_active()
        )
        if should_write_legacy_cfg:
            json_path.parent.mkdir(parents=True, exist_ok=True)
            existing: dict[str, Any] = {}
            if json_path.exists():
                try:
                    loaded = json.loads(json_path.read_text(encoding="utf-8-sig"))
                    if isinstance(loaded, dict):
                        existing = loaded
                except (json.JSONDecodeError, OSError):
                    existing = {}
            if getattr(config, "_extra", None):
                for ek, ev in dict(config._extra).items():
                    existing.setdefault(str(ek), ev)
            existing.update(
                {
                    "source_dir": str(config.source_dir),
                    "processed_dir": str(config.processed_dir),
                    "media_libraries": [str(p) for p in (config.media_libraries or []) if str(p).strip()],
                    "staging_dir": str(config.staging_dir),
                    "scratch_dir": str(config.scratch_dir),
                    "cache_dir": str(config.cache_dir),
                    "log_dir": str(config.log_dir),
                    "auto_promote_default": bool(config.auto_promote_default),
                    "auto_watcher_default": bool(config.auto_watcher_default),
                    "redroom_confidence_threshold": float(config.confidence_threshold),
                    "stall_timeout_seconds": float(config.stall_timeout_seconds),
                    "file_stability_seconds": int(config.file_stability_seconds),
                    "log_retention_days": int(config.log_retention_days),
                    "asr_full_transcribe_max_seconds": config.asr_full_transcribe_max_seconds,
                    "process_priority_name": str(config.process_priority_name),
                    "subtitle_mode": str(config.subtitle_mode),
                    "ai_escalation_mode": str(config.ai_escalation_mode),
                    "enable_tier4_auto": bool(config.enable_tier4_auto),
                    "deep_scan": bool(config.deep_scan),
                    "enable_asr_fallback": bool(config.enable_asr_fallback),
                    "enable_auto_split": bool(config.enable_auto_split),
                    "multipart_handling_mode": str(getattr(config, "multipart_handling_mode", "merge") or "merge"),
                    "auto_stitch_parts": bool(getattr(config, "auto_stitch_parts", True)),
                    "subtitle_delivery_mode": str(getattr(config, "subtitle_delivery_mode", "both") or "both"),
                    "inject_srt_into_mkv": bool(getattr(config, "inject_srt_into_mkv", True)),
                    "tv_episode_ordering_source": str(
                        getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"
                    ),
                    "keep_source_on_promote": bool(config.keep_source_on_promote),
                    "verify_promotions": bool(config.verify_promotions),
                    "write_hash_sidecars_on_promote": bool(config.write_hash_sidecars_on_promote),
                    "auto_align_with_sister_apps": bool(config.auto_align_with_sister_apps),
                    "hide_console_window": bool(config.hide_console_window),
                    "movie_runtime_tolerance_pct": float(config.movie_runtime_tolerance_pct),
                    "tv_runtime_tolerance_pct": float(config.tv_runtime_tolerance_pct),
                    "antigravity_cli_path": str(config.antigravity_cli_path or ""),
                    "ai_local_openai_url": str(config.ai_local_openai_url or ""),
                    "ai_local_model_name": str(config.ai_local_model_name or ""),
                    "ai_litert_model_path": str(config.ai_litert_model_path or ""),
                    "web_host": str(config.web_host or "0.0.0.0"),
                    "web_port": int(config.web_port or 5180),
                    "trust_localhost": bool(config.trust_localhost),
                    "trust_tailscale_headers": bool(config.trust_tailscale_headers),
                    "ui_density": str(config.ui_density or "compact"),
                    "forensic_tool_paths": {
                        k: v for k, v in (config.forensic_tool_paths or {}).items() if k != "python" and v
                    },
                }
            )
            if "gemini_api_key" in existing and not str(getattr(config, "gemini_api_key", "") or "").strip():
                existing.pop("gemini_api_key", None)
            if "admin_pin_hash" in existing and not str(getattr(config, "admin_pin_hash", "") or "").strip():
                existing.pop("admin_pin_hash", None)

            tmp_path = json_path.with_suffix(f".json.{os.getpid()}.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2)
            os.replace(str(tmp_path), str(json_path))
        return True
    except OSError as e:
        config.log_to_file(f"[Warning] Failed to save config to {json_path}: {e}", level="WARNING")
        return False
