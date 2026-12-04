# @module: redroom.core.settings_v2
# @purpose: Wrapped Foundation GranularSettingsStore (data/config/settings*.json v2) with DPAPI split.
# @depends-on: json, logging, pathlib, foundation_core.locks, foundation_core.settings, secrets_dpapi
# @exports: SETTINGS_SCHEMA_VERSION, SettingsBundleResult, SettingsStoreV2, migrate_v1_payload_to_v2

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from foundation_core.locks import utc_iso_ms
from foundation_core.settings import GranularSettingsStore
from redroom.core.secrets_dpapi import (
    DpapiSecretsStore,
    extract_secrets_from_mapping,
    scrub_plaintext_secrets,
)

logger = logging.getLogger(__name__)
SETTINGS_SCHEMA_VERSION = 2
SETTINGS_SCHEMA_URI = "https://schemas.local/settings.v2.json"
SETTINGS_FILE, PIPELINE_SETTINGS_FILE, TOOLS_SETTINGS_FILE = (
    "settings.json",
    "settings.pipeline.json",
    "settings.tools.json",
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
    "logRetentionDays",
    "autoDeferCpuThresholdPercent",
    "taskPriorityClass",
    "hashFilePlacement",
    "isConsoleHidden",
    "isLocalhostTrusted",
    "isTailscaleHeadersTrusted",
    "shouldAutoAlignSisterApps",
)
PIPELINE_SETTINGS_KEYS: tuple[str, ...] = (
    "tvEpisodeOrderingSource",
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
    "aiEscalationMode",
    "isTier4AutoEnabled",
    "antigravityCliPath",
    "aiLocalOpenAiUrl",
    "aiLocalModelName",
    "aiLitertModelPath",
    "forensicToolPaths",
)
_ENVELOPE_KEYS: frozenset[str] = frozenset({"$schema", "schemaVersion", "appId", "domain", "updatedAtUtc"})
_ALL_KNOWN_KEYS: frozenset[str] = (
    frozenset(CORE_SETTINGS_KEYS) | frozenset(PIPELINE_SETTINGS_KEYS) | frozenset(TOOLS_SETTINGS_KEYS) | _ENVELOPE_KEYS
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
    "ai_escalation_mode": "aiEscalationMode",
    "enable_tier4_auto": "isTier4AutoEnabled",
    "antigravity_cli_path": "antigravityCliPath",
    "ai_local_openai_url": "aiLocalOpenAiUrl",
    "ai_local_model_name": "aiLocalModelName",
    "ai_litert_model_path": "aiLitertModelPath",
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


def _normalize_delivery_v2(raw: Any) -> str:
    norm = str(raw or "sidecar_and_inject").strip().lower()
    if norm in ("inject_only", "inject_mkv", "inject", "mkv_only", "embedded"):
        return "inject_mkv"
    return "sidecar_only" if norm in ("sidecar_only", "sidecar", "sidecars", "external") else "sidecar_and_inject"


def _delivery_v2_to_v1(raw: Any) -> str:
    v2 = _normalize_delivery_v2(raw)
    return "inject_only" if v2 == "inject_mkv" else ("sidecar_only" if v2 == "sidecar_only" else "both")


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
        "aiEscalationMode": "tiered",
        "isTier4AutoEnabled": False,
        "antigravityCliPath": "",
        "aiLocalOpenAiUrl": "",
        "aiLocalModelName": "",
        "aiLitertModelPath": "",
        "forensicToolPaths": {},
    }


