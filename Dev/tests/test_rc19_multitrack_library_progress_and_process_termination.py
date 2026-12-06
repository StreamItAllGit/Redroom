"""Unit regression suite for Redroom v1.0.0-rc.19:
- Phase 1 & 2: Installer Win32 window close (WM_CLOSE), dedicated browser termination & port 5180 release
- Phase 3 & 4: Multi-Track isolated progress engine (pipeline, promotion, solver) & dedicated promotion transfer strip
- Phase 5: Library ingestion/refresh progress bar, callback telemetry & SSE broadcast
- Phase 6: Version lockstep across codebase, manifests, and root documentation
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PROJECT_ROOT = DEV_ROOT.parent

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.library_index import LibraryMasterIndex
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRC19MultiTrackLibraryAndProcessTermination(unittest.TestCase):
    def test_version_lockstep_rc19(self) -> None:
        active_state = json.loads((PROJECT_ROOT / "active.state").read_text(encoding="utf-8-sig"))
        expected_ver = active_state["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        pyproject = (DEV_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{expected_ver}"', pyproject)
        installer_csproj = (DEV_ROOT / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
        base_ver, _, suffix = expected_ver.partition("-")
        hf_rev = suffix.split(".")[-1] if any(suffix.startswith(p) for p in ("hf.", "alpha.", "beta.", "rc.")) else "0"
        expected_file_ver = f"{base_ver}.{hf_rev}"
        self.assertIn(f">{expected_ver}</Version>", installer_csproj)
        self.assertIn(f">{expected_file_ver}</FileVersion>", installer_csproj)
        launcher_csproj = (DEV_ROOT / "launcher" / "Redroom.Launcher.csproj").read_text(encoding="utf-8")
        self.assertIn(f">{expected_ver}</Version>", launcher_csproj)
        self.assertIn(f">{expected_file_ver}</FileVersion>", launcher_csproj)
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"redroom-shell-v{expected_ver}", sw_js)
        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f">v{expected_ver}</span>", index_html)
        app_js = (DEV_ROOT / "redroom" / "web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn(f'version: "{expected_ver}"', app_js)
        changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(
            f"## [{expected_ver}] -" in changelog or "## [Unreleased]" in changelog,
            f"CHANGELOG.md missing release or [Unreleased] section for {expected_ver}",
        )

    def test_phase1_installer_window_close_and_browser_process_termination(self) -> None:
        installer_cs = "\n".join(p.read_text(encoding="utf-8") for p in sorted((DEV_ROOT / "installer").glob("*.cs")))
        # Win32 EnumWindows + PostMessage WM_CLOSE
        self.assertIn("CloseRunningRedroomWindows", installer_cs)
        self.assertIn("EnumWindows", installer_cs)
        self.assertIn("PostMessage(hWnd, WmClose, IntPtr.Zero, IntPtr.Zero)", installer_cs)
        self.assertIn("WmClose = 0x0010", installer_cs)

        # Dedicated browser process search
        self.assertIn("FindDedicatedBrowserProcessIds", installer_cs)
        self.assertIn("msedge", installer_cs)
        self.assertIn("chrome", installer_cs)
        self.assertIn("--app=", installer_cs)
        self.assertIn("5180", installer_cs)

        # Port 5180 release verification
        self.assertIn("EnsurePortReleased", installer_cs)
        self.assertIn("TcpClient", installer_cs)

        # PID file cleanup includes redroom_web.pid
        self.assertIn("redroom_web.pid", installer_cs)
        self.assertIn("redroom_web_5180.pid", installer_cs)

    def test_phase2_app_js_window_close_on_shutdown(self) -> None:
        app_js = (DEV_ROOT / "redroom" / "web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("window.close()", app_js)
        self.assertIn('es.addEventListener("shutdown"', app_js)

    def test_phase3_multitrack_progress_isolation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(
                source_dir=root / "Source",
                staging_dir=root / "Staging",
                processed_dir=root / "Processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                jobs_db_path=root / "jobs.db",
            )
            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)

            # Check tracks initialization
            self.assertIn("pipeline", orch._progress_tracks)
            self.assertIn("promotion", orch._progress_tracks)
            self.assertIn("solver", orch._progress_tracks)

            # 1. Update pipeline track
            orch._set_track_progress("pipeline", "Scanning track 1...", 65.0, batch_label="Scanning", active=True)
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 65.0)
            self.assertEqual(orch.progress_pct, 65.0)
            self.assertEqual(orch.progress_text, "Scanning track 1...")

            # 2. Concurrently emit promotion track progress (e.g. 3% copying large file)
            orch._set_track_progress(
                "promotion", "Copying 3%...", 3.2, batch_label="Promoting Episode", speed_str="8.5 MB/s", active=True
            )
            self.assertEqual(orch._progress_tracks["promotion"].pct, 3.2)
            self.assertEqual(orch._progress_tracks["promotion"].speed_str, "8.5 MB/s")

            # Pipeline track MUST NOT be overwritten or reversed by promotion!
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 65.0)
            self.assertEqual(orch._progress_tracks["pipeline"].text, "Scanning track 1...")
            # Orchestrator root progress prioritizes active pipeline track
            self.assertEqual(orch.progress_pct, 65.0)

            # 3. Verify serialized queue payload contains both tracks
            q_payload = orch.serialize_queue()
            self.assertIn("tracks", q_payload)
            tracks_dict = q_payload["tracks"]
            self.assertIn("pipeline", tracks_dict)
            self.assertIn("promotion", tracks_dict)
            self.assertEqual(tracks_dict["pipeline"]["pct"], 65.0)
            self.assertEqual(tracks_dict["promotion"]["pct"], 3.2)
            self.assertEqual(tracks_dict["promotion"]["speed_str"], "8.5 MB/s")

            # 4. Deactivate promotion track
            orch._set_track_progress("promotion", "Promotion complete.", 100.0, active=False)
            self.assertFalse(orch._progress_tracks["promotion"].active)
            self.assertEqual(orch._progress_tracks["promotion"].pct, 100.0)

    def test_phase4_html_and_css_progress_dual_lanes(self) -> None:
        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="promo-progress-strip"', index_html)
        self.assertIn('id="promo-progress-text"', index_html)
        self.assertIn('id="promo-batch-summary"', index_html)
        self.assertIn('id="promo-bar-wrap"', index_html)
        self.assertIn('id="promo-fill"', index_html)

        styles_css = (DEV_ROOT / "redroom" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".rr-promo-strip", styles_css)
        self.assertIn(".rr-promo-track", styles_css)
        self.assertIn(".rr-promo-fill", styles_css)

    def test_phase5_library_progress_callback_and_ui(self) -> None:
        # 1. Test LibraryMasterIndex refresh with progress_callback
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            lib_dir = root / "Media" / "Movies"
            lib_dir.mkdir(parents=True, exist_ok=True)
            (lib_dir / "Test Movie (2020)").mkdir(parents=True, exist_ok=True)
            (lib_dir / "Test Movie (2020)" / "Test Movie (2020).mkv").write_bytes(b"dummy")

            cfg = RedroomConfig(
                source_dir=root / "Source",
                staging_dir=root / "Staging",
                processed_dir=root / "Processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                media_libraries=[str(root / "Media")],
            )

            lib_idx = LibraryMasterIndex(cfg)
            progress_events: list[tuple[str, float]] = []

            def _on_prog(msg: str, pct: float) -> None:
                progress_events.append((msg, pct))

            entries = lib_idx.refresh(force=True, root_timeout_seconds=2.0, progress_callback=_on_prog)
            self.assertEqual(len(entries), 1)
            self.assertTrue(len(progress_events) >= 2)
            self.assertEqual(progress_events[-1][1], 100.0)
            self.assertIn("Library index complete", progress_events[-1][0])

        # 2. Test orchestrator list_unified_library publishes library_progress SSE event
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(
                source_dir=root / "Source",
                staging_dir=root / "Staging",
                processed_dir=root / "Processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
            )
            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
            published: list[tuple[str, dict]] = []
            with patch.object(orch.sse, "publish", side_effect=lambda ev, data: published.append((ev, data))):
                res = orch.list_unified_library(page=1, limit=50, refresh=True)
                self.assertIn("items", res)
                lib_events = [data for ev, data in published if ev == "library_progress"]
                self.assertTrue(len(lib_events) >= 2)
                # First should be active=True
                self.assertTrue(lib_events[0].get("active"))
                # Last should be active=False and pct=100.0
                self.assertFalse(lib_events[-1].get("active"))
                self.assertEqual(lib_events[-1].get("pct"), 100.0)

        # 3. Test HTML and CSS have library progress bar components
        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="lib-progress-container"', index_html)
        self.assertIn('id="lib-progress-label"', index_html)
        self.assertIn('id="lib-progress-pct"', index_html)
        self.assertIn('id="lib-progress-bar"', index_html)

        styles_css = (DEV_ROOT / "redroom" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".rr-lib-progress-container", styles_css)
        self.assertIn(".rr-lib-progress-status", styles_css)
        self.assertIn(".rr-progress-bar-track", styles_css)
        self.assertIn(".rr-progress-bar-fill", styles_css)
        self.assertIn("rrShimmer", styles_css)
        self.assertIn("rrSpin", styles_css)


if __name__ == "__main__":
    unittest.main()
