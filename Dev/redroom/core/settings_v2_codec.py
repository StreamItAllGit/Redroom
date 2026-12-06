# @module: redroom.core.settings_v2_codec
# @purpose: Migration, serialization, and RedroomConfig hydration helpers for v2 granular settings.
# @depends-on: collections, pathlib, typing, foundation_core.locks, config_options, secrets_dpapi, settings_v2_schema
# @exports: migrate_v1_payload_to_v2, config_to_v2_sections, config_to_v2_all_sections, apply_v2_to_config
"""V1 -> V2 migration and RedroomConfig <-> JSON section serialization helpers."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from foundation_core.locks import utc_iso_ms
from redroom.core.secrets_dpapi import DpapiSecretsStore, extract_secrets_from_mapping, scrub_plaintext_secrets
from redroom.core.settings_v2_schema import (
    _ALL_KNOWN_KEYS,
    _BOOL_MAP,
    _DEFAULT_SUITE_ROLES,
    _ENVELOPE_KEYS,
    _STR_MAP,
    _V1_SNAKE_TO_V2,
    PIPELINE_SETTINGS_KEYS,
    SETTINGS_SCHEMA_URI,
    SETTINGS_SCHEMA_VERSION,
    default_v2_settings,
    normalize_ordering_map,
    normalize_tv_ordering_source,
)


def _normalize_delivery_v2(raw: Any) -> str:
    norm = str(raw or "sidecar_and_inject").strip().lower()
    if norm in ("inject_only", "inject_mkv", "inject", "mkv_only", "embedded"):
        return "inject_mkv"
    return "sidecar_only" if norm in ("sidecar_only", "sidecar", "sidecars", "external") else "sidecar_and_inject"


def _delivery_v2_to_v1(raw: Any) -> str:
    v2 = _normalize_delivery_v2(raw)
    return "inject_only" if v2 == "inject_mkv" else ("sidecar_only" if v2 == "sidecar_only" else "both")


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
    out["tvEpisodeOrderingSource"] = normalize_tv_ordering_source(out.get("tvEpisodeOrderingSource"))
    out["perShowOrderingMap"] = normalize_ordering_map(out.get("perShowOrderingMap"))
    out["libraryOrderingOverrides"] = normalize_ordering_map(out.get("libraryOrderingOverrides"), is_path=True)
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


def config_to_v2_all_sections(
    config: Any,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Splits a `RedroomConfig` instance into `(core, pipeline, tools, ai, extra)` v2 dictionaries."""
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
        "isConsoleHidden": bool(getattr(config, "hide_console_window", False)),
        "isLocalhostTrusted": bool(getattr(config, "trust_localhost", True)),
        "isTailscaleHeadersTrusted": bool(getattr(config, "trust_tailscale_headers", True)),
    }
    pipeline = {
        **base_env,
        "domain": "pipeline",
        "tvEpisodeOrderingSource": normalize_tv_ordering_source(
            getattr(config, "tv_episode_ordering_source", "tvdb_aired")
        ),
        "perShowOrderingMap": normalize_ordering_map(getattr(config, "per_show_ordering_map", None)),
        "libraryOrderingOverrides": normalize_ordering_map(
            getattr(config, "library_ordering_overrides", None), is_path=True
        ),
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
        "autoDeferCpuThresholdPercent": float(getattr(config, "auto_defer_cpu_threshold_percent", 65.0) or 65.0),
        "taskPriorityClass": str(getattr(config, "process_priority_name", "normal") or "normal"),
        "hashFilePlacement": str(getattr(config, "hash_file_placement", "SidecarBeside") or "SidecarBeside"),
        "logRetentionDays": int(getattr(config, "log_retention_days", 30) or 30),
        "shouldAutoAlignSisterApps": bool(getattr(config, "auto_align_with_sister_apps", False)),
        "forensicToolPaths": {
            str(k): str(v)
            for k, v in (getattr(config, "forensic_tool_paths", None) or {}).items()
            if k != "python" and v
        },
    }
    ai = {
        **base_env,
        "domain": "ai",
        "aiProviderKind": str(getattr(config, "ai_provider_kind", "auto") or "auto"),
        "aiEscalationMode": str(getattr(config, "ai_escalation_mode", "tiered") or "tiered"),
        "isTier4AutoEnabled": bool(getattr(config, "enable_tier4_auto", False)),
        **{k: str(getattr(config, attr, "") or "") for attr, k in _STR_MAP},
        "isSmartGopBoundaryCutEnabled": bool(getattr(config, "enable_smart_gop_cut", False)),
        "libraryHealAutonomyProfile": str(getattr(config, "library_heal_autonomy_profile", "manual") or "manual"),
        "miniMediaCacheLimitGb": float(getattr(config, "mini_media_cache_limit_gb", 2.0) or 2.0),
        "isMcpServerEnabled": bool(getattr(config, "enable_mcp_server", True)),
        "mcpTransportMode": str(getattr(config, "mcp_transport_mode", "dual") or "dual"),
    }
    extra = scrub_plaintext_secrets(dict(getattr(config, "_extra", None) or {}), remove_keys=True)
    return core, pipeline, tools, ai, extra


