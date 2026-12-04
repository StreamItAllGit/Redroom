# @module: redroom.core.antigravity_bridge
# @purpose: Backward-compatible facade for Tier 1-4 AI disambiguation, runtime probes, and folder solving.
# @depends-on: shutil, sys, pathlib, redroom.core.config, redroom.features.ai
# @exports: STOPWORDS, clean_dialogue_fragment, extract_json_object, clean_ai_episode_title, AntigravityBridge
"""Compatibility facade delegating AntigravityBridge capabilities to `redroom.features.ai` slices."""

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import CONFIG, RedroomConfig
from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.features.ai import (
    batch_consult,
    candidate_pool,
    cli_runner,
    consult_ladder,
    folder_offline,
    folder_solver,
    runtime_discovery,
    sdk_consult,
    tool_registry,
    topology_scoring,
)
from redroom.features.ai.text_utils import (
    _VOBSUB_TIMESTAMP_RE,
    STOPWORDS,
    _hms_to_seconds,
    _seconds_to_hms,
    _seconds_to_hms_ms,
    _slice_vobsub_idx_to_window,
    clean_ai_episode_title,
    clean_dialogue_fragment,
    extract_json_object,
)

__all__ = [
    "STOPWORDS",
    "_VOBSUB_TIMESTAMP_RE",
    "AntigravityBridge",
    "_hms_to_seconds",
    "_seconds_to_hms",
    "_seconds_to_hms_ms",
    "_slice_vobsub_idx_to_window",
    "clean_ai_episode_title",
    "clean_dialogue_fragment",
    "extract_json_object",
    "shutil",
]


