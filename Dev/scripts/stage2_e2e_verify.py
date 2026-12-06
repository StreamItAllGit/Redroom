# @module: scripts.stage2_e2e_verify
# @purpose: Direct HTTP, Mother v0.3.0 proxy, SSE, Range 206, DPAPI, and 4-domain config verification.
# @depends-on: json, pathlib, shutil, socket, subprocess, time, urllib.parse, stage2_e2e_helpers, stage2_e2e_ui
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

from stage2_e2e_helpers import (
    build_sandbox_env,
    find_ffmpeg,
    free_port,
    http_json,
    http_raw,
    read_sse_first_event,
    sandbox_d_root,
    stop_proc,
    wait_http_ok,
)
from stage2_e2e_ui import verify_cdp_ui_suite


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
) -> float:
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
    startup_ms = 0.0
    try:
        t0 = time.monotonic()
        wait_http_ok(f"http://127.0.0.1:{rr_port}/api/v1/health", timeout=25.0)
        startup_ms = round((time.monotonic() - t0) * 1000.0, 1)
        print(f"[STAGE2] Redroom HTTP server ready in {startup_ms:.1f}ms", flush=True)
        assert startup_ms < 25000.0, f"Direct HTTP startup took {startup_ms:.1f}ms (>=25000ms)"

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
            {
                "source_dir": str(rips_dir),
                "tmdb_api_key": "rr_stage2_secret_tmdb_987654",
                "ui_density": "comfortable",
                "tvEpisodeOrderingSource": "tmdb_aired",
                "aiProviderKind": "local_openai",
                "perShowOrderingMap": {"Sample Show": "tmdb_episode_groups"},
            },
        )
        assert st_p == 200
        for sf in (rr_data / "config").glob("settings*.json"):
            assert "rr_stage2_secret_tmdb_987654" not in sf.read_text(encoding="utf-8"), (
                f"Plaintext secret leaked to {sf}"
            )
        assert "domain" not in json.loads((rr_data / "config" / "settings.json").read_text(encoding="utf-8"))
        ai_cfg = json.loads((rr_data / "config" / "settings.ai.json").read_text(encoding="utf-8"))
        assert ai_cfg.get("domain") == "ai" and ai_cfg.get("aiProviderKind") == "local_openai"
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
    log_file = rr_logs / "redroom.log"
    if log_file.is_file():
        assert "Traceback (most recent call last)" not in log_file.read_text(encoding="utf-8", errors="replace")
    return startup_ms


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
    assert cfg_ps.get("tvEpisodeOrderingSource") == "tmdb_aired"
    assert cfg_ps.get("aiProviderKind") == "local_openai"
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


def run_app_mother_and_browser_checks(
    install_dir: Path, mother_dir: Path, cfg: dict[str, Any], artifacts: Path, ver: str
) -> dict[str, Any]:
    """Verify Redroom HTTP server, DPAPI/v2 persistence, Mother proxy SSE/Range 206, and full CDP UI."""
    import run_sandbox_e2e

    d_root = sandbox_d_root(cfg)
    media_dirs = _prepare_sandbox_media(d_root)
    rr_port = free_port()
    env = build_sandbox_env(cfg)
    rel_q = urllib.parse.quote("Movies/Sample (2024)/Sample (2024).mkv")

    startup_ms = _verify_direct_redroom_http(install_dir, env, media_dirs, rr_port, rel_q)
    mother_proc, mother_port, proxy_base = _start_mother_proxy(install_dir, mother_dir, d_root, rr_port, env)
    edge_handle: dict[str, Any] | None = None
    try:
        _verify_mother_proxy_http_and_sse(proxy_base, mother_port, ver, rel_q)
        edge_handle = verify_cdp_ui_suite(proxy_base, cfg, env, artifacts, ver)
        http_json("POST", f"{proxy_base}/api/v1/system/shutdown", {})
        time.sleep(1.0)
    finally:
        run_sandbox_e2e.kill_spawndock_spawn(edge_handle)
        stop_proc(mother_proc)
    return {"startupToHealthyMs": startup_ms}
