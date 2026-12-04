# @module: scripts.stage2_e2e_install
# @purpose: Installer wizard automation, offline upgrade, online negative gates, and portable relocation checks.
# @depends-on: contextlib, hashlib, json, pathlib, shutil, subprocess, sys, time, uuid, zipfile, stage2_e2e_clients
# @exports: drive_installer_wizard, run_offline_wizard_and_upgrade, run_online_and_negative_gates
"""Stage 2 E2E installer wizard automation, upgrade preservation, and portable checks."""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import uuid
import zipfile
from pathlib import Path
from typing import Any

from stage2_e2e_clients import AutomationClient, attach_automation, detach_automation, find_node
from stage2_e2e_helpers import build_sandbox_env, free_port, sandbox_d_root, start_payload_server, stop_proc


def drive_installer_wizard(
    exe: Path,
    extra_args: list[str],
    env: dict[str, str],
    ctl_port: int,
    snap_tmp: Path,
    expected_label: str,
    label: str,
    start_png: Path,
    done_png: Path | None = None,
) -> None:
    """Launch an automated installer wizard, verify UI state, install, and capture snapshots."""
    port, tok = free_port(), uuid.uuid4().hex
    cmd = [
        str(exe),
        *extra_args,
        "--automation-port",
        str(port),
        "--automation-token",
        tok,
        "--automation-snapshot-dir",
        str(snap_tmp),
        "--no-launch",
        "--no-daemon-restart",
    ]
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL)
    attach_automation(ctl_port, port, tok, proc.pid, label, snap_tmp)
    try:
        ac = AutomationClient(port, tok, snap_tmp)
        ac.wait_ready()
        tree0 = ac.tree()
        badge = find_node(tree0, text_contains=expected_label)
        assert badge is not None, f"Expected '{expected_label}' subtitle/badge in tree: {tree0}"
        if launch_cb := find_node(tree0, control_type="CheckBox", text_contains="launch"):
            ac.click(launch_cb["id"])
            time.sleep(0.15)
        ac.snapshot(start_png)
        install_btn = find_node(tree0, control_type="Button", text_contains="Install") or find_node(
            tree0, control_type="Button", text_contains="Upgrade"
        )
        assert install_btn is not None, f"Install/Upgrade button not found in wizard tree: {tree0}"
        ac.click(install_btn["id"])
        deadline = time.monotonic() + 240.0
        while proc.poll() is None and time.monotonic() < deadline:
            with contextlib.suppress(RuntimeError, OSError, urllib.error.URLError, TimeoutError, ValueError):
                tree = ac.tree()
                done_btn = (
                    find_node(tree, control_type="Button", text_contains="Finish")
                    or find_node(tree, control_type="Button", text_contains="Close")
                    or find_node(tree, control_type="Button", text_contains="Launch")
                )
                if done_btn and done_btn.get("isEnabled"):
                    if "launch" in str(done_btn.get("text", "")).lower():
                        if cb := find_node(tree, control_type="CheckBox", text_contains="launch"):
                            ac.click(cb["id"])
                            time.sleep(0.2)
                            done_btn = find_node(ac.tree(), control_type="Button", text_contains="Finish") or done_btn
                    if done_png is not None:
                        ac.snapshot(done_png)
                    ac.click(done_btn["id"])
                    break
            time.sleep(0.5)
        assert proc.wait(timeout=30) == 0, f"{label} exited {proc.returncode}"
    finally:
        detach_automation(ctl_port, port, proc.pid)
        stop_proc(proc)


def run_offline_wizard_and_upgrade(
    offline_exe: Path, cfg: dict[str, Any], artifacts: Path, ctl_port: int, snap_tmp: Path
) -> Path:
    """Verify Offline Setup wizard install and silent --upgrade config/DPAPI preservation."""
    d_root = sandbox_d_root(cfg)
    install_dir = d_root / "Programs" / "StreamItAll" / "Mother" / "Redroom"
    shutil.rmtree(install_dir, ignore_errors=True)
    env = build_sandbox_env(cfg, offline_no_proxy=True)
    drive_installer_wizard(
        offline_exe,
        ["--install-dir", str(install_dir)],
        env,
        ctl_port,
        snap_tmp,
        "OFFLINE SETUP",
        "Redroom Offline Setup",
        artifacts / "setup_offline_wizard.png",
        artifacts / "setup_offline_complete.png",
    )

    assert (install_dir / "Redroom.exe").is_file()
    assert (install_dir / "app" / "python" / "python.exe").is_file()
    assert (install_dir / "app" / "LICENSE").is_file()
    assert not (install_dir / "AGENTS.md").exists()
    assert (install_dir / "logs" / "installer.log").is_file()

    cfg_dir = install_dir / "data" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    seed_settings = cfg_dir / "settings.json"
    seed_settings.write_text(json.dumps({"schemaVersion": 2, "ui_density": "touch"}, indent=2), encoding="utf-8")
    sys.path.insert(0, str(install_dir / "app"))
    from redroom.core.secrets_dpapi import DpapiSecretsStore

    DpapiSecretsStore(install_dir / "data").set_secret("tmdb_api_key", "rr_upgrade_preserve_sentinel_9988")
    sys.path.pop(0)

    up = subprocess.run(
        [str(offline_exe), "--silent", "--upgrade", "--install-dir", str(install_dir), "--no-daemon-restart"],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )
    assert up.returncode == 0, f"Offline --upgrade failed ({up.returncode}): {up.stdout}\n{up.stderr}"
    assert DpapiSecretsStore(install_dir / "data").get_secret("tmdbApiKey") == "rr_upgrade_preserve_sentinel_9988"
    assert json.loads(seed_settings.read_text(encoding="utf-8"))["ui_density"] == "touch"
    return install_dir


