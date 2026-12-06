# @module: scripts.stage2_e2e_ui
# @purpose: Host load sampling and full multi-tab, modal, drawer, and aspect-ratio CDP UI checks.
# @depends-on: ctypes, json, subprocess, time, pathlib, typing, stage2_e2e_clients, stage2_e2e_helpers
# @exports: sample_host_load, verify_cdp_ui_suite
"""Windows host-load sampler and multi-viewport CDP UI verification for Stage 2 E2E."""

from __future__ import annotations

import ctypes
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from stage2_e2e_clients import CdpClient
from stage2_e2e_helpers import find_browser, free_port

_ALL_TABS = (
    ("#tab-btn-dashboard", "stage2_desktop_dashboard.png"),
    ("#tab-btn-inspector", "stage2_desktop_inspector.png"),
    ("#tab-btn-library", None),
    ("#tab-btn-schedules", None),
    ("#tab-btn-remote", None),
    ("#tab-btn-doctor", None),
    ("#tab-btn-settings", "stage2_desktop_settings.png"),
)

_VIEWPORT_MATRIX: tuple[tuple[int, int, float, bool, str, str | None], ...] = (
    (1920, 1080, 1.0, False, "", "stage2_fhd_1920x1080.png"),
    (1280, 720, 1.0, False, "", None),
    (1280, 800, 1.0, False, "", None),
    (1280, 800, 1.3, False, "1.3", "stage2_laptop_1280x800_130.png"),
    (1024, 768, 1.0, False, "", None),
    (800, 600, 1.0, False, "", "stage2_compact_800x600.png"),
    (1680, 720, 1.0, False, "", "stage2_ultrawide_1680x720.png"),
    (390, 844, 2.0, True, "", "stage2_mobile_390x844.png"),
    (390, 844, 2.0, True, "1.3", "stage2_mobile_390x844_130.png"),
    (844, 390, 2.0, True, "", "stage2_mobile_844x390.png"),
)


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def sample_host_load() -> dict[str, Any]:
    """Samples live Windows CPU, RAM, and optional NVIDIA GPU telemetry without external deps."""
    ram_pct = 0.0
    try:
        ms = _MemoryStatusEx()
        ms.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            ram_pct = float(ms.dwMemoryLoad)
    except (AttributeError, OSError):
        ram_pct = 0.0

    cpu_pct = 0.0
    try:
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Processor).LoadPercentage | Select-Object -First 1",
            ],
            capture_output=True,
            text=True,
            timeout=6,
            stdin=subprocess.DEVNULL,
        )
        raw_cpu = (res.stdout or "").strip()
        if raw_cpu:
            cpu_pct = float(raw_cpu.splitlines()[0].strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        cpu_pct = 0.0

    gpu_pct, vram_mb = 0.0, 0.0
    try:
        nv = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4,
            stdin=subprocess.DEVNULL,
        )
        if nv.returncode == 0 and nv.stdout.strip():
            parts = [p.strip() for p in nv.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 2:
                gpu_pct, vram_mb = float(parts[0]), float(parts[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        gpu_pct, vram_mb = 0.0, 0.0

    band = (
        "HEAVY"
        if (cpu_pct >= 80.0 or ram_pct >= 88.0)
        else ("MODERATE" if (cpu_pct >= 45.0 or ram_pct >= 72.0) else "CLEAN")
    )
    return {
        "hostLoadBand": band,
        "hostCpuPct": round(cpu_pct, 1),
        "hostRamUsedPct": round(ram_pct, 1),
        "hostGpuUtilPct": round(gpu_pct, 1),
        "hostVramUsedMb": round(vram_mb, 1),
    }


def _check_tabs_and_controls(cdp: CdpClient, artifacts: Path) -> None:
    for tab_sel, shot_name in _ALL_TABS:
        cdp.eval_js(f"document.querySelector({json.dumps(tab_sel)})?.click(); true;")
        time.sleep(0.35)
        assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
            f"Overflow on {tab_sel}"
        )
        if shot_name:
            cdp.screenshot(artifacts / shot_name)

    assert cdp.eval_js("document.querySelector('#ui-density-select')?.value") == "comfortable"
    cdp.eval_js(
        "document.querySelector('#add-forensic-tool-form')?.closest('details')?.setAttribute('open', '');"
        "document.querySelector('#new-tool-id').value = 'BAD!KEY';"
        "document.querySelector('#new-tool-path').value = '';"
        "document.querySelector('#add-forensic-tool-btn')?.click(); true;"
    )
    time.sleep(0.35)
    assert cdp.eval_js("document.querySelector('#new-tool-id-err')?.hidden === false") is True
    cdp.screenshot(artifacts / "stage2_error_banner.png")

    cdp.eval_js("document.querySelector('#tab-btn-dashboard')?.click(); true;")
    cdp.eval_js("document.querySelector('#drawer-toggle-btn')?.click(); true;")
    time.sleep(0.35)
    cdp.eval_js("document.querySelector('#drawer-clear-logs-btn')?.click(); true;")
    time.sleep(0.2)
    cdp.screenshot(artifacts / "stage2_terminal_drawer.png")
    cdp.eval_js("document.querySelector('#drawer-close-btn')?.click(); true;")
    time.sleep(0.25)

    cdp.eval_js("document.querySelector('#btn-open-drives-modal')?.click(); true;")
    time.sleep(0.3)
    assert cdp.eval_js("Boolean(document.querySelector('#drives-table-dialog')?.open)") is True, (
        "DrivesTableModal did not open"
    )
    cdp.screenshot(artifacts / "stage2_drives_modal.png")
    cdp.eval_js("document.querySelector('#drives-table-dialog')?.close(); true;")
    time.sleep(0.2)


def verify_cdp_ui_suite(
    proxy_base: str, cfg: dict[str, Any], env: dict[str, str], artifacts: Path, ver: str
) -> dict[str, Any]:
    """Runs non-headless Chromium CDP checks across all 7 tabs, drawer, modal, and aspect-ratio matrix."""
    import run_sandbox_e2e

    cdp_port = free_port()
    browser = find_browser()
    edge_handle = run_sandbox_e2e.spawn_visible_via_spawndock(
        browser,
        [
            f"--app={proxy_base}/",
            f"--user-data-dir={Path(cfg['sandboxRoot']) / 'browser_profile'}",
            "--new-window",
            "--window-size=1440,900",
            f"--remote-debugging-port={cdp_port}",
        ],
        Path(cfg["sandboxRoot"]),
        "Redroom CDP UI",
        env,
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
        assert "Redroom" in (cdp.eval_js("document.title") or "")
        assert cdp.eval_js("document.querySelector('#version-pill')?.textContent?.trim()") == f"v{ver}"
        assert cdp.eval_js("document.querySelector('#topbar-density-select')?.value") == "comfortable"

        _check_tabs_and_controls(cdp, artifacts)

        cdp.eval_js("document.querySelector('#tab-btn-dashboard')?.click(); true;")
        for width, height, dsf, is_mobile, zoom_val, shot_name in _VIEWPORT_MATRIX:
            cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": dsf, "mobile": is_mobile},
            )
            cdp.eval_js(f"document.documentElement.style.zoom = {json.dumps(zoom_val)}; true;")
            time.sleep(0.4)
            assert cdp.eval_js("document.documentElement.scrollWidth <= window.innerWidth") is True, (
                f"Viewport {width}x{height} (zoom={zoom_val or '1.0'}) overflowed horizontally"
            )
            if shot_name:
                cdp.screenshot(artifacts / shot_name)

        cdp.eval_js("document.documentElement.style.zoom = ''; true;")
        assert not cdp.console_errors, f"Uncaught console errors: {cdp.console_errors}"
    finally:
        cdp.sock.close()
    return edge_handle
