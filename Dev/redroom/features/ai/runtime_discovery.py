# @module: redroom.features.ai.runtime_discovery
# @purpose: Antigravity SDK, standalone CLI, API key discovery, and live connection probes.
# @depends-on: contextlib, os, shutil, subprocess, sys, time, pathlib, redroom.core.config
# @exports: is_gui_antigravity_binary, is_isolated_test_context, discover_agy_cli_binary, test_connection
"""Runtime environment discovery, credential resolution, and connectivity testing for AI backends."""

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from redroom.core.config import CONFIG, RedroomConfig

HOST_APPDATA = os.path.normcase(os.environ.get("APPDATA", "").strip())
HOST_LOCALAPPDATA = os.path.normcase(os.environ.get("LOCALAPPDATA", "").strip())
HOST_USERPROFILE = os.path.normcase(os.environ.get("USERPROFILE", "").strip())
HOST_GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
HOST_GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()


def is_gui_antigravity_binary(candidate: Path) -> bool:
    """Returns True if `candidate` is an Electron/GUI desktop launcher rather than a headless CLI."""
    norm = str(candidate).replace("/", "\\").lower()
    name = candidate.name.lower()
    if "antigravity-ide" in name or "\\antigravity ide\\" in norm:
        return True
    if name == "language_server.exe":
        return True
    if name == "antigravity.exe" and "\\programs\\antigravity\\" in norm:
        return True
    return False


def is_isolated_test_context(config: RedroomConfig | None = None) -> bool:
    """Returns True when running inside isolated test harnesses so host keys/binaries do not leak."""
    return bool(
        "unittest" in sys.modules
        or os.environ.get("PYTEST_CURRENT_TEST")
        or (config is not None and bool(getattr(config, "isolated_test", False)))
        or (os.environ.get("APP_ISOLATED_TEST") or "").strip().lower() in ("1", "true", "yes", "on")
    )


def resolve_env_gemini_api_key(
    config: RedroomConfig | None = None,
    *,
    host_gemini_key: str | None = None,
    host_google_key: str | None = None,
) -> str:
    """Resolves `GEMINI_API_KEY` or `GOOGLE_API_KEY` from process env unless masked in isolated tests."""
    isolated = is_isolated_test_context(config)
    eff_host_gemini = HOST_GEMINI_API_KEY if host_gemini_key is None else host_gemini_key
    eff_host_google = HOST_GOOGLE_API_KEY if host_google_key is None else host_google_key
    for env_name, host_val in (
        ("GEMINI_API_KEY", eff_host_gemini),
        ("GOOGLE_API_KEY", eff_host_google),
    ):
        val = os.environ.get(env_name, "").strip()
        if not val:
            continue
        if isolated and host_val and val == host_val:
            continue
        return val
    return ""


def discover_agy_cli_binary(
    config: RedroomConfig | None = None,
    *,
    host_appdata: str | None = None,
    host_localappdata: str | None = None,
    host_userprofile: str | None = None,
) -> Path | None:
    """Discovers a standalone headless `agy` CLI binary across configured path, PATH, and standard Windows paths."""
    eff_appdata = HOST_APPDATA if host_appdata is None else host_appdata
    eff_localappdata = HOST_LOCALAPPDATA if host_localappdata is None else host_localappdata
    eff_userprofile = HOST_USERPROFILE if host_userprofile is None else host_userprofile
    candidates: list[Path] = []
    cfg_cli = str(getattr(config, "antigravity_cli_path", "") or "").strip() if config else ""
    if cfg_cli:
        candidates.append(Path(cfg_cli))
    env_cli = os.environ.get("ANTIGRAVITY_CLI_PATH", "").strip()
    if env_cli:
        candidates.append(Path(env_cli))

    in_isolated_test = is_isolated_test_context(config)
    if not in_isolated_test:
        which_agy = shutil.which("agy")
        if which_agy:
            candidates.append(Path(which_agy))

    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        localappdata = os.environ.get("LOCALAPPDATA", "").strip()
        userprofile = os.environ.get("USERPROFILE", "").strip()
        if appdata and (not in_isolated_test or os.path.normcase(appdata) != eff_appdata):
            candidates.extend(
                [
                    Path(appdata) / "npm" / "agy.cmd",
                    Path(appdata) / "npm" / "agy.exe",
                ]
            )
        if localappdata and (not in_isolated_test or os.path.normcase(localappdata) != eff_localappdata):
            candidates.extend(
                [
                    Path(localappdata) / "agy" / "bin" / "agy.exe",
                    Path(localappdata) / "agy" / "bin" / "agy.cmd",
                    Path(localappdata) / "Programs" / "antigravity-cli" / "agy.exe",
                    Path(localappdata) / "Programs" / "agy" / "agy.exe",
                    Path(localappdata) / "Programs" / "agy" / "bin" / "agy.exe",
                    Path(localappdata) / "Microsoft" / "WinGet" / "Links" / "agy.exe",
                ]
            )
        if userprofile and (not in_isolated_test or os.path.normcase(userprofile) != eff_userprofile):
            candidates.extend(
                [
                    Path(userprofile) / ".gemini" / "antigravity-cli" / "bin" / "agy.cmd",
                    Path(userprofile) / ".gemini" / "antigravity-cli" / "bin" / "agy.exe",
                    Path(userprofile) / ".local" / "bin" / "agy.exe",
                ]
            )

    if not in_isolated_test:
        which_full = shutil.which("antigravity")
        if which_full:
            candidates.append(Path(which_full))

    for cand in candidates:
        try:
            if cand and cand.exists() and cand.is_file() and not is_gui_antigravity_binary(cand):
                return cand
        except OSError:
            continue
    return None


