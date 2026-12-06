# @module: redroom.core.settings_v2
# @purpose: Wrapped Foundation GranularSettingsStore (data/config/settings*.json v2) with DPAPI split.
# @depends-on: json, logging, pathlib, foundation_core.locks, foundation_core.settings, secrets_dpapi, settings_v2_*
# @exports: SETTINGS_SCHEMA_VERSION, SettingsBundleResult, SettingsStoreV2, migrate_v1_payload_to_v2
"""Atomic 4-domain v2 granular settings store (core, pipeline, tools, ai) with DPAPI isolation."""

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
from redroom.core.settings_v2_codec import (
    apply_v030_config_patch,
    apply_v2_to_config,
    config_to_v2_all_sections,
    config_to_v2_sections,
    migrate_v1_payload_to_v2,
    serialize_v030_config_fields,
)
from redroom.core.settings_v2_schema import (
    _ALL_KNOWN_KEYS,
    _ENVELOPE_KEYS,
    _V1_SNAKE_TO_V2,
    AI_SETTINGS_FILE,
    AI_SETTINGS_KEYS,
    CORE_SETTINGS_KEYS,
    PIPELINE_SETTINGS_FILE,
    PIPELINE_SETTINGS_KEYS,
    SETTINGS_FILE,
    SETTINGS_SCHEMA_URI,
    SETTINGS_SCHEMA_VERSION,
    TOOLS_SETTINGS_FILE,
    TOOLS_SETTINGS_KEYS,
    default_v2_settings,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettingsBundleResult:
    """Merged v2 settings load result across core, pipeline, tools, and ai splits."""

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

    def _split_sections(
        self, v2_doc: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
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
        ai = {**base_env, "domain": "ai", **{k: v2_doc.get(k, defaults[k]) for k in AI_SETTINGS_KEYS}}
        extra = dict(v2_doc.get("_extra") or {}) if isinstance(v2_doc.get("_extra"), Mapping) else {}
        return core, pipeline, tools, ai, scrub_plaintext_secrets(extra, remove_keys=True)

    def _split_dict(
        self, v2_doc: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
        core, pipeline, tools, _ai, extra = self._split_sections(v2_doc)
        return core, pipeline, tools, extra

    def _raw_keys(self, filename: str) -> set[str]:
        path = self.store.config_dir / filename
        if not path.exists():
            return set()
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Ignoring unreadable settings keys scan for %s: %s", filename, exc)
            return set()
        return set(doc.keys()) if isinstance(doc, Mapping) else set()

    def _route_extra_entries(
        self,
        raw_extra: Mapping[str, Any],
        core_doc: dict[str, Any],
        seeded_pipe: dict[str, Any],
        seeded_tools: dict[str, Any],
        seeded_ai: dict[str, Any],
        combined_extra: dict[str, Any],
    ) -> None:
        buckets = {
            PIPELINE_SETTINGS_KEYS: seeded_pipe,
            TOOLS_SETTINGS_KEYS: seeded_tools,
            AI_SETTINGS_KEYS: seeded_ai,
        }
        for k, v in dict(raw_extra).items():
            if k == "_extra" and isinstance(v, Mapping):
                combined_extra.update(dict(v))
                continue
            secrets_found = extract_secrets_from_mapping({k: v})
            if secrets_found:
                for sk, sv in secrets_found.items():
                    self.secrets_store.set_secret(sk, sv)
                continue
            mk = _V1_SNAKE_TO_V2.get(k, k) if (k in _V1_SNAKE_TO_V2 or k in _ALL_KNOWN_KEYS) else None
            if mk is not None:
                dest = next((b for keys, b in buckets.items() if mk in keys), core_doc)
                dest.setdefault(mk, v)
            elif k not in _ENVELOPE_KEYS:
                combined_extra[k] = v

    def save_v2(
        self,
        core: Mapping[str, Any],
        pipeline: Mapping[str, Any],
        tools: Mapping[str, Any],
        *,
        ai: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
        create_snapshot: bool = True,
    ) -> Path:
        """Persists scrubbed `settings*.json` domains (`core`, `pipeline`, `tools`, `ai`) atomically."""
        ai_doc = ai if ai is not None else self._split_sections(default_v2_settings(self.data_dir))[3]
        primary = self.store.save_atomic(
            SETTINGS_FILE,
            scrub_plaintext_secrets(core, remove_keys=True),
            extra=scrub_plaintext_secrets(extra or {}, remove_keys=True),
            create_snapshot=create_snapshot,
        )
        for filename, payload in (
            (PIPELINE_SETTINGS_FILE, pipeline),
            (TOOLS_SETTINGS_FILE, tools),
            (AI_SETTINGS_FILE, ai_doc),
        ):
            self.store.save_atomic(filename, scrub_plaintext_secrets(payload, remove_keys=True), create_snapshot=False)
        return Path(primary)

    def save_from_config(self, config: Any, *, create_snapshot: bool = True) -> Path:
        """Saves `RedroomConfig` into v2 `data/config/settings*.json` without plaintext secrets."""
        core, pipeline, tools, ai, extra = config_to_v2_all_sections(config)
        return self.save_v2(core, pipeline, tools, ai=ai, extra=extra, create_snapshot=create_snapshot)

    def migrate_from_v1_config(self, legacy_path: str | Path) -> SettingsBundleResult:
        """Stepwise `v1 -> v2` migration from `config.json` into `data/config/settings*.json` + DPAPI."""
        raw = json.loads(Path(legacy_path).read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError(f"Legacy config at '{legacy_path}' must be a JSON object.")
        self.store.ensure_directories()
        self.store._write_snapshot_and_prune("config_v1", json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
        v2_doc = migrate_v1_payload_to_v2(raw, data_dir=self.data_dir, secrets_store=self.secrets_store)
        core, pipeline, tools, ai, extra = self._split_sections(v2_doc)
        self.save_v2(core, pipeline, tools, ai=ai, extra=extra, create_snapshot=True)
        return SettingsBundleResult(merged=v2_doc, extra=extra, migrated_from_v1=True)

    def load_or_self_heal(self, legacy_config_path: Path | None = None) -> SettingsBundleResult:
        """Loads `data/config/settings*.json`, auto-migrating legacy `config.json` when v2 files are absent."""
        self.store.ensure_directories()
        if not (self.store.config_dir / SETTINGS_FILE).exists():
            v1_cand = legacy_config_path or (self.data_dir / "config.json")
            if v1_cand.exists():
                return self.migrate_from_v1_config(v1_cand)
        had_pipe = (self.store.config_dir / PIPELINE_SETTINGS_FILE).exists()
        had_tools = (self.store.config_dir / TOOLS_SETTINGS_FILE).exists()
        had_ai = (self.store.config_dir / AI_SETTINGS_FILE).exists()
        raw_tools_keys = self._raw_keys(TOOLS_SETTINGS_FILE) if had_tools else set()
        raw_ai_keys = self._raw_keys(AI_SETTINGS_FILE) if had_ai else set()

        def_core, def_pipe, def_tools, def_ai, _ = self._split_sections(default_v2_settings(self.data_dir))
        res_core = self.store.load_or_self_heal(
            SETTINGS_FILE,
            lambda: def_core,
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            migrations={
                1: lambda doc: migrate_v1_payload_to_v2(doc, data_dir=self.data_dir, secrets_store=self.secrets_store)
            },
            known_keys=CORE_SETTINGS_KEYS,
        )
        core_doc = dict(res_core.value)
        combined_extra: dict[str, Any] = {}
        seeded_pipe: dict[str, Any] = {}
        seeded_tools: dict[str, Any] = {}
        seeded_ai: dict[str, Any] = {}
        self._route_extra_entries(res_core.extra, core_doc, seeded_pipe, seeded_tools, seeded_ai, combined_extra)

        res_pipe = self.store.load_or_self_heal(
            PIPELINE_SETTINGS_FILE,
            lambda: {**def_pipe, **seeded_pipe},
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            known_keys=PIPELINE_SETTINGS_KEYS,
        )
        res_tools = self.store.load_or_self_heal(
            TOOLS_SETTINGS_FILE,
            lambda: {**def_tools, **seeded_tools},
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            known_keys=TOOLS_SETTINGS_KEYS,
        )
        for sub_res in (res_pipe, res_tools):
            self._route_extra_entries(sub_res.extra, core_doc, seeded_pipe, seeded_tools, seeded_ai, combined_extra)
        res_ai = self.store.load_or_self_heal(
            AI_SETTINGS_FILE,
            lambda: {**def_ai, **seeded_ai},
            current_schema_version=SETTINGS_SCHEMA_VERSION,
            known_keys=AI_SETTINGS_KEYS,
        )
        self._route_extra_entries(res_ai.extra, core_doc, seeded_pipe, seeded_tools, seeded_ai, combined_extra)

        merged = {**default_v2_settings(self.data_dir), **core_doc}
        merged.update(res_pipe.value if (had_pipe or not seeded_pipe) else seeded_pipe)
        merged.update(res_tools.value if (had_tools or not seeded_tools) else seeded_tools)
        for tk, tv in seeded_tools.items():
            if not had_tools or tk not in raw_tools_keys:
                merged[tk] = tv
        merged.update(res_ai.value if (had_ai or not seeded_ai) else seeded_ai)
        for ak, av in seeded_ai.items():
            if not had_ai or ak not in raw_ai_keys:
                merged[ak] = av
        merged = migrate_v1_payload_to_v2(merged, data_dir=self.data_dir, secrets_store=self.secrets_store)
        if combined_extra:
            merged["_extra"] = {
                **(merged.get("_extra") or {}),
                **scrub_plaintext_secrets(combined_extra, remove_keys=True),
            }
        warnings = [
            w
            for w in (
                res_core.diagnostic_warning,
                res_pipe.diagnostic_warning,
                res_tools.diagnostic_warning,
                res_ai.diagnostic_warning,
            )
            if w
        ]
        for warn in warnings:
            logger.warning(warn)
        return SettingsBundleResult(
            merged=merged,
            extra=dict(merged.get("_extra") or {}),
            warnings=warnings,
            migrated_from_v1=bool(res_core.migrated_from_version == 1),
        )


__all__ = [
    "AI_SETTINGS_FILE",
    "AI_SETTINGS_KEYS",
    "CORE_SETTINGS_KEYS",
    "PIPELINE_SETTINGS_KEYS",
    "SETTINGS_FILE",
    "SETTINGS_SCHEMA_URI",
    "SETTINGS_SCHEMA_VERSION",
    "TOOLS_SETTINGS_FILE",
    "TOOLS_SETTINGS_KEYS",
    "SettingsBundleResult",
    "SettingsStoreV2",
    "apply_v030_config_patch",
    "apply_v2_to_config",
    "config_to_v2_all_sections",
    "config_to_v2_sections",
    "default_v2_settings",
    "migrate_v1_payload_to_v2",
    "serialize_v030_config_fields",
]
