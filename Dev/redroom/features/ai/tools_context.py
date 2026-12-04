# @module: redroom.features.ai.tools_context
# @purpose: Shared forensic tool runtime context, MKV/SRT resolution, and call telemetry wrapper.
# @depends-on: dataclasses, functools, os, time, pathlib
# @exports: ForensicToolContext, build_tool_context, wrap_tools
"""Shared context dataclass, target/SRT path resolvers, and telemetry wrappers for AI forensic tools."""

import functools
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession


@dataclass
class ForensicToolContext:
    """Shared dependency and state bag for Tier 2-4 investigative AI tools."""

    bridge: Any
    srt_entries: list[tuple[str, str]]
    source_path: Path | None
    tmdb_client: Any | None
    discovered_pool: dict[str, dict[str, Any]]
    resolved_srt_files: list[Path]
    sibling_mkvs: list[Path]
    staged_dir: Path | None = None
    staged_mkv: Path | None = None
    folder_map_by_name: dict[str, dict[str, Any]] = field(default_factory=dict)
    api_key: str = ""
    tool_telemetry: dict[str, Any] | None = None
    forensic_sandbox: ForensicSandboxSession | None = None
    eff_vision_dir: Path | None = None

    def resolve_target_mkv(self, target_file: str = "") -> Path | None:
        """Resolves either the primary target MKV or a named sibling MKV inside the workspace."""
        t_clean = os.path.basename(str(target_file or "").strip())
        if not t_clean:
            if self.staged_mkv and Path(self.staged_mkv).exists():
                return Path(self.staged_mkv)
            if self.source_path and Path(self.source_path).exists():
                return Path(self.source_path)
            return self.sibling_mkvs[0] if self.sibling_mkvs else None

        t_low = t_clean.lower()
        if t_low in self.folder_map_by_name:
            fi_entry = self.folder_map_by_name[t_low]
            for p_key in ("source_path", "staged_mkv"):
                cand_p = fi_entry.get(p_key)
                if cand_p and Path(cand_p).exists():
                    return Path(cand_p)
        for sib in self.sibling_mkvs:
            if sib.name.lower() == t_low:
                return sib
        if self.source_path and Path(self.source_path).name.lower() == t_low and Path(self.source_path).exists():
            return Path(self.source_path)
        return None

    def resolve_srt_list_for_target(self, target_file: str = "") -> list[Path]:
        """Returns discovered `.srt` sidecar paths for the target or named sibling track."""
        t_clean = os.path.basename(str(target_file or "").strip()).lower()
        if t_clean and t_clean in self.folder_map_by_name:
            fi_sd = self.folder_map_by_name[t_clean].get("staged_dir")
            if fi_sd:
                return list(self.bridge._discover_srt_files(staged_dir=Path(fi_sd)))
        return self.resolved_srt_files


def build_tool_context(
    bridge: Any,
    srt_entries: list[tuple[str, str]],
    source_path: Path | None,
    tmdb_client: Any | None,
    discovered_pool: dict[str, dict[str, Any]],
    *,
    srt_files: list[Path] | None = None,
    staged_dir: Path | None = None,
    staged_mkv: Path | None = None,
    folder_items: list[dict[str, Any]] | None = None,
    api_key: str = "",
    tool_telemetry: dict[str, Any] | None = None,
    forensic_sandbox: ForensicSandboxSession | None = None,
    vision_artifact_dir: Path | None = None,
) -> ForensicToolContext:
    """Constructs a `ForensicToolContext` by discovering SRT sidecars and sibling MKVs."""
    eff_vision_dir = vision_artifact_dir or (forensic_sandbox.out_dir if forensic_sandbox is not None else None)
    resolved_srt_files = list(srt_files or [])
    if not resolved_srt_files and staged_dir:
        resolved_srt_files = bridge._discover_srt_files(staged_dir=staged_dir)
    sibling_mkvs = bridge._collect_sibling_mkvs(source_path)

    folder_map_by_name: dict[str, dict[str, Any]] = {}
    for fi in folder_items or []:
        fn_key = str(fi.get("filename") or "").strip().lower()
        if fn_key:
            folder_map_by_name[fn_key] = fi

    return ForensicToolContext(
        bridge=bridge,
        srt_entries=srt_entries,
        source_path=source_path,
        tmdb_client=tmdb_client,
        discovered_pool=discovered_pool,
        resolved_srt_files=resolved_srt_files,
        sibling_mkvs=sibling_mkvs,
        staged_dir=staged_dir,
        staged_mkv=staged_mkv,
        folder_map_by_name=folder_map_by_name,
        api_key=api_key,
        tool_telemetry=tool_telemetry,
        forensic_sandbox=forensic_sandbox,
        eff_vision_dir=eff_vision_dir,
    )


def wrap_tools(ctx: ForensicToolContext, fn_list: list[Callable[..., str]]) -> list[Callable[..., str]]:
    """Wraps forensic tool callables with telemetry counting and concise drawer call logging."""
    telemetry = ctx.tool_telemetry
    if telemetry is not None:
        telemetry.setdefault("used_tools", set())
        telemetry.setdefault("total_calls", 0)
    wrapped_out: list[Callable[..., str]] = []
    for raw_fn in fn_list:

        def _make_tracked(f_target: Callable[..., str]) -> Callable[..., str]:
            @functools.wraps(f_target)
            def _tracked(*args: Any, **kwargs: Any) -> str:
                if telemetry is not None:
                    telemetry["used_tools"].add(f_target.__name__)
                    telemetry["total_calls"] = int(telemetry.get("total_calls", 0)) + 1
                arg_bits: list[str] = []
                for a in args[:3]:
                    s_a = str(a)
                    arg_bits.append(repr(s_a[:37] + "..." if len(s_a) > 40 else s_a))
                for k_arg, v_arg in list(kwargs.items())[:3]:
                    s_v = str(v_arg)
                    s_v = s_v[:37] + "..." if len(s_v) > 40 else s_v
                    arg_bits.append(f"{k_arg}={s_v!r}")
                arg_preview = ", ".join(arg_bits)
                t_call0 = time.monotonic()
                out_str = f_target(*args, **kwargs)
                dt_ms = round((time.monotonic() - t_call0) * 1000.0)
                first_line = str(out_str or "").strip().splitlines()[0][:110] if out_str else "empty"
                ctx.bridge.log(f"  🛠️ [AI Tool] {f_target.__name__}({arg_preview}) -> {first_line} ({dt_ms}ms)")
                return out_str

            return _tracked

        wrapped_out.append(_make_tracked(raw_fn))
    return wrapped_out