def discover_runtime_environment(
    config: RedroomConfig | None = None,
    cli_bin_override: Path | None = None,
) -> dict[str, Any]:
    """Inspects installed Antigravity SDK (`localharness.exe`), standalone `agy` CLI, Desktop binaries, and auth."""
    cfg = config or CONFIG
    sdk_installed = False
    sdk_module_path = ""
    localharness_path = ""
    localharness_exists = False
    with contextlib.suppress(ImportError, OSError, AttributeError):
        import google.antigravity as agy_mod

        sdk_installed = True
        sdk_module_path = str(Path(agy_mod.__file__).resolve())
        lh_name = "localharness.exe" if os.name == "nt" else "localharness"
        lh_cand = Path(agy_mod.__file__).resolve().parent / "bin" / lh_name
        localharness_path = str(lh_cand)
        localharness_exists = lh_cand.exists()

    cli_path = cli_bin_override if cli_bin_override is not None else discover_agy_cli_binary(cfg)
    cli_exists = bool(cli_path and Path(cli_path).exists() and not is_gui_antigravity_binary(Path(cli_path)))

    localappdata = os.environ.get("LOCALAPPDATA", "")
    userprofile = os.environ.get("USERPROFILE", "")
    desktop_exe = Path(localappdata) / "Programs" / "antigravity" / "Antigravity.exe" if localappdata else None
    ide_cmd = (
        Path(localappdata) / "Programs" / "Antigravity IDE" / "bin" / "antigravity-ide.cmd" if localappdata else None
    )
    agentapi_shim = Path(userprofile) / ".gemini" / "antigravity" / "bin" / "agentapi.bat" if userprofile else None
    in_agent_subsession = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip())

    env_key = resolve_env_gemini_api_key(cfg)
    cfg_key = str(getattr(cfg, "gemini_api_key", "") or "").strip()
    effective_key = cfg_key or env_key
    key_source = "environment" if env_key else ("config" if cfg_key else "")

    local_openai_url = str(getattr(cfg, "ai_local_openai_url", "") or "").strip()
    local_model_name = str(getattr(cfg, "ai_local_model_name", "") or "").strip()
    litert_model_path = str(getattr(cfg, "ai_litert_model_path", "") or "").strip()
    litert_ready = bool(litert_model_path and Path(litert_model_path).exists())

    if sdk_installed and localharness_exists and effective_key:
        active_backend = "antigravity_sdk_gemini"
        ready = True
        pill_label = "AI Ready • Gemini"
        status_label = "Antigravity SDK (localharness.exe + Gemini API)"
        detail = f"Live Tier 1-3 Antigravity agent active via {Path(localharness_path).name} ({key_source} key)."
    elif sdk_installed and localharness_exists and local_openai_url:
        active_backend = "antigravity_sdk_local_openai"
        ready = True
        pill_label = "AI Ready • Local LLM"
        status_label = f"Antigravity SDK (Local OpenAI • {local_model_name or 'default'})"
        detail = f"Live zero-key Antigravity agent active via {local_openai_url}."
    elif sdk_installed and localharness_exists and litert_ready:
        active_backend = "antigravity_sdk_litert"
        ready = True
        pill_label = "AI Ready • LiteRT"
        status_label = "Antigravity SDK (On-Device LiteRT)"
        detail = f"Live on-device LiteRT agent active ({Path(litert_model_path).name})."
    elif cli_exists and cli_path is not None:
        active_backend = "antigravity_cli"
        ready = True
        pill_label = "AI Ready • CLI"
        status_label = f"Antigravity CLI ({Path(cli_path).name})"
        detail = f"Standalone Antigravity CLI discovered at {cli_path}."
    else:
        active_backend = "offline_heuristic"
        ready = False
        pill_label = "AI Key Needed"
        status_label = "Offline 0-Token Heuristics (No Live AI Key Configured)"
        if sdk_installed and localharness_exists:
            detail = (
                f"Antigravity SDK runtime ({Path(localharness_path).name}) is installed, "
                "but no Gemini API Key, Local OpenAI URL, or standalone 'agy' CLI is configured yet. "
                "Add a Gemini API Key (or Local OpenAI URL) in Settings to unlock live Tier 2/3 research, "
                "vision frame OCR, and generative folder solving."
            )
        else:
            detail = "Install google-antigravity SDK or standalone 'agy' CLI and configure an API key in Settings."

    return {
        "ready": ready,
        "pill_state": "ready" if ready else "needs_key",
        "pill_label": pill_label,
        "active_backend": active_backend,
        "status_label": status_label,
        "detail": detail,
        "sdk_installed": sdk_installed,
        "sdk_module_path": sdk_module_path,
        "localharness_path": localharness_path,
        "localharness_exists": localharness_exists,
        "agy_cli_found": cli_exists,
        "agy_cli_path": str(cli_path) if (cli_exists and cli_path) else "",
        "desktop_installed": bool(desktop_exe and desktop_exe.exists()),
        "desktop_app_path": str(desktop_exe) if (desktop_exe and desktop_exe.exists()) else "",
        "ide_installed": bool(ide_cmd and ide_cmd.exists()),
        "ide_launcher_path": str(ide_cmd) if (ide_cmd and ide_cmd.exists()) else "",
        "agentapi_shim_exists": bool(agentapi_shim and agentapi_shim.exists()),
        "agentapi_shim_path": str(agentapi_shim) if (agentapi_shim and agentapi_shim.exists()) else "",
        "in_agent_subsession": in_agent_subsession,
        "gemini_key_configured": bool(effective_key),
        "gemini_key_source": key_source,
        "local_openai_url": local_openai_url,
        "local_model_name": local_model_name,
        "litert_model_path": litert_model_path,
    }