class AntigravityBridge:
    """Thin public facade over `redroom.features.ai.*` preserving method and mock compatibility."""

    _HOST_APPDATA = runtime_discovery.HOST_APPDATA
    _HOST_LOCALAPPDATA = runtime_discovery.HOST_LOCALAPPDATA
    _HOST_USERPROFILE = runtime_discovery.HOST_USERPROFILE
    _HOST_GEMINI_API_KEY = runtime_discovery.HOST_GEMINI_API_KEY
    _HOST_GOOGLE_API_KEY = runtime_discovery.HOST_GOOGLE_API_KEY

    def __init__(self, config: RedroomConfig | None = None, log_callback: Callable[[str], None] | None = None):
        self.config = config or CONFIG
        self.log_callback = log_callback
        self.antigravity_bin: Path | None = self.discover_agy_cli_binary(self.config)
        self._lazy_asr_engine: Any | None = None
        self._cli_mode_auto_supported: bool = True

    _is_gui_antigravity_binary = staticmethod(runtime_discovery.is_gui_antigravity_binary)
    _is_isolated_test_context = staticmethod(runtime_discovery.is_isolated_test_context)

    @classmethod
    def _resolve_env_gemini_api_key(cls, config: RedroomConfig | None = None) -> str:
        return runtime_discovery.resolve_env_gemini_api_key(
            config,
            host_gemini_key=cls._HOST_GEMINI_API_KEY,
            host_google_key=cls._HOST_GOOGLE_API_KEY,
        )

    @classmethod
    def discover_agy_cli_binary(cls, config: RedroomConfig | None = None) -> Path | None:
        return runtime_discovery.discover_agy_cli_binary(
            config,
            host_appdata=cls._HOST_APPDATA,
            host_localappdata=cls._HOST_LOCALAPPDATA,
            host_userprofile=cls._HOST_USERPROFILE,
        )

    @classmethod
    def discover_runtime_environment(
        cls,
        config: RedroomConfig | None = None,
        cli_bin_override: Path | None = None,
    ) -> dict[str, Any]:
        return runtime_discovery.discover_runtime_environment(config, cli_bin_override=cli_bin_override)

    def get_runtime_status(self) -> dict[str, Any]:
        refreshed_cli = self.discover_agy_cli_binary(self.config)
        if refreshed_cli is not None and self.antigravity_bin is None:
            self.antigravity_bin = refreshed_cli
        return self.discover_runtime_environment(self.config, cli_bin_override=self.antigravity_bin)

    def log(self, msg: str) -> None:
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
            return
        try:
            print(msg)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(str(msg).encode(enc, errors="replace").decode(enc, errors="replace"))

    def _resolve_gemini_api_key(self) -> str:
        return runtime_discovery.resolve_gemini_api_key(
            self.config,
            host_gemini_key=self._HOST_GEMINI_API_KEY,
            host_google_key=self._HOST_GOOGLE_API_KEY,
        )

    def _has_zero_key_sdk_backend(self) -> bool:
        return runtime_discovery.has_zero_key_sdk_backend(self.config)

    def _has_live_sdk_backend(self, api_key: str = "") -> bool:
        return runtime_discovery.has_live_sdk_backend(
            self.config,
            api_key=api_key,
            host_gemini_key=self._HOST_GEMINI_API_KEY,
            host_google_key=self._HOST_GOOGLE_API_KEY,
        )

    def _create_sdk_agent_config(self, agy_mod: Any, api_key: str, **common_kwargs: Any) -> Any:
        return cli_runner.create_sdk_agent_config(self, agy_mod, api_key, **common_kwargs)

    def _inspect_sandbox_image_via_sdk(self, image_path: Path, prompt_text: str, api_key: str = "") -> str:
        return cli_runner.inspect_sandbox_image_via_sdk(self, image_path, prompt_text, api_key=api_key)

    def _create_tier4_forensic_sandbox(
        self,
        *,
        source_path: Path | None = None,
        staged_mkv: Path | None = None,
        srt_files: list[Path] | None = None,
        folder_items: list[dict[str, Any]] | None = None,
        brief_snapshot: dict[str, Any] | None = None,
        api_key: str = "",
        sandbox_mode: str = "tier4_full",
    ) -> ForensicSandboxSession:
        return cli_runner.create_tier4_forensic_sandbox(
            self,
            source_path=source_path,
            staged_mkv=staged_mkv,
            srt_files=srt_files,
            folder_items=folder_items,
            brief_snapshot=brief_snapshot,
            api_key=api_key,
            sandbox_mode=sandbox_mode,
        )

    def test_connection(self) -> dict[str, Any]:
        return runtime_discovery.test_connection(self)

    def _invoke_agy_cli(
        self,
        prompt: str,
        *,
        tier_label: str = "AI CLI",
        timeout: float | None = 90.0,
        cwd: Path | None = None,
        add_dirs: list[Path] | None = None,
        heartbeat_callback: Callable[[float], None] | None = None,
        enable_agent_tools: bool = False,
        ipc_bridge: Any | None = None,
        heartbeat_interval_sec: float = 5.0,
    ) -> subprocess.CompletedProcess:
        return cli_runner.invoke_agy_cli(
            self,
            prompt,
            tier_label=tier_label,
            timeout=timeout,
            cwd=cwd,
            add_dirs=add_dirs,
            heartbeat_callback=heartbeat_callback,
            enable_agent_tools=enable_agent_tools,
            ipc_bridge=ipc_bridge,
            heartbeat_interval_sec=heartbeat_interval_sec,
        )

    def build_micro_prompt(
        self,
        show_or_movie_hint: str,
        filename: str,
        runtime_seconds: float,
        dialogue_samples: dict[str, str],
        candidates: list[dict[str, Any]],
        disc_tag: str | None = None,
    ) -> dict[str, Any]:
        return candidate_pool.build_micro_prompt(
            show_or_movie_hint, filename, runtime_seconds, dialogue_samples, candidates, disc_tag=disc_tag
        )

    _run_coro_sync = staticmethod(cli_runner.run_coro_sync)
    _enrich_from_candidate = staticmethod(candidate_pool.enrich_from_candidate)
    _discover_srt_files = staticmethod(candidate_pool.discover_srt_files)
    _load_clean_srt_entries = staticmethod(candidate_pool.load_clean_srt_entries)
    _register_candidate_in_pool = staticmethod(candidate_pool.register_candidate_in_pool)
    _normalize_resolution_type = staticmethod(candidate_pool.normalize_resolution_type)
    _lookup_candidate_in_pool = staticmethod(candidate_pool.lookup_candidate_in_pool)
    _dump_valid_json_list = staticmethod(candidate_pool.dump_valid_json_list)

    def _collect_sibling_mkvs(self, anchor_path: Path | None) -> list[Path]:
        return candidate_pool.collect_sibling_mkvs(anchor_path)

    def _build_investigative_tools(
        self,
        srt_entries: list[tuple[str, str]],
        source_path: Path | None,
        tmdb_client: Any | None,
        discovered_pool: dict[str, dict[str, Any]],
        *,
        include_extended_tools: bool = False,
        include_tier4_forensics: bool = False,
        srt_files: list[Path] | None = None,
        staged_dir: Path | None = None,
        staged_mkv: Path | None = None,
        folder_items: list[dict[str, Any]] | None = None,
        api_key: str = "",
        tool_telemetry: dict[str, Any] | None = None,
        forensic_sandbox: ForensicSandboxSession | None = None,
        vision_artifact_dir: Path | None = None,
    ) -> list[Callable[..., str]]:
        return tool_registry.build_investigative_tools(
            self,
            srt_entries,
            source_path,
            tmdb_client,
            discovered_pool,
            include_extended_tools=include_extended_tools,
            include_tier4_forensics=include_tier4_forensics,
            srt_files=srt_files,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
            api_key=api_key,
            tool_telemetry=tool_telemetry,
            forensic_sandbox=forensic_sandbox,
            vision_artifact_dir=vision_artifact_dir,
        )

    _build_disambig_schema = staticmethod(sdk_consult.build_disambig_schema)

    def _consult_via_sdk_tier(
        self,
        brief: dict[str, Any],
        api_key: str,
        tier: int = 1,
        target_confidence: float = 0.90,
        custom_tools: list[Callable[..., str]] | None = None,
        allowed_workspaces: list[str] | None = None,
        prior_hypothesis: dict[str, Any] | None = None,
        tool_telemetry: dict[str, Any] | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        discovered_pool: dict[str, dict[str, Any]] | None = None,
        forensic_sandbox: ForensicSandboxSession | None = None,
    ) -> dict[str, Any] | None:
        return sdk_consult.consult_via_sdk_tier(
            self,
            brief,
            api_key,
            tier=tier,
            target_confidence=target_confidence,
            custom_tools=custom_tools,
            allowed_workspaces=allowed_workspaces,
            prior_hypothesis=prior_hypothesis,
            tool_telemetry=tool_telemetry,
            progress_callback=progress_callback,
            discovered_pool=discovered_pool,
            forensic_sandbox=forensic_sandbox,
        )

    def _consult_via_sdk(self, brief: dict[str, Any], api_key: str) -> dict[str, Any] | None:
        return self._consult_via_sdk_tier(brief, api_key, tier=1)

    def _consult_batch_via_sdk(self, batch_brief: dict[str, Any], api_key: str) -> dict[str, dict[str, Any]] | None:
        return sdk_consult.consult_batch_via_sdk(self, batch_brief, api_key)

    _normalize_phrase = staticmethod(topology_scoring.normalize_phrase)
    _score_candidate_pool_deterministic = staticmethod(topology_scoring.score_candidate_pool_deterministic)
    _parse_optional_ts_sec = staticmethod(topology_scoring.parse_optional_ts_sec)
    _extract_segment_bounds_sec = staticmethod(topology_scoring.extract_segment_bounds_sec)
    _normalize_segment_timestamps_dict = staticmethod(topology_scoring.normalize_segment_timestamps_dict)
    _is_valid_topology_resolution = staticmethod(topology_scoring.is_valid_topology_resolution)

    def consult(
        self,
        brief: dict[str, Any],
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 60.0,
        *,
        escalation_mode: str | None = None,
        target_confidence: float | None = None,
        source_path: Path | None = None,
        staged_dir: Path | None = None,
        staged_mkv: Path | None = None,
        transcript_paths: list[Path] | None = None,
        tmdb_client: Any | None = None,
        folder_items: list[dict[str, Any]] | None = None,
        allow_compilation_split: bool = False,
        warn_if_unauthenticated: bool = False,
        max_tier_override: int | None = None,
        min_tier: int = 1,
    ) -> dict[str, Any]:
        return consult_ladder.consult(
            self,
            brief,
            progress_callback=progress_callback,
            current_pct=current_pct,
            escalation_mode=escalation_mode,
            target_confidence=target_confidence,
            source_path=source_path,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            transcript_paths=transcript_paths,
            tmdb_client=tmdb_client,
            folder_items=folder_items,
            allow_compilation_split=allow_compilation_split,
            warn_if_unauthenticated=warn_if_unauthenticated,
            max_tier_override=max_tier_override,
            min_tier=min_tier,
        )

    def _solve_folder_offline_deterministic(
        self, folder_items_payload: list[dict[str, Any]], shared_candidates: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return folder_offline.solve_folder_offline_deterministic(self, folder_items_payload, shared_candidates)

    def solve_folder(
        self,
        folder_items_payload: list[dict[str, Any]],
        shared_candidates: list[dict[str, Any]] | None = None,
        tmdb_client: Any | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        target_confidence: float | None = None,
        unleashed_tier4: bool = False,
    ) -> dict[str, Any]:
        return folder_solver.solve_folder(
            self,
            folder_items_payload,
            shared_candidates=shared_candidates,
            tmdb_client=tmdb_client,
            progress_callback=progress_callback,
            target_confidence=target_confidence,
            unleashed_tier4=unleashed_tier4,
        )

    def build_batch_micro_prompt(self, items_payload: list[dict[str, Any]]) -> dict[str, Any]:
        return batch_consult.build_batch_micro_prompt(items_payload)

    def consult_batch(
        self,
        batch_brief: dict[str, Any],
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 94.0,
    ) -> dict[str, dict[str, Any]]:
        return batch_consult.consult_batch(
            self, batch_brief, progress_callback=progress_callback, current_pct=current_pct
        )
