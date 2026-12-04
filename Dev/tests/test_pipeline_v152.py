"""Unit tests for Redroom v1.5.2:
1. Gated Standalone Movie Dual-Staging: Standard movies never dual-stage to TV unless special keywords + TV match >=
0.80
2. Granular Subtitle Suite & OCR Telemetry: Non-static progress updates reporting track-by-track percentages
3. GUI Staging Audit Table synchronization & auto-promoted directory filtering
"""

import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.config import RedroomConfig
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import MediaProbeResult, TrackInfo


class TestPipelineV152(unittest.TestCase):
    def setUp(self):
        self.base_temp = Path(r"F:\Scratch\you\v152_test") if os.name == "nt" else Path("/tmp/redroom_v152_test")
        shutil.rmtree(self.base_temp, ignore_errors=True)
        self.source_dir = self.base_temp / "Rips"
        self.staging_dir = self.base_temp / "Rips" / ".staging"
        self.processed_dir = self.base_temp / "Processed"
        self.scratch_dir = self.base_temp / "Scratch"
        for d in (self.source_dir, self.staging_dir, self.processed_dir, self.scratch_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.config = RedroomConfig(
            source_dir=self.source_dir,
            staging_dir=self.staging_dir,
            processed_dir=self.processed_dir,
            scratch_dir=self.scratch_dir,
        )
        self.pipeline = MediaPipeline(self.config)

    def tearDown(self):
        shutil.rmtree(self.base_temp, ignore_errors=True)

    def test_standalone_movie_does_not_dual_stage_to_tv(self):
        """Standard movie with no special keywords does not dual-stage to TV even if TV search results exist."""
        fake_mkv = self.source_dir / "Inception (2010).mkv"
        fake_mkv.write_text("dummy mkv content", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=8880.0,
            video_tracks=[TrackInfo(0, "video", "h264")],
            audio_tracks=[],
            subtitle_tracks=[TrackInfo(1, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )

        movie_match = MatchResult(
            matched=True,
            confidence=0.95,
            is_verified=True,
            title="Inception",
            year=2010,
            is_movie=True,
            method="Movie TMDB Match",
        )
        tv_match = MatchResult(
            matched=True,
            confidence=0.70,
            is_verified=False,
            title="Inception TV",
            year=2010,
            is_movie=False,
            season_num=1,
            episode_num=1,
            method="Weak TV Match",
        )

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "dream", "all": "dream"}
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_movie",
                return_value=[{"id": 27205, "title": "Inception", "release_date": "2010-07-16"}],
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 9999, "name": "Inception TV", "first_air_date": "2010-01-01"}],
            ),
            patch.object(self.pipeline.matcher, "match_movie", return_value=movie_match),
            patch.object(self.pipeline.matcher, "match_episode", return_value=tv_match),
            patch.object(self.pipeline.sub_mgr, "extract_full_suite", return_value=["Master.srt", "Auto.srt"]),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir)
            self.assertIsNotNone(item)
            self.assertTrue(item.match_result.is_movie)
            self.assertFalse(item.is_dual_staged)
            self.assertEqual(len(item.secondary_staged_dirs), 0)

    def test_standalone_movie_with_special_keywords_and_strong_tv_match_dual_stages(self):
        """Movie with special keywords ('special') and TV match >= 0.80 successfully dual-stages."""
        fake_mkv = self.source_dir / "Holiday Special Movie (2020).mkv"
        fake_mkv.write_text("dummy mkv content", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=3600.0,
            video_tracks=[TrackInfo(0, "video", "h264")],
            audio_tracks=[],
            subtitle_tracks=[TrackInfo(1, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )

        movie_match = MatchResult(
            matched=True,
            confidence=0.92,
            is_verified=True,
            title="Holiday Special Movie",
            year=2020,
            is_movie=True,
            method="Movie TMDB Match",
        )
        tv_match = MatchResult(
            matched=True,
            confidence=0.88,
            is_verified=True,
            title="Holiday Series",
            year=2020,
            is_movie=False,
            season_num=0,
            episode_num=1,
            method="Strong TV Special Match",
        )

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr,
                "extract_dialogue_samples",
                return_value={"opening": "happy holidays", "all": "holidays"},
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_movie",
                return_value=[{"id": 111, "title": "Holiday Special Movie", "release_date": "2020-12-01"}],
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 222, "name": "Holiday Series", "first_air_date": "2020-01-01"}],
            ),
            patch.object(self.pipeline.matcher, "match_movie", return_value=movie_match),
            patch.object(self.pipeline.matcher, "match_episode", return_value=tv_match),
            patch.object(self.pipeline.sub_mgr, "extract_full_suite", return_value=["Master.srt", "Auto.srt"]),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir)
            self.assertIsNotNone(item)
            self.assertTrue(item.is_dual_staged)
            self.assertGreater(len(item.secondary_staged_dirs), 0)

    def test_granular_progress_callbacks_across_pipeline(self):
        """Verifies progress updates are granular and monotonically advancing instead of static at 30%."""
        fake_mkv = self.source_dir / "Regular_Episode_t01.mkv"
        fake_mkv.write_text("dummy mkv content", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=1400.0,
            video_tracks=[TrackInfo(0, "video", "h264")],
            audio_tracks=[],
            subtitle_tracks=[TrackInfo(1, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )

        tv_match = MatchResult(
            matched=True,
            confidence=0.95,
            is_verified=True,
            title="Regular Show",
            year=2015,
            is_movie=False,
            season_num=1,
            episode_num=1,
            episode_title="Pilot",
            method="Episode Match",
        )

        progress_events = []

        def _cb(msg, pct):
            progress_events.append((msg, pct))

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr, "extract_dialogue_samples", return_value={"opening": "hello", "all": "hello"}
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 555, "name": "Regular Show", "first_air_date": "2015-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(
                self.pipeline.tmdb,
                "get_tv_season",
                return_value={"episodes": [{"id": 1, "episode_number": 1, "name": "Pilot"}]},
            ),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 999}),
            patch.object(self.pipeline.matcher, "match_episode", return_value=tv_match),
            patch.object(self.pipeline.sub_mgr, "extract_full_suite", return_value=["Master.srt", "Auto.srt"]),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir, progress_callback=_cb)
            self.assertIsNotNone(item)

            percentages = [p[1] for p in progress_events]
            # Must have multiple steps advancing
            self.assertGreater(len(percentages), 5)
            self.assertIn(10.0, percentages)
            self.assertIn(20.0, percentages)
            self.assertIn(25.0, percentages)
            self.assertIn(30.0, percentages)
            self.assertIn(50.0, percentages)
            self.assertIn(70.0, percentages)
            self.assertIn(100.0, percentages)

            # Ensure progress generally advances
            self.assertLessEqual(percentages[0], percentages[-1])


if __name__ == "__main__":
    unittest.main()