def resolve_gemini_api_key(
    config: RedroomConfig | None,
    *,
    host_gemini_key: str | None = None,
    host_google_key: str | None = None,
) -> str:
    """Resolves Gemini API key from RedroomConfig or GEMINI_API_KEY / GOOGLE_API_KEY environment."""
    cfg_key = str(getattr(config, "gemini_api_key", "") or "").strip() if config else ""
    if cfg_key:
        return cfg_key
    return resolve_env_gemini_api_key(
        config,
        host_gemini_key=host_gemini_key,
        host_google_key=host_google_key,
    )


def has_zero_key_sdk_backend(config: RedroomConfig | None) -> bool:
    """Returns True if LocalOpenAIAgentConfig or LiteRTAgentConfig is configured."""
    if not config:
        return False
    local_url = str(getattr(config, "ai_local_openai_url", "") or "").strip()
    if local_url:
        return True
    litert_p = str(getattr(config, "ai_litert_model_path", "") or "").strip()
    if litert_p and Path(litert_p).exists():
        return True
    return False


def has_live_sdk_backend(
    config: RedroomConfig | None,
    api_key: str = "",
    *,
    host_gemini_key: str | None = None,
    host_google_key: str | None = None,
) -> bool:
    """Returns True when either an API key or zero-key local SDK backend is available."""
    return bool(
        api_key
        or resolve_gemini_api_key(
            config,
            host_gemini_key=host_gemini_key,
            host_google_key=host_google_key,
        )
        or has_zero_key_sdk_backend(config)
    )