def migrate_v1_payload_to_v2(
    raw_doc: Mapping[str, Any], *, data_dir: Path, secrets_store: DpapiSecretsStore | None = None
) -> dict[str, Any]:
    """Executes deterministic v1 -> v2 schema migration, isolating secrets into DPAPI and preserving `_extra`."""
    defaults = default_v2_settings(data_dir)
    if secrets_store is not None:
        for sec_k, sec_v in extract_secrets_from_mapping(raw_doc).items():
            secrets_store.set_secret(sec_k, sec_v)
    scrubbed = scrub_plaintext_secrets(raw_doc, remove_keys=True)
    extra: dict[str, Any] = dict(scrubbed.get("_extra") or {}) if isinstance(scrubbed.get("_extra"), Mapping) else {}
    out = dict(defaults)
    consumed = {"_extra", "multipart_handling_mode", "multipartHandlingMode", "auto_stitch_parts", "autoStitchParts"}
    for k, v in scrubbed.items():
        if k not in consumed and k not in _ENVELOPE_KEYS:
            target_k = _V1_SNAKE_TO_V2.get(k, k)
            (out if target_k in _ALL_KNOWN_KEYS else extra)[target_k if target_k in _ALL_KNOWN_KEYS else k] = v
    if out.get("confidenceThresholdPercent") is not None:
        c_val = float(out["confidenceThresholdPercent"])
        out["confidenceThresholdPercent"] = round(c_val * 100.0) if c_val <= 1.0 else round(c_val)
    for tol_k in ("movieRuntimeTolerancePercent", "tvRuntimeTolerancePercent"):
        if out.get(tol_k) is not None:
            t_val = float(out[tol_k])
            out[tol_k] = round(t_val * 100.0, 2) if t_val <= 1.0 else round(t_val, 2)
    out["subtitleDeliveryMode"] = _normalize_delivery_v2(out.get("subtitleDeliveryMode"))
    if not any(k in scrubbed for k in ("isSubtitleMkvInjectionEnabled", "inject_srt_into_mkv", "injectSrtIntoMkv")):
        out["isSubtitleMkvInjectionEnabled"] = out["subtitleDeliveryMode"] in ("sidecar_and_inject", "inject_mkv")
    mp_mode = scrubbed.get("multipart_handling_mode") or scrubbed.get("multipartHandlingMode")
    auto_stitch = (
        scrubbed.get("auto_stitch_parts") if "auto_stitch_parts" in scrubbed else scrubbed.get("autoStitchParts")
    )
    if mp_mode is not None:
        is_split = str(mp_mode).strip().lower() in ("keep_ptx", "keep", "ptx", "separate")
        out["leaveMultipartFilesSplit"], out["autoMergeMultipartMedia"] = is_split, not is_split
    elif auto_stitch is not None:
        out["autoMergeMultipartMedia"], out["leaveMultipartFilesSplit"] = bool(auto_stitch), not bool(auto_stitch)
    elif "leaveMultipartFilesSplit" in scrubbed and "autoMergeMultipartMedia" not in scrubbed:
        out["autoMergeMultipartMedia"] = not bool(out["leaveMultipartFilesSplit"])
    elif "autoMergeMultipartMedia" in scrubbed and "leaveMultipartFilesSplit" not in scrubbed:
        out["leaveMultipartFilesSplit"] = not bool(out["autoMergeMultipartMedia"])
    if isinstance(out.get("forensicToolPaths"), Mapping):
        out["forensicToolPaths"] = {
            str(fk).strip().lower(): str(fv).strip()
            for fk, fv in out["forensicToolPaths"].items()
            if str(fk).strip() != "python" and str(fv or "").strip()
        }
    out.update(
        {
            "schemaVersion": SETTINGS_SCHEMA_VERSION,
            "$schema": SETTINGS_SCHEMA_URI,
            "appId": "redroom",
            "updatedAtUtc": utc_iso_ms(),
        }
    )
    if extra:
        out["_extra"] = extra
    return out


