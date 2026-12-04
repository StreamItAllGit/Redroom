# @module: redroom.features.ai.cli_runner
# @purpose: SDK agent config construction, sandbox session setup, CLI invocation, and coroutine execution.
# @depends-on: asyncio, concurrent.futures, contextlib, inspect, os, re, subprocess, time, pathlib, forensic_sandbox
# @exports: create_sdk_agent_config, create_tier4_forensic_sandbox, invoke_agy_cli, run_coro_sync
"""SDK config builder, Tier 4 sandbox factory, `agy` CLI launcher, and async runner."""

import asyncio
import concurrent.futures
import contextlib
import inspect
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession


def run_coro_sync(
    coro: Any,
    timeout_sec: float | None = 45.0,
    abort_check: Callable[[], bool] | None = None,
) -> Any:
    """Runs an async coroutine safely whether or not an event loop is active in the current thread."""

    async def _guarded() -> Any:
        task = asyncio.ensure_future(coro)
        started = time.monotonic()
        while not task.done():
            if abort_check is not None and abort_check():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                raise TimeoutError("Aborted by user cancellation.")
            if timeout_sec is not None and (time.monotonic() - started) >= float(timeout_sec):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                raise TimeoutError(f"Timed out after {timeout_sec}s")
            done, _ = await asyncio.wait({task}, timeout=0.5)
            if done:
                break
        return await task

    try:
        asyncio.get_running_loop()
        loop_running = True
    except RuntimeError:
        loop_running = False

    if loop_running:
        ext_timeout = (float(timeout_sec) + 5.0) if timeout_sec is not None else None
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, _guarded()).result(timeout=ext_timeout)
    return asyncio.run(_guarded())


def create_sdk_agent_config(bridge: Any, agy_mod: Any, api_key: str, **common_kwargs: Any) -> Any:
    """Creates the appropriate official `google.antigravity` AgentConfig."""

    def _filter_for_cls(cls_target: Any, kw: dict[str, Any]) -> dict[str, Any]:
        try:
            sig = inspect.signature(cls_target)
            if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                return dict(kw)
            allowed_keys = set(sig.parameters.keys())
            return {k: v for k, v in kw.items() if k in allowed_keys}
        except (TypeError, ValueError):
            return dict(kw)

    eff_key = (api_key or bridge._resolve_gemini_api_key() or "").strip()
    if eff_key:
        filtered_local = _filter_for_cls(agy_mod.LocalAgentConfig, common_kwargs)
        return agy_mod.LocalAgentConfig(api_key=eff_key, **filtered_local)

    local_url = str(getattr(bridge.config, "ai_local_openai_url", "") or "").strip()
    if local_url and hasattr(agy_mod, "LocalOpenAIAgentConfig"):
        cls_cfg = agy_mod.LocalOpenAIAgentConfig
        sig_params = set(inspect.signature(cls_cfg).parameters.keys())
        filtered = _filter_for_cls(cls_cfg, common_kwargs)
        if "base_url" in sig_params:
            filtered["base_url"] = local_url
        model_name = str(getattr(bridge.config, "ai_local_model_name", "") or "").strip() or "gemma4:26b"
        if "model" in sig_params:
            filtered["model"] = model_name
        elif "model_name" in sig_params:
            filtered["model_name"] = model_name
        return cls_cfg(**filtered)

    litert_p = str(getattr(bridge.config, "ai_litert_model_path", "") or "").strip()
    if litert_p and Path(litert_p).exists() and hasattr(agy_mod, "LiteRTAgentConfig"):
        cls_cfg = agy_mod.LiteRTAgentConfig
        sig_params = set(inspect.signature(cls_cfg).parameters.keys())
        filtered = _filter_for_cls(cls_cfg, common_kwargs)
        if "model_path" in sig_params:
            filtered["model_path"] = litert_p
        return cls_cfg(**filtered)

    raise ValueError("No Gemini API key, Local OpenAI URL, or LiteRT model path configured for Antigravity SDK.")


def inspect_sandbox_image_via_sdk(bridge: Any, image_path: Path, prompt_text: str, api_key: str = "") -> str:
    """Multimodal vision callback for `ForensicSandboxSession.sandbox_inspect_image`."""
    if not bridge._has_live_sdk_backend(api_key):
        return ""
    import google.antigravity as agy
    from google.antigravity.hooks import policy

    prompt_parts: list[Any] = [
        str(prompt_text),
        agy.types.Image.from_file(str(image_path)),
    ]

    async def _vision_read() -> str:
        v_cfg = bridge._create_sdk_agent_config(
            agy,
            api_key,
            system_instructions="You are a forensic optical title-card, video-frame, and waveform image analyst.",
            capabilities=agy.types.CapabilitiesConfig(
                enable_subagents=False,
                enabled_tools=[agy.types.BuiltinTools.FINISH],
            ),
            policies=[policy.deny_all(), policy.allow("finish")],
            budget_config=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000),
        )
        async with agy.Agent(v_cfg) as v_agent:
            v_resp = await v_agent.chat(prompt_parts)
            return str((await v_resp.text()).strip())

    out_txt: str = bridge._run_coro_sync(
        _vision_read(),
        timeout_sec=45.0,
        abort_check=lambda: bool(getattr(bridge.config, "abort_subprocesses", False)),
    )
    return out_txt


