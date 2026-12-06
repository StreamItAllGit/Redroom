# @module: redroom.core.settings_v2_schema
# @purpose: Canonical v2 settings domain schemas, key tuples, normalization helpers, and default builders.
# @depends-on: os, collections, pathlib, typing, foundation_core.locks
# @exports: SETTINGS_SCHEMA_VERSION, AI_SETTINGS_FILE, normalize_tv_ordering_source, default_v2_settings
"""Canonical schema definitions and default builders for Redroom v2 split JSON settings."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from foundation_core.locks import utc_iso_ms


def normalize_tv_ordering_source(raw: Any) -> str:
    """Normalizes TV episode ordering authority to `tvdb_aired`, `tmdb_aired`, or `tmdb_episode_groups`."""
    norm = str(raw or "tvdb_aired").strip().lower()
    if norm in ("tmdb", "tmdb_aired", "tmdb_default", "themoviedb"):
        return "tmdb_aired"
    if norm in ("tmdb_episode_groups", "episode_groups", "tmdb_groups"):
        return "tmdb_episode_groups"
    return "tvdb_aired"


def normalize_ordering_path_key(raw_key: Any, *, is_path: bool = False) -> str:
    """Normalizes a show key or library root path key inside ordering override maps."""
    cleaned = str(raw_key or "").strip()
    if not cleaned:
        return ""
    if is_path:
        try:
            return os.path.normcase(os.path.normpath(str(Path(cleaned).resolve())))
        except OSError:
            return os.path.normcase(os.path.normpath(cleaned))
    return cleaned.lower()


def normalize_ordering_map(raw: Any, *, is_path: bool = False) -> dict[str, str]:
    """Sanitizes a per-show or per-library ordering map stored inside `SettingsStoreV2`."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        norm_k = str(k or "").strip() if not is_path else normalize_ordering_path_key(k, is_path=True)
        if norm_k:
            out[norm_k] = normalize_tv_ordering_source(v)
    return out


SETTINGS_SCHEMA_VERSION = 2
SETTINGS_SCHEMA_URI = "https://schemas.local/settings.v2.json"
SETTINGS_FILE, PIPELINE_SETTINGS_FILE, TOOLS_SETTINGS_FILE, AI_SETTINGS_FILE = (
    "settings.json",
    "settings.pipeline.json",
    "settings.tools.json",
    "settings.ai.json",
)

CORE_SETTINGS_KEYS: tuple[str, ...] = (
    "controlDeckPort",
    "webHost",
    "maxPathChars",
    "density",
    "themeMode",
    "sourceDir",
    "stagingDir",
    "libraryDir",
    "mediaLibraries",
    "scratchDir",
    "cacheDir",
    "logDir",
    "isConsoleHidden",
    "isLocalhostTrusted",
    "isTailscaleHeadersTrusted",
)

PIPELINE_SETTINGS_KEYS: tuple[str, ...] = (
    "tvEpisodeOrderingSource",
    "perShowOrderingMap",
    "libraryOrderingOverrides",
    "subtitleExtractionMode",
    "subtitleDeliveryMode",
    "confidenceThresholdPercent",
    "movieRuntimeTolerancePercent",
    "tvRuntimeTolerancePercent",
    "stallTimeoutSeconds",
    "fileStabilitySeconds",
    "asrFullTranscribeMaxSeconds",
    "isAutoIngestEnabled",
    "isAutoPromoteEnabled",
    "shouldVerifyChecksums",
    "isSubtitleMkvInjectionEnabled",
    "shouldPreserveSourceOnPromote",
    "shouldWriteHashSidecarsOnPromote",
    "isAsrFallbackEnabled",
    "isAutoSplitEnabled",
    "isDeepScanEnabled",
    "leaveMultipartFilesSplit",
    "autoMergeMultipartMedia",
    "suiteRoles",
)

TOOLS_SETTINGS_KEYS: tuple[str, ...] = (
    "autoDeferCpuThresholdPercent",
    "taskPriorityClass",
    "hashFilePlacement",
    "logRetentionDays",
    "shouldAutoAlignSisterApps",
    "forensicToolPaths",
)

AI_SETTINGS_KEYS: tuple[str, ...] = (
    "aiProviderKind",
    "aiEscalationMode",
    "isTier4AutoEnabled",
    "antigravityCliPath",
    "aiLocalOpenAiUrl",
    "aiLocalModelName",
    "aiLitertModelPath",
    "isSmartGopBoundaryCutEnabled",
    "libraryHealAutonomyProfile",
    "miniMediaCacheLimitGb",
    "isMcpServerEnabled",
    "mcpTransportMode",
)

_ENVELOPE_KEYS: frozenset[str] = frozenset({"$schema", "schemaVersion", "appId", "domain", "updatedAtUtc"})
_ALL_KNOWN_KEYS: frozenset[str] = (
    frozenset(CORE_SETTINGS_KEYS)
    | frozenset(PIPELINE_SETTINGS_KEYS)
    | frozenset(TOOLS_SETTINGS_KEYS)
    | frozenset(AI_SETTINGS_KEYS)
    | _ENVELOPE_KEYS
)

