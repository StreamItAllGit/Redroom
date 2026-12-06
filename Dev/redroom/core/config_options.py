# @module: redroom.core.config_options
# @purpose: Operating-mode normalization, setattr hooks, and file-logger lifecycle helpers.
# @depends-on: os, sys, collections, pathlib, typing, config_paths, logger
# @exports: normalize_tv_ordering_source, normalize_ordering_map, resolve_tv_ordering_source_on, apply_config_setattr
"""Operating-mode setters, paired-flag synchronization, and logger lifecycle helpers."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from redroom.core.config_paths import _DEFAULT_REPO_LOG_DIR, _UNITTEST_FALLBACK_LOG_DIR
from redroom.core.logger import RedroomLogger
from redroom.core.settings_v2_schema import (
    normalize_ordering_map,
    normalize_ordering_path_key,
    normalize_tv_ordering_source,
)


def normalize_ai_provider_kind(raw: Any) -> str:
    """Normalizes pluggable AI provider selector string."""
    norm = str(raw or "auto").strip().lower()
    if norm in ("auto", "antigravity_cli", "gemini_api", "local_openai", "litert", "offline"):
        return norm
    return "auto"


def normalize_library_heal_profile(raw: Any) -> str:
    """Normalizes autonomous library healing policy profile."""
    norm = str(raw or "manual").strip().lower()
    if norm in ("manual", "propose", "auto_safe"):
        return norm
    return "manual"


def normalize_mcp_transport_mode(raw: Any) -> str:
    """Normalizes dual-transport MCP mode (`dual`, `stdio`, or `http`)."""
    norm = str(raw or "dual").strip().lower()
    if norm in ("dual", "stdio", "http"):
        return norm
    return "dual"


def set_show_ordering_override_on(
    config: Any, show_key: str, source: str | None, persist: bool = True
) -> dict[str, str]:
    """Assigns or clears a per-show episode ordering override inside SettingsStoreV2."""
    key = str(show_key or "").strip()
    updated = dict(getattr(config, "per_show_ordering_map", None) or {})
    if key:
        for existing_k in [k for k in updated if k.lower() == key.lower()]:
            updated.pop(existing_k, None)
        if source is not None and str(source).strip():
            updated[key] = normalize_tv_ordering_source(source)
    config.per_show_ordering_map = updated
    if persist:
        config.save()
    return dict(config.per_show_ordering_map)


def set_library_ordering_override_on(
    config: Any, library_root: Path | str, source: str | None, persist: bool = True
) -> dict[str, str]:
    """Assigns or clears a per-library episode ordering override inside SettingsStoreV2."""
    norm_map = normalize_ordering_map({str(library_root): source or "tvdb_aired"}, is_path=True)
    updated = dict(getattr(config, "library_ordering_overrides", None) or {})
    for k in norm_map:
        if source is None or not str(source).strip():
            updated.pop(k, None)
        else:
            updated[k] = norm_map[k]
    config.library_ordering_overrides = updated
    if persist:
        config.save()
    return dict(config.library_ordering_overrides)


def resolve_tv_ordering_source_on(
    config: Any, show_key: str | None = None, library_root: Path | str | None = None
) -> str:
    """Resolves effective TV ordering authority: per-show -> per-library -> global default."""
    show_map = getattr(config, "per_show_ordering_map", None) or {}
    if show_key and isinstance(show_map, Mapping):
        sk_norm = str(show_key).strip().lower()
        for k, v in show_map.items():
            if str(k).strip().lower() == sk_norm:
                return normalize_tv_ordering_source(v)

    lib_map = getattr(config, "library_ordering_overrides", None) or {}
    if library_root is not None and isinstance(lib_map, Mapping):
        target_norm = normalize_ordering_path_key(library_root, is_path=True)
        normed_libs = [(normalize_ordering_path_key(k, is_path=True), v) for k, v in lib_map.items() if str(k).strip()]
        for lk, lv in sorted(normed_libs, key=lambda kv: len(kv[0]), reverse=True):
            if target_norm == lk or target_norm.startswith(lk.rstrip("\\/") + os.sep):
                return normalize_tv_ordering_source(lv)

    return normalize_tv_ordering_source(getattr(config, "tv_episode_ordering_source", "tvdb_aired"))


def apply_config_setattr(config: Any, name: str, value: Any) -> None:
    """Normalizes paired configuration attributes during `RedroomConfig.__setattr__`."""
    if name == "multipart_handling_mode" and value is not None:
        norm_mp = str(value).strip().lower()
        eff_mp = "keep_ptx" if norm_mp in ("keep_ptx", "keep", "ptx", "separate", "false", "0") else "merge"
        object.__setattr__(config, "multipart_handling_mode", eff_mp)
        object.__setattr__(config, "auto_stitch_parts", eff_mp == "merge")
        return
    if name == "auto_stitch_parts" and value is not None:
        b_val = bool(value)
        object.__setattr__(config, "auto_stitch_parts", b_val)
        object.__setattr__(config, "multipart_handling_mode", "merge" if b_val else "keep_ptx")
        return
    if name == "subtitle_delivery_mode" and value is not None:
        norm_sd = str(value).strip().lower()
        if norm_sd in ("sidecar_only", "sidecar", "sidecars", "external"):
            eff_sd = "sidecar_only"
        elif norm_sd in ("inject_only", "inject", "mkv_only", "embedded"):
            eff_sd = "inject_only"
        else:
            eff_sd = "both"
        object.__setattr__(config, "subtitle_delivery_mode", eff_sd)
        object.__setattr__(config, "inject_srt_into_mkv", eff_sd in ("both", "inject_only"))
        return
    if name == "inject_srt_into_mkv" and value is not None:
        b_inj = bool(value)
        object.__setattr__(config, "inject_srt_into_mkv", b_inj)
        cur_sd = getattr(config, "subtitle_delivery_mode", "both")
        if not b_inj and cur_sd != "sidecar_only":
            object.__setattr__(config, "subtitle_delivery_mode", "sidecar_only")
        elif b_inj and cur_sd == "sidecar_only":
            object.__setattr__(config, "subtitle_delivery_mode", "both")
        return
    if name == "tv_episode_ordering_source" and value is not None:
        object.__setattr__(config, "tv_episode_ordering_source", normalize_tv_ordering_source(value))
        return
    if name == "per_show_ordering_map" and value is not None:
        object.__setattr__(config, "per_show_ordering_map", normalize_ordering_map(value))
        return
    if name == "library_ordering_overrides" and value is not None:
        object.__setattr__(config, "library_ordering_overrides", normalize_ordering_map(value, is_path=True))
        return
    if name == "ai_provider_kind" and value is not None:
        object.__setattr__(config, "ai_provider_kind", normalize_ai_provider_kind(value))
        return
    if name == "library_heal_autonomy_profile" and value is not None:
        object.__setattr__(config, "library_heal_autonomy_profile", normalize_library_heal_profile(value))
        return
    if name == "mcp_transport_mode" and value is not None:
        object.__setattr__(config, "mcp_transport_mode", normalize_mcp_transport_mode(value))
        return
    if name == "mini_media_cache_limit_gb" and value is not None:
        object.__setattr__(config, "mini_media_cache_limit_gb", max(0.25, round(float(value), 2)))
        return
    if (
        name == "admin_pin_hash"
        and not str(value or "").strip()
        and str(getattr(config, "admin_pin_hash", "") or "").strip()
    ):
        object.__setattr__(config, "_clear_admin_pin_pending", True)
    object.__setattr__(config, name, value)
    if name == "enable_auto_split" and value is not None:
        object.__setattr__(config, "split_multi_episode", bool(value))
    elif name == "split_multi_episode" and value is not None:
        object.__setattr__(config, "enable_auto_split", bool(value))


def sync_paired_flags(config: Any) -> None:
    """Reconciles legacy and canonical operating flags during `__post_init__`."""
    if config.split_multi_episode is None:
        object.__setattr__(config, "split_multi_episode", bool(config.enable_auto_split))
    else:
        object.__setattr__(config, "enable_auto_split", bool(config.split_multi_episode))
    if config.auto_stitch_parts is None:
        object.__setattr__(config, "auto_stitch_parts", config.multipart_handling_mode == "merge")
    else:
        object.__setattr__(config, "multipart_handling_mode", "merge" if bool(config.auto_stitch_parts) else "keep_ptx")
    if config.inject_srt_into_mkv is None:
        object.__setattr__(config, "inject_srt_into_mkv", config.subtitle_delivery_mode in ("both", "inject_only"))
    elif not bool(config.inject_srt_into_mkv) and config.subtitle_delivery_mode != "sidecar_only":
        object.__setattr__(config, "subtitle_delivery_mode", "sidecar_only")


def set_subtitle_mode_on(config: Any, mode: str, persist: bool = True) -> str:
    """Sets subtitle extraction mode: `'full'`, `'primary'`, or `'off'`."""
    norm = str(mode or "full").strip().lower()
    if norm in ("full", "full_suite", "all", "suite"):
        config.subtitle_mode = "full"
    elif norm in ("primary", "primary_only", "main", "master"):
        config.subtitle_mode = "primary"
    elif norm in ("off", "none", "skip", "false", "0"):
        config.subtitle_mode = "off"
    else:
        config.subtitle_mode = "full"
    if persist:
        config.save()
    return str(config.subtitle_mode)


def set_ai_escalation_mode_on(config: Any, mode: str, persist: bool = True) -> str:
    """Sets Antigravity AI escalation mode: `'tiered'`, `'tier4'`, `'micro'`, or `'manual'`."""
    norm = str(mode or "tiered").strip().lower()
    if norm in ("tier4", "tiered4", "unleashed", "uncapped"):
        config.ai_escalation_mode = "tier4"
        config.enable_tier4_auto = True
    elif norm in ("tiered", "tiered (full ai)", "full", "full_ai", "auto", "all"):
        config.ai_escalation_mode = "tiered"
    elif norm in ("micro", "micro-brief (frugal)", "micro_brief", "frugal", "tier1"):
        config.ai_escalation_mode = "micro"
    elif norm in ("manual", "manual only", "manual_only", "off", "none", "disabled", "false", "0"):
        config.ai_escalation_mode = "manual"
    else:
        config.ai_escalation_mode = "tiered"
    if persist:
        config.save()
    return str(config.ai_escalation_mode)


def get_logger_on(config: Any) -> RedroomLogger:
    """Lazily initializes and returns the active `RedroomLogger` instance for `config`."""
    with config._logger_lock:
        eff_log_dir = Path(config.log_dir) if config.log_dir is not None else _UNITTEST_FALLBACK_LOG_DIR
        if not config._log_dir_explicit and "unittest" in sys.modules and eff_log_dir == _DEFAULT_REPO_LOG_DIR:
            eff_log_dir = _UNITTEST_FALLBACK_LOG_DIR
            config.log_dir = eff_log_dir
        if config._file_logger is None or config._file_logger.log_dir != eff_log_dir:
            if config._file_logger is not None:
                config._file_logger.close()
            config._file_logger = RedroomLogger(
                log_dir=eff_log_dir,
                retention_days=config.log_retention_days,
                fallback_dir=Path(config.cache_dir) / "logs",
            )
            if "unittest" not in sys.modules and "pytest" not in sys.modules:
                config._file_logger.install_crash_hooks()
        logger_inst: RedroomLogger = config._file_logger
        return logger_inst


def set_log_dir_on(config: Any, custom_path: Path, persist: bool = False) -> None:
    """Dynamically updates the persistent log directory and reconfigures file handlers."""
    with config._logger_lock:
        config.log_dir = Path(custom_path)
        config._log_dir_explicit = True
        if config._file_logger is not None:
            config._file_logger.reconfigure(config.log_dir, retention_days=config.log_retention_days)
    get_logger_on(config)
    if persist:
        config.save()


def close_logger_on(config: Any) -> None:
    """Flushes and closes active file logger handles on `config`."""
    with config._logger_lock:
        if config._file_logger is not None:
            config._file_logger.close()
            config._file_logger = None
