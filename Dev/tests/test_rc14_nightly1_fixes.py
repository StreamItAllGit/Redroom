"""Unit tests for Redroom v1.0.0-rc.14-nightly.1 fixes:
1. _expand_multi_story_episodes unrolling '/' and ';' multi-story TMDB seasons & anthology blocks.
2. Candidate re-binding title precedence (c_clean_t == resp_clean_t over stale matched_id) and episode_title fallback.
3. Two-pass standalone-first file ordering (C1..Cn before B1 / play_all / large compilations) and covered_episodes
deduplication.
4. RedroomConfig(data_dir=...) dynamic subdirectory scoping and split_multi_episode alias.
5. ForensicSandboxSession creating rr_ocr_* temp directories strictly inside sandbox_root.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import (
    MediaPipeline,
    StagedItem,
    _expand_multi_story_episodes,
)
from redroom.core.prober import MediaProbeResult
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRc14Nightly1Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rr_test_rc14n1_", ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_expand_multi_story_episodes_unrolls_rugrats_and_anthology_premieres(self) -> None:
        # 1. Rugrats-style season: 26 half-hours where each entry has "Story A / Story B" (>= 30% delimiter ratio)
        rugrats_raw = [
            {
                "id": 1000 + i,
                "season_number": 2,
                "episode_number": i,
                "name": f"Story {2 * i - 1}A / Story {2 * i}B",
                "runtime": 24,
                "overview": f"Combined overview {i}",
            }
            for i in range(1, 27)
        ]
        expanded = _expand_multi_story_episodes(rugrats_raw)
        self.assertEqual(len(expanded), 52)
        self.assertEqual(expanded[0]["episode_number"], 1)
        self.assertEqual(expanded[0]["name"], "Story 1A")
        self.assertEqual(expanded[0]["runtime"], 12)
        self.assertTrue(expanded[0].get("_unrolled_multi_story"))
        self.assertEqual(expanded[1]["episode_number"], 2)
        self.assertEqual(expanded[1]["name"], "Story 2B")
        self.assertEqual(expanded[51]["episode_number"], 52)
        self.assertEqual(expanded[51]["name"], "Story 52B")

        # 2. Tales from the Crypt Season 5 style: E01 is a 3-story 81m anthology premiere, E02..E11 are single stories
        crypt_s5_raw = [
            {
                "id": 179329,
                "season_number": 5,
                "episode_number": 1,
                "name": "Death of Some Salesmen / As Ye Sow / Forever Ambergris",
                "runtime": 81,
                "overview": "Three-part season premiere.",
            },
            {
                "id": 179330,
                "season_number": 5,
                "episode_number": 2,
                "name": "Food for Thought",
                "runtime": 27,
                "overview": "Circus mind reader story.",
            },
            *[
                {
                    "id": 179330 + idx,
                    "season_number": 5,
                    "episode_number": idx,
                    "name": f"Crypt Story {idx}",
                    "runtime": 27,
                }
                for idx in range(3, 12)
            ],
        ]
        crypt_expanded = _expand_multi_story_episodes(crypt_s5_raw)
        self.assertEqual(len(crypt_expanded), 13)
        self.assertEqual(crypt_expanded[0]["episode_number"], 1)
        self.assertEqual(crypt_expanded[0]["name"], "Death of Some Salesmen")
        self.assertEqual(crypt_expanded[1]["episode_number"], 2)
        self.assertEqual(crypt_expanded[1]["name"], "As Ye Sow")
        self.assertEqual(crypt_expanded[2]["episode_number"], 3)
        self.assertEqual(crypt_expanded[2]["name"], "Forever Ambergris")
        self.assertEqual(crypt_expanded[3]["episode_number"], 4)
        self.assertEqual(crypt_expanded[3]["name"], "Food for Thought")

        # 3. Normal single-story drama season (< 30% delimiter ratio, e.g. 1 episode out of 10 has a slash in its title)
        drama_raw = [
            {
                "id": 500 + i,
                "season_number": 1,
                "episode_number": i,
                "name": "Pilot / Beginning" if i == 1 else f"Episode {i}",
                "runtime": 45,
            }
            for i in range(1, 11)
        ]
        drama_out = _expand_multi_story_episodes(drama_raw)
        self.assertEqual(len(drama_out), 10)
        self.assertEqual(drama_out[0]["name"], "Pilot / Beginning")
        self.assertEqual(drama_out[1]["episode_number"], 2)

    def test_candidate_rebinding_title_precedence_over_stale_matched_id(self) -> None:
        cfg = RedroomConfig(data_dir=self.root / "isolated_data")
        bridge = AntigravityBridge(cfg)
        candidates = [
            {
                "id": "179329",
                "tmdb_id": 2527,
                "show_title": "Tales from the Crypt",
                "season_number": 5,
                "episode_number": 1,
                "title": "Death of Some Salesmen",
                "name": "Death of Some Salesmen",
                "runtime": 27,
            },
            {
                "id": "179329_p2",
                "tmdb_id": 2527,
                "show_title": "Tales from the Crypt",
                "season_number": 5,
                "episode_number": 2,
                "title": "As Ye Sow",
                "name": "As Ye Sow",
                "runtime": 27,
            },
            {
                "id": "179329_p3",
                "tmdb_id": 2527,
                "show_title": "Tales from the Crypt",
                "season_number": 5,
                "episode_number": 3,
                "title": "Forever Ambergris",
                "name": "Forever Ambergris",
                "runtime": 27,
            },
        ]
        pool = {c["id"]: c for c in candidates}
        # Even if AI returns matched_id='179329' (E01) with title='As Ye Sow' (E02), title match wins in Pass 1
        found = bridge._lookup_candidate_in_pool(
            pool=pool,
            candidates=candidates,
            matched_id="179329",
            tmdb_id=2527,
            season_num=5,
            episode_num=1,
            title_hint="As Ye Sow",
        )
        self.assertIsNotNone(found)
        self.assertEqual(found["episode_number"], 2)
        self.assertEqual(found["title"], "As Ye Sow")

        # Verify RedroomWebOrchestrator._apply_ai_resolution_to_item also prioritizes explicit title over stale
        # matched_id
        orch = RedroomWebOrchestrator(cfg)
        src_mkv = cfg.source_dir / "TALES_S5_D1-C2.mkv"
        src_mkv.parent.mkdir(parents=True, exist_ok=True)
        src_mkv.write_bytes(b"\x00" * 1024)
        staged_dir = cfg.staging_dir / "TV Shows" / "Tales from the Crypt (1989)" / "Season 05" / "S05E01"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / "Tales from the Crypt (1989) - S05E01.mkv"
        staged_mkv.write_bytes(b"\x00" * 1024)

        mr = MatchResult(
            matched=True,
            is_verified=False,
            confidence=0.60,
            title="Tales from the Crypt",
            year=1989,
            is_movie=False,
            season_num=5,
            episode_num=1,
            episode_title="Death of Some Salesmen",
            tmdb_id=2527,
            source_type="DVD",
            candidates_ranked=list(candidates),
            confidence_breakdown=ConfidenceBreakdown(final_score=0.60, verdict="ESCALATE"),
        )
        item = StagedItem(
            source_path=src_mkv,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            match_result=mr,
            runtime_seconds=1600.0,
            subtitles_generated=[],
            canonical_folder_path=mr.standard_folder_path,
            canonical_stem=mr.standard_stem,
            working_uid="testuid1",
        )
        ai_res = {
            "matched_id": "179329",
            "resolution_type": "single",
            "title": "As Ye Sow",
            "show_title": "Tales from the Crypt",
            "season_number": 5,
            "episode_number": 1,
            "confidence": 0.96,
            "reasoning": "Matched story 'As Ye Sow' from dialogue.",
        }
        applied = orch._apply_ai_resolution_to_item(item, ai_res, "Tier 2")
        self.assertTrue(applied)
        self.assertEqual(item.match_result.episode_num, 2)
        self.assertEqual(item.match_result.episode_title, "As Ye Sow")

    def test_two_pass_standalone_first_ordering_and_covered_episodes_deduplication(self) -> None:
        cfg = RedroomConfig(data_dir=self.root / "dedup_data", enable_asr_fallback=False)
        pipeline = MediaPipeline(cfg)

        disc_dir = cfg.source_dir / "TALES_FROM_THE_CRYPT_S5_D1"
        disc_dir.mkdir(parents=True, exist_ok=True)
        b1_playall = disc_dir / "TALES_FROM_THE_CRYPT_S5_D1-B1.mkv"
        c1_ep1 = disc_dir / "TALES_FROM_THE_CRYPT_S5_D1-C1.mkv"
        c2_ep2 = disc_dir / "TALES_FROM_THE_CRYPT_S5_D1-C2.mkv"
        c3_ep3 = disc_dir / "TALES_FROM_THE_CRYPT_S5_D1-C3.mkv"

        # B1 is 3x larger than standalone C1..C3
        b1_playall.write_bytes(b"\x00" * 30_000)
        c1_ep1.write_bytes(b"\x00" * 10_000)
        c2_ep2.write_bytes(b"\x00" * 10_000)
        c3_ep3.write_bytes(b"\x00" * 10_000)

        # Alphabetically B1 comes first, but _order_standalone_before_compilations must put C1..C3 before B1
        raw_order = sorted([b1_playall, c1_ep1, c2_ep2, c3_ep3])
        self.assertEqual(raw_order[0], b1_playall)
        ordered = pipeline._order_standalone_before_compilations(raw_order)
        self.assertEqual(ordered[:3], [c1_ep1, c2_ep2, c3_ep3])
        self.assertEqual(ordered[3], b1_playall)

        # Verify _get_covered_episodes detects staged S05E01..S05E03 folders + extra_covered set
        ep1_dir = (
            cfg.staging_dir
            / "TV Shows"
            / "Tales from the Crypt (1989)"
            / "Season 05"
            / "Tales from the Crypt (1989) - S05E01 [work-aaa111]"
        )
        ep1_dir.mkdir(parents=True, exist_ok=True)
        (ep1_dir / "Tales from the Crypt (1989) - S05E01 - Death of Some Salesmen [work-aaa111].mkv").write_bytes(
            b"\x00" * 1024
        )
        covered = pipeline._get_covered_episodes(
            staging_dir=cfg.staging_dir,
            show_title="Tales from the Crypt",
            season_num=5,
            extra_covered={(5, 2), (5, 3)},
        )
        self.assertEqual(covered, {(5, 1), (5, 2), (5, 3)})

        # Verify Step 8 compilation splitting skips split_compilation when all segments are in covered_episodes
        fake_probe = MediaProbeResult(
            path=b1_playall,
            filename=b1_playall.name,
            size_bytes=30_000,
            duration_seconds=4860.0,
            chapters=[],
        )
        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=fake_probe),
            patch.object(
                pipeline.tmdb,
                "search_tv_resilient",
                return_value=[{"id": 2527, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}],
            ),
            patch.object(pipeline.tmdb, "search_movie_resilient", return_value=[]),
            patch.object(pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 70726}),
            patch.object(
                pipeline.tmdb,
                "get_tv_season",
                return_value={
                    "episodes": [
                        {"id": 1, "season_number": 5, "episode_number": 1, "name": "Ep 1", "runtime": 27},
                        {"id": 2, "season_number": 5, "episode_number": 2, "name": "Ep 2", "runtime": 27},
                        {"id": 3, "season_number": 5, "episode_number": 3, "name": "Ep 3", "runtime": 27},
                    ]
                },
            ),
            patch.object(pipeline.splitter, "split_compilation") as mock_split,
        ):
            # Force compilation path with covered_episodes={(5, 1), (5, 2), (5, 3)} while pretending no disc siblings
            with patch.object(MediaPipeline, "has_individual_disc_episode_siblings", return_value=False):
                staged = pipeline.process_file(
                    b1_playall,
                    staging_root=cfg.staging_dir,
                    covered_episodes={(5, 1), (5, 2), (5, 3)},
                )
                self.assertIsNotNone(staged)
                mock_split.assert_not_called()
                self.assertIn("Redundant Play-All Compilation", staged.match_result.method)
                self.assertIn("safe to Remove", staged.match_result.method)

    def test_redroom_config_dynamic_data_dir_scoping_and_split_alias(self) -> None:
        custom_data = self.root / "isolated_data"
        cfg = RedroomConfig(data_dir=custom_data, split_multi_episode=False)
        self.assertEqual(cfg.data_dir, custom_data)
        self.assertEqual(cfg.source_dir, custom_data / "rips")
        self.assertEqual(cfg.staging_dir, custom_data / "rips" / ".staging")
        self.assertEqual(cfg.processed_dir, custom_data / "processed")
        self.assertEqual(cfg.scratch_dir, custom_data / "scratch")
        self.assertEqual(cfg.cache_dir, custom_data / "cache")
        self.assertEqual(cfg.config_file, custom_data / "config.json")
        self.assertEqual(cfg.tmdb_cache_path, custom_data / "cache" / "tmdb_cache.json")
        self.assertEqual(cfg.jobs_db_path, custom_data / "jobs.db")
        self.assertEqual(cfg.log_dir, custom_data / "logs")
        self.assertFalse(cfg.enable_auto_split)
        self.assertFalse(cfg.split_multi_episode)

        cfg.split_multi_episode = True
        self.assertTrue(cfg.enable_auto_split)
        cfg.enable_auto_split = False
        self.assertFalse(cfg.split_multi_episode)
        cfg.validate_data_containment()

    def test_forensic_sandbox_session_ocr_temp_dir_strictly_inside_sandbox_root(self) -> None:
        cfg = RedroomConfig(data_dir=self.root / "forensic_data")
        with ForensicSandboxSession(cfg) as session:
            ocr_dir = session.create_ocr_temp_dir()
            try:
                self.assertTrue(ocr_dir.exists())
                self.assertTrue(ocr_dir.name.startswith("rr_ocr_"))
                self.assertEqual(ocr_dir.parent.resolve(), session.sandbox_root.resolve())
            finally:
                if ocr_dir.exists():
                    ocr_dir.rmdir()

            # Also verify sandbox_inspect_image cleans up its rr_ocr_* directory inside sandbox_root
            sample_img = session.work_dir / "test_frame.jpg"
            sample_img.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")
            with patch.object(cfg, "resolve_forensic_tool_binary", return_value=None):
                res_json = session.sandbox_inspect_image("work/test_frame.jpg")
                self.assertIn("test_frame.jpg", res_json)
            leftover_ocr = list(session.sandbox_root.glob("rr_ocr_*"))
            self.assertEqual(leftover_ocr, [])


if __name__ == "__main__":
    unittest.main()
