# @module: redroom.core.config
# @purpose: Backward-compatible configuration facade re-exporting RedroomConfig, CONFIG, and helpers.
# @depends-on: subprocess, pathlib, config_env, config_models, config_paths, config_priority, config_scratch
# @exports: CONFIG, RedroomConfig, configure_runtime_environment, register_active_scratch, unregister_active_scratch
"""Backward-compatible configuration facade and shared `CONFIG` instance for Redroom."""

import subprocess as subprocess
from pathlib import Path

from redroom.core.config_env import (
    configure_runtime_environment_for as configure_runtime_environment_for,
    get_secret_status_for as get_secret_status_for,
    load_redroom_config as load_redroom_config,
    parse_dotenv_file as parse_dotenv_file,
)
from redroom.core.config_models import (
    VALID_AI_PROVIDER_KINDS as VALID_AI_PROVIDER_KINDS,
    VALID_LIBRARY_HEAL_PROFILES as VALID_LIBRARY_HEAL_PROFILES,
    VALID_MCP_TRANSPORT_MODES as VALID_MCP_TRANSPORT_MODES,
    VALID_MULTIPART_HANDLING_MODES as VALID_MULTIPART_HANDLING_MODES,
    VALID_SUBTITLE_DELIVERY_MODES as VALID_SUBTITLE_DELIVERY_MODES,
    VALID_SUBTITLE_MODES as VALID_SUBTITLE_MODES,
    VALID_TV_EPISODE_ORDERING_SOURCES as VALID_TV_EPISODE_ORDERING_SOURCES,
    RedroomConfig as RedroomConfig,
)
from redroom.core.config_paths import (
    _DEFAULT_REPO_LOG_DIR as _DEFAULT_REPO_LOG_DIR,
    _DEFAULT_SCRATCH_DIR as _DEFAULT_SCRATCH_DIR,
    _HOST_GEMINI_KEYS as _HOST_GEMINI_KEYS,
    _UNITTEST_FALLBACK_LOG_DIR as _UNITTEST_FALLBACK_LOG_DIR,
    _WINDOWS_ILLEGAL_CHARS_RE as _WINDOWS_ILLEGAL_CHARS_RE,
    _default_cache_dir as _default_cache_dir,
    _default_config_file as _default_config_file,
    _default_data_home as _default_data_home,
    _default_google_lens_path as _default_google_lens_path,
    _default_processed_dir as _default_processed_dir,
    _default_scratch_dir as _default_scratch_dir,
    _default_source_dir as _default_source_dir,
    _default_staging_dir as _default_staging_dir,
    _resolve_env_data_dir as _resolve_env_data_dir,
    _resolve_install_or_repo_root as _resolve_install_or_repo_root,
    sanitize_filename as sanitize_filename,
    validate_data_containment_paths,
)
from redroom.core.config_priority import (
    _PRIORITY_TLS as _PRIORITY_TLS,
    ABOVE_NORMAL_PRIORITY_CLASS as ABOVE_NORMAL_PRIORITY_CLASS,
    BELOW_NORMAL_PRIORITY_CLASS as BELOW_NORMAL_PRIORITY_CLASS,
    CREATE_NO_WINDOW as CREATE_NO_WINDOW,
    HIGH_PRIORITY_CLASS as HIGH_PRIORITY_CLASS,
    IDLE_PRIORITY_CLASS as IDLE_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS as NORMAL_PRIORITY_CLASS,
    PRIORITY_NAME_TO_FLAG as PRIORITY_NAME_TO_FLAG,
    PROCESS_QUERY_LIMITED_INFORMATION as PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_SET_INFORMATION as PROCESS_SET_INFORMATION,
    STILL_ACTIVE as STILL_ACTIVE,
    VALID_TASK_PRIORITIES as VALID_TASK_PRIORITIES,
    _iter_process_tree_pids as _iter_process_tree_pids,
    _Win32IoCounters as _Win32IoCounters,
    enforce_process_priority as enforce_process_priority,
    get_process_io_bytes as get_process_io_bytes,
    is_pid_alive as is_pid_alive,
)
from redroom.core.config_scratch import (
    _ACTIVE_SCRATCH_LOCK as _ACTIVE_SCRATCH_LOCK,
    _ACTIVE_SCRATCH_PATHS as _ACTIVE_SCRATCH_PATHS,
    _CONSOLE_TS_PREFIX_RE as _CONSOLE_TS_PREFIX_RE,
    _PID_TAG_RE as _PID_TAG_RE,
    _is_work_dir_actively_locked as _is_work_dir_actively_locked,
    clean_scratch_and_orphans as clean_scratch_and_orphans,
    format_console_log as format_console_log,
    format_console_timestamp as format_console_timestamp,
    is_scratch_path_active as is_scratch_path_active,
    register_active_scratch as register_active_scratch,
    safe_unlink as safe_unlink,
    unregister_active_scratch as unregister_active_scratch,
)
from redroom.core.config_self_heal import (
    heal_polluted_temp_paths_if_needed as heal_polluted_temp_paths_if_needed,
    save_config_json as save_config_json,
)
from redroom.core.config_tools import (
    _FORENSIC_TOOL_ID_RE as _FORENSIC_TOOL_ID_RE,
    DEFAULT_FORENSIC_TOOL_SPECS as DEFAULT_FORENSIC_TOOL_SPECS,
    FORENSIC_TOOL_BLOCKLIST as FORENSIC_TOOL_BLOCKLIST,
)
from redroom.core.logger import RedroomLogger as RedroomLogger
from redroom.core.secrets_dpapi import (
    DpapiSecretsStore as DpapiSecretsStore,
    extract_secrets_from_mapping as extract_secrets_from_mapping,
    mask_secret_hint as mask_secret_hint,
)
from redroom.core.settings_v2 import (
    SettingsStoreV2 as SettingsStoreV2,
    apply_v2_to_config as apply_v2_to_config,
    migrate_v1_payload_to_v2 as migrate_v1_payload_to_v2,
)

validate_data_containment = validate_data_containment_paths
CONFIG = RedroomConfig.load()


def configure_runtime_environment(
    data_dir: Path | None = None,
    config_file: Path | None = None,
    log_dir: Path | None = None,
    isolated_test: bool | None = None,
    tray_only: bool | None = None,
    migrate_legacy: bool | None = None,
) -> RedroomConfig:
    """Applies CLI runtime overrides to environment variables and refreshes CONFIG."""
    res: RedroomConfig = configure_runtime_environment_for(
        CONFIG,
        RedroomConfig,
        data_dir=data_dir,
        config_file=config_file,
        log_dir=log_dir,
        isolated_test=isolated_test,
        tray_only=tray_only,
        migrate_legacy=migrate_legacy,
    )
    return res