def _test_sdk_connection(
    bridge: Any,
    runtime: dict[str, Any],
    backend: str,
    backend_label: str,
    t0: float,
) -> dict[str, Any]:
    """Pings the configured Antigravity SDK backend with a minimal structured-output turn."""
    import google.antigravity as agy
    import pydantic
    from google.antigravity.hooks import policy

    PingSchema = pydantic.create_model("RedroomAIPingResponse", status=(str, ...))
    api_key = bridge._resolve_gemini_api_key()

    async def _ping() -> tuple[str, int]:
        agent_cfg = bridge._create_sdk_agent_config(
            agy,
            api_key,
            system_instructions="Reply immediately with status='ok'.",
            response_schema=PingSchema,
            capabilities=agy.types.CapabilitiesConfig(
                enable_subagents=False,
                enabled_tools=[agy.types.BuiltinTools.FINISH],
            ),
            policies=[policy.deny_all(), policy.allow("finish")],
            budget_config=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=512),
        )
        async with agy.Agent(agent_cfg) as agent:
            resp = await agent.chat("Health check: return status='ok'.")
            toks = 0
            try:
                usage = getattr(agent.conversation, "total_usage", None)
                toks = int(getattr(usage, "total_token_count", 0) or 0)
            except Exception:
                toks = 0
            st = await resp.structured_output()
            if isinstance(st, dict) and st.get("status"):
                return str(st["status"]), toks
            return (await resp.text()).strip()[:40], toks

    reply_txt, toks_used = bridge._run_coro_sync(_ping(), timeout_sec=25.0)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0)
    return {
        "ok": True,
        "backend": backend,
        "backend_label": backend_label,
        "latency_ms": elapsed_ms,
        "tokens_used": toks_used,
        "message": f"Antigravity SDK responded '{reply_txt}' in {elapsed_ms} ms ({toks_used} tokens).",
        "runtime": runtime,
    }


def _test_cli_connection(
    bridge: Any,
    runtime: dict[str, Any],
    backend: str,
    backend_label: str,
    t0: float,
) -> dict[str, Any]:
    """Verifies standalone Antigravity CLI responsiveness via `--version`."""
    res = bridge.config.run_cmd(
        [str(bridge.antigravity_bin), "--version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0)
    ver_out = ((res.stdout or "") + " " + (res.stderr or "")).strip()[:120]
    if res.returncode == 0:
        return {
            "ok": True,
            "backend": backend,
            "backend_label": backend_label,
            "latency_ms": elapsed_ms,
            "tokens_used": 0,
            "message": f"Antigravity CLI verified ({ver_out or bridge.antigravity_bin.name}) in {elapsed_ms} ms.",
            "runtime": runtime,
        }
    return {
        "ok": False,
        "backend": backend,
        "backend_label": backend_label,
        "latency_ms": elapsed_ms,
        "tokens_used": 0,
        "message": f"Antigravity CLI exited with code {res.returncode}: {ver_out}",
        "runtime": runtime,
    }


def test_connection(bridge: Any) -> dict[str, Any]:
    """Executes a lightweight live health check against the configured Antigravity AI backend."""
    runtime = bridge.get_runtime_status()
    backend_label = str(runtime.get("status_label") or runtime.get("active_backend") or "Offline Heuristics")
    if not runtime.get("ready"):
        return {
            "ok": False,
            "backend": runtime.get("active_backend", "offline_heuristic"),
            "backend_label": backend_label,
            "latency_ms": 0,
            "tokens_used": 0,
            "message": runtime.get("detail", "No live AI backend configured."),
            "runtime": runtime,
        }

    t0 = time.monotonic()
    backend = runtime["active_backend"]
    try:
        if backend.startswith("antigravity_sdk_"):
            return _test_sdk_connection(bridge, runtime, backend, backend_label, t0)
        if backend == "antigravity_cli" and bridge.antigravity_bin and bridge.antigravity_bin.exists():
            return _test_cli_connection(bridge, runtime, backend, backend_label, t0)
    except Exception as exc:
        elapsed_ms = round((time.monotonic() - t0) * 1000.0)
        return {
            "ok": False,
            "backend": backend,
            "backend_label": backend_label,
            "latency_ms": elapsed_ms,
            "tokens_used": 0,
            "message": f"AI connection test failed: {exc}",
            "runtime": runtime,
        }

    return {
        "ok": False,
        "backend": backend,
        "backend_label": backend_label,
        "latency_ms": 0,
        "tokens_used": 0,
        "message": "Unable to verify AI backend.",
        "runtime": runtime,
    }
