"""Unit tests for Redroom v1.3.0 enhancements:
- Hybrid splitting engine: split_by_timestamps using mkvmerge parts:
- Time-based splitting fallback when chapters are missing (< est_ep_count)
- Time-based splitting fallback when chapter markers are misaligned (> 120s delta)
- Token minimization in batch escalation micro-prompt (shared_candidates + stopword stripping)
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.antigravity_bridge import AntigravityBridge, clean_dialogue_fragment
from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import ChapterInfo, MediaProbeResult, TrackInfo
from redroom.core.splitter import LosslessSplitter, ms_to_mkvmerge_timestamp


class TestPipelineV130(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = RedroomConfig(
            source_dir=self.root / "Rips",
            staging_dir=self.root / "staging_v130_test",
            processed_dir=self.root / "processed_v130_test",
            scratch_dir=self.root,
            log_dir=self.root / "logs",
        )
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)
        self.pipeline = MediaPipeline(self.config)
        self.splitter = LosslessSplitter(self.config)

    def tearDown(self):
        self.config.close_logger()
        self.tmp.cleanup()

    def test_ms_to_mkvmerge_timestamp(self):
        """ms_to_mkvmerge_timestamp outputs HH:MM:SS.mmm format."""
        self.assertEqual(ms_to_mkvmerge_timestamp(0), "00:00:00.000")
        self.assertEqual(ms_to_mkvmerge_timestamp(1500), "00:00:01.500")
        self.assertEqual(ms_to_mkvmerge_timestamp(2700000), "00:45:00.000")
        self.assertEqual(ms_to_mkvmerge_timestamp(5401234), "01:30:01.234")

    def test_split_by_timestamps_command(self):
        """split_by_timestamps constructs mkvmerge --split parts:HH:MM:SS.mmm-HH:MM:SS.mmm,..."""
        mkv_path = Path("fake_compilation.mkv")
        out_dir = self.config.staging_dir / "time_split"
        out_dir.mkdir(parents=True, exist_ok=True)
        ranges = [("00:00:00.000", "00:24:00.000"), ("00:24:00.000", "00:48:00.000")]

        # Write dummy output files so glob finds them
        (out_dir / "test_part-01.mkv").write_text("part 1", encoding="utf-8")
        (out_dir / "test_part-02.mkv").write_text("part 2", encoding="utf-8")

        with patch.object(self.config, "run_cmd") as mock_cmd:
            mock_cmd.return_value.returncode = 0

            parts = self.splitter.split_by_timestamps(mkv_path, ranges, out_dir, output_prefix="test_part")
            self.assertEqual(len(parts), 2)

            called_args = mock_cmd.call_args[0][0]
            self.assertIn("--split", called_args)
            split_idx = called_args.index("--split")
            self.assertEqual(called_args[split_idx + 1], "parts:00:00:00.000-00:24:00.000,00:24:00.000-00:48:00.000")

    def test_compilation_time_based_fallback_when_chapters_missing(self):
        """When a compilation rip lacks chapters (len < est_ep_count), falls back to time ranges."""
        fake_mkv = self.config.staging_dir / "No_Chapters_Compilation.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        # 90 minute compilation, but 0 chapters
        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2000000,
            duration_seconds=5400.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[],  # No chapters!
        )

        episodes = [
            {"episode_number": 1, "name": "Part One", "runtime": 45, "overview": "First half of adventure."},
            {"episode_number": 2, "name": "Part Two", "runtime": 45, "overview": "Second half of adventure."},
        ]

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "slice_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "adventure part"}),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 20, "name": "Adventure Show", "first_air_date": "2020-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.splitter, "split_compilation") as mock_split,
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            mock_p1 = (
                self.config.staging_dir
                / "TV Shows"
                / "Adventure Show (2020)"
                / "Season 01"
                / "Adventure Show (2020) - S01E01"
                / "p1.mkv"
            )
            mock_p2 = (
                self.config.staging_dir
                / "TV Shows"
                / "Adventure Show (2020)"
                / "Season 01"
                / "Adventure Show (2020) - S01E02"
                / "p2.mkv"
            )
            mock_split.return_value = [mock_p1, mock_p2]

            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            mock_split.assert_called_once()
            called_kwargs = mock_split.call_args[1]
            self.assertIsNone(called_kwargs.get("segment_chapter_splits"))
            self.assertIsNotNone(called_kwargs.get("segment_time_ranges"))
            self.assertEqual(len(called_kwargs["segment_time_ranges"]), 2)
            # S01E01 window 0 to 45 min (2,700,000 ms)
            self.assertEqual(called_kwargs["segment_time_ranges"][0], (0, 2700000))
            # S01E02 window 45 to 90 min (2,700,000 to 5,400,000 ms)
            self.assertEqual(called_kwargs["segment_time_ranges"][1], (2700000, 5400000))

    def test_compilation_time_based_fallback_when_chapters_misaligned(self):
        """When chapter markers exist but deviate > 120s from target, falls back to time ranges."""
        fake_mkv = self.config.staging_dir / "Misaligned_Chapters_Compilation.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        # 90 minute compilation, but chapter 2 is at 5 minutes instead of ~45 minutes
        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2000000,
            duration_seconds=5400.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[
                ChapterInfo(1, 0, "00:00:00.000", "Intro"),
                ChapterInfo(2, 300000, "00:05:00.000", "Scene 2"),  # 5 minutes in (delta = 40 min > 2 min)
            ],
        )

        episodes = [
            {"episode_number": 1, "name": "Part One", "runtime": 45, "overview": "First half of adventure."},
            {"episode_number": 2, "name": "Part Two", "runtime": 45, "overview": "Second half of adventure."},
        ]

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "slice_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "adventure part"}),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 20, "name": "Adventure Show", "first_air_date": "2020-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.splitter, "split_compilation") as mock_split,
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            mock_p1 = (
                self.config.staging_dir
                / "TV Shows"
                / "Adventure Show (2020)"
                / "Season 01"
                / "Adventure Show (2020) - S01E01"
                / "p1.mkv"
            )
            mock_p2 = (
                self.config.staging_dir
                / "TV Shows"
                / "Adventure Show (2020)"
                / "Season 01"
                / "Adventure Show (2020) - S01E02"
                / "p2.mkv"
            )
            mock_split.return_value = [mock_p1, mock_p2]

            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            mock_split.assert_called_once()
            called_kwargs = mock_split.call_args[1]
            self.assertIsNone(called_kwargs.get("segment_chapter_splits"))
            self.assertIsNotNone(called_kwargs.get("segment_time_ranges"))

    def test_clean_dialogue_fragment_strips_stopwords_and_truncates(self):
        """clean_dialogue_fragment removes stopwords and truncates at max_chars on word boundary."""
        raw_text = "A shadowy phantom is haunting the grand opera house castle."
        cleaned = clean_dialogue_fragment(raw_text, max_chars=45)
        self.assertNotIn("is", cleaned.lower().split())
        self.assertNotIn("the", cleaned.lower().split())
        self.assertIn("phantom", cleaned.lower().split())
        self.assertIn("haunting", cleaned.lower().split())
        self.assertLessEqual(len(cleaned), 45)

    def test_batch_micro_prompt_token_minimization_and_shared_candidates(self):
        """build_batch_micro_prompt shares candidates top-level and keeps prompt compact."""
        bridge = AntigravityBridge(self.config)
        items = [
            {
                "key": "disc1_t01.mkv",
                "hint": "Mystery Series",
                "filename": "disc1_t01.mkv",
                "runtime_seconds": 2700.0,
                "dialogue_samples": {
                    "opening": "There is a shadowy phantom haunting the opera house corridors at night.",
                    "middle": "We found strange footsteps in the dust leading upstairs to the balcony.",
                    "climax": "The phantom unmasked was the stage manager all along!",
                },
                "candidates": [
                    {
                        "id": "S01E01",
                        "name": "Opera Phantom",
                        "runtime": 45,
                        "overview": "A mysterious phantom stalks the theatre corridors.",
                    },
                    {
                        "id": "S01E02",
                        "name": "Lighthouse Ghost",
                        "runtime": 45,
                        "overview": "A keeper vanishes into the sea fog.",
                    },
                ],
            },
            {
                "key": "disc1_t02.mkv",
                "hint": "Mystery Series",
                "filename": "disc1_t02.mkv",
                "runtime_seconds": 2700.0,
                "dialogue_samples": {
                    "opening": "The fog horn blew three times before the light went dark.",
                    "middle": "Search parties combed the rocky shoreline in heavy rain.",
                    "climax": "They discovered smuggling caves beneath the cliff face.",
                },
                "candidates": [
                    {
                        "id": "S01E01",
                        "name": "Opera Phantom",
                        "runtime": 45,
                        "overview": "A mysterious phantom stalks the theatre corridors.",
                    },
                    {
                        "id": "S01E02",
                        "name": "Lighthouse Ghost",
                        "runtime": 45,
                        "overview": "A keeper vanishes into the sea fog.",
                    },
                ],
            },
        ]

        batch_brief = bridge.build_batch_micro_prompt(items)

        # 1. Shared candidates pool exists and deduplicates across both items
        self.assertIn("shared_candidates", batch_brief)
        shared = batch_brief["shared_candidates"]
        self.assertEqual(len(shared), 2)
        self.assertIn("S01E01", shared)
        self.assertIn("S01E02", shared)

        # 2. Items reference candidate_ids rather than full candidate objects
        for it in batch_brief["items"]:
            self.assertIn("candidate_ids", it)
            self.assertNotIn("candidates", it)
            self.assertEqual(it["candidate_ids"], ["S01E01", "S01E02"])

            # 3. Dialogue fragments are truncated and stripped
            for frag in it["dialogue_fragments"]:
                self.assertLessEqual(len(frag), 120)

        # 4. JSON dump is extremely compact (< 1800 characters, ~350-450 tokens)
        serialized = json.dumps(batch_brief)
        self.assertLess(len(serialized), 1800)

        # 5. Deterministic fallback resolves accurately with shared pool
        results = bridge.consult_batch(batch_brief)
        self.assertEqual(results["disc1_t01.mkv"]["matched_id"], "S01E01")
        self.assertEqual(results["disc1_t02.mkv"]["matched_id"], "S01E02")


if __name__ == "__main__":
    unittest.main()