_V1_SNAKE_TO_V2: dict[str, str] = {
    "web_port": "controlDeckPort",
    "port": "controlDeckPort",
    "web_host": "webHost",
    "max_path_limit": "maxPathChars",
    "maxPathLimit": "maxPathChars",
    "ui_density": "density",
    "uiDensity": "density",
    "theme_mode": "themeMode",
    "themePreference": "themeMode",
    "source_dir": "sourceDir",
    "staging_dir": "stagingDir",
    "processed_dir": "libraryDir",
    "processedDir": "libraryDir",
    "library_dir": "libraryDir",
    "media_libraries": "mediaLibraries",
    "scratch_dir": "scratchDir",
    "cache_dir": "cacheDir",
    "log_dir": "logDir",
    "log_retention_days": "logRetentionDays",
    "auto_defer_cpu_threshold": "autoDeferCpuThresholdPercent",
    "auto_defer_cpu_threshold_percent": "autoDeferCpuThresholdPercent",
    "process_priority_name": "taskPriorityClass",
    "processPriorityName": "taskPriorityClass",
    "hash_file_placement": "hashFilePlacement",
    "hide_console_window": "isConsoleHidden",
    "hideConsoleWindow": "isConsoleHidden",
    "trust_localhost": "isLocalhostTrusted",
    "trustLocalhost": "isLocalhostTrusted",
    "trust_tailscale_headers": "isTailscaleHeadersTrusted",
    "trustTailscaleHeaders": "isTailscaleHeadersTrusted",
    "auto_align_with_sister_apps": "shouldAutoAlignSisterApps",
    "autoAlignWithSisterApps": "shouldAutoAlignSisterApps",
    "tv_episode_ordering_source": "tvEpisodeOrderingSource",
    "per_show_ordering_map": "perShowOrderingMap",
    "library_ordering_overrides": "libraryOrderingOverrides",
    "subtitle_mode": "subtitleExtractionMode",
    "subtitleMode": "subtitleExtractionMode",
    "subtitle_delivery_mode": "subtitleDeliveryMode",
    "redroom_confidence_threshold": "confidenceThresholdPercent",
    "confidence_threshold": "confidenceThresholdPercent",
    "confidenceThreshold": "confidenceThresholdPercent",
    "movie_runtime_tolerance_pct": "movieRuntimeTolerancePercent",
    "movieRuntimeTolerancePct": "movieRuntimeTolerancePercent",
    "tv_runtime_tolerance_pct": "tvRuntimeTolerancePercent",
    "tvRuntimeTolerancePct": "tvRuntimeTolerancePercent",
    "stall_timeout_seconds": "stallTimeoutSeconds",
    "file_stability_seconds": "fileStabilitySeconds",
    "asr_full_transcribe_max_seconds": "asrFullTranscribeMaxSeconds",
    "auto_watcher_default": "isAutoIngestEnabled",
    "autoWatcherDefault": "isAutoIngestEnabled",
    "auto_promote_default": "isAutoPromoteEnabled",
    "autoPromoteDefault": "isAutoPromoteEnabled",
    "verify_promotions": "shouldVerifyChecksums",
    "verifyPromotions": "shouldVerifyChecksums",
    "inject_srt_into_mkv": "isSubtitleMkvInjectionEnabled",
    "injectSrtIntoMkv": "isSubtitleMkvInjectionEnabled",
    "keep_source_on_promote": "shouldPreserveSourceOnPromote",
    "keepSourceOnPromote": "shouldPreserveSourceOnPromote",
    "write_hash_sidecars_on_promote": "shouldWriteHashSidecarsOnPromote",
    "writeHashSidecarsOnPromote": "shouldWriteHashSidecarsOnPromote",
    "enable_asr_fallback": "isAsrFallbackEnabled",
    "enableAsrFallback": "isAsrFallbackEnabled",
    "enable_auto_split": "isAutoSplitEnabled",
    "enableAutoSplit": "isAutoSplitEnabled",
    "split_multi_episode": "isAutoSplitEnabled",
    "splitMultiEpisode": "isAutoSplitEnabled",
    "deep_scan": "isDeepScanEnabled",
    "deepScan": "isDeepScanEnabled",
    "ai_provider_kind": "aiProviderKind",
    "ai_escalation_mode": "aiEscalationMode",
    "enable_tier4_auto": "isTier4AutoEnabled",
    "antigravity_cli_path": "antigravityCliPath",
    "ai_local_openai_url": "aiLocalOpenAiUrl",
    "ai_local_model_name": "aiLocalModelName",
    "ai_litert_model_path": "aiLitertModelPath",
    "enable_smart_gop_cut": "isSmartGopBoundaryCutEnabled",
    "library_heal_autonomy_profile": "libraryHealAutonomyProfile",
    "mini_media_cache_limit_gb": "miniMediaCacheLimitGb",
    "enable_mcp_server": "isMcpServerEnabled",
    "mcp_transport_mode": "mcpTransportMode",
    "forensic_tool_paths": "forensicToolPaths",
}

