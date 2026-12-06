"""Unit & Regression Tests for Redroom v0.1.22:
1. Dynamic Schedule Titles & Descriptions (Pure Cadence Prefix: Daily / Weekly / Periodic, zero hardcoded 'Nightly'
or 'overnight')
2. Smart Heavy-Load Auto-Deferral Engine (CPU %, Win32 Fullscreen/D3D Game guard, RAM pressure, active pipeline hold
& resumption)
3. 5-Tier Spawned Task Priority Controls (Per-Schedule dropdown + Scoped thread-local subprocess priority override +
Dashboard/Settings selectors)
4. Version Lockstep (v0.1.22 / FileVersion 0.1.22.0)
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import redroom
from redroom.core.config import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    BELOW_NORMAL_PRIORITY_CLASS,
    IDLE_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    RedroomConfig,
)
from redroom.web.parity import ParityServiceManager

DEV_ROOT = Path(__file__).resolve().parent.parent


class TestRc19Hf2SchedulesAutoDeferAndPriority(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.cfg = RedroomConfig(
            source_dir=self.root / "rips",
            staging_dir=self.root / "rips" / ".staging",
            processed_dir=self.root / "processed",
            scratch_dir=self.root / "scratch",
            cache_dir=self.root / "cache",
            log_dir=self.root / "logs",
            config_file=self.root / "config.json",
            isolated_test=True,
            tray_only=True,
        )
        self.pm = ParityServiceManager(self.cfg, lambda msg, lvl=None: None)

    def tearDown(self) -> None:
        self.cfg.close_logger()
        self.tmp_dir.cleanup()

    def test_1_dynamic_schedule_titles_and_descriptions_pure_cadence_prefix(self) -> None:
        """Switching cadence/time dynamically updates job title prefix (Daily/Weekly/Periodic) and description with
        zero 'Nightly'/'overnight'.
        """
        status = self.pm.get_scheduler_status()
        by_id = {j["id"]: j for j in status["jobs"]}

        # Default nightly_scan is daily at 03:00 -> "Daily Source Folder Scan & Stage"
        scan_job = by_id["nightly_scan"]
        self.assertEqual(scan_job["name"], "Daily Source Folder Scan & Stage")
        self.assertNotIn("Nightly", scan_job["name"])
        self.assertNotIn("overnight", scan_job["description"].lower())
        self.assertIn("daily at 03:00", scan_job["description"])

        # Switch nightly_scan to 09:00 daily -> stays "Daily Source Folder Scan & Stage" with "daily at 09:00"
        res_0900 = self.pm.update_schedule({"id": "nightly_scan", "cadence_type": "daily", "run_time": "09:00"})
        scan_0900 = {j["id"]: j for j in res_0900["jobs"]}["nightly_scan"]
        self.assertEqual(scan_0900["name"], "Daily Source Folder Scan & Stage")
        self.assertIn("daily at 09:00", scan_0900["description"])
        self.assertEqual(scan_0900["schedule"], "Daily at 09:00")

        # Switch daily_integrity_audit to weekly on Wed at 14:30 -> "Weekly Library CRC32 Ledger Verification"
        res_weekly = self.pm.update_schedule(
            {
                "id": "daily_integrity_audit",
                "cadence_type": "weekly",
                "day_of_week": "wed",
                "run_time": "14:30",
            }
        )
        audit_weekly = {j["id"]: j for j in res_weekly["jobs"]}["daily_integrity_audit"]
        self.assertEqual(audit_weekly["name"], "Weekly Library CRC32 Ledger Verification")
        self.assertIn("every Wed at 14:30", audit_weekly["description"])
        self.assertEqual(audit_weekly["schedule"], "Every Wed at 14:30")

        # Switch weekly_scratch_clean to interval (every 12 hours) -> "Periodic Scratch & Orphan Cleanup"
        res_periodic = self.pm.update_schedule(
            {
                "id": "weekly_scratch_clean",
                "cadence_type": "interval",
                "interval_hours": 12,
            }
        )
        clean_periodic = {j["id"]: j for j in res_periodic["jobs"]}["weekly_scratch_clean"]
        self.assertEqual(clean_periodic["name"], "Periodic Scratch & Orphan Cleanup")
        self.assertIn("every 12 hours", clean_periodic["description"])
        self.assertEqual(clean_periodic["schedule"], "Every 12 hours")

    def test_2_smart_heavy_load_auto_deferral_holds_and_resumes_due_jobs(self) -> None:
        """Due scheduled jobs automatically defer when CPU/Fullscreen/Pipeline load is high and resume once idle."""
        self.pm.update_schedule(
            {
                "id": "weekly_scratch_clean",
                "enabled": True,
                "auto_defer_enabled": True,
                "auto_defer_cpu_threshold": 60,
                "auto_defer_fullscreen": True,
            }
        )

        # Simulate high CPU load (82%) -> due job should be held in pending_deferred
        with (
            patch("redroom.web.parity.psutil.cpu_percent", return_value=82.0),
            patch.object(ParityServiceManager, "_query_win32_fullscreen_state", return_value=(False, "Normal")),
        ):
            self.pm._load_cache = (0.0, (), {})
            due_while_busy = self.pm.evaluate_and_pop_due_jobs(
                pipeline_busy=False,
                force_job_ids=["weekly_scratch_clean"],
            )
            self.assertEqual(due_while_busy, [])
            st_busy = self.pm.get_scheduler_status()
            self.assertTrue(st_busy["is_auto_deferred"])
            self.assertIn("Host CPU 82% >= 60%", st_busy["auto_defer_reason"])
            job_busy = {j["id"]: j for j in st_busy["jobs"]}["weekly_scratch_clean"]
            self.assertTrue(job_busy.get("pending_deferred"))
            self.assertIn("Auto-Deferred", job_busy.get("last_result", ""))

        # Simulate Fullscreen D3D Game active even after CPU drops to 15% -> still held
        with (
            patch("redroom.web.parity.psutil.cpu_percent", return_value=15.0),
            patch.object(
                ParityServiceManager,
                "_query_win32_fullscreen_state",
                return_value=(True, "Fullscreen D3D Game/Application active"),
            ),
        ):
            self.pm._load_cache = (0.0, (), {})
            due_while_game = self.pm.evaluate_and_pop_due_jobs(pipeline_busy=False)
            self.assertEqual(due_while_game, [])
            st_game = self.pm.get_scheduler_status()
            self.assertTrue(st_game["is_auto_deferred"])
            self.assertIn("Fullscreen D3D Game", st_game["auto_defer_reason"])

        # Simulate system returning to idle (CPU 12%, Normal window state) -> held job pops and executes!
        with (
            patch("redroom.web.parity.psutil.cpu_percent", return_value=12.0),
            patch.object(ParityServiceManager, "_query_win32_fullscreen_state", return_value=(False, "Normal")),
        ):
            self.pm._load_cache = (0.0, (), {})
            due_resumed = self.pm.evaluate_and_pop_due_jobs(pipeline_busy=False)
            self.assertEqual(len(due_resumed), 1)
            self.assertEqual(due_resumed[0]["id"], "weekly_scratch_clean")
            self.assertEqual(due_resumed[0]["last_result"], "Resumed after load cleared")

            st_idle = self.pm.get_scheduler_status()
            job_idle = {j["id"]: j for j in st_idle["jobs"]}["weekly_scratch_clean"]
            self.assertFalse(job_idle.get("pending_deferred"))

    def test_3_five_tier_process_priority_and_per_schedule_scoped_override(self) -> None:
        """All 5 Win32 priority tiers map accurately and per-schedule scoped priority overrides work without mutating
        global priority.
        """
        self.assertEqual(self.cfg.set_process_priority("low", persist=False), IDLE_PRIORITY_CLASS)
        self.assertEqual(self.cfg.process_priority_name, "low")

        self.assertEqual(self.cfg.set_process_priority("below_normal", persist=False), BELOW_NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.cfg.process_priority_name, "below_normal")

        self.assertEqual(self.cfg.set_process_priority("normal", persist=False), NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.cfg.process_priority_name, "normal")

        self.assertEqual(self.cfg.set_process_priority("above_normal", persist=False), ABOVE_NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.cfg.process_priority_name, "above_normal")

        self.assertEqual(self.cfg.set_process_priority("high", persist=False), ABOVE_NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.cfg.process_priority_name, "high")

        # Scoped thread-local priority override for scheduled jobs
        self.assertEqual(self.cfg.get_effective_process_priority(), ABOVE_NORMAL_PRIORITY_CLASS)
        prev = self.cfg.set_scoped_priority_override("low")
        try:
            self.assertEqual(self.cfg.get_effective_process_priority(), IDLE_PRIORITY_CLASS)
            self.assertEqual(self.cfg.process_priority_name, "high")
        finally:
            self.cfg.set_scoped_priority_override(prev)
        self.assertEqual(self.cfg.get_effective_process_priority(), ABOVE_NORMAL_PRIORITY_CLASS)

        # Per-schedule task_priority persistence
        updated = self.pm.update_schedule({"id": "nightly_scan", "task_priority": "low"})
        scan_job = {j["id"]: j for j in updated["jobs"]}["nightly_scan"]
        self.assertEqual(scan_job["task_priority"], "low")

    def test_4_frontend_and_manifest_version_lockstep(self) -> None:
        """Verifies active.state lockstep and frontend Smart Load Guard + 5-tier Task Priority controls."""
        expected_ver = json.loads((DEV_ROOT.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        index_html = (DEV_ROOT / "redroom" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        app_js = (DEV_ROOT / "redroom" / "web" / "static" / "app.js").read_text(encoding="utf-8")
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        inst_csproj = (DEV_ROOT / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
        launch_csproj = (DEV_ROOT / "launcher" / "Redroom.Launcher.csproj").read_text(encoding="utf-8")

        self.assertIn(f"v{expected_ver}", index_html)
        self.assertIn("sched-auto-defer-chk", index_html)
        self.assertIn("sched-cpu-thresh", index_html)
        self.assertIn("sched-fullscreen-chk", index_html)
        self.assertIn("set-process-priority", index_html)
        self.assertIn('<option value="low">Low / Idle</option>', index_html)
        self.assertIn('<option value="above_normal">Above Normal</option>', index_html)
        self.assertIn(expected_ver, app_js)
        self.assertIn("rr-sched-priority", app_js)
        self.assertIn('$("sched-status-pill")', app_js)
        self.assertIn(expected_ver, sw_js)
        base_ver, _, suffix = expected_ver.partition("-")
        hf_rev = suffix.split(".")[-1] if any(suffix.startswith(p) for p in ("hf.", "alpha.", "beta.", "rc.")) else "0"
        expected_file_ver = f"{base_ver}.{hf_rev}"
        self.assertIn(f">{expected_file_ver}</FileVersion>", inst_csproj)
        self.assertIn(f">{expected_file_ver}</FileVersion>", launch_csproj)
        self.assertIn(f">{expected_ver}</Version>", inst_csproj)


if __name__ == "__main__":
    unittest.main()
