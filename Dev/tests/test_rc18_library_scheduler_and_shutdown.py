"""Unit regression suite for Redroom v1.0.0-rc.18:
- Phase 1: Uvicorn SSE stream termination, timeout_graceful_shutdown=2 & 2.5s watchdog
- Phase 2: Native .NET Redroom.exe & Base64 -EncodedCommand daemon termination in installer
- Phase 3: Auto-Promote on initial hydration, config re-assertion & periodic sweeper
- Phase 4 & 5: Unified "Library" explorer API (/api/v1/library), chunking, caching & source filters
- Phase 6: Interactive Scheduler Cadence, Run Time, Day-of-Week & Catch-Up controls
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PROJECT_ROOT = DEV_ROOT.parent

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import StagedItem
from redroom.web.media import is_path_within_allowed_roots, resolve_media_target
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


class TestRC18LibrarySchedulerAndShutdown(unittest.TestCase):
    def test_version_lockstep_rc18(self) -> None:
        active_state = json.loads((PROJECT_ROOT / "active.state").read_text(encoding="utf-8-sig"))
        expected_ver = active_state["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        pyproject = (DEV_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{expected_ver}"', pyproject)
        installer_csproj = (DEV_ROOT / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
        self.assertIn(f">{expected_ver}</Version>", installer_csproj)
        launcher_csproj = (DEV_ROOT / "launcher" / "Redroom.Launcher.csproj").read_text(encoding="utf-8")
        self.assertIn(f">{expected_ver}</Version>", launcher_csproj)
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"redroom-shell-v{expected_ver}", sw_js)
        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f">v{expected_ver}</span>", index_html)
        self.assertIn('<span class="rr-tab-label">Library</span>', index_html)
        self.assertIn('id="lib-source-pills"', index_html)
        self.assertIn('id="lib-pagination-bar"', index_html)
        self.assertRegex(expected_ver, r"^\d+\.\d+\.\d+")
        changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [Unreleased]", changelog)

    def test_phase1_sse_shutdown_event_and_uvicorn_timeout_graceful_shutdown(self) -> None:
        daemon_py = (DEV_ROOT / "redroom" / "web" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn("timeout_graceful_shutdown=2", daemon_py)
        self.assertIn("threading.Timer(2.5, lambda: os._exit(0))", daemon_py)
        self.assertIn("psutil.process_iter", daemon_py)

        server_py = (DEV_ROOT / "redroom" / "web" / "server.py").read_text(encoding="utf-8")
        self.assertIn("orch._is_shutting_down.is_set()", server_py)
        self.assertIn('msg.get("event") == "shutdown"', server_py)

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
            with patch.object(orch.sse, "publish") as mock_pub:
                orch.shutdown_engine()
                self.assertTrue(orch._is_shutting_down.is_set())
                self.assertTrue(
                    any(call.args and call.args[0] == "shutdown" for call in mock_pub.call_args_list)
                )
            cfg.close_logger()

    def test_phase2_installer_encoded_command_and_redroom_exe_termination(self) -> None:
        installer_cs = "\n".join(
            p.read_text(encoding="utf-8") for p in sorted((DEV_ROOT / "installer").glob("*.cs"))
        )
        self.assertIn("-EncodedCommand", installer_cs)
        self.assertIn("Convert.ToBase64String(Encoding.Unicode.GetBytes(", installer_cs)
        self.assertIn('Process.GetProcessesByName("Redroom")', installer_cs)
        self.assertIn("Kill(entireProcessTree: true)", installer_cs)
        self.assertIn("ctx.DataDirectory", installer_cs)

    def test_phase3_auto_promote_on_initial_hydration_and_config_update(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            staging_root = root / "Staging"
            job_dir = staging_root / "Movies" / "TestMovie (2024) [work-12345678]"
            job_dir.mkdir(parents=True, exist_ok=True)
            mkv_file = job_dir / "TestMovie (2024) [work-12345678].mkv"
            mkv_file.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 512)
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
            (job_dir / ".staged_meta.json").write_text(
                json.dumps(staged_item.to_dict(), indent=2), encoding="utf-8"
            )

            cfg = RedroomConfig(
                source_dir=root / "Source",
                staging_dir=staging_root,
                processed_dir=root / "Processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                jobs_db_path=root / "jobs.db",
                auto_promote_default=True,
            )
            cfg.save()

            with patch.object(
                RedroomWebOrchestrator, "_promote_verified_if_auto_enabled"
            ) as mock_promote:
                orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
                orch.start_async_hydration()
                orch.wait_for_hydration(timeout=5.0)
                self.assertTrue(
                    any(
                        call.args and call.args[0] == "Initial Hydration"
                        for call in mock_promote.call_args_list
                    ),
                    "Expected _promote_verified_if_auto_enabled('Initial Hydration') on startup",
                )

                mock_promote.reset_mock()
                orch.update_config({"auto_promote": True})
                self.assertTrue(
                    mock_promote.called,
                    "Expected update_config({'auto_promote': True}) to trigger auto-promotion even when already True",
                )
                orch._is_shutting_down.set()
            cfg.close_logger()

    def test_phase4_and_5_unified_library_explorer_pagination_source_filters_and_media_preview(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            ext_lib = root / "ExternalPlexLibrary"
            ext_mov_dir = ext_lib / "Movies" / "Inception (2010)"
            ext_mov_dir.mkdir(parents=True, exist_ok=True)
            ext_mkv = ext_mov_dir / "Inception (2010) - BR (Original).mkv"
            ext_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"A" * 2048)
            ext_srt = ext_mov_dir / "Inception (2010) - BR (Original).en.srt"
            ext_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nDream within a dream.\n", encoding="utf-8")

            dest_dir = root / "Processed"
            prom_dir = dest_dir / "TV Shows" / "Severance (2022)" / "Season 01"
            prom_dir.mkdir(parents=True, exist_ok=True)
            prom_mkv = prom_dir / "Severance (2022) - S01E01 - Good News About Hell - BR (Original).mkv"
            prom_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"B" * 2048)

            cfg = RedroomConfig(
                source_dir=root / "Source",
                staging_dir=root / "Staging",
                processed_dir=dest_dir,
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
                config_file=root / "config.json",
                jobs_db_path=root / "jobs.db",
                media_libraries=[dest_dir, ext_lib],
            )
            cfg.save()

            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
            orch.library_index.refresh(force=True)
            app = create_web_app(config=cfg, orchestrator=orch)

            with TestClient(app, base_url="http://127.0.0.1:5180") as client:
                all_res = client.get("/api/v1/library?page=1&limit=50&source=all&refresh=1").json()
                self.assertTrue(all_res["ok"])
                self.assertEqual(all_res["total"], 2)
                self.assertEqual(all_res["promoted_total"], 1)
                self.assertEqual(all_res["library_total"], 1)

                prom_only = client.get("/api/v1/library?source=promoted").json()
                self.assertEqual(prom_only["total"], 1)
                self.assertTrue(prom_only["items"][0]["is_promoted"])
                self.assertEqual(prom_only["items"][0]["source"], "promoted")

                ext_only = client.get("/api/v1/library?source=library").json()
                self.assertEqual(ext_only["total"], 1)
                self.assertFalse(ext_only["items"][0]["is_promoted"])
                self.assertEqual(ext_only["items"][0]["source"], "library")
                self.assertIn("Inception", ext_only["items"][0]["stem"])

                # Verify pagination chunking (limit=1 -> total_pages=2)
                page1 = client.get("/api/v1/library?page=1&limit=1").json()
                self.assertEqual(len(page1["items"]), 1)
                self.assertEqual(page1["total_pages"], 2)

                # Verify external library media path containment & resolution
                self.assertTrue(is_path_within_allowed_roots(ext_mkv, cfg))
                target_mkv, title_lbl, variants = resolve_media_target(
                    orchestrator=orch, config=cfg, history_rel=str(ext_mkv)
                )
                self.assertEqual(target_mkv.resolve(), ext_mkv.resolve())
                self.assertIn("Inception", title_lbl)
                self.assertGreaterEqual(len(variants), 1)

            orch._is_shutting_down.set()
            cfg.close_logger()

    def test_phase6_interactive_scheduler_cadence_time_day_interval_and_sse(self) -> None:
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
            app = create_web_app(config=cfg, orchestrator=orch)

            with TestClient(app, base_url="http://127.0.0.1:5180") as client:
                st = client.get("/api/v1/scheduler/status").json()
                self.assertTrue(st["ok"])
                jobs_by_id = {j["id"]: j for j in st["scheduler"]["jobs"]}
                self.assertEqual(jobs_by_id["nightly_scan"]["cadence_type"], "daily")
                self.assertEqual(jobs_by_id["nightly_scan"]["run_time"], "03:00")
                self.assertTrue(jobs_by_id["nightly_scan"]["next_run_at"])

                # Update nightly_scan to Weekly on Wednesday at 02:30 with Catch-Up OFF
                upd_weekly = client.post(
                    "/api/v1/scheduler/update",
                    json={
                        "id": "nightly_scan",
                        "cadence_type": "weekly",
                        "day_of_week": "Wed",
                        "run_time": "02:30",
                        "run_if_missed": False,
                    },
                ).json()
                self.assertTrue(upd_weekly["ok"])
                ns_job = {j["id"]: j for j in upd_weekly["scheduler"]["jobs"]}["nightly_scan"]
                self.assertEqual(ns_job["cadence_type"], "weekly")
                self.assertEqual(ns_job["day_of_week"], "Wed")
                self.assertEqual(ns_job["run_time"], "02:30")
                self.assertEqual(ns_job["interval_hours"], 168)
                self.assertEqual(ns_job["schedule"], "Every Wed at 02:30")
                self.assertFalse(ns_job["run_if_missed"])

                # Update daily_integrity_audit to 12-hour interval
                upd_int = client.post(
                    "/api/v1/scheduler/update",
                    json={
                        "id": "daily_integrity_audit",
                        "cadence_type": "interval",
                        "interval_hours": 12,
                    },
                ).json()
                self.assertTrue(upd_int["ok"])
                ia_job = {j["id"]: j for j in upd_int["scheduler"]["jobs"]}["daily_integrity_audit"]
                self.assertEqual(ia_job["cadence_type"], "interval")
                self.assertEqual(ia_job["interval_hours"], 12)
                self.assertEqual(ia_job["schedule"], "Every 12 hours")

            orch._is_shutting_down.set()
            cfg.close_logger()


if __name__ == "__main__":
    unittest.main()
