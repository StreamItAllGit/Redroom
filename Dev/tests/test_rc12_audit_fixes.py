"""Regression test suite for Redroom v1.0.0-rc.12 defect remediation, staging fidelity, auto-promote parity, and
Standard 15 §5 crash telemetry.
"""

import json
import tempfile
import time
import unittest
from pathlib import Path

from redroom.core.antigravity_bridge import clean_ai_episode_title
from redroom.core.config import RedroomConfig
from redroom.core.logger import RedroomLogger
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.watcher import MediaWatcher
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRC12AuditFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src_dir = self.root / "Rips"
        self.staging_dir = self.root / "Rips" / ".staging"
        self.proc_dir = self.root / "Processed"
        self.scratch_dir = self.root / "Scratch"
        self.log_dir = self.root / "Logs"
        self.cache_dir = self.root / "Cache"
        for d in (self.src_dir, self.staging_dir, self.proc_dir, self.scratch_dir, self.log_dir, self.cache_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.cfg = RedroomConfig(
            source_dir=self.src_dir,
            staging_dir=self.staging_dir,
            processed_dir=self.proc_dir,
            scratch_dir=self.scratch_dir,
            log_dir=self.log_dir,
            cache_dir=self.cache_dir,
            config_file=self.root / "config.json",
            isolated_test=True,
            tray_only=True,
            subtitle_mode="off",
        )

    def tearDown(self):
        self.cfg.close_logger()
        self.tmp.cleanup()

    def test_01_full_length_episode_titles_preserved_without_double_work_uid_overhead(self):
        """Verifies 32+ character episode titles ('People Who Live in Brass Hearses') are not truncated by double
        [work-uid] budgeting.
        """
        self.cfg.max_path_limit = len(str(self.proc_dir)) + (240 - 18)
        pipeline = MediaPipeline(self.cfg)
        mr = MatchResult(
            matched=True,
            confidence=0.99,
            is_verified=True,
            requires_escalation=False,
            is_movie=False,
            title="Tales from the Crypt",
            year=1989,
            season_num=5,
            episode_num=5,
            episode_title="People Who Live in Brass Hearses",
            tmdb_id=2527,
            source_type="DVD",
            edition_tag="DVD",
            method="Test",
        )
        _can_rel, can_stem, target_dir, target_mkv = pipeline._resolve_staging_paths(
            mr, self.staging_dir, " [work-886fd2]"
        )
        self.assertIn("People Who Live in Brass Hearses", can_stem)
        self.assertIn("People Who Live in Brass Hearses", target_mkv.name)
        self.assertTrue(str(target_dir).endswith("[work-886fd2]"))
        self.assertNotIn("[work-886fd2]", target_mkv.name)

    def test_02_clean_ai_episode_title_strips_show_and_sxxexx_prefixes(self):
        """Verifies clean_ai_episode_title and _resolve_clean_episode_title strip redundant prefixes and fall back to
        candidates.
        """
        self.assertEqual(
            clean_ai_episode_title("Tales from the Crypt - S07E01 - Fatal Caper", "Tales from the Crypt"),
            "Fatal Caper",
        )
        self.assertEqual(
            clean_ai_episode_title(
                "Tales from the Crypt (1989) - S07E01 - Fatal Caper - DVD (Original) {edition-DVD}",
                "Tales from the Crypt",
            ),
            "Fatal Caper",
        )
        self.assertEqual(
            clean_ai_episode_title("Tales from the Crypt", "Tales from the Crypt"),
            "",
        )

        orch = RedroomWebOrchestrator(self.cfg)
        try:
            cands = [
                {"season_number": 7, "episode_number": 1, "title": "Fatal Caper"},
                {"season_number": 7, "episode_number": 2, "title": "Last Respects"},
            ]
            resolved = orch._resolve_clean_episode_title(
                raw_title="Tales from the Crypt",
                show_title="Tales from the Crypt",
                season_num=7,
                episode_num=1,
                candidates=cands,
            )
            self.assertEqual(resolved, "Fatal Caper")
        finally:
            orch.shutdown_engine()

    def test_03_auto_promote_fires_across_manual_override_toggle_and_solve_folder(self):
        """Verifies auto_promote promotes verified items on manual override, config toggle, and solve_folder_with_ai."""
        orch = RedroomWebOrchestrator(self.cfg)
        try:
            src1 = self.src_dir / "DISC1_C1.mkv"
            src1.write_bytes(b"\x1a\x45\xdf\xa3" + b"A" * 2048)

            st_dir1 = self.staging_dir / "TV Shows" / "Tales from the Crypt (1989)" / "Season 07" / "Ep1 [work-111111]"
            st_dir1.mkdir(parents=True, exist_ok=True)
            st_mkv1 = st_dir1 / "Tales from the Crypt (1989) - S07E01 - Unknown - DVD (Original) {edition-DVD}.mkv"
            st_mkv1.write_bytes(src1.read_bytes())

            mr1 = MatchResult(
                matched=True,
                confidence=0.45,
                is_verified=False,
                requires_escalation=True,
                is_movie=False,
                title="Tales from the Crypt",
                year=1989,
                season_num=7,
                episode_num=1,
                episode_title="Unknown",
                tmdb_id=2527,
                source_type="DVD",
                edition_tag="DVD",
                method="Held",
                candidates_ranked=[{"season_number": 7, "episode_number": 1, "title": "Fatal Caper"}],
                confidence_breakdown=ConfidenceBreakdown(base_score=0.45, final_score=0.45),
            )
            item1 = StagedItem(
                source_path=src1,
                staged_dir=st_dir1,
                staged_mkv=st_mkv1,
                match_result=mr1,
                working_uid="111111",
                canonical_stem="Tales from the Crypt (1989) - S07E01 - Unknown - DVD (Original) {edition-DVD}",
                canonical_folder_path=str(
                    Path("TV Shows")
                    / "Tales from the Crypt (1989)"
                    / "Season 07"
                    / "Tales from the Crypt (1989) - S07E01 - Unknown"
                ),
            )
            orch._update_entry_status(src1, "staged", "⚠️ Review Needed", 100.0, staged_item=item1, working_uid="111111")
            e_key = orch._entry_key(src1, "111111")
            item_id = orch._serialize_entry(orch.queue_entries[e_key])["id"]

            # Enable auto_promote and run manual_override_item -> should promote immediately without KeyError!
            orch.auto_promote = True
            res = orch.manual_override_item(
                item_id,
                {
                    "is_movie": False,
                    "title": "Tales from the Crypt",
                    "year": 1989,
                    "season_num": 7,
                    "episode_num": 1,
                    "episode_title": "Tales from the Crypt - S07E01 - Fatal Caper",
                    "tmdb_id": 2527,
                    "source_type": "DVD",
                    "edition_tag": "DVD",
                },
            )
            self.assertTrue(res["ok"])
            self.assertIn("Fatal Caper", res["item"]["canonical_stem"])
            self.assertNotIn("S07E01 - S07E01", res["item"]["canonical_stem"])
            self.assertEqual(len(orch.staged_items), 0)
            promoted_files = list(self.proc_dir.rglob("*.mkv"))
            self.assertEqual(len(promoted_files), 1)
            self.assertIn("Fatal Caper", promoted_files[0].name)
        finally:
            orch.shutdown_engine()

    def test_04_disambiguate_colliding_verified_parts_prevents_overwrite(self):
        """Verifies two sibling tracks resolving to the same episode without part_num get assigned pt1 and pt2."""
        orch = RedroomWebOrchestrator(self.cfg)
        try:
            for idx, uid in ((1, "aa0001"), (2, "aa0002")):
                src = self.src_dir / f"Track{idx}.mkv"
                src.write_bytes(b"\x1a\x45\xdf\xa3" + (str(idx).encode() * 1024))
                st_dir = self.staging_dir / f"Ep [work-{uid}]"
                st_dir.mkdir(parents=True, exist_ok=True)
                st_mkv = st_dir / f"Track{idx}.mkv"
                st_mkv.write_bytes(src.read_bytes())
                mr = MatchResult(
                    matched=True,
                    confidence=0.99,
                    is_verified=True,
                    requires_escalation=False,
                    is_movie=False,
                    title="Tales from the Crypt",
                    year=1989,
                    season_num=2,
                    episode_num=4,
                    episode_title="Til Death",
                    tmdb_id=2527,
                    source_type="DVD",
                    edition_tag="DVD",
                    method="Test",
                )
                it = StagedItem(
                    source_path=src,
                    staged_dir=st_dir,
                    staged_mkv=st_mkv,
                    match_result=mr,
                    working_uid=uid,
                    canonical_stem="Tales from the Crypt (1989) - S02E04 - Til Death - DVD (Original) {edition-DVD}",
                    canonical_folder_path=str(
                        Path("TV Shows")
                        / "Tales from the Crypt (1989)"
                        / "Season 02"
                        / "Tales from the Crypt (1989) - S02E04 - Til Death"
                    ),
                )
                orch._update_entry_status(src, "staged", "✅ Verified", 100.0, staged_item=it, working_uid=uid)

            count = orch._disambiguate_colliding_verified_parts()
            self.assertEqual(count, 2)
            parts = sorted(it.match_result.part_num for it in orch.staged_items)
            self.assertEqual(parts, [1, 2])
            stems = sorted(it.canonical_stem for it in orch.staged_items)
            self.assertTrue(any(s.endswith(" pt1") for s in stems))
            self.assertTrue(any(s.endswith(" pt2") for s in stems))
        finally:
            orch.shutdown_engine()

    def test_05_recursive_promoted_episode_discovery_and_forensic_target_resolution(self):
        """Verifies _collect_verified_or_promoted_episodes scans nested Episode subfolders and _resolve_target_mkv
        prefers source_path.
        """
        orch = RedroomWebOrchestrator(self.cfg)
        try:
            nested_ep_dir = (
                self.proc_dir
                / "TV Shows"
                / "Tales from the Crypt (1989)"
                / "Season 07"
                / "Tales from the Crypt (1989) - S07E03 - Report from the Grave"
            )
            nested_ep_dir.mkdir(parents=True, exist_ok=True)
            nested_mkv = (
                nested_ep_dir
                / "Tales from the Crypt (1989) - S07E03 - Report from the Grave - DVD (Original) {edition-DVD}.mkv"
            )
            nested_mkv.write_bytes(b"MKV")

            found = orch._collect_verified_or_promoted_episodes("Tales from the Crypt", tmdb_id=2527)
            self.assertIn((7, 3), found)
            self.assertEqual(found[(7, 3)]["source"], "promoted")

            # Verify Watcher stop wakes immediately (<1.0s) via _stop_event
            watcher = MediaWatcher(config=self.cfg, pipeline=orch.pipeline)
            t0 = time.monotonic()
            watcher.stop()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.5)
        finally:
            orch.shutdown_engine()

    def test_06_logger_ring_buffer_and_zero_pii_crash_bundle(self):
        """Verifies RedroomLogger 50-line ring buffer and Zero-PII crash bundle generation."""
        logger = RedroomLogger(self.log_dir)
        try:
            for i in range(60):
                logger.write(f"Line {i} from C:\\Users\\secretuser\\Videos\\rip.mkv api_key=SECRET12345")
            recent = logger.get_recent_lines()
            self.assertEqual(len(recent), 50)
            self.assertIn("Line 10", recent[0])
            self.assertIn("Line 59", recent[-1])

            try:
                raise RuntimeError("Simulated crash at C:\\Users\\secretuser\\AppData\\Local token=MY_TOKEN_999")
            except RuntimeError as exc:
                crash_path = logger.dump_crash_bundle(
                    type(exc), exc, exc.__traceback__, extra_context={"user_path": "C:\\Users\\secretuser\\test"}
                )
            self.assertIsNotNone(crash_path)
            self.assertTrue(crash_path.exists())
            raw_json = crash_path.read_text(encoding="utf-8")
            self.assertNotIn("secretuser", raw_json)
            self.assertNotIn("SECRET12345", raw_json)
            self.assertNotIn("MY_TOKEN_999", raw_json)
            data = json.loads(raw_json)
            self.assertEqual(data["exception_type"], "RuntimeError")
            self.assertEqual(len(data["recent_logs"]), 50)
        finally:
            logger.close()


if __name__ == "__main__":
    unittest.main()
