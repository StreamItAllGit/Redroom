# @module: redroom.features.ai.sandbox_setup
# @purpose: Pre-launch forensic sandbox seeding, manifests, README, and CLI bridge setup.
# @depends-on: json, os, shutil, sys, collections.abc, pathlib, sandbox_bootstrap, sandbox_ipc
# @exports: register_readonly_file, setup_sandbox_workspace, write_context_file, attach_cli_tool_bridge
"""Pre-launch forensic sandbox seeding, manifests, README, and CLI bridge attachment."""

import json
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.features.ai.sandbox_bootstrap import _PYTHON_SANDBOX_BOOTSTRAP_CODE
from redroom.features.ai.sandbox_ipc import ForensicLoopbackBridge


def register_readonly_file(session: Any, candidate: Path | None) -> None:
    """Registers an existing file as read-only input accessible to pathed media tools."""
    if not candidate:
        return
    try:
        p = Path(candidate)
        if p.exists() and p.is_file():
            rp = p.resolve()
            nc = os.path.normcase(str(rp))
            session._allowed_readonly_nc.add(nc)
            session._allowed_readonly_paths[nc] = rp
            if rp.suffix.lower() == ".mkv":
                session._sibling_alias_map[rp.name.lower()] = rp
                if session._primary_readonly_mkv is None:
                    session._primary_readonly_mkv = rp
    except OSError as exc:
        session._log(f"  [Forensic Sandbox] Skipped unreadable media path '{candidate}': {exc}")


def _register_session_media_inputs(session: Any) -> None:
    if session.target_mkv:
        register_readonly_file(session, session.target_mkv)
        if session._primary_readonly_mkv is None and session.target_mkv.exists():
            session._primary_readonly_mkv = session.target_mkv.resolve()
    for sib in session.sibling_mkvs:
        register_readonly_file(session, sib)
    for srt in session.srt_files:
        register_readonly_file(session, srt)
    for fi in session.folder_items:
        for k in ("staged_mkv", "source_path"):
            v = fi.get(k)
            if v:
                register_readonly_file(session, Path(str(v)))
        sd = fi.get("staged_dir")
        if sd and Path(str(sd)).exists():
            try:
                for sub_f in sorted(Path(str(sd)).glob("*.srt"))[:8]:
                    register_readonly_file(session, sub_f)
            except OSError as exc:
                session._log(f"  [Forensic Sandbox] Skipped scanning staged dir '{sd}': {exc}")


def _seed_context_srts(session: Any) -> list[str]:
    copied_srts: list[str] = []
    seen_srt_nc: set[str] = set()
    all_srts_to_seed = list(session.srt_files)
    for nc_k, rp_val in list(session._allowed_readonly_paths.items()):
        if rp_val.suffix.lower() == ".srt" and nc_k not in seen_srt_nc:
            all_srts_to_seed.append(rp_val)
    for idx_s, srt_p in enumerate(all_srts_to_seed[:32]):
        try:
            if not srt_p.exists() or not srt_p.is_file():
                continue
            nc_s = os.path.normcase(str(srt_p.resolve()))
            if nc_s in seen_srt_nc:
                continue
            seen_srt_nc.add(nc_s)
            dest_p = session.context_srts_dir / srt_p.name
            if dest_p.exists():
                dest_p = session.context_srts_dir / f"{idx_s:02d}_{srt_p.name}"
            shutil.copyfile(srt_p, dest_p)
            copied_srts.append(str(dest_p.relative_to(session.sandbox_root)).replace("\\", "/"))
        except OSError:
            continue
    return copied_srts


