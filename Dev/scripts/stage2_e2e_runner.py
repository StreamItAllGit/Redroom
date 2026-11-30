# @module stage2_e2e_runner.py
# @purpose Execute Two-Build 4-Drive Sandbox Stage 2 E2E across Offline/Online installers, Portable ZIP, Mother v0.3.0 proxy, DPAPI restart persistence, and live CDP screenshots.
# @inputs TestAutomation bundle directory, Mother v0.3.0 build directory, Foundation sandbox_ctl, and sandbox CLI overrides (@depends-on argparse, stage2_e2e_helpers, sandbox_ctl, secrets_dpapi)
# @outputs Stage 2 PNG evidence artifacts, redroom-v<Version>-stage2-e2e.json receipt, and zero host snapshot diff (@exports main)
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import uuid
import zipfile
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_DEV_ROOT = _SCRIPT_DIR.parent
_REPO_ROOT = _DEV_ROOT.parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import stage2_e2e_helpers as h  # noqa: E402


def _resolve_tools_dir(explicit: str) -> Path:
    candidates: list[Path] = []
    if explicit.strip():
        candidates.append(Path(explicit))
    if env_tools := os.environ.get("FOUNDATION_TOOLS_DIR", "").strip():
        candidates.append(Path(env_tools))
    projects_root = _REPO_ROOT.parent.parent
    candidates.extend([
        projects_root / "_SharedLibs" / "Foundation" / "Latest" / "tools",
        projects_root / "_SharedLibs" / "Foundation" / "v0.5.5" / "tools",
        _REPO_ROOT.parent / "Foundation" / "Dev" / "tools",
    ])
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


def _drive_installer_wizard(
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
    port, tok = h.free_port(), uuid.uuid4().hex
    cmd = [
        str(exe),
        *extra_args,
        "--automation-port", str(port),
        "--automation-token", tok,
        "--automation-snapshot-dir", str(snap_tmp),
        "--no-launch",
        "--no-daemon-restart",
    ]
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL)
    h.attach_automation(ctl_port, port, tok, proc.pid, label, snap_tmp)
    try:
        ac = h.AutomationClient(port, tok, snap_tmp)
        ac.wait_ready()
        tree0 = ac.tree()
        badge = h.find_node(tree0, text_contains=expected_label)
        assert badge is not None, f"Expected '{expected_label}' subtitle/badge in tree: {tree0}"
        if launch_cb := h.find_node(tree0, control_type="CheckBox", text_contains="launch"):
            ac.click(launch_cb["id"])
            time.sleep(0.15)
        ac.snapshot(start_png)
        install_btn = (
            h.find_node(tree0, control_type="Button", text_contains="Install")
            or h.find_node(tree0, control_type="Button", text_contains="Upgrade")
        )
        assert install_btn is not None, f"Install/Upgrade button not found in wizard tree: {tree0}"
        ac.click(install_btn["id"])
        deadline = time.monotonic() + 240.0
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                tree = ac.tree()
                done_btn = (
                    h.find_node(tree, control_type="Button", text_contains="Finish")
                    or h.find_node(tree, control_type="Button", text_contains="Close")
                    or h.find_node(tree, control_type="Button", text_contains="Launch")
                )
                if done_btn and done_btn.get("isEnabled"):
                    if "launch" in str(done_btn.get("text", "")).lower():
                        if cb := h.find_node(tree, control_type="CheckBox", text_contains="launch"):
                            ac.click(cb["id"])
                            time.sleep(0.2)
                            done_btn = h.find_node(ac.tree(), control_type="Button", text_contains="Finish") or done_btn
                    if done_png is not None:
                        ac.snapshot(done_png)
                    ac.click(done_btn["id"])
                    break
            except Exception:
                pass
            time.sleep(0.5)
        assert proc.wait(timeout=30) == 0, f"{label} exited {proc.returncode}"
    finally:
        h.detach_automation(ctl_port, port, proc.pid)
        h.stop_proc(proc)


