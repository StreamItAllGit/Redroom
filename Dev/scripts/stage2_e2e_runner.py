# @module: scripts.stage2_e2e_runner
# @purpose: Two-Build 4-Drive Sandbox Stage 2 E2E runner for installers, Mother proxy, and CDP UI.
# @depends-on: argparse, json, os, pathlib, sys, uuid, stage2_e2e_clients, stage2_e2e_install, stage2_e2e_verify
# @exports: main
"""CLI entrypoint for the Redroom Two-Build 4-Drive Sandbox Stage 2 E2E test suite."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_DEV_ROOT = _SCRIPT_DIR.parent
_REPO_ROOT = _DEV_ROOT.parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from stage2_e2e_install import (  # noqa: E402
    run_offline_wizard_and_upgrade as _run_offline_wizard_and_upgrade,
    run_online_and_negative_gates as _run_online_and_negative_gates,
    run_portable_relocation_check as _run_portable_relocation_check,
)
from stage2_e2e_ui import sample_host_load  # noqa: E402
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
            _REPO_ROOT.parent / "Foundation" / "Dev" / "tools",
            Path(r"D:\Projects\Personal\Foundation\Dev\tools"),
            projects_root / "_SharedLibs" / "Foundation" / "Latest" / "tools",
            projects_root / "_SharedLibs" / "Foundation" / "v0.5.5" / "tools",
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
    ap.add_argument("--version", default="0.3.0-alpha.1")
    ap.add_argument("--test-automation-dir", required=True)
    ap.add_argument("--mother-build-dir", default="")
    ap.add_argument("--sandbox-tools-dir", default="")
    ap.add_argument("--artifacts-dir", required=True)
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


def _run_release_fail_closed_gates(ver: str, sandbox_cfg: dict[str, Any]) -> None:
    rel_dir = _REPO_ROOT / "Releases" / f"v{ver}"
    if not rel_dir.is_dir():
        return
    from stage2_e2e_helpers import build_sandbox_env, sandbox_d_root

    env = build_sandbox_env(sandbox_cfg)
    for rel_setup in sorted(rel_dir.glob("Redroom-*Setup-v*-win-x64.exe")):
        rc_auto = subprocess.run(
            [str(rel_setup), "--automation-port", "5999"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
        ).returncode
        assert rc_auto == 2, f"Release installer {rel_setup.name} returned {rc_auto} (expected 2)"

    d_root = sandbox_d_root(sandbox_cfg)
    install_exe = d_root / "Programs" / "StreamItAll" / "Mother" / "Redroom" / "Redroom.exe"
    if install_exe.is_file():
        outside_probe = Path(str(sandbox_cfg["sandboxRoot"])).parent / "OutsideSandbox"
        rc_esc = subprocess.run(
            [str(install_exe), "--dry-run"],
            env={**env, "REDROOM_DATA_DIR": str(outside_probe)},
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
        ).returncode
        assert rc_esc == 3, f"Sandbox escape probe returned {rc_esc} (expected 3)"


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

    host_load = sample_host_load()
    offline_exe = next(ta_dir.glob("Redroom-Offline-Setup-v*-win-x64.exe"))
    online_exe = next(ta_dir.glob("Redroom-Setup-v*-win-x64.exe"))
    portable_zip = next(ta_dir.glob("Redroom-v*-win-x64-Portable.zip"))

    install_dir = _run_offline_wizard_and_upgrade(offline_exe, cfg, artifacts, snap_tmp)
    up_tmp = install_dir / "data" / "config" / "_stage2_upgrade_ms.tmp"
    upgrade_ms = float(up_tmp.read_text(encoding="utf-8")) if up_tmp.is_file() else 0.0
    if up_tmp.is_file():
        up_tmp.unlink()
    _run_online_and_negative_gates(online_exe, portable_zip, cfg, artifacts, snap_tmp)
    ver_probe_ms = _run_portable_relocation_check(portable_zip, cfg, ver)
    verify_metrics = _run_app_mother_and_browser_checks(install_dir, mother_dir, cfg, artifacts, ver)
    _run_release_fail_closed_gates(ver, cfg)

    host_diff_count = _assert_host_clean(sandbox_ctl, cfg, snap_name)
    receipt = {
        "version": ver,
        "spawnDockPort": 5299,
        "hostDiffCount": host_diff_count,
        "hostLoad": host_load,
        "metrics": {
            "shippedUpgradeMs": upgrade_ms,
            "installedVersionProbeMs": ver_probe_ms,
            **(verify_metrics or {}),
        },
        "artifacts": sorted(p.name for p in artifacts.glob("*.png")),
        "verifiedAtUtc": sandbox_ctl.utc_now_iso(),
    }
    sandbox_ctl.atomic_write_json(Path(cfg["sandboxRoot"]) / "runs" / f"redroom-v{ver}-stage2-e2e.json", receipt)
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