def config_to_v2_sections(config: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Backward-compatible 4-tuple adapter returning `(core, pipeline, tools, extra)`."""
    core, pipeline, tools, _ai, extra = config_to_v2_all_sections(config)
    return core, pipeline, tools, extra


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
        ("set_ai_provider_kind", "aiProviderKind"),
        ("set_library_heal_autonomy_profile", "libraryHealAutonomyProfile"),
    ):
        if v2_data.get(key):
            getattr(config, m_name)(str(v2_data[key]), persist=False)
    if isinstance(v2_data.get("perShowOrderingMap"), Mapping):
        config.per_show_ordering_map = normalize_ordering_map(v2_data["perShowOrderingMap"])
    if isinstance(v2_data.get("libraryOrderingOverrides"), Mapping):
        config.library_ordering_overrides = normalize_ordering_map(v2_data["libraryOrderingOverrides"], is_path=True)
    if v2_data.get("mcpTransportMode"):
        config.mcp_transport_mode = str(v2_data["mcpTransportMode"])
    if v2_data.get("miniMediaCacheLimitGb") is not None:
        config.mini_media_cache_limit_gb = float(v2_data["miniMediaCacheLimitGb"])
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


def serialize_v030_config_fields(config: Any) -> dict[str, Any]:
    """Serializes v0.3.0 ordering-map and AI-domain fields in both snake_case and camelCase."""
    pairs = (
        ("per_show_ordering_map", "perShowOrderingMap", dict(getattr(config, "per_show_ordering_map", {}) or {})),
        (
            "library_ordering_overrides",
            "libraryOrderingOverrides",
            dict(getattr(config, "library_ordering_overrides", {}) or {}),
        ),
        ("ai_provider_kind", "aiProviderKind", str(getattr(config, "ai_provider_kind", "auto") or "auto")),
        ("enable_smart_gop_cut", "isSmartGopBoundaryCutEnabled", bool(getattr(config, "enable_smart_gop_cut", False))),
        (
            "library_heal_autonomy_profile",
            "libraryHealAutonomyProfile",
            str(getattr(config, "library_heal_autonomy_profile", "manual") or "manual"),
        ),
        (
            "mini_media_cache_limit_gb",
            "miniMediaCacheLimitGb",
            float(getattr(config, "mini_media_cache_limit_gb", 2.0) or 2.0),
        ),
        ("enable_mcp_server", "isMcpServerEnabled", bool(getattr(config, "enable_mcp_server", True))),
        ("mcp_transport_mode", "mcpTransportMode", str(getattr(config, "mcp_transport_mode", "dual") or "dual")),
    )
    out: dict[str, Any] = {}
    for snake_k, camel_k, val in pairs:
        out[snake_k] = val
        out[camel_k] = val
    return out


def apply_v030_config_patch(config: Any, patch_data: Mapping[str, Any]) -> None:
    """Applies v0.3.0 ordering-map and AI-domain patch fields from HTTP config update payloads."""
    for snake_k, camel_k in (
        ("per_show_ordering_map", "perShowOrderingMap"),
        ("library_ordering_overrides", "libraryOrderingOverrides"),
    ):
        val = patch_data.get(snake_k) if snake_k in patch_data else patch_data.get(camel_k)
        if isinstance(val, Mapping):
            setattr(config, snake_k, dict(val))
    for snake_k, camel_k, setter_n in (
        ("ai_provider_kind", "aiProviderKind", "set_ai_provider_kind"),
        ("library_heal_autonomy_profile", "libraryHealAutonomyProfile", "set_library_heal_autonomy_profile"),
    ):
        raw_s = patch_data.get(snake_k) or patch_data.get(camel_k)
        if raw_s:
            getattr(config, setter_n)(str(raw_s), persist=False)
    for snake_k, camel_k in (
        ("enable_smart_gop_cut", "isSmartGopBoundaryCutEnabled"),
        ("enable_mcp_server", "isMcpServerEnabled"),
    ):
        if snake_k in patch_data or camel_k in patch_data:
            raw_b = patch_data.get(snake_k) if snake_k in patch_data else patch_data.get(camel_k)
            setattr(config, snake_k, bool(raw_b))
    raw_cache = (
        patch_data.get("mini_media_cache_limit_gb")
        if "mini_media_cache_limit_gb" in patch_data
        else patch_data.get("miniMediaCacheLimitGb")
    )
    if raw_cache is not None:
        config.mini_media_cache_limit_gb = float(raw_cache)
    raw_mcp = patch_data.get("mcp_transport_mode") or patch_data.get("mcpTransportMode")
    if raw_mcp:
        config.mcp_transport_mode = str(raw_mcp)
