# @module: redroom.core.config_self_heal
# @purpose: Config persistence, ThreeFileSettingsStore mirror, unittest save guard, and temp-path self-healing for RedroomConfig
# @depends-on: json, os, sys, tempfile, pathlib, redroom.foundation_core.settings
# @exports: is_ephemeral_unittest_temp_path, resolve_safe_save_target, heal_polluted_temp_paths_if_needed, save_config_json
"""Config persistence, unittest save guard, and ephemeral temp-path self-healing for Redroom."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional

from redroom.foundation_core.settings import ThreeFileSettingsStore


def is_ephemeral_unittest_temp_path(p: Optional[Path]) -> bool:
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


def resolve_safe_save_target(config: Any, custom_path: Optional[Path] = None) -> Path:
    """Resolves the target config JSON path, guarding `~/.mkv-episode-matcher/config.json` during unit tests."""
    json_path = Path(custom_path or config.config_file)
    if custom_path is None and getattr(config, "data_dir", None) is None and _is_test_runner_active():
        try:
            live_home_cfg = (Path.home() / ".mkv-episode-matcher" / "config.json").resolve()
            if os.path.normcase(str(json_path.resolve())) == os.path.normcase(str(live_home_cfg)):
                fallback_dir = Path(tempfile.gettempdir()) / "redroom_unittest_logs"
                fallback_dir.mkdir(parents=True, exist_ok=True)
                return fallback_dir / "unittest_config.json"
        except OSError:
            pass
    return json_path


def heal_polluted_temp_paths_if_needed(
    config: Any,
    json_path: Path,
    eff_data_dir: Optional[Path],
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


def save_config_json(config: Any, custom_path: Optional[Path] = None) -> bool:
    """Atomically persists `RedroomConfig` settings to `config.json` while preserving external keys."""
    json_path = resolve_safe_save_target(config, custom_path=custom_path)
    if getattr(config, "data_dir", None) is not None:
        extra_roots: List[Path] = []
        if getattr(config, "_log_dir_explicit", False) and getattr(config, "log_dir", None) is not None:
            extra_roots.append(Path(config.log_dir))
        if custom_path is not None:
            extra_roots.append(json_path.parent)
        config.validate_data_containment(extra_allowed_roots=extra_roots)
    try:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        existing: Dict[str, Any] = {}
        if json_path.exists():
            try:
                with open(json_path, "r", encoding="utf-8-sig") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        existing = loaded
            except (json.JSONDecodeError, OSError):
                existing = {}

        existing.update({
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
            "multipartHandlingMode": str(getattr(config, "multipart_handling_mode", "merge") or "merge"),
            "auto_stitch_parts": bool(getattr(config, "auto_stitch_parts", True)),
            "autoStitchParts": bool(getattr(config, "auto_stitch_parts", True)),
            "subtitle_delivery_mode": str(getattr(config, "subtitle_delivery_mode", "both") or "both"),
            "subtitleDeliveryMode": str(getattr(config, "subtitle_delivery_mode", "both") or "both"),
            "inject_srt_into_mkv": bool(getattr(config, "inject_srt_into_mkv", True)),
            "injectSrtIntoMkv": bool(getattr(config, "inject_srt_into_mkv", True)),
            "tv_episode_ordering_source": str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
            "tvEpisodeOrderingSource": str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
            "keep_source_on_promote": bool(config.keep_source_on_promote),
            "verify_promotions": bool(config.verify_promotions),
            "write_hash_sidecars_on_promote": bool(config.write_hash_sidecars_on_promote),
            "auto_align_with_sister_apps": bool(config.auto_align_with_sister_apps),
            "hide_console_window": bool(config.hide_console_window),
            "movie_runtime_tolerance_pct": float(config.movie_runtime_tolerance_pct),
            "tv_runtime_tolerance_pct": float(config.tv_runtime_tolerance_pct),
            "open_subtitles_api_key": config.open_subtitles_api_key,
            "antigravity_cli_path": str(config.antigravity_cli_path or ""),
            "ai_local_openai_url": str(config.ai_local_openai_url or ""),
            "ai_local_model_name": str(config.ai_local_model_name or ""),
            "ai_litert_model_path": str(config.ai_litert_model_path or ""),
            "web_host": str(config.web_host or "0.0.0.0"),
            "web_port": int(config.web_port or 5180),
            "trust_localhost": bool(config.trust_localhost),
            "trust_tailscale_headers": bool(config.trust_tailscale_headers),
            "admin_pin_hash": str(config.admin_pin_hash or ""),
            "api_token": str(config.api_token or ""),
            "ui_density": str(config.ui_density or "compact"),
            "forensic_tool_paths": {
                k: v for k, v in (config.forensic_tool_paths or {}).items()
                if k != "python" and v
            },
        })
        if config.tmdb_api_key:
            existing["tmdb_api_key"] = config.tmdb_api_key
        else:
            existing.setdefault("tmdb_api_key", "")
        if getattr(config, "_clear_gemini_key_pending", False):
            existing.pop("gemini_api_key", None)
            config._clear_gemini_key_pending = False
        elif config.gemini_api_key:
            existing["gemini_api_key"] = config.gemini_api_key

        tmp_path = json_path.with_suffix(f".json.{os.getpid()}.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2)
        os.replace(str(tmp_path), str(json_path))

        # Mirror settings to <DataDir>/settings.json and ThreeFileSettingsStore (app/paths/integrations + config_history/)
        store_dir = Path(getattr(config, "data_dir", None) or json_path.parent)
        try:
            settings_mirror = store_dir / "settings.json"
            if os.path.normcase(str(settings_mirror.resolve())) != os.path.normcase(str(json_path.resolve())):
                tmp_set = settings_mirror.with_suffix(f".json.{os.getpid()}.tmp")
                tmp_set.write_text(json.dumps(existing, indent=2), encoding="utf-8")
                os.replace(str(tmp_set), str(settings_mirror))
            three_store = ThreeFileSettingsStore(store_dir, max_snapshots=10)
            three_store.save_file_atomic(
                "app.settings.json",
                {
                    "schemaVersion": 1,
                    "confidenceThreshold": float(config.confidence_threshold),
                    "subtitleMode": str(config.subtitle_mode),
                    "multipartHandlingMode": str(getattr(config, "multipart_handling_mode", "merge") or "merge"),
                    "autoStitchParts": bool(getattr(config, "auto_stitch_parts", True)),
                    "subtitleDeliveryMode": str(getattr(config, "subtitle_delivery_mode", "both") or "both"),
                    "injectSrtIntoMkv": bool(getattr(config, "inject_srt_into_mkv", True)),
                    "tvEpisodeOrderingSource": str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
                    "processPriorityName": str(config.process_priority_name),
                    "aiEscalationMode": str(config.ai_escalation_mode),
                    "enableAutoSplit": bool(config.enable_auto_split),
                    "verifyPromotions": bool(config.verify_promotions),
                    "writeHashSidecarsOnPromote": bool(config.write_hash_sidecars_on_promote),
                    "uiDensity": str(config.ui_density or "compact"),
                },
                create_snapshot=True,
            )
            three_store.save_file_atomic(
                "paths.settings.json",
                {
                    "schemaVersion": 1,
                    "sourceDir": str(config.source_dir),
                    "processedDir": str(config.processed_dir),
                    "mediaLibraries": [str(p) for p in (config.media_libraries or []) if str(p).strip()],
                    "stagingDir": str(config.staging_dir),
                    "scratchDir": str(config.scratch_dir),
                    "cacheDir": str(config.cache_dir),
                    "logDir": str(config.log_dir),
                },
                create_snapshot=False,
            )
            three_store.save_file_atomic(
                "integrations.settings.json",
                {
                    "schemaVersion": 1,
                    "webHost": str(config.web_host or "0.0.0.0"),
                    "webPort": int(config.web_port or 5180),
                    "autoAlignWithSisterApps": bool(config.auto_align_with_sister_apps),
                    "forensicToolPaths": {
                        k: v for k, v in (config.forensic_tool_paths or {}).items()
                        if k != "python" and v
                    },
                },
                create_snapshot=False,
            )
        except Exception:
            pass
        return True
    except OSError as e:
        config.log_to_file(f"[Warning] Failed to save config to {json_path}: {e}", level="WARNING")
        return False