def _run_silent_online_install(
    online_exe: Path,
    install_dir: Path,
    payload_url: str,
    payload_sha: str,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(online_exe),
            "--silent",
            "--allow-loopback-http",
            "--install-dir",
            str(install_dir),
            "--payload-url",
            payload_url,
            "--payload-sha256",
            payload_sha,
            "--no-daemon-restart",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


def run_online_and_negative_gates(
    online_exe: Path, portable_zip: Path, cfg: dict[str, Any], artifacts: Path, ctl_port: int, snap_tmp: Path
) -> None:
    """Verify Online Setup loopback HTTP download and fail-closed 404/SHA-256 gates."""
    d_root = sandbox_d_root(cfg)
    p_sha = hashlib.sha256(portable_zip.read_bytes()).hexdigest()
    srv = start_payload_server(portable_zip)
    try:
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        env = build_sandbox_env(cfg, extra={"REDROOM_ALLOW_LOOPBACK_HTTP": "1"})
        target_ok = d_root / "Programs" / "Redroom_Online"
        fail404 = d_root / "Programs" / "Redroom_Fail404"
        failsha = d_root / "Programs" / "Redroom_FailSha"
        for stale_dir in (target_ok, fail404, failsha):
            shutil.rmtree(stale_dir, ignore_errors=True)
        drive_installer_wizard(
            online_exe,
            [
                "--install-dir",
                str(target_ok),
                "--allow-loopback-http",
                "--payload-url",
                f"{base_url}/{portable_zip.name}",
                "--payload-sha256",
                p_sha,
            ],
            env,
            ctl_port,
            snap_tmp,
            "ONLINE SETUP",
            "Redroom Online Setup",
            artifacts / "setup_online_wizard.png",
        )
        assert (target_ok / "Redroom.exe").is_file()

        r404 = _run_silent_online_install(online_exe, fail404, f"{base_url}/missing.zip", p_sha, env)
        assert r404.returncode != 0 and srv.missing_hits == 1, (
            f"404 must fail cleanly with 0 retries (rc={r404.returncode}, hits={srv.missing_hits})"
        )

        rsha = _run_silent_online_install(online_exe, failsha, f"{base_url}/tampered.zip", p_sha, env)
        assert rsha.returncode != 0 and not (failsha / "app").exists(), (
            f"Tampered SHA-256 must fail closed (rc={rsha.returncode})."
        )
    finally:
        srv.shutdown()


def run_portable_relocation_check(portable_zip: Path, cfg: dict[str, Any], ver: str) -> None:
    """Verify Portable ZIP extracts and runs with embedded Python without host Python on PATH."""
    reloc = sandbox_d_root(cfg) / "PortableReloc"
    shutil.rmtree(reloc, ignore_errors=True)
    with zipfile.ZipFile(portable_zip, "r") as zf:
        zf.extractall(reloc)
    env = build_sandbox_env(cfg, strip_python_from_path=True)
    t0 = time.monotonic()
    r1 = subprocess.run(
        [str(reloc / "Redroom.exe"), "--dry-run"],
        cwd=str(reloc),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        stdin=subprocess.DEVNULL,
    )
    dt = time.monotonic() - t0
    assert r1.returncode == 0 and dt < 5.0, (
        f"Portable --dry-run failed or slow ({dt:.2f}s, rc={r1.returncode}): {r1.stdout}\n{r1.stderr}"
    )
    r2 = subprocess.run(
        [str(reloc / "Redroom.exe"), "--version"],
        cwd=str(reloc),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    assert r2.returncode == 0 and ver in r2.stdout, f"Portable --version failed: {r2.stdout}\n{r2.stderr}"
    assert not (reloc / "app" / "scripts" / "stage_git_scrub_dryrun.py").exists()
    r3 = subprocess.run(
        [
            str(reloc / "app" / "python" / "python.exe"),
            "-c",
            "import redroom, foundation_core; print(redroom.__version__)",
        ],
        cwd=str(reloc),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        stdin=subprocess.DEVNULL,
    )
    assert r3.returncode == 0 and ver in r3.stdout, f"Embedded python import failed: {r3.stderr}"