def _run_offline_wizard_and_upgrade(offline_exe: Path, cfg: dict, artifacts: Path, ctl_port: int, snap_tmp: Path) -> Path:
    d_root = Path(f"{cfg['drives']['SANDBOX_D_DRIVE']}\\") if cfg["drives"].get("SANDBOX_D_DRIVE") else Path(cfg["dBackingDir"])
    install_dir = d_root / "Programs" / "StreamItAll" / "Mother" / "Redroom"
    shutil.rmtree(install_dir, ignore_errors=True)
    env = h.build_sandbox_env(cfg, offline_no_proxy=True)
    _drive_installer_wizard(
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

    up = subprocess.run([str(offline_exe), "--silent", "--upgrade", "--install-dir", str(install_dir), "--no-daemon-restart"], env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
    assert up.returncode == 0, f"Offline --upgrade failed ({up.returncode}): {up.stdout}\n{up.stderr}"
    assert DpapiSecretsStore(install_dir / "data").get_secret("tmdbApiKey") == "rr_upgrade_preserve_sentinel_9988"
    assert json.loads(seed_settings.read_text(encoding="utf-8"))["ui_density"] == "touch"
    return install_dir


def _run_online_and_negative_gates(online_exe: Path, portable_zip: Path, cfg: dict, artifacts: Path, ctl_port: int, snap_tmp: Path) -> None:
    d_root = Path(f"{cfg['drives']['SANDBOX_D_DRIVE']}\\") if cfg["drives"].get("SANDBOX_D_DRIVE") else Path(cfg["dBackingDir"])
    p_sha = hashlib.sha256(portable_zip.read_bytes()).hexdigest()
    srv = h.start_payload_server(portable_zip)
    try:
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        env = h.build_sandbox_env(cfg, extra={"REDROOM_ALLOW_LOOPBACK_HTTP": "1"})
        target_ok = d_root / "Programs" / "Redroom_Online"
        fail404 = d_root / "Programs" / "Redroom_Fail404"
        failsha = d_root / "Programs" / "Redroom_FailSha"
        for stale_dir in (target_ok, fail404, failsha):
            shutil.rmtree(stale_dir, ignore_errors=True)
        _drive_installer_wizard(
            online_exe,
            ["--install-dir", str(target_ok), "--allow-loopback-http", "--payload-url", f"{base_url}/{portable_zip.name}", "--payload-sha256", p_sha],
            env,
            ctl_port,
            snap_tmp,
            "ONLINE SETUP",
            "Redroom Online Setup",
            artifacts / "setup_online_wizard.png",
        )
        assert (target_ok / "Redroom.exe").is_file()

        fail404 = d_root / "Programs" / "Redroom_Fail404"
        r404 = subprocess.run([str(online_exe), "--silent", "--allow-loopback-http", "--install-dir", str(fail404), "--payload-url", f"{base_url}/missing.zip", "--payload-sha256", p_sha, "--no-daemon-restart"], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert r404.returncode != 0 and srv.missing_hits == 1, f"404 must fail cleanly with 0 retries (rc={r404.returncode}, hits={srv.missing_hits})"

        failsha = d_root / "Programs" / "Redroom_FailSha"
        rsha = subprocess.run([str(online_exe), "--silent", "--allow-loopback-http", "--install-dir", str(failsha), "--payload-url", f"{base_url}/tampered.zip", "--payload-sha256", p_sha, "--no-daemon-restart"], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert rsha.returncode != 0 and not (failsha / "app").exists(), f"Tampered SHA-256 must fail closed (rc={rsha.returncode})."
    finally:
        srv.shutdown()


def _run_portable_relocation_check(portable_zip: Path, cfg: dict, ver: str) -> None:
    d_root = Path(f"{cfg['drives']['SANDBOX_D_DRIVE']}\\") if cfg["drives"].get("SANDBOX_D_DRIVE") else Path(cfg["dBackingDir"])
    reloc = d_root / "PortableReloc"
    shutil.rmtree(reloc, ignore_errors=True)
    with zipfile.ZipFile(portable_zip, "r") as zf:
        zf.extractall(reloc)
    env = h.build_sandbox_env(cfg, strip_python_from_path=True)
    t0 = time.monotonic()
    r1 = subprocess.run([str(reloc / "Redroom.exe"), "--dry-run"], cwd=str(reloc), env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    dt = time.monotonic() - t0
    assert r1.returncode == 0 and dt < 5.0, f"Portable --dry-run failed or slow ({dt:.2f}s, rc={r1.returncode}): {r1.stdout}\n{r1.stderr}"
    r2 = subprocess.run([str(reloc / "Redroom.exe"), "--version"], cwd=str(reloc), env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    assert r2.returncode == 0 and ver in r2.stdout, f"Portable --version failed: {r2.stdout}\n{r2.stderr}"
    assert not (reloc / "app" / "scripts" / "stage_git_scrub_dryrun.py").exists()
    r3 = subprocess.run([str(reloc / "app" / "python" / "python.exe"), "-c", "import redroom, foundation_core; print(redroom.__version__)"], cwd=str(reloc), env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    assert r3.returncode == 0 and ver in r3.stdout, f"Embedded python import failed: {r3.stderr}"


def _wait_port_closed(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.2)


def _run_app_mother_and_browser_checks(install_dir: Path, mother_dir: Path, cfg: dict, artifacts: Path, ver: str) -> None:
    d_root = Path(f"{cfg['drives']['SANDBOX_D_DRIVE']}\\") if cfg["drives"].get("SANDBOX_D_DRIVE") else Path(cfg["dBackingDir"])
    media_root = d_root / "SandboxMedia"
    shutil.rmtree(media_root, ignore_errors=True)
    shutil.rmtree(d_root / "SandboxMother", ignore_errors=True)
    rips_dir, proc_dir, scratch_dir = media_root / "Rips", media_root / "Processed", media_root / "Scratch"
    sample_dir = proc_dir / "Movies" / "Sample (2024)"
    for p in (rips_dir, sample_dir, scratch_dir):
        p.mkdir(parents=True, exist_ok=True)
    sample_mkv = sample_dir / "Sample (2024).mkv"
    ff = h.find_ffmpeg()
    for target in (rips_dir / "Synthetic_Rip_Test.mkv", sample_mkv):
        r_ff = subprocess.run([ff, "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(target)], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        assert r_ff.returncode == 0 and target.is_file(), f"ffmpeg failed: {r_ff.stderr}"
    (sample_dir / "Regular.srt").write_text("1\n00:00:00,100 --> 00:00:01,500\nRedroom Stage 2 Sample\n", encoding="utf-8")

    rr_data, rr_logs = install_dir / "data", install_dir / "logs"
    rr_port = h.free_port()
    env = h.build_sandbox_env(cfg)
    empty_rips = media_root / "EmptyRips"
    empty_rips.mkdir(parents=True, exist_ok=True)

    p1 = subprocess.Popen([str(install_dir / "Redroom.exe"), "--data-dir", str(rr_data), "--log-dir", str(rr_logs), "--tray-only", "--no-browser", "--managed-by-mother", "--bind", "127.0.0.1", "--port", str(rr_port)], cwd=str(install_dir), env=env, stdin=subprocess.DEVNULL)
    try:
        t0 = time.monotonic()
        h.wait_http_ok(f"http://127.0.0.1:{rr_port}/api/v1/health", timeout=25.0)
        startup_s = time.monotonic() - t0
        print(f"[STAGE2] Redroom HTTP server ready in {startup_s:.2f}s", flush=True)
        assert startup_s < 25.0, f"Direct HTTP startup took {startup_s:.2f}s (>=25s)"

        st_c, _, _ = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/config", {"source_dir": str(empty_rips), "processed_dir": str(proc_dir), "scratch_dir": str(scratch_dir)})
        assert st_c == 200
        st_scan, _, scan_empty = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/scan", {})
        assert st_scan in (200, 409), f"Unexpected empty scan status {st_scan}: {scan_empty}"
        st_dr, _, drives_res = h.http_json("GET", f"http://127.0.0.1:{rr_port}/api/v1/system/drives")
        assert st_dr == 200 and drives_res.get("sandboxActive") is True
        st_stp, _, _ = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/jobs/stop-all", {})
        assert st_stp == 200

        st_p, _, _ = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/config", {"source_dir": str(rips_dir), "tmdb_api_key": "rr_stage2_secret_tmdb_987654", "ui_density": "comfortable"})
        assert st_p == 200
        for sf in (rr_data / "config").glob("settings*.json"):
            assert "rr_stage2_secret_tmdb_987654" not in sf.read_text(encoding="utf-8"), f"Plaintext secret leaked to {sf}"
        assert "domain" not in json.loads((rr_data / "config" / "settings.json").read_text(encoding="utf-8"))
        assert (rr_data / "secrets.dpapi").is_file()
        st_scan2, _, scan_media = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/scan", {})
        assert st_scan2 in (200, 409), f"Unexpected Stage 2 media scan status {st_scan2}: {scan_media}"

        rel_q = urllib.parse.quote("Movies/Sample (2024)/Sample (2024).mkv")
        st_mi, _, mi = h.http_json("GET", f"http://127.0.0.1:{rr_port}/api/v1/media/info?history_rel={rel_q}")
        raw_u0 = str((mi.get("launch") or {}).get("raw_url") or mi.get("raw_url") or "")
        assert st_mi == 200 and "/api/v1/media/raw/" in raw_u0, f"media/info failed: {mi}"
        st_rng, rng_hdrs, rng_bytes = h.http_raw("GET", f"http://127.0.0.1:{rr_port}/api/v1/media/raw/Sample.mkv?history_rel={rel_q}", headers={"Range": "bytes=0-15"})
        assert st_rng == 206 and len(rng_bytes) == 16 and "content-range" in rng_hdrs
        st_sd, _, _ = h.http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/system/shutdown", {})
        assert st_sd == 200 and p1.wait(timeout=15) is not None
    finally:
        h.stop_proc(p1)
    _wait_port_closed(rr_port, timeout=5.0)

    mother_data, mother_logs = d_root / "SandboxMother" / "data", d_root / "SandboxMother" / "logs"
    (mother_data / "manifests").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((install_dir / "app" / "suite.manifest.json").read_text(encoding="utf-8"))
    manifest["installDir"] = str(install_dir)
    manifest["executable"] = "Redroom.exe"
    manifest["internalPort"] = rr_port
    manifest["controlDeckPort"] = rr_port
    manifest["workerArgs"] = ["--managed-by-suite", "--bind", "127.0.0.1", "--data-dir", str(rr_data), "--log-dir", str(rr_logs)]
    (mother_data / "manifests" / "redroom.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    mother_port, cdp_port = h.free_port(), h.free_port()
    mother_proc = subprocess.Popen([str(mother_dir / "Mother.exe"), "--tray-only", "--data-dir", str(mother_data), "--log-dir", str(mother_logs), "--port", str(mother_port)], cwd=str(mother_dir), env=env, stdin=subprocess.DEVNULL)
    edge_proc = None
    try:
        h.wait_http_ok(f"http://127.0.0.1:{mother_port}/api/v1/health", timeout=20.0)
        proxy_base = f"http://127.0.0.1:{mother_port}/app/redroom"
        h.wait_http_ok(f"{proxy_base}/", timeout=25.0)
        st_idx, _, idx_raw = h.http_raw("GET", f"{proxy_base}/", timeout=15.0)
        idx_html = idx_raw.decode("utf-8", errors="replace")
        assert st_idx == 200 and "subpath-base.js" in idx_html, f"Mother /app/redroom/ HTML proxy failed ({st_idx})"

        st_ps, _, ps = h.http_json("GET", f"{proxy_base}/api/v1/status")
        assert st_ps == 200 and ps.get("version") == ver
        cfg_ps = ps.get("config") or {}
        assert cfg_ps.get("hasTmdbApiKey") is True and cfg_ps.get("ui_density") == "comfortable", f"Cross-restart persistence failed: {cfg_ps}"
        assert "987654" not in json.dumps(ps) and bool((cfg_ps.get("maskedKeyHint") or {}).get("tmdbApiKey"))

        sse_st, sse_hdrs, sse_chunk = h.read_sse_first_event(f"{proxy_base}/api/v1/events", timeout=10.0)
        assert sse_st == 200 and "text/event-stream" in sse_hdrs.get("content-type", "")
        assert "gzip" not in sse_hdrs.get("content-encoding", "").lower() and "no" in sse_hdrs.get("x-accel-buffering", "").lower()
        assert "data:" in sse_chunk

        st_pm, _, pm = h.http_json("GET", f"{proxy_base}/api/v1/media/info?history_rel={rel_q}")
        raw_u1 = str((pm.get("launch") or {}).get("raw_url") or pm.get("raw_url") or "")
        parsed_u1 = urllib.parse.urlparse(raw_u1)
        assert st_pm == 200 and parsed_u1.path.startswith("/app/redroom/api/v1/media/"), f"Expected prefixed raw_url, got {pm}"
        fetch_u1 = raw_u1 if parsed_u1.scheme else f"http://127.0.0.1:{mother_port}{raw_u1}"
        st_pr, _, pr_bytes = h.http_raw("GET", fetch_u1, headers={"Range": "bytes=0-15"})
        assert st_pr == 206 and len(pr_bytes) == 16

        browser = h.find_browser()
        edge_proc = subprocess.Popen(
            [str(browser), f"--app={proxy_base}/", f"--user-data-dir={Path(cfg['sandboxRoot']) / 'browser_profile'}", "--new-window", "--window-size=1440,900", f"--remote-debugging-port={cdp_port}"],
            env=env, stdin=subprocess.DEVNULL,
        )
        cdp = h.CdpClient(cdp_port, url_fragment="/app/redroom")
        try:
            cdp.call("Page.enable")
            cdp.call("Runtime.enable")
            cdp.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            time.sleep(1.5)
            cdp.screenshot(artifacts / "stage2_desktop_dashboard.png")
            assert "Redroom" in (cdp.eval_js("document.title") or "")
            assert cdp.eval_js("document.querySelector('#version-pill')?.textContent?.trim()") == f"v{ver}"
            assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, "Desktop dashboard horizontal overflow"
            assert cdp.eval_js("document.querySelector('#topbar-density-select')?.value") == "comfortable"
            for extra_tab in ("#tab-btn-library", "#tab-btn-schedules", "#tab-btn-doctor"):
                cdp.eval_js(f"document.querySelector('{extra_tab}')?.click(); true;")
                time.sleep(0.3)
                assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, f"Overflow on {extra_tab}"
            cdp.eval_js("document.querySelector('#tab-btn-settings')?.click(); true;")
            time.sleep(0.7)
            assert cdp.eval_js("document.querySelector('#ui-density-select')?.value") == "comfortable"
            assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, "Desktop settings horizontal overflow"
            cdp.screenshot(artifacts / "stage2_desktop_settings.png")
            cdp.eval_js(
                "document.querySelector('#add-forensic-tool-form')?.closest('details')?.setAttribute('open', '');"
                "document.querySelector('#new-tool-id').value = 'BAD!KEY';"
                "document.querySelector('#new-tool-path').value = '';"
                "document.querySelector('#add-forensic-tool-btn')?.click(); true;"
            )
            time.sleep(0.4)
            assert cdp.eval_js("document.querySelector('#new-tool-id-err')?.hidden === false") is True
            cdp.screenshot(artifacts / "stage2_error_banner.png")
            cdp.eval_js("document.querySelector('#tab-btn-dashboard')?.click(); true;")
            cdp.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
            time.sleep(0.7)
            assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, "Mobile horizontal overflow"
            cdp.screenshot(artifacts / "stage2_mobile_390x844.png")
            assert not cdp.console_errors, f"Uncaught console errors: {cdp.console_errors}"
        finally:
            cdp.sock.close()
        h.http_json("POST", f"{proxy_base}/api/v1/system/shutdown", {})
        time.sleep(1.0)
    finally:
        h.stop_proc(edge_proc)
        h.stop_proc(mother_proc)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Redroom Stage 2 Sandbox E2E Runner")
    ap.add_argument("--version", default="0.2.1")
    ap.add_argument("--test-automation-dir", required=True)
    ap.add_argument("--mother-build-dir", default="")
    ap.add_argument("--sandbox-tools-dir", default="")
    ap.add_argument("--artifacts-dir", required=True)
    ap.add_argument("--exebox-control-port", type=int, default=0)
    ap.add_argument("--exebox-session-id", default="")
    ap.add_argument("--hub-url", default="http://127.0.0.1:5005")
    for fl in ("--sandbox-root", "--c-drive", "--d-drive", "--removable-drive", "--disc-drive", "--profile-dir", "--env-file"):
        ap.add_argument(fl, default=argparse.SUPPRESS)
    args = ap.parse_args(argv)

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

    h.emit_hub_event(args.hub_url, args.exebox_session_id, "S2-01", "Offline Setup + Upgrade", "running", f"Installing Redroom v{ver} into sandbox...")
    install_dir = _run_offline_wizard_and_upgrade(offline_exe, cfg, artifacts, args.exebox_control_port, snap_tmp)

    h.emit_hub_event(args.hub_url, args.exebox_session_id, "S2-02", "Online Setup & Negative Gates", "running", "Verifying loopback HTTP payload + 404/SHA fail-closed...")
    _run_online_and_negative_gates(online_exe, portable_zip, cfg, artifacts, args.exebox_control_port, snap_tmp)

    h.emit_hub_event(args.hub_url, args.exebox_session_id, "S2-03", "Portable ZIP Relocation", "running", "Verifying embedded Python 3.13 without host Python on PATH...")
    _run_portable_relocation_check(portable_zip, cfg, ver)

    h.emit_hub_event(args.hub_url, args.exebox_session_id, "S2-04", "Mother v0.3.0 Proxy, DPAPI & CDP UI", "running", "Verifying /app/redroom/ proxy, SSE, Range 206, DPAPI, and screenshots...")
    _run_app_mother_and_browser_checks(install_dir, mother_dir, cfg, artifacts, ver)

    diff = sandbox_ctl.diff_host_snapshots(cfg, name=snap_name)
    _ign = (".tmp.driveupload", ".tmp.drivedownload", "desktop.ini", "thumbs.db")
    host_files = [p for k in ("addedFiles", "removedFiles", "modifiedFiles") for p in diff.get(k, []) if not any(t in p.lower() for t in _ign)]
    host_reg = sum(len(diff.get(k, [])) for k in ("addedRegistryEntries", "removedRegistryEntries", "modifiedRegistryEntries"))
    assert len(host_files) == 0 and host_reg == 0, f"Host mutation leaked outside sandbox: {diff}"

    receipt = {
        "version": ver,
        "hostDiffCount": len(host_files) + host_reg,
        "artifacts": sorted(p.name for p in artifacts.glob("*.png")),
        "verifiedAtUtc": sandbox_ctl.utc_now_iso(),
    }
    sandbox_ctl.atomic_write_json(Path(cfg["sandboxRoot"]) / "runs" / f"redroom-v{ver}-stage2-e2e.json", receipt)
    h.emit_hub_event(args.hub_url, args.exebox_session_id, "S2-05", "Stage 2 E2E Complete", "passed", json.dumps(receipt))
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
