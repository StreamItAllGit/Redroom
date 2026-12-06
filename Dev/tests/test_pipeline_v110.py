"""Unit tests for Redroom v1.1.0 pipeline enhancements:
- Nested path title extraction
- Metadata serialization (.staged_meta.json)
- Generalized compilation dual-staging
- Antigravity candidate re-binding
"""

import json
import tempfile
import unittest
from pathlib import Path

from redroom.core.config import RedroomConfig
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem


class TestPipelineV110(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = RedroomConfig(
            source_dir=self.root / "Rips",
            staging_dir=self.root / "staging_test",
            processed_dir=self.root / "processed_test",
            scratch_dir=self.root,
            log_dir=self.root / "logs",
        )
        self.pipeline = MediaPipeline(self.config)

    def tearDown(self):
        self.config.close_logger()
        self.tmp.cleanup()

    def test_clean_title_from_path_nested_structure_and_tags(self):
        # Nested inside Season 1 folder
        p1 = self.config.source_dir / "Doctor Who (2005)" / "Season 1" / "disc1_t01.mkv"
        title1, year1 = self.pipeline.clean_title_from_path(p1)
        self.assertEqual(title1, "Doctor Who")
        self.assertEqual(year1, 2005)

        # Nested inside Disc 2 folder
        p2 = self.config.source_dir / "Batman (Animated) (1992)" / "Disc 2" / "batman_c1.mkv"
        title2, year2 = self.pipeline.clean_title_from_path(p2)
        self.assertEqual(title2, "Batman (Animated)")
        self.assertEqual(year2, 1992)

        # Descriptive tag (US) preserved, technical noise (1080p) stripped
        p3 = self.config.source_dir / "The Office (US) (2005) (1080p)" / "Season 03" / "s03e01.mkv"
        title3, year3 = self.pipeline.clean_title_from_path(p3)
        self.assertEqual(title3, "The Office (US)")
        self.assertEqual(year3, 2005)

        # Root file with edition tag
        p4 = self.config.source_dir / "Practical Magic (1998) - DVD (Original) {edition-DVD}.mkv"
        title4, year4 = self.pipeline.clean_title_from_path(p4)
        self.assertEqual(title4, "Practical Magic")
        self.assertEqual(year4, 1998)

    def test_staged_meta_serialization_and_load(self):
        test_staging = self.root / "test_meta_dir"
        test_staging.mkdir(parents=True, exist_ok=True)
        mkv_path = test_staging / "Sample Show (2020) - S01E01.mkv"
        mkv_path.write_text("dummy video content", encoding="utf-8")

        match_res = MatchResult(
            matched=True,
            confidence=0.95,
            is_verified=True,
            title="Sample Show",
            year=2020,
            is_movie=False,
            season_num=1,
            episode_num=1,
            episode_title="Pilot",
        )
        item = StagedItem(
            source_path=Path(r"D:\Media\Rips\sample_rip.mkv"),
            staged_dir=test_staging,
            staged_mkv=mkv_path,
            match_result=match_res,
            is_dual_staged=False,
            subtitles_generated=["Master.srt", "Auto.srt"],
            runtime_seconds=2700.0,
            dialogue_samples={"opening": "Hello world"},
        )

        meta_file = test_staging / ".staged_meta.json"
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(item.to_dict(), f, indent=2)

        loaded_items = self.pipeline.load_staged_items(test_staging.parent)
        matching = [it for it in loaded_items if it.staged_dir == test_staging]
        self.assertEqual(len(matching), 1)
        loaded = matching[0]
        self.assertEqual(loaded.match_result.title, "Sample Show")
        self.assertEqual(loaded.match_result.episode_num, 1)
        self.assertEqual(loaded.runtime_seconds, 2700.0)
        self.assertEqual(loaded.dialogue_samples.get("opening"), "Hello world")

        # Clean up
        mkv_path.unlink(missing_ok=True)
        meta_file.unlink(missing_ok=True)
        test_staging.rmdir()

    def test_antigravity_fallback_scoring(self):
        from redroom.core.antigravity_bridge import AntigravityBridge

        bridge = AntigravityBridge(self.config)

        brief = {
            "task": "media_disambiguation",
            "item": {
                "hint": "Doctor Who",
                "filename": "disc1_t02.mkv",
                "probed_runtime_min": 45.0,
                "dialogue_fragments": ["cardiff 1869 charles dickens gelth ghosts"],
            },
            "candidates": [
                {"id": "S01E01", "title": "Rose", "expected_min": 45.0, "synopsis_sample": "auton invasion london"},
                {
                    "id": "S01E03",
                    "title": "The Unquiet Dead",
                    "expected_min": 45.0,
                    "synopsis_sample": "cardiff christmas dickens gelth",
                },
            ],
        }
        res = bridge.consult(brief)
        self.assertEqual(res["matched_id"], "S01E03")
        self.assertGreaterEqual(res["confidence"], 0.90)

    def test_promote_staged_item_cleans_meta_and_purges_raw(self):
        source_rip = self.root / "test_source_rip.mkv"
        source_rip.parent.mkdir(parents=True, exist_ok=True)
        source_rip.write_text("raw rip", encoding="utf-8")

        test_staging = self.root / "staging_test" / "Movies" / "Test Movie (2022)"
        test_staging.mkdir(parents=True, exist_ok=True)
        staged_mkv = test_staging / "Test Movie (2022) - DVD (Original) {edition-DVD}.mkv"
        staged_mkv.write_text("video", encoding="utf-8")
        meta_file = test_staging / ".staged_meta.json"
        meta_file.write_text("{}", encoding="utf-8")

        sec_staging = self.root / "staging_test" / "TV Shows" / "Test Show (2022)" / "Season 00" / "Test Show - S00E01"
        sec_staging.mkdir(parents=True, exist_ok=True)
        sec_mkv = sec_staging / "Test Show - S00E01.mkv"
        sec_mkv.write_text("sec video", encoding="utf-8")

        match_res = MatchResult(
            matched=True, confidence=0.95, is_verified=True, title="Test Movie", year=2022, is_movie=True
        )
        item = StagedItem(
            source_path=source_rip,
            staged_dir=test_staging,
            staged_mkv=staged_mkv,
            match_result=match_res,
            is_dual_staged=True,
            secondary_staged_dirs=[sec_staging],
            runtime_seconds=3600.0,
        )

        dest_processed = self.root / "processed_test"
        self.pipeline.promote_staged_item(item, dest_processed_root=dest_processed)

        # 1. Source rip was safely auto-purged
        self.assertFalse(source_rip.exists())

        # 2. Primary directory moved to processed
        final_movie_dir = dest_processed / "Movies" / "Test Movie (2022)"
        self.assertTrue(final_movie_dir.exists())
        self.assertTrue((final_movie_dir / staged_mkv.name).exists())

        # 3. .staged_meta.json was deleted before/during promotion
        self.assertFalse((final_movie_dir / ".staged_meta.json").exists())

        # 4. Secondary dual-staged TV directory also moved to processed
        final_tv_dir = dest_processed / "TV Shows" / "Test Show (2022)" / "Season 00" / "Test Show - S00E01"
        self.assertTrue(final_tv_dir.exists())
        self.assertTrue((final_tv_dir / "Test Show - S00E01.mkv").exists())

        # Clean up processed test tree
        import shutil

        shutil.rmtree(dest_processed, ignore_errors=True)
        shutil.rmtree(self.root / "staging_test", ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