def _write_sandbox_manifests(session: Any, copied_srts: list[str]) -> list[str]:
    registry_rows = session.config.get_forensic_tool_registry()
    (session.context_dir / "TOOL_REGISTRY.json").write_text(
        json.dumps({"tools": registry_rows}, indent=2),
        encoding="utf-8",
    )

    sibling_manifest = []
    for _base_low, rp_mkv in sorted(session._sibling_alias_map.items()):
        try:
            sz_mb = round(rp_mkv.stat().st_size / (1024 * 1024), 2)
        except OSError:
            sz_mb = 0.0
        sibling_manifest.append(
            {
                "filename": rp_mkv.name,
                "alias": f"@SIBLING:{rp_mkv.name}",
                "readonly_path": str(rp_mkv),
                "size_mb": sz_mb,
            }
        )

    folder_manifest = {
        "sandbox_root": str(session.sandbox_root),
        "work_dir": str(session.work_dir),
        "scripts_dir": str(session.scripts_dir),
        "out_dir": str(session.out_dir),
        "context_dir": str(session.context_dir),
        "target_mkv_alias": "@TARGET_MKV",
        "target_mkv_readonly_path": str(session._primary_readonly_mkv) if session._primary_readonly_mkv else "",
        "sibling_mkvs": sibling_manifest,
        "seeded_sandbox_srts": copied_srts,
    }
    (session.context_dir / "FOLDER_MANIFEST.json").write_text(
        json.dumps(folder_manifest, indent=2),
        encoding="utf-8",
    )
    if session.brief_snapshot:
        (session.context_dir / "BRIEF_SNAPSHOT.json").write_text(
            json.dumps(session.brief_snapshot, indent=2),
            encoding="utf-8",
        )
    return [str(r["id"]) for r in registry_rows if r.get("ok")]


def _write_sandbox_readme(session: Any, ready_tool_ids: list[str], is_t3_ro: bool) -> None:
    tier_heading = (
        "# Redroom Tier 3 Read-Only Investigative Workspace\n\n"
        if is_t3_ro
        else "# Redroom Tier 4 Isolated Forensic Sandbox\n\n"
    )
    rules_block = (
        "## Rules & Capabilities (Tier 3 Read-Only Research)\n"
        "1. Inspect full untruncated JSON context files inside `@CONTEXT` (`CONTAINER_CHAPTERS.json`, "
        "`DISC_FOLDER_TOPOLOGY.json`, `BRIEF_SNAPSHOT.json`, `srts/`).\n"
        "2. Execute live read-only investigative tools (audio window ASR, frame/contact-sheet vision OCR, "
        "embedded subtitle OCR, MakeMKV tags, TMDB/DVD ordering) via `run_forensic_tool.py`.\n"
        "3. Do NOT modify or delete host media files.\n"
        if is_t3_ro
        else "## Rules & Capabilities (Tier 4 Uncapped Forensic Sandbox)\n"
        "1. You have **full create, read, edit/modify, delete, and Python script execution freedom** inside "
        "`@SANDBOX`.\n"
        "2. All writes, edits, and deletions outside `@SANDBOX` are hard-blocked (`PermissionError`).\n"
        "3. Invoke forensic & pathed external media tools via `run_forensic_tool.py` (or "
        "`run_registered_media_tool(tool_name, args_json)`) using `@TARGET_MKV` "
        "(or `@SIBLING:<filename.mkv>`) as read-only inputs and relative paths (landing in `@WORK`) or "
        "`@OUT/...` for outputs.\n"
    )
    readme_text = (
        tier_heading
        + f"- **Sandbox Root (`@SANDBOX`)**: `{session.sandbox_root}`\n"
        + f"- **Default Working Dir (`@WORK`)**: `{session.work_dir}`\n"
        + f"- **Scripts Dir (`@SCRIPTS`)**: `{session.scripts_dir}`\n"
        + f"- **Outputs Dir (`@OUT`)**: `{session.out_dir}`\n"
        + (
            f"- **Seeded Context (`@CONTEXT`)**: `{session.context_dir}` "
            "(`TOOL_REGISTRY.json`, `FOLDER_MANIFEST.json`, `srts/`)\n"
        )
        + (
            f"- **Primary Read-Only Target MKV (`@TARGET_MKV`)**: "
            f"`{session._primary_readonly_mkv or 'See FOLDER_MANIFEST.json'}`\n"
        )
        + f"- **Ready Pathed Media Tools**: `{', '.join(ready_tool_ids)}`\n\n"
        + rules_block
    )
    (session.sandbox_root / "README_SANDBOX.md").write_text(readme_text, encoding="utf-8")


