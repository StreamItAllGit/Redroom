# @module: redroom.core.config_models
# @purpose: RedroomConfig dataclass, operating-mode synchronization, and runtime facade methods.
# @depends-on: contextlib, subprocess, threading, collections.abc, dataclasses, pathlib, typing
# @exports: RedroomConfig, VALID_SUBTITLE_MODES, VALID_MULTIPART_HANDLING_MODES, VALID_SUBTITLE_DELIVERY_MODES
"""RedroomConfig dataclass and bound configuration lifecycle methods."""

import contextlib
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config_env import get_secret_status_for, load_redroom_config, parse_dotenv_file
from redroom.core.config_options import (
    apply_config_setattr,
    close_logger_on,
    get_logger_on,
    normalize_ai_provider_kind,
    normalize_library_heal_profile,
    normalize_tv_ordering_source,
    resolve_tv_ordering_source_on,
    set_ai_escalation_mode_on,
    set_library_ordering_override_on,
    set_log_dir_on,
    set_show_ordering_override_on,
    set_subtitle_mode_on,
    sync_paired_flags,
)
from redroom.core.config_paths import (
    _default_cache_dir,
    _default_config_file,
    _default_data_home,
    _default_google_lens_path,
    _default_processed_dir,
    _default_scratch_dir,
    _default_source_dir,
    _default_staging_dir,
    apply_data_dir_on,
    get_effective_media_libraries_for,
    init_config_data_dir_paths,
    init_config_log_dir,
    normalize_media_libraries,
    validate_data_containment_paths,
)
from redroom.core.config_priority import (
    NORMAL_PRIORITY_CLASS,
    apply_process_priority,
    get_effective_process_priority,
    resolve_priority_flag,
    set_scoped_priority_override,
)
from redroom.core.config_scratch import clean_scratch_and_orphans
from redroom.core.config_self_heal import save_config_json
from redroom.core.config_subprocess import (
    get_active_subprocesses_for,
    log_subprocess_result,
    run_subprocess_cmd,
    summarize_cmd_detail,
    terminate_active_subprocesses_for,
)
from redroom.core.config_tools import (
    discover_default_forensic_tool_path,
    get_forensic_tool_registry_on,
    is_blocked_forensic_tool,
    refresh_forensic_tool_paths_on,
    resolve_forensic_tool_binary_on,
    set_forensic_tool_paths_on,
)
from redroom.core.logger import RedroomLogger

VALID_SUBTITLE_MODES = ("full", "primary", "off")
VALID_MULTIPART_HANDLING_MODES = ("merge", "keep_ptx")
VALID_SUBTITLE_DELIVERY_MODES = ("both", "sidecar_only", "inject_only")
VALID_TV_EPISODE_ORDERING_SOURCES = ("tvdb_aired", "tmdb_aired", "tmdb_episode_groups")
VALID_AI_PROVIDER_KINDS = ("auto", "antigravity_cli", "gemini_api", "local_openai", "litert", "offline")
VALID_LIBRARY_HEAL_PROFILES = ("manual", "propose", "auto_safe")
VALID_MCP_TRANSPORT_MODES = ("dual", "stdio", "http")


