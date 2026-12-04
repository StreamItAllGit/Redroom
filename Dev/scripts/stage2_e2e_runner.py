# @module: scripts.stage2_e2e_runner
# @purpose: Two-Build 4-Drive Sandbox Stage 2 E2E runner for installers, Mother proxy, and CDP UI.
# @depends-on: argparse, json, os, pathlib, sys, uuid, stage2_e2e_clients, stage2_e2e_install, stage2_e2e_verify
# @exports: main
"""CLI entrypoint for the Redroom Two-Build 4-Drive Sandbox Stage 2 E2E test suite."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_DEV_ROOT = _SCRIPT_DIR.parent
_REPO_ROOT = _DEV_ROOT.parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from stage2_e2e_clients import emit_hub_event  # noqa: E402
from stage2_e2e_install import (  # noqa: E402
    run_offline_wizard_and_upgrade as _run_offline_wizard_and_upgrade,
    run_online_and_negative_gates as _run_online_and_negative_gates,
    run_portable_relocation_check as _run_portable_relocation_check,
)
from stage2_e2e_verify import (  # noqa: E402
    run_app_mother_and_browser_checks as _run_app_mother_and_browser_checks,
)


def __getattr__(name: str) -> Any:
    if name == "_drive_installer_wizard":
        from stage2_e2e_install import drive_installer_wizard

        return drive_installer_wizard
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _resolve_tools_dir(explicit: str) -> Path:
    candidates: list[Path] = []
    if explicit.strip():
        candidates.append(Path(explicit))
    if env_tools := os.environ.get("FOUNDATION_TOOLS_DIR", "").strip():
        candidates.append(Path(env_tools))
    projects_root = _REPO_ROOT.parent.parent
    candidates.extend(
        [
            projects_root / "_SharedLibs" / "Foundation" / "Latest" / "tools",
            projects_root / "_SharedLibs" / "Foundation" / "v0.5.5" / "tools",
            _REPO_ROOT.parent / "Foundation" / "Dev" / "tools",
        ]
    )
    for cand in candidates:
        if (cand / "sandbox_ctl.py").is_file():
            return cand
    raise FileNotFoundError("Unable to locate Foundation sandbox_ctl.py via --sandbox-tools-dir or sibling paths.")


def _resolve_mother_dir(explicit: str) -> Path:
    candidates: list[Path] = []
    if explicit.strip():
        candidates.append(Path(explicit))
    if env_mother := os.environ.get("REDROOM_STAGE2_MOTHER_DIR", "").strip():
        candidates.append(Path(env_mother))
    builds = _REPO_ROOT.parent / "Mother" / "Builds"
    if builds.is_dir():
        candidates.extend([builds / "v0.3.0", builds / "Latest", *sorted(builds.iterdir(), reverse=True)])
    for cand in candidates:
        if (cand / "Mother.exe").is_file():
            return cand
    raise FileNotFoundError("Unable to locate Mother.exe via --mother-build-dir or sibling Mother/Builds.")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Redroom Stage 2 Sandbox E2E Runner")
    ap.add_argument("--version", default="0.2.1")
    ap.add_argument("--test-automation-dir", required=True)
    ap.add_argument("--mother-build-dir", default="")
    ap.add_argument("--sandbox-tools-dir", default="")
    ap.add_argument("--artifacts-dir", required=True)
    ap.add_argument("--exebox-control-port", type=int, default=0)
    ap.add_argument("--exebox-session-id", default="")
    ap.add_argument("--hub-url", default="http://127.0.0.1:5005")
    for fl in (
        "--sandbox-root",
        "--c-drive",
        "--d-drive",
        "--removable-drive",
        "--disc-drive",
        "--profile-dir",
        "--env-file",
    ):
        ap.add_argument(fl, default=argparse.SUPPRESS)
    return ap.parse_args(argv)


def _assert_host_clean(sandbox_ctl: Any, cfg: dict[str, Any], snap_name: str) -> int:
    diff = sandbox_ctl.diff_host_snapshots(cfg, name=snap_name)
    ign = (".tmp.driveupload", ".tmp.drivedownload", "desktop.ini", "thumbs.db")
    host_files = [
        p
        for k in ("addedFiles", "removedFiles", "modifiedFiles")
        for p in diff.get(k, [])
        if not any(t in p.lower() for t in ign)
    ]
    host_reg = sum(
        len(diff.get(k, [])) for k in ("addedRegistryEntries", "removedRegistryEntries", "modifiedRegistryEntries")
    )
    assert len(host_files) == 0 and host_reg == 0, f"Host mutation leaked outside sandbox: {diff}"
    return len(host_files) + host_reg


def main(argv: list[str] | None = None) -> int:
    """Execute the full Two-Build 4-Drive Sandbox Stage 2 E2E test suite."""
    args = _parse_args(argv)
    tools_dir = _resolve_tools_dir(args.sandbox_tools_dir)
    mother_dir = _resolve_mother_dir(args.mother_build_dir)
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import sandbox_ctl

    cfg = sandbox_ctl.resolve_sandbox_config(args)
    sandbox_ctl.init_sandbox(cfg)
    snap_name = f"redroom-s2-{uuid.uuid4().hex[:6]}"
    sandbox_ctl.take_host_snapshot(cfg, name=snap_name)

    ver = args.version.lstrip("v")
    raw_ta = Path(args.test_automation_dir)
    ta_dir = (raw_ta / f"v{ver}") if (raw_ta / f"v{ver}").is_dir() else raw_ta
    artifacts = Path(args.artifacts_dir)
    artifacts.mkdir(parents=True, exist_ok=True)
    snap_tmp = Path(cfg["sandboxRoot"]) / "stream_tmp"
    snap_tmp.mkdir(parents=True, exist_ok=True)

    offline_exe = next(ta_dir.glob("Redroom-Offline-Setup-v*-win-x64.exe"))
    online_exe = next(ta_dir.glob("Redroom-Setup-v*-win-x64.exe"))
    portable_zip = next(ta_dir.glob("Redroom-v*-win-x64-Portable.zip"))

    emit_hub_event(
        args.hub_url,
        args.exebox_session_id,
        "S2-01",
        "Offline Setup + Upgrade",
        "running",
        f"Installing Redroom v{ver} into sandbox...",
    )
    install_dir = _run_offline_wizard_and_upgrade(offline_exe, cfg, artifacts, args.exebox_control_port, snap_tmp)

    emit_hub_event(
        args.hub_url,
        args.exebox_session_id,
        "S2-02",
        "Online Setup & Negative Gates",
        "running",
        "Verifying loopback HTTP payload + 404/SHA fail-closed...",
    )
    _run_online_and_negative_gates(online_exe, portable_zip, cfg, artifacts, args.exebox_control_port, snap_tmp)

    emit_hub_event(
        args.hub_url,
        args.exebox_session_id,
        "S2-03",
        "Portable ZIP Relocation",
        "running",
        "Verifying embedded Python 3.13 without host Python on PATH...",
    )
    _run_portable_relocation_check(portable_zip, cfg, ver)

    emit_hub_event(
        args.hub_url,
        args.exebox_session_id,
        "S2-04",
        "Mother v0.3.0 Proxy, DPAPI & CDP UI",
        "running",
        "Verifying /app/redroom/ proxy, SSE, Range 206, DPAPI, and screenshots...",
    )
    _run_app_mother_and_browser_checks(install_dir, mother_dir, cfg, artifacts, ver)

    host_diff_count = _assert_host_clean(sandbox_ctl, cfg, snap_name)
    receipt = {
        "version": ver,
        "hostDiffCount": host_diff_count,
        "artifacts": sorted(p.name for p in artifacts.glob("*.png")),
        "verifiedAtUtc": sandbox_ctl.utc_now_iso(),
    }
    sandbox_ctl.atomic_write_json(Path(cfg["sandboxRoot"]) / "runs" / f"redroom-v{ver}-stage2-e2e.json", receipt)
    emit_hub_event(args.hub_url, args.exebox_session_id, "S2-05", "Stage 2 E2E Complete", "passed", json.dumps(receipt))
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