def create_tier4_forensic_sandbox(
    bridge: Any,
    *,
    source_path: Path | None = None,
    staged_mkv: Path | None = None,
    srt_files: list[Path] | None = None,
    folder_items: list[dict[str, Any]] | None = None,
    brief_snapshot: dict[str, Any] | None = None,
    api_key: str = "",
    sandbox_mode: str = "tier4_full",
) -> ForensicSandboxSession:
    """Initializes and seeds an isolated forensic workspace (`tier3_readonly` or `tier4_full`) before launch."""
    primary_mkv: Path | None = None
    if staged_mkv and Path(staged_mkv).exists():
        primary_mkv = Path(staged_mkv)
    elif source_path and Path(source_path).exists():
        primary_mkv = Path(source_path)

    sibs = list(bridge._collect_sibling_mkvs(source_path))
    if source_path and Path(source_path).exists() and Path(source_path) not in sibs:
        sibs.insert(0, Path(source_path))

    v_cb = (
        (lambda img_p, q_txt: bridge._inspect_sandbox_image_via_sdk(img_p, q_txt, api_key=api_key))
        if bridge._has_live_sdk_backend(api_key)
        else None
    )
    session = ForensicSandboxSession(
        bridge.config,
        target_mkv=primary_mkv,
        sibling_mkvs=sibs,
        srt_files=srt_files,
        folder_items=folder_items,
        brief_snapshot=brief_snapshot,
        vision_callback=v_cb,
        log_callback=bridge.log,
        sandbox_mode=sandbox_mode,
    )
    return session.setup()


def _resolve_cli_dirs(add_dirs: list[Path] | None) -> list[str]:
    """Resolves unique existing directory paths for CLI `--add-dir` flags."""
    resolved_dirs: list[str] = []
    for d in add_dirs or []:
        if d:
            with contextlib.suppress(OSError):
                rd = str(Path(d).resolve())
                if rd not in resolved_dirs:
                    resolved_dirs.append(rd)
    return resolved_dirs


def _prepare_cli_prompt(
    bridge: Any,
    prompt: str,
    cwd: Path | None,
    resolved_dirs: list[str],
) -> tuple[str, Path | None]:
    """Spills oversized CLI prompts into a temporary brief file and registers its parent dir."""
    if len(prompt) <= 18000:
        return prompt, None
    spill_parent = Path(cwd) if (cwd and Path(cwd).exists()) else Path(bridge.config.scratch_dir)
    spill_parent.mkdir(parents=True, exist_ok=True)
    brief_file = spill_parent / f"agy_cli_brief_p{os.getpid()}_{int(time.time() * 1000)}.txt"
    brief_file.write_text(prompt, encoding="utf-8")
    sp_str = str(spill_parent.resolve())
    if sp_str not in resolved_dirs:
        resolved_dirs.append(sp_str)
    effective_prompt = (
        f"Read the complete forensic media disambiguation brief in '{brief_file}' "
        "and follow its instructions strictly. Output ONLY valid JSON with no markdown prose."
    )
    return effective_prompt, brief_file


def _build_agy_cli_cmd(
    bridge: Any,
    exe_str: str,
    effective_prompt: str,
    resolved_dirs: list[str],
    enable_agent_tools: bool,
) -> list[str]:
    """Assembles the headless `agy` CLI command-line argument list."""
    cmd: list[str] = [exe_str, "--disable-slash-commands", "--output-format", "text"]
    if enable_agent_tools:
        if getattr(bridge, "_cli_mode_auto_supported", True):
            cmd.extend(["--mode", "auto", "--dangerously-skip-permissions"])
        else:
            cmd.extend(["--dangerously-skip-permissions"])
    for rd in resolved_dirs:
        cmd.extend(["--add-dir", rd])
    cmd.extend(["-p", effective_prompt])
    return cmd