@dataclass
class RedroomConfig:
    """Central runtime configuration, path containment, tool registry, and process orchestrator."""

    source_dir: Path = field(default_factory=_default_source_dir)
    processed_dir: Path = field(default_factory=_default_processed_dir)
    media_libraries: list[Path] = field(default_factory=list)
    staging_dir: Path = field(default_factory=_default_staging_dir)
    scratch_dir: Path = field(default_factory=_default_scratch_dir)
    cache_dir: Path = field(default_factory=_default_cache_dir)
    log_dir: Path | None = None
    config_file: Path = field(default_factory=_default_config_file)
    tmdb_cache_path: Path = field(default_factory=lambda: _default_cache_dir() / "tmdb_cache.json")
    jobs_db_path: Path = field(default_factory=lambda: _default_data_home() / "jobs.db")
    data_dir: Path | None = None
    isolated_test: bool = False
    tray_only: bool = False

    tmdb_api_key: str = ""
    open_subtitles_api_key: str = ""
    gemini_api_key: str = ""
    antigravity_cli_path: str = ""
    ai_local_openai_url: str = ""
    ai_local_model_name: str = ""
    ai_litert_model_path: str = ""
    _clear_gemini_key_pending: bool = field(default=False, init=False, repr=False, compare=False)

    mkvmerge_path: str = r"C:\Program Files\MKVToolNix\mkvmerge.exe"
    mkvextract_path: str = r"C:\Program Files\MKVToolNix\mkvextract.exe"
    mkvinfo_path: str = r"C:\Program Files\MKVToolNix\mkvinfo.exe"
    subtitle_edit_path: str = r"C:\Program Files\Subtitle Edit\SubtitleEdit.exe"
    google_lens_path: str = field(default_factory=_default_google_lens_path)
    tesseract_path: str = r"C:\Program Files\Subtitle Edit\Tesseract302\tesseract.exe"
    mediainfo_path: str = r"C:\Program Files\MediaInfo\MediaInfo.exe"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    forensic_tool_paths: dict[str, str] = field(default_factory=dict)

    confidence_threshold: float = 0.90
    stall_timeout_seconds: float = 120.0
    file_stability_seconds: int = 30
    auto_promote_default: bool = False
    auto_watcher_default: bool = False
    log_retention_days: int = 30
    process_priority: int = NORMAL_PRIORITY_CLASS
    process_priority_name: str = "normal"
    subtitle_mode: str = "full"
    ai_escalation_mode: str = "tiered"
    enable_tier4_auto: bool = False
    ai_provider_kind: str = "auto"
    enable_smart_gop_cut: bool = False
    library_heal_autonomy_profile: str = "manual"
    mini_media_cache_limit_gb: float = 2.0
    enable_mcp_server: bool = True
    mcp_transport_mode: str = "dual"
    deep_scan: bool = False
    enable_asr_fallback: bool = True
    enable_auto_split: bool = True
    split_multi_episode: bool | None = None
    multipart_handling_mode: str = "merge"
    auto_stitch_parts: bool | None = None
    subtitle_delivery_mode: str = "both"
    inject_srt_into_mkv: bool | None = None
    tv_episode_ordering_source: str = "tvdb_aired"
    per_show_ordering_map: dict[str, str] = field(default_factory=dict)
    library_ordering_overrides: dict[str, str] = field(default_factory=dict)
    keep_source_on_promote: bool = False
    verify_promotions: bool = True
    write_hash_sidecars_on_promote: bool = True
    auto_align_with_sister_apps: bool = False
    hide_console_window: bool = False
    movie_runtime_tolerance_pct: float = 0.15
    tv_runtime_tolerance_pct: float = 0.20
    max_path_limit: int = 240
    asr_full_transcribe_max_seconds: float | None = None

    web_host: str = "0.0.0.0"
    web_port: int = 5180
    trust_localhost: bool = True
    trust_tailscale_headers: bool = True
    admin_pin_hash: str = ""
    api_token: str = ""
    ui_density: str = "compact"
    theme_mode: str = "dark"
    auto_defer_cpu_threshold_percent: float = 65.0
    hash_file_placement: str = "SidecarBeside"

    _file_logger: RedroomLogger | None = field(default=None, init=False, repr=False, compare=False)
    _extra: dict[str, Any] = field(default_factory=dict, init=False, repr=False, compare=False)
    _clear_admin_pin_pending: bool = field(default=False, init=False, repr=False, compare=False)

    suite_roles: list[str] = field(
        default_factory=lambda: [
            "Master.srt",
            "Auto.srt",
            "Forced.srt",
            "Translation.srt",
            "JPN.srt",
            "Regular.srt",
            "Commentary.srt",
            "Extra.srt",
        ]
    )

    _log_dir_explicit: bool = field(default=False, init=False, repr=False, compare=False)
    _logger_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)
    _active_procs: set = field(default_factory=set, init=False, repr=False, compare=False)
    _active_proc_meta: dict[int, dict[str, Any]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _proc_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)
    abort_subprocesses: bool = field(default=False, init=False, repr=False, compare=False)

    def __setattr__(self, name: str, value: Any) -> None:
        apply_config_setattr(self, name, value)

    def __post_init__(self) -> None:
        sync_paired_flags(self)
        init_config_data_dir_paths(self)
        init_config_log_dir(self)
        self.refresh_forensic_tool_paths()

    def get_active_subprocesses(self) -> list[dict[str, Any]]:
        """Returns live telemetry for all currently running child media/AI subprocesses."""
        return get_active_subprocesses_for(self)

    def reset_abort_flag(self) -> None:
        """Clears the subprocess abort flag prior to starting a new scan or watcher session."""
        self.abort_subprocesses = False

    def terminate_active_subprocesses(self) -> int:
        """Terminates all tracked child subprocesses cleanly on cancel or shutdown."""
        return terminate_active_subprocesses_for(self)

    @staticmethod
    def _summarize_cmd_detail(args: list[Any]) -> str:
        """Builds a compact, safe summary of subprocess CLI arguments for live engine UI telemetry."""
        return summarize_cmd_detail(args)

    def get_effective_media_libraries(self) -> list[Path]:
        """Returns all configured master library roots, always including `processed_dir` and deduplicating paths."""
        return get_effective_media_libraries_for(self.processed_dir, self.media_libraries)

    def set_media_libraries(self, libraries: list[Any], persist: bool = True) -> list[Path]:
        """Updates the list of master media library directories scanned for existing Movies/TV Shows."""
        self.media_libraries = normalize_media_libraries(libraries)
        if persist:
            self.save()
        return list(self.media_libraries)

    def apply_data_dir(self, data_dir: Path, update_config_file: bool = True, update_log_dir: bool = True) -> None:
        """Roots all runtime state, working folders, cache, and config under an isolated `data_dir`."""
        apply_data_dir_on(self, data_dir, update_config_file=update_config_file, update_log_dir=update_log_dir)

    def validate_data_containment(self, extra_allowed_roots: list[Path] | None = None) -> None:
        """Fail-closed guard: aborts if sandbox containment is violated or state escapes `data_dir`."""
        validate_data_containment_paths(self, extra_allowed_roots=extra_allowed_roots)

    @staticmethod
    def _is_blocked_forensic_tool(tool_id: str, exe_path: str = "") -> bool:
        return is_blocked_forensic_tool(tool_id, exe_path)

    def _discover_default_forensic_tool_path(self, tool_id: str) -> str:
        return discover_default_forensic_tool_path(self, tool_id)

    def refresh_forensic_tool_paths(self) -> dict[str, str]:
        """Synchronizes `forensic_tool_paths` with canonical tool attributes and auto-discovered defaults."""
        return refresh_forensic_tool_paths_on(self)

    def set_forensic_tool_paths(
        self, updates: dict[str, str | None] | None = None, remove_ids: list[str] | None = None, persist: bool = True
    ) -> dict[str, str]:
        """Updates or resets entries in Redroom's pathed Forensic Tool Registry."""
        return set_forensic_tool_paths_on(self, updates=updates, remove_ids=remove_ids, persist=persist)

    def resolve_forensic_tool_binary(self, tool_id: str) -> Path | None:
        """Resolves a registered `tool_id` strictly from Redroom's allowlisted Forensic Tool Registry."""
        return resolve_forensic_tool_binary_on(self, tool_id)

    def get_forensic_tool_registry(self) -> list[dict[str, Any]]:
        """Returns structured metadata, configured paths, and live binary availability for registered tools."""
        return get_forensic_tool_registry_on(self)

    def _get_logger(self) -> RedroomLogger:
        return get_logger_on(self)

    def set_log_dir(self, custom_path: Path, persist: bool = False) -> None:
        """Dynamically updates the persistent log directory and reconfigures file handlers."""
        set_log_dir_on(self, custom_path, persist=persist)

    def log_to_file(self, msg: str, level: str = "INFO") -> None:
        """Writes a log entry to `logs/redroom.log` and `logs/redroom_YYYY-MM-DD.log`."""
        with contextlib.suppress(Exception):
            self._get_logger().write(msg, level=level)

    def close_logger(self) -> None:
        """Flushes and closes file logger handles."""
        close_logger_on(self)

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close_logger()

    def set_scratch_dir(self, custom_path: Path, persist: bool = False) -> None:
        """Dynamically overrides the scratch directory and ensures it exists."""
        self.scratch_dir = Path(custom_path)
        with contextlib.suppress(OSError):
            self.scratch_dir.mkdir(parents=True, exist_ok=True)
        if persist:
            self.save()

    def set_confidence_threshold(self, threshold: float, persist: bool = True) -> float:
        """Validates and updates the confidence threshold (0.50..0.99 or 50..99 percentage)."""
        val = float(threshold)
        if val > 1.0:
            val = val / 100.0
        self.confidence_threshold = max(0.50, min(0.99, round(val, 4)))
        if persist:
            self.save()
        return self.confidence_threshold

    @staticmethod
    def resolve_priority_flag(priority: Any, default_flag: int = NORMAL_PRIORITY_CLASS) -> int:
        """Resolves a priority name or Win32 int flag."""
        return resolve_priority_flag(priority, default_flag)

    def get_effective_process_priority(self, priority_override: Any = None) -> int:
        """Returns the effective Win32 priority class (override -> thread-local -> global config)."""
        return get_effective_process_priority(self, priority_override)

    def set_scoped_priority_override(self, priority: Any | None) -> int | None:
        """Sets or clears a thread-local subprocess priority override for scheduled jobs."""
        return set_scoped_priority_override(self, priority)

    def set_process_priority(self, priority: Any, persist: bool = True) -> int:
        """Sets subprocess priority class by name or Win32 flag."""
        return apply_process_priority(self, priority, persist=persist)

    def set_subtitle_mode(self, mode: str, persist: bool = True) -> str:
        """Sets subtitle extraction mode: 'full' | 'primary' | 'off'."""
        return set_subtitle_mode_on(self, mode, persist=persist)

    def set_multipart_handling_mode(self, mode: str, persist: bool = True) -> str:
        """Sets multi-part media handling mode: 'merge' (default) | 'keep_ptx'."""
        self.multipart_handling_mode = mode
        if persist:
            self.save()
        return self.multipart_handling_mode

    def set_subtitle_delivery_mode(self, mode: str, persist: bool = True) -> str:
        """Sets subtitle delivery mode: 'both' (default) | 'sidecar_only' | 'inject_only'."""
        self.subtitle_delivery_mode = mode
        if persist:
            self.save()
        return self.subtitle_delivery_mode

    def set_tv_episode_ordering_source(self, source: str, persist: bool = True) -> str:
        """Sets canonical TV episode ordering source: 'tvdb_aired' | 'tmdb_aired' | 'tmdb_episode_groups'."""
        self.tv_episode_ordering_source = normalize_tv_ordering_source(source)
        if persist:
            self.save()
        return self.tv_episode_ordering_source

    def set_show_ordering_override(self, show_key: str, source: str | None, persist: bool = True) -> dict[str, str]:
        """Assigns or clears a per-show episode ordering override inside SettingsStoreV2."""
        return set_show_ordering_override_on(self, show_key, source, persist=persist)

    def set_library_ordering_override(
        self, library_root: Path | str, source: str | None, persist: bool = True
    ) -> dict[str, str]:
        """Assigns or clears a per-library episode ordering override inside SettingsStoreV2."""
        return set_library_ordering_override_on(self, library_root, source, persist=persist)

    def resolve_tv_ordering_source(self, show_key: str | None = None, library_root: Path | str | None = None) -> str:
        """Resolves effective TV episode ordering: per-show -> per-library -> global default."""
        return resolve_tv_ordering_source_on(self, show_key=show_key, library_root=library_root)

    def set_ai_escalation_mode(self, mode: str, persist: bool = True) -> str:
        """Sets Antigravity AI escalation mode: 'tiered' | 'tier4' | 'micro' | 'manual'."""
        return set_ai_escalation_mode_on(self, mode, persist=persist)

    def set_ai_provider_kind(self, kind: str, persist: bool = True) -> str:
        """Sets active AI provider selector stored in settings.ai.json."""
        self.ai_provider_kind = normalize_ai_provider_kind(kind)
        if persist:
            self.save()
        return self.ai_provider_kind

    def set_library_heal_autonomy_profile(self, profile: str, persist: bool = True) -> str:
        """Sets Library Healing autonomy profile: 'manual' | 'propose' | 'auto_safe'."""
        self.library_heal_autonomy_profile = normalize_library_heal_profile(profile)
        if persist:
            self.save()
        return self.library_heal_autonomy_profile

    def clean_scratch_and_orphans(self, max_age_hours: float = 12.0, dry_run: bool = False) -> dict[str, Any]:
        """Sweeps orphaned scratch files and abandoned staging folders using configured paths."""
        return clean_scratch_and_orphans(
            scratch_dir=self.scratch_dir, staging_dir=self.staging_dir, max_age_hours=max_age_hours, dry_run=dry_run
        )

    def save(self, custom_path: Path | None = None) -> bool:
        """Atomically persists Redroom settings to v2 stores, DPAPI vault, and legacy config.json."""
        return save_config_json(self, custom_path=custom_path)

    def clear_gemini_api_key(self, persist: bool = True) -> None:
        """Explicitly clears the persisted Gemini API key from memory and DPAPI vault."""
        self.gemini_api_key = ""
        self._clear_gemini_key_pending = True
        if persist:
            self.save()

    def get_secret_status(self) -> dict[str, Any]:
        """Returns non-sensitive DPAPI/env secret presence flags and masked hints."""
        return get_secret_status_for(self)

    @staticmethod
    def _parse_dotenv_file(dotenv_path: Path) -> dict[str, str]:
        return parse_dotenv_file(dotenv_path)

    @classmethod
    def load(
        cls,
        custom_path: Path | None = None,
        data_dir: Path | None = None,
        log_dir: Path | None = None,
        isolated_test: bool | None = None,
        tray_only: bool | None = None,
        migrate_legacy: bool = False,
    ) -> "RedroomConfig":
        """Loads and hydrates a RedroomConfig instance from disk, dotenv, and env overrides."""
        res: RedroomConfig = load_redroom_config(
            cls,
            custom_path=custom_path,
            data_dir=data_dir,
            log_dir=log_dir,
            isolated_test=isolated_test,
            tray_only=tray_only,
            migrate_legacy=migrate_legacy,
        )
        return res

    def _log_subprocess_result(self, args: list[str], res: subprocess.CompletedProcess[Any]) -> None:
        log_subprocess_result(self, args, res)

    def run_cmd(
        self,
        args: list[str],
        heartbeat_callback: Callable[[float], None] | None = None,
        heartbeat_interval: float = 1.0,
        line_callback: Callable[[str], None] | None = None,
        telemetry_callback: Callable[[dict[str, Any]], None] | None = None,
        watched_paths: list[Path] | None = None,
        stall_timeout: float | None = None,
        external_activity_probe: Callable[[], float] | None = None,
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[Any]:
        """Runs a subprocess with configured Win32 priority and Multi-Signal Liveness Watchdog."""
        return run_subprocess_cmd(
            self,
            args,
            heartbeat_callback=heartbeat_callback,
            heartbeat_interval=heartbeat_interval,
            line_callback=line_callback,
            telemetry_callback=telemetry_callback,
            watched_paths=watched_paths,
            stall_timeout=stall_timeout,
            external_activity_probe=external_activity_probe,
            **kwargs,
        )
