# @module: scripts.stage2_e2e_verify
# @purpose: Direct HTTP, Mother v0.3.0 proxy, SSE, Range 206, DPAPI, and CDP UI verification.
# @depends-on: json, pathlib, shutil, socket, subprocess, time, urllib.parse, stage2_e2e_clients, stage2_e2e_helpers
# @exports: run_app_mother_and_browser_checks
"""Stage 2 E2E runtime checks for direct Redroom HTTP, Mother proxy, DPAPI, and CDP UI."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Any

from stage2_e2e_clients import CdpClient
from stage2_e2e_helpers import (
    build_sandbox_env,
    find_browser,
    find_ffmpeg,
    free_port,
    http_json,
    http_raw,
    read_sse_first_event,
    sandbox_d_root,
    stop_proc,
    wait_http_ok,
)


def _wait_port_closed(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.2)


def _prepare_sandbox_media(d_root: Path) -> tuple[Path, Path, Path, Path]:
    media_root = d_root / "SandboxMedia"
    shutil.rmtree(media_root, ignore_errors=True)
    shutil.rmtree(d_root / "SandboxMother", ignore_errors=True)
    rips_dir, proc_dir, scratch_dir = media_root / "Rips", media_root / "Processed", media_root / "Scratch"
    sample_dir = proc_dir / "Movies" / "Sample (2024)"
    empty_rips = media_root / "EmptyRips"
    for p in (rips_dir, sample_dir, scratch_dir, empty_rips):
        p.mkdir(parents=True, exist_ok=True)
    ff = find_ffmpeg()
    for target in (rips_dir / "Synthetic_Rip_Test.mkv", sample_dir / "Sample (2024).mkv"):
        r_ff = subprocess.run(
            [
                ff,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=320x240:d=2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )
        assert r_ff.returncode == 0 and target.is_file(), f"ffmpeg failed: {r_ff.stderr}"
    (sample_dir / "Regular.srt").write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nRedroom Stage 2 Sample\n", encoding="utf-8"
    )
    return rips_dir, proc_dir, scratch_dir, empty_rips


def _verify_direct_redroom_http(
    install_dir: Path,
    env: dict[str, str],
    media_dirs: tuple[Path, Path, Path, Path],
    rr_port: int,
    rel_q: str,
) -> None:
    rips_dir, proc_dir, scratch_dir, empty_rips = media_dirs
    rr_data, rr_logs = install_dir / "data", install_dir / "logs"
    p1 = subprocess.Popen(
        [
            str(install_dir / "Redroom.exe"),
            "--data-dir",
            str(rr_data),
            "--log-dir",
            str(rr_logs),
            "--tray-only",
            "--no-browser",
            "--managed-by-mother",
            "--bind",
            "127.0.0.1",
            "--port",
            str(rr_port),
        ],
        cwd=str(install_dir),
        env=env,
        stdin=subprocess.DEVNULL,
    )
    try:
        t0 = time.monotonic()
        wait_http_ok(f"http://127.0.0.1:{rr_port}/api/v1/health", timeout=25.0)
        startup_s = time.monotonic() - t0
        print(f"[STAGE2] Redroom HTTP server ready in {startup_s:.2f}s", flush=True)
        assert startup_s < 25.0, f"Direct HTTP startup took {startup_s:.2f}s (>=25s)"

        st_c, _, _ = http_json(
            "POST",
            f"http://127.0.0.1:{rr_port}/api/v1/config",
            {"source_dir": str(empty_rips), "processed_dir": str(proc_dir), "scratch_dir": str(scratch_dir)},
        )
        assert st_c == 200
        st_scan, _, scan_empty = http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/scan", {})
        assert st_scan in (200, 409), f"Unexpected empty scan status {st_scan}: {scan_empty}"
        st_dr, _, drives_res = http_json("GET", f"http://127.0.0.1:{rr_port}/api/v1/system/drives")
        assert st_dr == 200 and drives_res.get("sandboxActive") is True
        st_stp, _, _ = http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/jobs/stop-all", {})
        assert st_stp == 200

        st_p, _, _ = http_json(
            "POST",
            f"http://127.0.0.1:{rr_port}/api/v1/config",
            {"source_dir": str(rips_dir), "tmdb_api_key": "rr_stage2_secret_tmdb_987654", "ui_density": "comfortable"},
        )
        assert st_p == 200
        for sf in (rr_data / "config").glob("settings*.json"):
            assert "rr_stage2_secret_tmdb_987654" not in sf.read_text(encoding="utf-8"), (
                f"Plaintext secret leaked to {sf}"
            )
        assert "domain" not in json.loads((rr_data / "config" / "settings.json").read_text(encoding="utf-8"))
        assert (rr_data / "secrets.dpapi").is_file()
        st_scan2, _, scan_media = http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/scan", {})
        assert st_scan2 in (200, 409), f"Unexpected Stage 2 media scan status {st_scan2}: {scan_media}"

        st_mi, _, mi = http_json("GET", f"http://127.0.0.1:{rr_port}/api/v1/media/info?history_rel={rel_q}")
        raw_u0 = str((mi.get("launch") or {}).get("raw_url") or mi.get("raw_url") or "")
        assert st_mi == 200 and "/api/v1/media/raw/" in raw_u0, f"media/info failed: {mi}"
        st_rng, rng_hdrs, rng_bytes = http_raw(
            "GET",
            f"http://127.0.0.1:{rr_port}/api/v1/media/raw/Sample.mkv?history_rel={rel_q}",
            headers={"Range": "bytes=0-15"},
        )
        assert st_rng == 206 and len(rng_bytes) == 16 and "content-range" in rng_hdrs
        st_sd, _, _ = http_json("POST", f"http://127.0.0.1:{rr_port}/api/v1/system/shutdown", {})
        assert st_sd == 200 and p1.wait(timeout=15) is not None
    finally:
        stop_proc(p1)
    _wait_port_closed(rr_port, timeout=5.0)


def _start_mother_proxy(
    install_dir: Path, mother_dir: Path, d_root: Path, rr_port: int, env: dict[str, str]
) -> tuple[subprocess.Popen[Any], int, str]:
    rr_data, rr_logs = install_dir / "data", install_dir / "logs"
    mother_data, mother_logs = d_root / "SandboxMother" / "data", d_root / "SandboxMother" / "logs"
    (mother_data / "manifests").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((install_dir / "app" / "suite.manifest.json").read_text(encoding="utf-8"))
    manifest["installDir"] = str(install_dir)
    manifest["executable"] = "Redroom.exe"
    manifest["internalPort"] = rr_port
    manifest["controlDeckPort"] = rr_port
    manifest["workerArgs"] = [
        "--managed-by-suite",
        "--bind",
        "127.0.0.1",
        "--data-dir",
        str(rr_data),
        "--log-dir",
        str(rr_logs),
    ]
    (mother_data / "manifests" / "redroom.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    mother_port = free_port()
    mother_proc = subprocess.Popen(
        [
            str(mother_dir / "Mother.exe"),
            "--tray-only",
            "--data-dir",
            str(mother_data),
            "--log-dir",
            str(mother_logs),
            "--port",
            str(mother_port),
        ],
        cwd=str(mother_dir),
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return mother_proc, mother_port, f"http://127.0.0.1:{mother_port}/app/redroom"


def _verify_mother_proxy_http_and_sse(proxy_base: str, mother_port: int, ver: str, rel_q: str) -> None:
    wait_http_ok(f"http://127.0.0.1:{mother_port}/api/v1/health", timeout=20.0)
    wait_http_ok(f"{proxy_base}/", timeout=25.0)
    st_idx, _, idx_raw = http_raw("GET", f"{proxy_base}/", timeout=15.0)
    idx_html = idx_raw.decode("utf-8", errors="replace")
    assert st_idx == 200 and "subpath-base.js" in idx_html, f"Mother /app/redroom/ HTML proxy failed ({st_idx})"

    st_ps, _, ps = http_json("GET", f"{proxy_base}/api/v1/status")
    assert st_ps == 200 and ps.get("version") == ver
    cfg_ps = ps.get("config") or {}
    assert cfg_ps.get("hasTmdbApiKey") is True and cfg_ps.get("ui_density") == "comfortable", (
        f"Cross-restart persistence failed: {cfg_ps}"
    )
    assert "987654" not in json.dumps(ps) and bool((cfg_ps.get("maskedKeyHint") or {}).get("tmdbApiKey"))

    sse_st, sse_hdrs, sse_chunk = read_sse_first_event(f"{proxy_base}/api/v1/events", timeout=10.0)
    assert sse_st == 200 and "text/event-stream" in sse_hdrs.get("content-type", "")
    assert (
        "gzip" not in sse_hdrs.get("content-encoding", "").lower()
        and "no" in sse_hdrs.get("x-accel-buffering", "").lower()
    )
    assert "data:" in sse_chunk

    st_pm, _, pm = http_json("GET", f"{proxy_base}/api/v1/media/info?history_rel={rel_q}")
    raw_u1 = str((pm.get("launch") or {}).get("raw_url") or pm.get("raw_url") or "")
    parsed_u1 = urllib.parse.urlparse(raw_u1)
    assert st_pm == 200 and parsed_u1.path.startswith("/app/redroom/api/v1/media/"), (
        f"Expected prefixed raw_url, got {pm}"
    )
    fetch_u1 = raw_u1 if parsed_u1.scheme else f"http://127.0.0.1:{mother_port}{raw_u1}"
    st_pr, _, pr_bytes = http_raw("GET", fetch_u1, headers={"Range": "bytes=0-15"})
    assert st_pr == 206 and len(pr_bytes) == 16


def _verify_cdp_ui(
    proxy_base: str, cfg: dict[str, Any], env: dict[str, str], artifacts: Path, ver: str
) -> subprocess.Popen[Any]:
    cdp_port = free_port()
    browser = find_browser()
    edge_proc = subprocess.Popen(
        [
            str(browser),
            f"--app={proxy_base}/",
            f"--user-data-dir={Path(cfg['sandboxRoot']) / 'browser_profile'}",
            "--new-window",
            "--window-size=1440,900",
            f"--remote-debugging-port={cdp_port}",
        ],
        env=env,
        stdin=subprocess.DEVNULL,
    )
    cdp = CdpClient(cdp_port, url_fragment="/app/redroom")
    try:
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if (
                cdp.eval_js("document.querySelector('#version-pill')?.textContent?.trim()") == f"v{ver}"
                and cdp.eval_js("document.querySelector('#topbar-density-select')?.value") == "comfortable"
            ):
                break
            time.sleep(0.25)
        cdp.screenshot(artifacts / "stage2_desktop_dashboard.png")
        assert "Redroom" in (cdp.eval_js("document.title") or "")
        assert cdp.eval_js("document.querySelector('#version-pill')?.textContent?.trim()") == f"v{ver}"
        assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
            "Desktop dashboard horizontal overflow"
        )
        assert cdp.eval_js("document.querySelector('#topbar-density-select')?.value") == "comfortable"
        for extra_tab in ("#tab-btn-library", "#tab-btn-schedules", "#tab-btn-doctor"):
            cdp.eval_js(f"document.querySelector('{extra_tab}')?.click(); true;")
            time.sleep(0.3)
            assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
                f"Overflow on {extra_tab}"
            )
        cdp.eval_js("document.querySelector('#tab-btn-settings')?.click(); true;")
        time.sleep(0.7)
        assert cdp.eval_js("document.querySelector('#ui-density-select')?.value") == "comfortable"
        assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
            "Desktop settings horizontal overflow"
        )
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
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
        )
        time.sleep(0.7)
        assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
            "Mobile horizontal overflow"
        )
        cdp.screenshot(artifacts / "stage2_mobile_390x844.png")
        assert not cdp.console_errors, f"Uncaught console errors: {cdp.console_errors}"
    finally:
        cdp.sock.close()
    return edge_proc


def run_app_mother_and_browser_checks(
    install_dir: Path, mother_dir: Path, cfg: dict[str, Any], artifacts: Path, ver: str
) -> None:
    """Verify Redroom HTTP server, DPAPI persistence, Mother proxy SSE/Range 206, and CDP UI."""
    d_root = sandbox_d_root(cfg)
    media_dirs = _prepare_sandbox_media(d_root)
    rr_port = free_port()
    env = build_sandbox_env(cfg)
    rel_q = urllib.parse.quote("Movies/Sample (2024)/Sample (2024).mkv")

    _verify_direct_redroom_http(install_dir, env, media_dirs, rr_port, rel_q)
    mother_proc, mother_port, proxy_base = _start_mother_proxy(install_dir, mother_dir, d_root, rr_port, env)
    edge_proc: subprocess.Popen[Any] | None = None
    try:
        _verify_mother_proxy_http_and_sse(proxy_base, mother_port, ver, rel_q)
        edge_proc = _verify_cdp_ui(proxy_base, cfg, env, artifacts, ver)
        http_json("POST", f"{proxy_base}/api/v1/system/shutdown", {})
        time.sleep(1.0)
    finally:
        stop_proc(edge_proc)
        stop_proc(mother_proc)
