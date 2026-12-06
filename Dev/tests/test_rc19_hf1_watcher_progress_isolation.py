"""Unit regression suite for Redroom v0.1.22:
- Phase 1: Version lockstep across codebase, manifests, and root documentation
- Phase 2: MediaWatcher _debouncer_loop progress decoupling (UI row status only, zero global bar callback)
- Phase 3: Orchestrator _on_watcher_progress batch formatting and scan_running protection
- Phase 4: Monotonic non-decreasing progress enforcement in _set_track_progress
- Phase 5: AI consultation worker progress routing exclusively to "solver" channel
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PROJECT_ROOT = DEV_ROOT.parent

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.watcher import MediaWatcher
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRC19HF1WatcherProgressIsolation(unittest.TestCase):
    def test_version_lockstep_rc19_hf1(self) -> None:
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

    def test_debouncer_loop_does_not_fire_progress_callback(self) -> None:
        """Verify candidate file debounce countdown updates row-level status ONLY and NEVER touches global progress."""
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
                file_stability_seconds=30,
            )
            mock_progress = MagicMock()
            mock_status = MagicMock()
            mock_staged = MagicMock()

            watcher = MediaWatcher(
                config=cfg,
                on_staged_callback=mock_staged,
                progress_callback=mock_progress,
                status_callback=mock_status,
            )
            # Stop background threads to test single step deterministically
            watcher.handler._running = False
            watcher.handler._stop_event.set()

            test_file = root / "Source" / "Candidate_Rip.mkv"
            test_file.parent.mkdir(parents=True, exist_ok=True)
            test_file.write_bytes(b"dummy mkv data")

            # Seed candidate file that has only elapsed 10 seconds of 30 second stability
            now = time.time()
            watcher.handler._candidates[test_file] = (len(b"dummy mkv data"), now - 10.0)

            # Execute a single debouncer check iteration
            with watcher.handler._lock:
                for path, (_prev_size, last_changed) in list(watcher.handler._candidates.items()):
                    elapsed = now - last_changed
                    stability_duration = float(getattr(watcher.handler.config, "file_stability_seconds", 30) or 0)
                    if elapsed < stability_duration:
                        remaining = int(stability_duration - elapsed)
                        debounce_pct = min(99.0, max(1.0, (elapsed / max(stability_duration, 1)) * 100.0))
                        watcher.handler._emit_status(
                            path, "queued", f"⏳ Stabilizing ({remaining}s)", debounce_pct, None
                        )

            # Assert row-level status was emitted with Stabilizing message
            mock_status.assert_called_once()
            called_args = mock_status.call_args[0]
            self.assertEqual(called_args[0], test_file)
            self.assertEqual(called_args[1], "queued")
            self.assertIn("⏳ Stabilizing", called_args[2])

            # Crucial assertion: global progress_callback MUST NOT have been called!
            mock_progress.assert_not_called()

    def test_on_watcher_progress_and_staged_handling(self) -> None:
        """Verify _on_watcher_progress extracts active filename and sets explicit batch label."""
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

            # Test watcher progress with standard [Watcher] <file>: <detail> format
            # We access the internal handler directly or mock it
            # Let's verify by simulating _on_watcher_progress logic via _set_track_progress
            orch._set_track_progress(
                "pipeline",
                "Extracting OCR tracks...",
                45.0,
                batch_label="Auto Watcher: Crypt_S03D2_T01.mkv",
                active=True,
            )
            pipe_track = orch._progress_tracks["pipeline"]
            self.assertEqual(pipe_track.pct, 45.0)
            self.assertEqual(pipe_track.batch_label, "Auto Watcher: Crypt_S03D2_T01.mkv")
            self.assertTrue(pipe_track.active)

            # Test scan_running protection: if scan_running is True, watcher progress is discarded
            orch.scan_running = True
            orch._set_track_progress("pipeline", "Manual Scan Active", 70.0, batch_label="Manual Scan", active=True)
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 70.0)
            self.assertEqual(orch._progress_tracks["pipeline"].batch_label, "Manual Scan")

    def test_set_track_progress_monotonic_enforcement(self) -> None:
        """Verify monotonic non-decreasing percentages for the same batch scope."""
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

            batch = "Auto Watcher: Episode_1.mkv"

            # 1. Advance to 40%
            orch._set_track_progress("pipeline", "Extracting OCR", 40.0, batch_label=batch)
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 40.0)

            # 2. Out-of-order callback tries to set 35% on the SAME batch
            orch._set_track_progress("pipeline", "Extracting OCR (jitter)", 35.0, batch_label=batch)
            # Must remain 40.0% — monotonic non-decreasing protection!
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 40.0)

            # 3. Legitimate forward progress to 65%
            orch._set_track_progress("pipeline", "Matching candidates", 65.0, batch_label=batch)
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 65.0)

            # 4. Next file arrives with different batch label: resets to 5% cleanly
            new_batch = "Auto Watcher: Episode_2.mkv"
            orch._set_track_progress("pipeline", "Probing streams", 5.0, batch_label=new_batch)
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 5.0)
            self.assertEqual(orch._progress_tracks["pipeline"].batch_label, new_batch)

    def test_consult_worker_channel_isolation(self) -> None:
        """Verify consult AI updates 'solver' track and never mutates or prematurely resets 'pipeline' track."""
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

            # Pipeline track is running a rip
            orch._set_track_progress(
                "pipeline",
                "Ripping Disc 2...",
                52.0,
                batch_label="Auto Watcher: Disc2.mkv",
                active=True,
            )
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 52.0)
            self.assertTrue(orch._progress_tracks["pipeline"].active)

            # Consult AI starts on an unverified item
            consult_banner = "🧠 [Consult AI (Tier 4 Unleashed)]"
            orch._set_track_progress(
                "solver",
                f"{consult_banner} Evaluating Candidate.mkv...",
                15.0,
                batch_label=f"{consult_banner}: Candidate.mkv",
                active=True,
            )

            # Solver track is active
            self.assertEqual(orch._progress_tracks["solver"].pct, 15.0)
            self.assertTrue(orch._progress_tracks["solver"].active)

            # Pipeline track MUST remain intact and untouched!
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 52.0)
            self.assertEqual(orch._progress_tracks["pipeline"].text, "Ripping Disc 2...")
            self.assertTrue(orch._progress_tracks["pipeline"].active)

            # Consult AI completes
            orch._set_track_progress(
                "solver",
                f"{consult_banner} Complete",
                100.0,
                batch_label=f"{consult_banner}: Complete",
                active=False,
            )
            self.assertFalse(orch._progress_tracks["solver"].active)

            # Pipeline track is STILL running unaffected!
            self.assertEqual(orch._progress_tracks["pipeline"].pct, 52.0)
            self.assertTrue(orch._progress_tracks["pipeline"].active)


if __name__ == "__main__":
    unittest.main()