_BOOL_MAP: tuple[tuple[str, str], ...] = (
    ("auto_watcher_default", "isAutoIngestEnabled"),
    ("auto_promote_default", "isAutoPromoteEnabled"),
    ("verify_promotions", "shouldVerifyChecksums"),
    ("keep_source_on_promote", "shouldPreserveSourceOnPromote"),
    ("write_hash_sidecars_on_promote", "shouldWriteHashSidecarsOnPromote"),
    ("enable_asr_fallback", "isAsrFallbackEnabled"),
    ("enable_auto_split", "isAutoSplitEnabled"),
    ("deep_scan", "isDeepScanEnabled"),
    ("hide_console_window", "isConsoleHidden"),
    ("trust_localhost", "isLocalhostTrusted"),
    ("trust_tailscale_headers", "isTailscaleHeadersTrusted"),
    ("auto_align_with_sister_apps", "shouldAutoAlignSisterApps"),
    ("enable_tier4_auto", "isTier4AutoEnabled"),
    ("enable_smart_gop_cut", "isSmartGopBoundaryCutEnabled"),
    ("enable_mcp_server", "isMcpServerEnabled"),
)

_STR_MAP: tuple[tuple[str, str], ...] = (
    ("antigravity_cli_path", "antigravityCliPath"),
    ("ai_local_openai_url", "aiLocalOpenAiUrl"),
    ("ai_local_model_name", "aiLocalModelName"),
    ("ai_litert_model_path", "aiLitertModelPath"),
)

_DEFAULT_SUITE_ROLES = [
    "Master.srt",
    "Auto.srt",
    "Forced.srt",
    "Translation.srt",
    "JPN.srt",
    "Regular.srt",
    "Commentary.srt",
    "Extra.srt",
]


def default_v2_settings(data_dir: Path) -> dict[str, Any]:
    """Builds canonical v2 camelCase default settings dictionary."""
    base = Path(data_dir)
    return {
        "$schema": SETTINGS_SCHEMA_URI,
        "schemaVersion": SETTINGS_SCHEMA_VERSION,
        "appId": "redroom",
        "updatedAtUtc": utc_iso_ms(),
        "controlDeckPort": 5180,
        "webHost": "0.0.0.0",
        "maxPathChars": 240,
        "density": "compact",
        "themeMode": "dark",
        "sourceDir": str(base / "rips"),
        "stagingDir": str(base / "rips" / ".staging"),
        "libraryDir": str(base / "processed"),
        "mediaLibraries": [],
        "scratchDir": str(base / "scratch"),
        "cacheDir": str(base / "cache"),
        "logDir": str(base / "logs"),
        "logRetentionDays": 30,
        "autoDeferCpuThresholdPercent": 65.0,
        "taskPriorityClass": "normal",
        "hashFilePlacement": "SidecarBeside",
        "isConsoleHidden": False,
        "isLocalhostTrusted": True,
        "isTailscaleHeadersTrusted": True,
        "shouldAutoAlignSisterApps": False,
        "tvEpisodeOrderingSource": "tvdb_aired",
        "perShowOrderingMap": {},
        "libraryOrderingOverrides": {},
        "subtitleExtractionMode": "full",
        "subtitleDeliveryMode": "sidecar_and_inject",
        "confidenceThresholdPercent": 90,
        "movieRuntimeTolerancePercent": 15.0,
        "tvRuntimeTolerancePercent": 20.0,
        "stallTimeoutSeconds": 120.0,
        "fileStabilitySeconds": 30,
        "asrFullTranscribeMaxSeconds": None,
        "isAutoIngestEnabled": False,
        "isAutoPromoteEnabled": False,
        "shouldVerifyChecksums": True,
        "isSubtitleMkvInjectionEnabled": True,
        "shouldPreserveSourceOnPromote": False,
        "shouldWriteHashSidecarsOnPromote": True,
        "isAsrFallbackEnabled": True,
        "isAutoSplitEnabled": True,
        "isDeepScanEnabled": False,
        "leaveMultipartFilesSplit": False,
        "autoMergeMultipartMedia": True,
        "suiteRoles": list(_DEFAULT_SUITE_ROLES),
        "aiProviderKind": "auto",
        "aiEscalationMode": "tiered",
        "isTier4AutoEnabled": False,
        "antigravityCliPath": "",
        "aiLocalOpenAiUrl": "",
        "aiLocalModelName": "",
        "aiLitertModelPath": "",
        "isSmartGopBoundaryCutEnabled": False,
        "libraryHealAutonomyProfile": "manual",
        "miniMediaCacheLimitGb": 2.0,
        "isMcpServerEnabled": True,
        "mcpTransportMode": "dual",
        "forensicToolPaths": {},
    }