def setup_sandbox_workspace(session: Any, register_scratch_fn: Callable[[Path], Any]) -> Any:
    """Creates and seeds the isolated forensic sandbox BEFORE the model launches."""
    if session._initialized and session.sandbox_root.exists():
        return session

    for d in (
        session.sandbox_root,
        session.work_dir,
        session.scripts_dir,
        session.out_dir,
        session.context_dir,
        session.context_srts_dir,
        session.agy_appdata_dir,
        session.agy_sessions_dir,
        session._internal_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    session.sandbox_root = session.sandbox_root.resolve()
    session.work_dir = session.work_dir.resolve()
    session.scripts_dir = session.scripts_dir.resolve()
    session.out_dir = session.out_dir.resolve()
    session.context_dir = session.context_dir.resolve()
    session.context_srts_dir = session.context_srts_dir.resolve()
    session.agy_appdata_dir = session.agy_appdata_dir.resolve()
    session.agy_sessions_dir = session.agy_sessions_dir.resolve()
    session._internal_dir = session._internal_dir.resolve()
    session._runner_script = session._internal_dir / "_sandbox_runner.py"

    register_scratch_fn(session.sandbox_root)
    session._runner_script.write_text(_PYTHON_SANDBOX_BOOTSTRAP_CODE, encoding="utf-8")

    _register_session_media_inputs(session)
    copied_srts = _seed_context_srts(session)
    ready_tool_ids = _write_sandbox_manifests(session, copied_srts)
    is_t3_ro = session.sandbox_mode == "tier3_readonly"
    _write_sandbox_readme(session, ready_tool_ids, is_t3_ro)

    session._initialized = True
    mode_tag = "Tier 3 Workspace" if is_t3_ro else "Tier 4 Sandbox"
    session._log(
        f"  [{mode_tag}] Initialized isolated forensic workspace at {session.sandbox_root.name} "
        f"({len(ready_tool_ids)} pathed tools ready, {len(copied_srts)} SRT(s) seeded)."
    )
    return session


def write_context_file(session: Any, filename: str, content: str) -> Path:
    """Writes an untruncated UTF-8 context artifact into `context/`."""
    if not session._initialized:
        session.setup()
    safe_name = os.path.basename(str(filename or "context.json").strip()) or "context.json"
    dest = Path(session.context_dir) / safe_name
    dest.write_text(str(content or ""), encoding="utf-8")
    return dest


def attach_cli_tool_bridge(
    session: Any,
    tools: list[Callable[..., str]],
    *,
    tier: int = 4,
    bridge_cls: type[ForensicLoopbackBridge] = ForensicLoopbackBridge,
) -> ForensicLoopbackBridge:
    """Starts 127.0.0.1 loopback IPC server and seeds `run_forensic_tool.py`."""
    if not session._initialized:
        session.setup()
    if session._cli_bridge is not None:
        session._cli_bridge.close()

    bridge = bridge_cls(
        tools=tools,
        tier=tier,
        log_callback=session._log,
    )
    session._cli_bridge = bridge
    runner_code = bridge.render_runner_script()
    ctx_runner = session.context_dir / "run_forensic_tool.py"
    work_runner = session.work_dir / "run_forensic_tool.py"
    ctx_runner.write_text(runner_code, encoding="utf-8")
    work_runner.write_text(runner_code, encoding="utf-8")

    py_exe = session.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
    (session.context_dir / "AVAILABLE_CLI_TOOLS.json").write_text(
        json.dumps(
            {
                "tier": tier,
                "python_executable": str(py_exe),
                "runner_script_context": str(ctx_runner),
                "runner_script_work": str(work_runner),
                "tools": bridge.tool_schemas,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    with open(session.sandbox_root / "README_SANDBOX.md", "a", encoding="utf-8") as rf:
        rf.write(
            "\n## Live CLI Forensic Tool Runner (`run_forensic_tool.py`)\n"
            f'- **List available Tier {tier} tools**: `"{py_exe}" "{ctx_runner}" --list`\n'
            f'- **Invoke any tool**: `"{py_exe}" "{ctx_runner}" <tool_name> --<param> <value>` '
            '(or `--json-args \'{"param": "value"}\'`)\n'
        )
    return bridge
