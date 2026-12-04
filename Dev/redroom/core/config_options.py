# @module: redroom.core.config_options
# @purpose: Operating-mode normalization, setattr hooks, and file-logger lifecycle helpers.
# @depends-on: sys, pathlib, typing, config_paths, logger
# @exports: apply_config_setattr, sync_paired_flags, set_subtitle_mode_on, set_ai_escalation_mode_on, get_logger_on
"""Operating-mode setters, paired-flag synchronization, and logger lifecycle helpers."""

import sys
from pathlib import Path
from typing import Any

from redroom.core.config_paths import _DEFAULT_REPO_LOG_DIR, _UNITTEST_FALLBACK_LOG_DIR
from redroom.core.logger import RedroomLogger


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
        norm_ord = str(value).strip().lower()
        eff_ord = "tmdb" if norm_ord in ("tmdb", "tmdb_default", "themoviedb") else "tvdb_aired"
        object.__setattr__(config, "tv_episode_ordering_source", eff_ord)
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
