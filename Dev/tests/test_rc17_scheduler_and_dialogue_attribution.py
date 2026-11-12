from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = DEV_ROOT.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ProgressiveMatcher
from redroom.core.prober import MediaProbeResult
from redroom.web.parity import ParityServiceManager


class TestRC17SchedulerAndDialogueAttribution(unittest.TestCase):
    def test_version_lockstep_rc17(self) -> None:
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
        self.assertTrue(expected_ver.startswith("0.1."))
        changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.0.0-rc.17] - 2026-11-02", changelog)

    def test_phase1_scheduler_descriptions_auto_migration_and_dual_key_toggle(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            # Seed a legacy pre-RC17 schedules.json lacking description and interval_hours
            sched_file = cache_dir / "schedules.json"
            sched_file.write_text(
                json.dumps(
                    {
                        "deferred_until": 0.0,
                        "paused": False,
                        "jobs": [
                            {
                                "id": "nightly_scan",
                                "name": "Nightly Source Folder Scan & Stage",
                                "schedule": "Daily 03:00",
                                "enabled": False,
                                "run_if_missed": True,
                                "last_run_at": "",
                                "next_run_at": "03:00",
                            },
                            {
                                "id": "weekly_scratch_clean",
                                "name": "Weekly Scratch & Orphan Cleanup",
                                "schedule": "Sun 04:00",
                                "enabled": True,
                                "run_if_missed": True,
                                "last_run_at": "",
                                "next_run_at": "Sun 04:00",
                            },
                            {
                                "id": "daily_integrity_audit",
                                "name": "Daily Library CRC32 Ledger Verification",
                                "schedule": "Daily 05:00",
                                "enabled": False,
                                "run_if_missed": True,
                                "last_run_at": "",
                                "next_run_at": "05:00",
                            },
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                scratch_dir=root / "scratch",
                cache_dir=cache_dir,
                log_dir=root / "logs",
                config_file=root / "config.json",
            )
            pm = ParityServiceManager(cfg, lambda msg, lvl=None: None)
            st = pm.get_scheduler_status()
            self.assertTrue(st["ok"])
            self.assertEqual(len(st["jobs"]), 3)
            by_id = {j["id"]: j for j in st["jobs"]}
            self.assertIn("Scans raw source rip directories", by_id["nightly_scan"]["description"])
            self.assertEqual(by_id["nightly_scan"]["interval_hours"], 24)
            self.assertIn("Safely purges temporary OCR sheets", by_id["weekly_scratch_clean"]["description"])
            self.assertEqual(by_id["weekly_scratch_clean"]["interval_hours"], 168)
            self.assertIn("Performs background CRC32 sample checks", by_id["daily_integrity_audit"]["description"])
            self.assertEqual(by_id["daily_integrity_audit"]["interval_hours"], 24)

            # Verify on-disk schedules.json was auto-migrated with descriptions and without transient keys
            persisted = json.loads(sched_file.read_text(encoding="utf-8"))
            self.assertNotIn("ok", persisted)
            self.assertNotIn("schedules", persisted)
            self.assertEqual(persisted["jobs"][0]["interval_hours"], 24)
            self.assertTrue(bool(persisted["jobs"][0]["description"]))

            # Toggle via job_id (used by frontend POST) and via id
            updated1 = pm.update_schedule({"job_id": "nightly_scan", "enabled": True})
            self.assertTrue({j["id"]: j for j in updated1["jobs"]}["nightly_scan"]["enabled"])
            updated2 = pm.update_schedule({"id": "nightly_scan", "enabled": False})
            self.assertFalse({j["id"]: j for j in updated2["jobs"]}["nightly_scan"]["enabled"])

    def test_phase1_frontend_render_schedules_and_css(self) -> None:
        app_js = (DEV_ROOT / "redroom" / "web" / "static" / "app.js").read_text(encoding="utf-8")
        styles_css = (DEV_ROOT / "redroom" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("const displayName = j.name || j.label || actualId;", app_js)
        self.assertIn("rr-job-desc rr-muted", app_js)
        self.assertIn("JSON.stringify({ id: actualId, job_id: actualId, ...patch })", app_js)
        self.assertNotIn("Interval: every ${j.interval_hours}h • Last Run:", app_js)
        self.assertIn(".rr-job-desc", styles_css)

    def test_phase2_stage1_unique_title_hit_evaluates_full_window_keywords(self) -> None:
        cfg = RedroomConfig()
        matcher = ProgressiveMatcher(cfg)
        probe = MediaProbeResult(
            path=Path("TALES FROM THE CRYPT SEASON 5 DISC 1-C5.mkv"),
            filename="TALES FROM THE CRYPT SEASON 5 DISC 1-C5.mkv",
            size_bytes=1024 * 1024,
            duration_seconds=1615.0,
            source_hint="DVD",
        )
        candidates = [
            {
                "episode_number": 4,
                "season_number": 5,
                "name": "Food for Thought",
                "overview": "A cruel circus mind reader uses his powers on his wife at a carnival sideshow.",
                "runtime": 27,
            },
            {
                "episode_number": 5,
                "season_number": 5,
                "name": "People Who Live in Brass Hearses",
                "overview": (
                    "Ex-convict Billy and his slow-witted brother Virgil plot revenge and rob an ice cream "
                    "truck vendor who sent Billy to prison for stealing a precious gem."
                ),
                "runtime": 27,
            },
        ]
        # Stage 1 opening has ONLY the Crypt Keeper cold-open intro + spoken episode title (0 plot keywords)
        opening_intro = (
            "AH HA HA HA! ALL RIGHT CREEPS, IT IS FOURTH AND GHOUL. TONIGHT'S TALE IS A NASTY BIT "
            "OF OFFENSE I CALL PEOPLE WHO LIVE IN BRASS HEARSES."
        )
        # Full transcript has moderate episode dialogue with synopsis keywords (5 hits -> floored to 90% via Title Hit)
        full_dialogue = (
            f"{opening_intro} BILLY AND HIS BROTHER VIRGIL JUST GOT OUT OF PRISON "
            "AND FOLLOW THE ICE CREAM TRUCK DOWN THE STREET."
        )
        dialogue_samples = {
            "opening": opening_intro,
            "middle": "BILLY AND VIRGIL FOLLOW THE ICE CREAM TRUCK.",
            "all": full_dialogue,
        }

        res = matcher.match_episode(
            probe=probe,
            show_title="Tales from the Crypt",
            year=1989,
            season_num=5,
            candidates=candidates,
            dialogue_samples=dialogue_samples,
            file_index=5,
            inferred_ep_index=5,
        )
        self.assertTrue(res.matched)
        self.assertTrue(res.is_verified)
        self.assertEqual(res.episode_num, 5)
        self.assertIsNotNone(res.confidence_breakdown)
        bd = res.confidence_breakdown
        assert bd is not None
        # Must reflect full-window synopsis keyword hits rather than 0/N from the cold-open intro
        self.assertGreaterEqual(bd.keyword_hits, 4)
        summary = bd.summary_str()
        self.assertIn("(Title Hit,", summary)
        self.assertIn(f"{bd.keyword_hits}/{bd.keyword_total} hits)", summary)
        self.assertNotIn("(0/", summary)
        self.assertIn("Verbatim spoken title card matched;", bd.factors[0].description)

    def test_phase2_zero_keyword_spoken_title_guards_consensus_and_labels_honestly(self) -> None:
        cfg = RedroomConfig()
        matcher = ProgressiveMatcher(cfg)
        probe = MediaProbeResult(
            path=Path("TALES FROM THE CRYPT SEASON 5 DISC 1-C5.mkv"),
            filename="TALES FROM THE CRYPT SEASON 5 DISC 1-C5.mkv",
            size_bytes=1024 * 1024,
            duration_seconds=1615.0,
            source_hint="DVD",
        )
        candidates = [
            {
                "episode_number": 5,
                "season_number": 5,
                "name": "People Who Live in Brass Hearses",
                "overview": (
                    "Ex-convict Billy and his slow-witted brother Virgil plot revenge and rob an ice cream "
                    "truck vendor who sent Billy to prison for stealing a precious gem."
                ),
                "runtime": 27,
            },
        ]
        # Both opening and full window contain only the spoken title card and 0 synopsis keywords
        cold_only = "TONIGHT'S TALE I CALL PEOPLE WHO LIVE IN BRASS HEARSES."
        res = matcher.match_episode(
            probe=probe,
            show_title="Tales from the Crypt",
            year=1989,
            season_num=5,
            candidates=candidates,
            dialogue_samples={"opening": cold_only, "middle": "", "all": cold_only},
            file_index=5,
            inferred_ep_index=5,
        )
        self.assertTrue(res.matched)
        self.assertIsNotNone(res.confidence_breakdown)
        bd = res.confidence_breakdown
        assert bd is not None
        self.assertEqual(bd.keyword_hits, 0)
        # With 0 synopsis keyword hits, consensus_boost (+Consensus) must NOT fire
        self.assertFalse(bd.consensus_boost)
        summary = bd.summary_str()
        self.assertIn("Diag: 90% (Spoken Title, 0/", summary)
        self.assertNotIn("+Consensus", summary)


if __name__ == "__main__":
    unittest.main()