def _make_cli_stream_callbacks(
    bridge: Any,
    tier_label: str,
    exe_name: str,
    heartbeat_interval_sec: float,
    heartbeat_callback: Callable[[float], None] | None,
    ipc_bridge: Any | None,
    t0: float,
) -> tuple[Callable[[str], None], Callable[[float], None]]:
    """Creates stdout line-filtering and heartbeat callbacks for a running `agy` CLI call."""
    last_bucket = [0]
    last_stream_ts = [t0]
    ansi_re = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
    hb_step = max(1, round(float(heartbeat_interval_sec or 5.0)))
    json_keys = (
        '"matched_id"',
        '"resolution_type"',
        '"segments"',
        '"resolutions"',
        '"confidence"',
        '"reasoning"',
    )

    def _on_cli_line(raw_line: str) -> None:
        last_stream_ts[0] = time.monotonic()
        cleaned = ansi_re.sub("", str(raw_line or "")).strip()
        if not cleaned:
            return
        if "--mode auto is not available" in cleaned.lower():
            bridge._cli_mode_auto_supported = False
            return
        if cleaned.startswith(("{", "}", "[", "]", '"')) and any(k in cleaned for k in json_keys):
            return
        if cleaned in ("{", "}", "[", "]", "```", "```json"):
            return
        if cleaned.startswith('"') and cleaned.rstrip(",").endswith(('"', "true", "false", "null")):
            return
        bridge.log(f"  💬 [{tier_label}] {cleaned[:220]}")

    def _cli_hb(elapsed: float) -> None:
        bucket = int(elapsed) // hb_step
        if bucket > last_bucket[0]:
            last_bucket[0] = bucket
            latest_act = last_stream_ts[0]
            if ipc_bridge is not None and hasattr(ipc_bridge, "get_last_activity_monotonic"):
                with contextlib.suppress(TypeError, ValueError, OSError):
                    latest_act = max(latest_act, float(ipc_bridge.get_last_activity_monotonic() or 0.0))
            silent_for = time.monotonic() - latest_act
            if silent_for >= max(1.0, hb_step - 0.75):
                calls_n = int(getattr(ipc_bridge, "call_count", 0) or 0) if ipc_bridge is not None else 0
                calls_note = f", {calls_n} tool call(s)" if calls_n > 0 else ""
                bridge.log(f"  ⏳ [{tier_label}] {exe_name} thinking ({int(elapsed)}s elapsed{calls_note})...")
        if heartbeat_callback and callable(heartbeat_callback):
            heartbeat_callback(elapsed)

    return _on_cli_line, _cli_hb


def _log_cli_completion(
    bridge: Any,
    tier_label: str,
    exe_name: str,
    res: subprocess.CompletedProcess,
    dt: float,
    ipc_bridge: Any | None,
) -> None:
    """Updates CLI capability flags and emits completion or error telemetry."""
    if "--mode auto is not available" in ((res.stdout or "") + "\n" + (res.stderr or "")).lower():
        bridge._cli_mode_auto_supported = False
    if res.returncode == 0:
        out_chars = len((res.stdout or "").strip())
        calls_n = int(getattr(ipc_bridge, "call_count", 0) or 0) if ipc_bridge is not None else 0
        calls_note = f", {calls_n} IPC tool call(s)" if calls_n > 0 else ""
        bridge.log(f"  ✅ [{tier_label}] {exe_name} completed in {dt:.1f}s ({out_chars:,} output chars{calls_note}).")
    else:
        err_txt = ((res.stderr or "") or (res.stdout or "")).strip()[:220].replace("\n", " ")
        bridge.log(f"  ⚠️ [{tier_label}] {exe_name} exited with code {res.returncode} after {dt:.1f}s: {err_txt}")


def invoke_agy_cli(
    bridge: Any,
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
    """Invokes standalone `agy` CLI headlessly and streams readable telemetry lines and heartbeats."""
    if not bridge.antigravity_bin:
        raise FileNotFoundError("Standalone Antigravity CLI binary is not configured.")
    exe_str = str(bridge.antigravity_bin)
    exe_name = Path(exe_str).name
    resolved_dirs = _resolve_cli_dirs(add_dirs)

    brief_file: Path | None = None
    try:
        effective_prompt, brief_file = _prepare_cli_prompt(bridge, prompt, cwd, resolved_dirs)
        cmd = _build_agy_cli_cmd(bridge, exe_str, effective_prompt, resolved_dirs, enable_agent_tools)

        spill_note = f", brief file {brief_file.name}" if brief_file else ""
        mode_note = ", agent-tools=ON" if enable_agent_tools else ""
        bridge.log(f"  🚀 [{tier_label}] Launching {exe_name} (-p {len(prompt):,} chars{spill_note}{mode_note})...")
        t0 = time.monotonic()
        on_cli_line, cli_hb = _make_cli_stream_callbacks(
            bridge, tier_label, exe_name, heartbeat_interval_sec, heartbeat_callback, ipc_bridge, t0
        )

        eff_stall = 1800.0 if timeout is None else max(float(timeout), 90.0)
        run_kw: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "timeout": timeout,
            "heartbeat_callback": cli_hb,
            "line_callback": on_cli_line,
            "stall_timeout": eff_stall,
        }
        if ipc_bridge is not None and hasattr(ipc_bridge, "get_last_activity_monotonic"):
            run_kw["external_activity_probe"] = ipc_bridge.get_last_activity_monotonic
        if cwd is not None:
            run_kw["cwd"] = str(cwd)

        res: subprocess.CompletedProcess = bridge.config.run_cmd(cmd, **run_kw)
        _log_cli_completion(bridge, tier_label, exe_name, res, time.monotonic() - t0, ipc_bridge)
        return res
    finally:
        if brief_file is not None:
            with contextlib.suppress(OSError):
                brief_file.unlink(missing_ok=True)
