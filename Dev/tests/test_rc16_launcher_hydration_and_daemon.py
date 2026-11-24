from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PROJECT_ROOT = DEV_ROOT.parent

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.library_index import LibraryMasterIndex
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import StagedItem
from redroom.core.shortcuts import _resolve_default_install_root, ensure_windows_shortcuts
from redroom.web import daemon as daemon_mod
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRC16LauncherHydrationAndDaemon(unittest.TestCase):
    def test_version_lockstep_rc16(self) -> None:
        expected_ver = json.loads((PROJECT_ROOT / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        pyproject = (DEV_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{expected_ver}"', pyproject)
        installer_csproj = (DEV_ROOT / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
        self.assertIn(f">{expected_ver}</Version>", installer_csproj)
        launcher_csproj = (DEV_ROOT / "launcher" / "Redroom.Launcher.csproj").read_text(encoding="utf-8")
        self.assertIn(f">{expected_ver}</Version>", launcher_csproj)
        self.assertIn("<OutputType>WinExe</OutputType>", launcher_csproj)
        self.assertIn("<TreatWarningsAsErrors>true</TreatWarningsAsErrors>", launcher_csproj)
        self.assertIn("<Nullable>enable</Nullable>", launcher_csproj)
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"redroom-shell-v{expected_ver}", sw_js)

    def test_phase1_native_launcher_source_and_shortcut_resolution(self) -> None:
        launcher_cs = (DEV_ROOT / "launcher" / "Program.cs").read_text(encoding="utf-8")
        self.assertIn("AttachConsole(AttachParentProcess)", launcher_cs)
        self.assertIn("redroom.ui.cli", launcher_cs)
        self.assertIn('"open"', launcher_cs)
        self.assertIn('"serve"', launcher_cs)
        self.assertIn('"--daemon"', launcher_cs)
        self.assertIn("--no-browser", launcher_cs)
        self.assertIn("--data-dir", launcher_cs)
        self.assertIn("--config", launcher_cs)
        self.assertIn("--log-dir", launcher_cs)
        self.assertIn("APP_ISOLATED_TEST", launcher_cs)
        self.assertIn("--tray-only", launcher_cs)
        self.assertIn("--dry-run", launcher_cs)

        shortcuts_src = (DEV_ROOT / "redroom" / "core" / "shortcuts.py").read_text(encoding="utf-8")
        self.assertIn('"Redroom.exe"', shortcuts_src)
        self.assertTrue(_resolve_default_install_root().exists())
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            res_missing = ensure_windows_shortcuts(install_root=root, create_start_menu=False, create_launcher_lnk=True)
            self.assertFalse(res_missing["ok"])
            (root / "Redroom.exe").write_bytes(b"MZ")
            res_present = ensure_windows_shortcuts(install_root=root, create_start_menu=False, create_launcher_lnk=True)
            self.assertTrue(res_present["ok"])

    def test_phase2_library_index_trusts_cached_mtime_without_per_file_exists(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            lib_dir = root / "Library"
            show_dir = lib_dir / "TV Shows" / "Star Trek (1966)" / "Season 01"
            show_dir.mkdir(parents=True)
            ep_file = show_dir / "Star Trek (1966) - S01E01.mkv"
            ep_file.write_bytes(b"\x00" * 1024)

            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                cache_dir=root / "cache",
                media_libraries=[lib_dir],
            )
            idx = LibraryMasterIndex(config=cfg)
            first_entries = idx.refresh(force=True)
            self.assertEqual(len(first_entries), 1)
            self.assertTrue(idx.cache_path.exists())

            # On subsequent refresh(force=False), folder mtime_ns matches cache, so
            # _scan_single_media_folder must NOT be called and cached entries are trusted directly.
            with patch.object(
                LibraryMasterIndex,
                "_scan_single_media_folder",
                side_effect=AssertionError("Should not rescan unchanged folder"),
            ):
                cached_entries = idx.refresh(force=False)
            self.assertEqual(len(cached_entries), 1)
            self.assertEqual(cached_entries[0].title, "Star Trek")

    def test_phase2_library_index_per_root_timeout_falls_back_to_cache(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            lib_dir = root / "SlowNAS"
            show_dir = lib_dir / "Movies" / "Inception (2010)"
            show_dir.mkdir(parents=True)
            mkv_file = show_dir / "Inception (2010).mkv"
            mkv_file.write_bytes(b"\x00" * 2048)

            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                cache_dir=root / "cache",
                media_libraries=[lib_dir],
            )
            idx = LibraryMasterIndex(config=cfg)
            initial = idx.refresh(force=True)
            self.assertEqual(len(initial), 1)

            # Simulate an expired root deadline during _iter_media_leaf_WriteFolders
            with patch.object(
                LibraryMasterIndex,
                "_iter_media_leaf_WriteFolders",
                return_value=([], True),
            ):
                fallback_entries = idx.refresh(force=False, root_timeout_seconds=0.5)
            self.assertEqual(len(fallback_entries), 1)
            self.assertEqual(Path(fallback_entries[0].path), mkv_file.resolve())

    def test_phase2_orchestrator_defer_initial_scan_and_background_hydration(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            staging_root = root / "rips" / ".staging"
            job_dir = staging_root / "Movies" / "TestMovie (2024) [work-12345678]"
            job_dir.mkdir(parents=True)
            mkv_file = job_dir / "TestMovie (2024) [work-12345678].mkv"
            mkv_file.write_bytes(b"\x00" * 512)
            staged_item = StagedItem(
                source_path=mkv_file,
                staged_dir=job_dir,
                staged_mkv=mkv_file,
                match_result=MatchResult(
                    matched=True,
                    is_verified=True,
                    tmdb_id=101,
                    title="TestMovie",
                    year=2024,
                    is_movie=True,
                    confidence=0.96,
                ),
            )
            meta_file = job_dir / ".staged_meta.json"
            meta_file.write_text(json.dumps(staged_item.to_dict(), indent=2), encoding="utf-8")

            cfg = RedroomConfig(
                source_dir=root / "rips",
                processed_dir=root / "processed",
                staging_dir=staging_root,
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                jobs_db_path=root / "jobs.db",
                media_libraries=[root / "library"],
            )

            refresh_called = {"count": 0}

            def slow_refresh(*args, **kwargs):
                refresh_called["count"] += 1
                time.sleep(0.05)
                return []

            try:
                with patch.object(LibraryMasterIndex, "refresh", side_effect=slow_refresh):
                    t0 = time.monotonic()
                    orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
                    elapsed = time.monotonic() - t0
                    # Constructor must return without running synchronous library_index.refresh()
                    self.assertLess(elapsed, 0.25)
                    self.assertEqual(refresh_called["count"], 0)
                    self.assertFalse(orch._hydration_done_event.is_set())

                    orch.start_async_hydration()
                    self.assertTrue(orch.wait_for_hydration(timeout=5.0))
                    self.assertGreaterEqual(len(orch.staged_items), 1)
                    self.assertGreaterEqual(refresh_called["count"], 1)
            finally:
                cfg.close_logger()

    def test_phase3_start_daemon_kills_timed_out_child_and_open_suppresses_browser(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                web_host="127.0.0.1",
                web_port=59180,
            )

            fake_proc = MagicMock()
            fake_proc.pid = 42424
            fake_proc.poll.return_value = None

            monotonic_values = iter([100.0, 100.1, 131.0])

            with (
                patch.object(daemon_mod, "probe_health", return_value=None),
                patch.object(daemon_mod.subprocess, "Popen", return_value=fake_proc),
                patch.object(daemon_mod.time, "monotonic", side_effect=lambda: next(monotonic_values, 135.0)),
                patch.object(daemon_mod.time, "sleep", return_value=None),
            ):
                res = daemon_mod.start_daemon(cfg, port=59180)
                self.assertFalse(res["ok"])
                self.assertIn("Timed out", res["error"])
                fake_proc.kill.assert_called_once()

            with (
                patch.object(
                    daemon_mod,
                    "start_daemon",
                    return_value={"ok": False, "running": False, "url": "http://127.0.0.1:59180", "error": "Timed out"},
                ),
                patch.object(daemon_mod, "launch_browser_window") as mock_browser,
            ):
                open_res = daemon_mod.open_desktop_window(cfg)
                self.assertFalse(open_res["ok"])
                self.assertFalse(open_res["window_opened"])
                mock_browser.assert_not_called()

    def test_phase3_run_foreground_server_uses_defer_initial_scan_and_os_exit(self) -> None:
        daemon_src = (DEV_ROOT / "redroom" / "web" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn("RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)", daemon_src)
        self.assertIn("os._exit(0)", daemon_src)

    def test_phase4_installer_daemon_stop_and_legacy_cleanup_patterns(self) -> None:
        installer_cs = "\n".join(
            p.read_text(encoding="utf-8") for p in sorted((DEV_ROOT / "installer").glob("*.cs"))
        )
        self.assertIn("redroom_web*.pid", installer_cs)
        self.assertIn(".mkv-episode-matcher", installer_cs)
        self.assertIn("/api/v1/system/shutdown", installer_cs)
        self.assertIn('psi.ArgumentList.Add("redroom.ui.cli")', installer_cs)
        self.assertIn("entireProcessTree: true", installer_cs)
        self.assertIn('"Launch.bat"', installer_cs)
        self.assertIn('"Redroom.exe"', installer_cs)


if __name__ == "__main__":
    unittest.main()