def config_to_v2_sections(config: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Splits a `RedroomConfig` instance into `(core, pipeline, tools, extra)` v2 dictionaries."""
    mp_keep = str(getattr(config, "multipart_handling_mode", "merge") or "merge").lower() == "keep_ptx"
    base_env = {
        "$schema": SETTINGS_SCHEMA_URI,
        "schemaVersion": SETTINGS_SCHEMA_VERSION,
        "appId": "redroom",
        "updatedAtUtc": utc_iso_ms(),
    }
    core = {
        **base_env,
        "controlDeckPort": int(getattr(config, "web_port", 5180) or 5180),
        "webHost": str(getattr(config, "web_host", "0.0.0.0") or "0.0.0.0"),
        "maxPathChars": int(getattr(config, "max_path_limit", 240) or 240),
        "density": str(getattr(config, "ui_density", "compact") or "compact"),
        "themeMode": str(getattr(config, "theme_mode", "dark") or "dark"),
        "sourceDir": str(config.source_dir),
        "stagingDir": str(config.staging_dir),
        "libraryDir": str(config.processed_dir),
        "mediaLibraries": [str(p) for p in (getattr(config, "media_libraries", None) or []) if str(p).strip()],
        "scratchDir": str(config.scratch_dir),
        "cacheDir": str(config.cache_dir),
        "logDir": str(config.log_dir),
        "logRetentionDays": int(getattr(config, "log_retention_days", 30) or 30),
        "autoDeferCpuThresholdPercent": float(getattr(config, "auto_defer_cpu_threshold_percent", 65.0) or 65.0),
        "taskPriorityClass": str(getattr(config, "process_priority_name", "normal") or "normal"),
        "hashFilePlacement": str(getattr(config, "hash_file_placement", "SidecarBeside") or "SidecarBeside"),
        "isConsoleHidden": bool(getattr(config, "hide_console_window", False)),
        "isLocalhostTrusted": bool(getattr(config, "trust_localhost", True)),
        "isTailscaleHeadersTrusted": bool(getattr(config, "trust_tailscale_headers", True)),
        "shouldAutoAlignSisterApps": bool(getattr(config, "auto_align_with_sister_apps", False)),
    }
    pipeline = {
        **base_env,
        "domain": "pipeline",
        "tvEpisodeOrderingSource": str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
        "subtitleExtractionMode": str(getattr(config, "subtitle_mode", "full") or "full"),
        "subtitleDeliveryMode": _normalize_delivery_v2(getattr(config, "subtitle_delivery_mode", "both")),
        "confidenceThresholdPercent": round(float(getattr(config, "confidence_threshold", 0.90)) * 100.0),
        "movieRuntimeTolerancePercent": round(float(getattr(config, "movie_runtime_tolerance_pct", 0.15)) * 100.0, 2),
        "tvRuntimeTolerancePercent": round(float(getattr(config, "tv_runtime_tolerance_pct", 0.20)) * 100.0, 2),
        "stallTimeoutSeconds": float(getattr(config, "stall_timeout_seconds", 120.0)),
        "fileStabilitySeconds": int(getattr(config, "file_stability_seconds", 30)),
        "asrFullTranscribeMaxSeconds": getattr(config, "asr_full_transcribe_max_seconds", None),
        "leaveMultipartFilesSplit": mp_keep,
        "autoMergeMultipartMedia": not mp_keep,
        "isSubtitleMkvInjectionEnabled": bool(getattr(config, "inject_srt_into_mkv", True)),
        "suiteRoles": list(getattr(config, "suite_roles", _DEFAULT_SUITE_ROLES) or _DEFAULT_SUITE_ROLES),
        **{k: bool(getattr(config, attr, False)) for attr, k in _BOOL_MAP if k in PIPELINE_SETTINGS_KEYS},
    }
    tools = {
        **base_env,
        "domain": "tools",
        "aiEscalationMode": str(getattr(config, "ai_escalation_mode", "tiered") or "tiered"),
        "isTier4AutoEnabled": bool(getattr(config, "enable_tier4_auto", False)),
        **{k: str(getattr(config, attr, "") or "") for attr, k in _STR_MAP},
        "forensicToolPaths": {
            str(k): str(v)
            for k, v in (getattr(config, "forensic_tool_paths", None) or {}).items()
            if k != "python" and v
        },
    }
    return core, pipeline, tools, scrub_plaintext_secrets(dict(getattr(config, "_extra", None) or {}), remove_keys=True)


def apply_v2_to_config(config: Any, v2_data: Mapping[str, Any]) -> None:
    """Hydrates a `RedroomConfig` instance from a canonical v2 merged dictionary."""
    if v2_data.get("sourceDir"):
        config.source_dir = Path(str(v2_data["sourceDir"]))
        config.staging_dir = config.source_dir / ".staging"
    for attr, key in (
        ("staging_dir", "stagingDir"),
        ("processed_dir", "libraryDir"),
        ("scratch_dir", "scratchDir"),
        ("cache_dir", "cacheDir"),
    ):
        if v2_data.get(key):
            setattr(config, attr, Path(str(v2_data[key])))
    if v2_data.get("logDir"):
        config.log_dir, config._log_dir_explicit = Path(str(v2_data["logDir"])), True
    if isinstance(v2_data.get("mediaLibraries"), list):
        config.set_media_libraries(list(v2_data["mediaLibraries"]), persist=False)
    if v2_data.get("controlDeckPort") is not None:
        config.web_port = max(1024, min(65535, int(v2_data["controlDeckPort"])))
    if v2_data.get("webHost"):
        config.web_host = str(v2_data["webHost"]).strip()
    if v2_data.get("maxPathChars") is not None:
        config.max_path_limit = max(128, min(32767, int(v2_data["maxPathChars"])))
    if v2_data.get("density"):
        d = str(v2_data["density"]).strip().lower()
        config.ui_density = d if d in ("compact", "comfortable", "touch", "default") else "compact"
    for attr, key in (("theme_mode", "themeMode"), ("hash_file_placement", "hashFilePlacement")):
        if v2_data.get(key) is not None:
            setattr(config, attr, str(v2_data[key]).strip().lower() if key == "themeMode" else str(v2_data[key]))
    if v2_data.get("logRetentionDays") is not None:
        config.log_retention_days = max(1, int(v2_data["logRetentionDays"]))
    if v2_data.get("autoDeferCpuThresholdPercent") is not None:
        config.auto_defer_cpu_threshold_percent = float(v2_data["autoDeferCpuThresholdPercent"])
    for m_name, key in (
        ("set_process_priority", "taskPriorityClass"),
        ("set_tv_episode_ordering_source", "tvEpisodeOrderingSource"),
        ("set_subtitle_mode", "subtitleExtractionMode"),
        ("set_ai_escalation_mode", "aiEscalationMode"),
    ):
        if v2_data.get(key):
            getattr(config, m_name)(str(v2_data[key]), persist=False)
    if v2_data.get("subtitleDeliveryMode"):
        config.set_subtitle_delivery_mode(_delivery_v2_to_v1(v2_data["subtitleDeliveryMode"]), persist=False)
    if v2_data.get("isSubtitleMkvInjectionEnabled") is not None:
        config.inject_srt_into_mkv = bool(v2_data["isSubtitleMkvInjectionEnabled"])
    if v2_data.get("confidenceThresholdPercent") is not None:
        config.set_confidence_threshold(float(v2_data["confidenceThresholdPercent"]), persist=False)
    for attr, key in (
        ("movie_runtime_tolerance_pct", "movieRuntimeTolerancePercent"),
        ("tv_runtime_tolerance_pct", "tvRuntimeTolerancePercent"),
    ):
        if v2_data.get(key) is not None:
            val = float(v2_data[key])
            setattr(config, attr, max(0.02, min(0.50, val / 100.0 if val > 1.0 else val)))
    if v2_data.get("stallTimeoutSeconds") is not None:
        config.stall_timeout_seconds = max(5.0, float(v2_data["stallTimeoutSeconds"]))
    if v2_data.get("fileStabilitySeconds") is not None:
        config.file_stability_seconds = max(1, int(v2_data["fileStabilitySeconds"]))
    if "asrFullTranscribeMaxSeconds" in v2_data:
        asr_v = v2_data["asrFullTranscribeMaxSeconds"]
        config.asr_full_transcribe_max_seconds = float(asr_v) if asr_v is not None else None
    for attr, key in _BOOL_MAP:
        if v2_data.get(key) is not None:
            setattr(config, attr, bool(v2_data[key]))
    if v2_data.get("leaveMultipartFilesSplit") is not None:
        config.set_multipart_handling_mode(
            "keep_ptx" if bool(v2_data["leaveMultipartFilesSplit"]) else "merge", persist=False
        )
    elif v2_data.get("autoMergeMultipartMedia") is not None:
        config.set_multipart_handling_mode(
            "merge" if bool(v2_data["autoMergeMultipartMedia"]) else "keep_ptx", persist=False
        )
    for attr, key in _STR_MAP:
        if v2_data.get(key) is not None:
            setattr(config, attr, str(v2_data[key]).strip())
    if isinstance(v2_data.get("forensicToolPaths"), Mapping):
        config.forensic_tool_paths = {
            str(k).strip().lower(): str(v).strip()
            for k, v in v2_data["forensicToolPaths"].items()
            if str(k).strip() and str(v or "").strip()
        }
    if isinstance(v2_data.get("_extra"), Mapping):
        config._extra = dict(v2_data["_extra"])


@dataclass(frozen=True)
class SettingsBundleResult:
    """Merged v2 settings load result across core, pipeline, and tools splits."""

    merged: dict[str, Any]
    extra: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    migrated_from_v1: bool = False


class SettingsStoreV2:
    """Wraps `GranularSettingsStore` for `data/config/settings*.json` (v2) with DPAPI secret isolation."""

    def __init__(self, data_dir: str | Path, secrets_store: DpapiSecretsStore | None = None) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.store = GranularSettingsStore(self.data_dir)
        self.secrets_store = secrets_store or DpapiSecretsStore(self.data_dir)

    def has_v2_files(self) -> bool:
        return bool((self.store.config_dir / SETTINGS_FILE).exists())

    def _split_dict(
        self, v2_doc: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
        defaults = default_v2_settings(self.data_dir)
        base_env = {
            "$schema": SETTINGS_SCHEMA_URI,
            "schemaVersion": SETTINGS_SCHEMA_VERSION,
            "appId": "redroom",
            "updatedAtUtc": utc_iso_ms(),
        }
        core = {**base_env, **{k: v2_doc.get(k, defaults[k]) for k in CORE_SETTINGS_KEYS}}
        pipeline = {**base_env, "domain": "pipeline", **{k: v2_doc.get(k, defaults[k]) for k in PIPELINE_SETTINGS_KEYS}}
        tools = {**base_env, "domain": "tools", **{k: v2_doc.get(k, defaults[k]) for k in TOOLS_SETTINGS_KEYS}}
        extra = dict(v2_doc.get("_extra") or {}) if isinstance(v2_doc.get("_extra"), Mapping) else {}
        return core, pipeline, tools, scrub_plaintext_secrets(extra, remove_keys=True)

    def save_v2(
        self,
        core: Mapping[str, Any],
        pipeline: Mapping[str, Any],
        tools: Mapping[str, Any],
        *,
        extra: Mapping[str, Any] | None = None,
        create_snapshot: bool = True,
    ) -> Path:
        """Persists scrubbed `settings.json`, `settings.pipeline.json`, and `settings.tools.json` atomically."""
        primary = self.store.save_atomic(
            SETTINGS_FILE,
            scrub_plaintext_secrets(core, remove_keys=True),
            extra=scrub_plaintext_secrets(extra or {}, remove_keys=True),
            create_snapshot=create_snapshot,
        )
        self.store.save_atomic(
            PIPELINE_SETTINGS_FILE, scrub_plaintext_secrets(pipeline, remove_keys=True), create_snapshot=False
        )
        self.store.save_atomic(
            TOOLS_SETTINGS_FILE, scrub_plaintext_secrets(tools, remove_keys=True), create_snapshot=False
        )
        return Path(primary)

    def save_from_config(self, config: Any, *, create_snapshot: bool = True) -> Path:
        """Saves `RedroomConfig` into v2 `data/config/settings*.json` without plaintext secrets."""
        core, pipeline, tools, extra = config_to_v2_sections(config)
        return self.save_v2(core, pipeline, tools, extra=extra, create_snapshot=create_snapshot)

    def migrate_from_v1_config(self, legacy_path: str | Path) -> SettingsBundleResult:
        """Stepwise `v1 -> v2` migration from `config.json` into `data/config/settings*.json` + DPAPI."""
        raw = json.loads(Path(legacy_path).read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError(f"Legacy config at '{legacy_path}' must be a JSON object.")
        self.store.ensure_directories()
        self.store._write_snapshot_and_prune("config_v1", json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
        v2_doc = migrate_v1_payload_to_v2(raw, data_dir=self.data_dir, secrets_store=self.secrets_store)
        core, pipeline, tools, extra = self._split_dict(v2_doc)
        self.save_v2(core, pipeline, tools, extra=extra, create_snapshot=True)
        return SettingsBundleResult(merged=v2_doc, extra=extra, migrated_from_v1=True)

    def load_or_self_heal(self, legacy_config_path: Path | None = None) -> SettingsBundleResult:
        """Loads `data/config/settings*.json`, auto-migrating legacy `config.json` when v2 files are absent."""
        self.store.ensure_directories()
        if not (self.store.config_dir / SETTINGS_FILE).exists():
            v1_cand = legacy_config_path or (self.data_dir / "config.json")
            if v1_cand.exists():
                return self.migrate_from_v1_config(v1_cand)
        had_pipe, had_tools = (
            (self.store.config_dir / PIPELINE_SETTINGS_FILE).exists(),
            (self.store.config_dir / TOOLS_SETTINGS_FILE).exists(),
        )
        res_core = self.store.load_or_self_heal(
            SETTINGS_FILE,
            lambda: self._split_dict(default_v2_settings(self.data_dir))[0],
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            migrations={
                1: lambda doc: migrate_v1_payload_to_v2(doc, data_dir=self.data_dir, secrets_store=self.secrets_store)
            },
            known_keys=CORE_SETTINGS_KEYS,
        )
        core_doc, combined_extra, seeded_pipe, seeded_tools = dict(res_core.value), {}, {}, {}
        for k, v in dict(res_core.extra).items():
            if k == "_extra" and isinstance(v, Mapping):
                combined_extra.update(dict(v))
            elif k in PIPELINE_SETTINGS_KEYS:
                seeded_pipe[k] = v
            elif k in TOOLS_SETTINGS_KEYS:
                seeded_tools[k] = v
            elif extract_secrets_from_mapping({k: v}):
                for sk, sv in extract_secrets_from_mapping({k: v}).items():
                    self.secrets_store.set_secret(sk, sv)
            elif k in _V1_SNAKE_TO_V2:
                mk = _V1_SNAKE_TO_V2[k]
                (
                    seeded_pipe
                    if mk in PIPELINE_SETTINGS_KEYS
                    else (seeded_tools if mk in TOOLS_SETTINGS_KEYS else core_doc)
                )[mk] = v
            elif k not in _ENVELOPE_KEYS:
                combined_extra[k] = v
        res_pipe = self.store.load_or_self_heal(
            PIPELINE_SETTINGS_FILE,
            lambda: {**self._split_dict(default_v2_settings(self.data_dir))[1], **seeded_pipe},
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            known_keys=PIPELINE_SETTINGS_KEYS,
        )
        res_tools = self.store.load_or_self_heal(
            TOOLS_SETTINGS_FILE,
            lambda: {**self._split_dict(default_v2_settings(self.data_dir))[2], **seeded_tools},
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            known_keys=TOOLS_SETTINGS_KEYS,
        )
        for sub_res in (res_pipe, res_tools):
            for ek, ev in dict(sub_res.extra).items():
                if ek == "_extra" and isinstance(ev, Mapping):
                    combined_extra.update(dict(ev))
                elif ek not in _ENVELOPE_KEYS and not extract_secrets_from_mapping({ek: ev}):
                    combined_extra[ek] = ev
        merged = {**default_v2_settings(self.data_dir), **core_doc}
        merged.update(res_pipe.value if (had_pipe or not seeded_pipe) else seeded_pipe)
        merged.update(res_tools.value if (had_tools or not seeded_tools) else seeded_tools)
        merged = migrate_v1_payload_to_v2(merged, data_dir=self.data_dir, secrets_store=self.secrets_store)
        if combined_extra:
            merged["_extra"] = {
                **(merged.get("_extra") or {}),
                **scrub_plaintext_secrets(combined_extra, remove_keys=True),
            }
        warnings = [
            w for w in (res_core.diagnostic_warning, res_pipe.diagnostic_warning, res_tools.diagnostic_warning) if w
        ]
        for warn in warnings:
            logger.warning(warn)
        return SettingsBundleResult(
            merged=merged,
            extra=dict(merged.get("_extra") or {}),
            warnings=warnings,
            migrated_from_v1=bool(res_core.migrated_from_version == 1),
        )
