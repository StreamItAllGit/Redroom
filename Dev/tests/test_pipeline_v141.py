"""Unit tests for Redroom v1.4.1 enhancements:
- Fix Compilation Movie Dual-Staging Crash: ensure compilation movies don't dual-stage over themselves in Movies
- Force True-Keyframe Parsing for Chapter Splits: chapter-based splits route through segment_time_ranges
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import ChapterInfo, MediaProbeResult, TrackInfo
from redroom.core.splitter import LosslessSplitter


class TestPipelineV141(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = RedroomConfig(
            source_dir=self.root / "Rips",
            staging_dir=self.root / "staging_v141_test",
            processed_dir=self.root / "processed_v141_test",
            scratch_dir=self.root,
            log_dir=self.root / "logs",
        )
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)
        self.pipeline = MediaPipeline(self.config)
        self.splitter = LosslessSplitter(self.config)

    def tearDown(self):
        self.config.close_logger()
        self.tmp.cleanup()

    def test_compilation_movie_does_not_dual_stage_over_itself(self):
        """When match_result.is_movie is True and is_compilation is True, does NOT attempt to dual-stage movie to
        Movies twice.
        """
        fake_mkv = self.config.staging_dir / "Movie_Compilation_Special.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=3000000,
            duration_seconds=5400.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[],
        )

        movie_res = [{"id": 100, "title": "Holiday Movie Special", "release_date": "2020-12-01", "runtime": 90}]
        tv_res = [{"id": 200, "name": "Holiday TV Show", "first_air_date": "2020-01-01"}]
        episodes = [
            {"episode_number": 1, "name": "Part 1", "runtime": 45, "overview": "Part 1"},
            {"episode_number": 2, "name": "Part 2", "runtime": 45, "overview": "Part 2"},
        ]

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "slice_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "holiday special"}
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=movie_res),
            patch.object(self.pipeline.tmdb, "search_tv", return_value=tv_res),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 999}),
            patch.object(self.pipeline.tmdb, "get_movie_external_ids", return_value={"imdb_id": "tt123"}),
            patch.object(self.pipeline.splitter, "split_compilation") as mock_split,
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            mock_p1 = self.config.staging_dir / "TV Shows" / "Holiday TV Show (2020)" / "Season 01" / "p1" / "p1.mkv"
            mock_p2 = self.config.staging_dir / "TV Shows" / "Holiday TV Show (2020)" / "Season 01" / "p2" / "p2.mkv"
            mock_split.return_value = [mock_p1, mock_p2]

            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            # Verify primary target is Movies
            self.assertTrue(item.match_result.is_movie)
            self.assertIn("Movies", str(item.staged_dir))

            # Verify secondary directories are the split TV episode folders, NOT duplicate Movies
            for sec_dir in item.secondary_staged_dirs:
                self.assertNotIn("Movies", str(sec_dir))
                self.assertIn("TV Shows", str(sec_dir))

    def test_chapter_splits_use_time_ranges_and_force_keyframe_sync(self):
        """When chapter markers exist and align, pipeline derives segment_time_ranges and passes them to
        split_compilation.
        """
        fake_mkv = self.config.staging_dir / "Two_Part_Show.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2000000,
            duration_seconds=3000.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[ChapterInfo(1, 0, "00:00:00.000", "Part 1"), ChapterInfo(2, 1500000, "00:25:00.000", "Part 2")],
        )

        episodes = [
            {"episode_number": 1, "name": "Part 1", "runtime": 25, "overview": "Part 1"},
            {"episode_number": 2, "name": "Part 2", "runtime": 25, "overview": "Part 2"},
        ]

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "slice_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "part 1"}),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 10, "name": "Two Part Show", "first_air_date": "2020-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 888}),
            patch.object(self.pipeline.splitter, "split_compilation") as mock_split,
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            mock_p1 = self.config.staging_dir / "TV Shows" / "Two Part Show (2020)" / "Season 01" / "ep1" / "ep1.mkv"
            mock_p2 = self.config.staging_dir / "TV Shows" / "Two Part Show (2020)" / "Season 01" / "ep2" / "ep2.mkv"
            mock_split.return_value = [mock_p1, mock_p2]

            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            mock_split.assert_called_once()
            called_kwargs = mock_split.call_args[1]

            # segment_chapter_splits must be None, and segment_time_ranges must be provided with exact millisecond
            # bounds
            self.assertIsNone(called_kwargs.get("segment_chapter_splits"))
            self.assertIsNotNone(called_kwargs.get("segment_time_ranges"))
            self.assertEqual(len(called_kwargs["segment_time_ranges"]), 2)
            self.assertEqual(called_kwargs["segment_time_ranges"][0], (0, 1500000))
            self.assertEqual(called_kwargs["segment_time_ranges"][1], (1500000, 3000000))


if __name__ == "__main__":
    unittest.main()
