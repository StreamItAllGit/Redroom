"""Unit tests for Redroom v1.2.0 pipeline enhancements and bug fixes:
- Fix false-positive dual-staging: Normal single-length TV episodes (<55 min) are not dual-staged to Movies.
- Compilation chapter-splitting with per-segment dialogue matching (E05, E06) without duplicates.
- Double-OCR prevention: skipping already-extracted Master.srt.
- Zero-token cross-season local fallback when s_match is None.
- ASR duration limit: duration_seconds=None extracts full rip without '-t 300.0'.
- Batch micro-prompt building and consultation via AntigravityBridge.
"""

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.asr import LocalASREngine
from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import ChapterInfo, MediaProbeResult, TrackInfo
from redroom.core.subtitles import SubtitleManager


class TestPipelineV120(unittest.TestCase):
    def setUp(self):
        self.config = RedroomConfig(
            source_dir=Path(r"D:\Media\Rips"),
            staging_dir=Path(r"F:\Scratch\you\staging_v120_test"),
            processed_dir=Path(r"F:\Scratch\you\processed_v120_test"),
            scratch_dir=Path(r"F:\Scratch\you"),
            log_dir=Path(r"F:\Scratch\you\staging_v120_test\logs"),
        )
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)
        self.pipeline = MediaPipeline(self.config)

    def tearDown(self):
        import shutil

        self.config.close_logger()
        shutil.rmtree(self.config.staging_dir, ignore_errors=True)

    def test_normal_tv_episode_not_dual_staged(self):
        """A normal 45-min TV episode must not dual-stage to Movies even if TMDB has franchise movies."""
        fake_mkv = self.config.staging_dir / "Doctor Who (2005) - S01E01 - Rose.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=2700.0,  # 45 minutes
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[],
        )

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr,
                "extract_dialogue_samples",
                return_value={"opening": "run", "all": "run for your life"},
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 1, "name": "Doctor Who", "first_air_date": "2005-03-26"}],
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_movie",
                return_value=[
                    {"id": 99, "title": "Doctor Who: The Movie", "release_date": "1996-05-12", "runtime": 89}
                ],
            ),
            patch.object(
                self.pipeline.tmdb,
                "get_tv_season",
                return_value={
                    "episodes": [
                        {
                            "episode_number": 1,
                            "name": "Rose",
                            "runtime": 45,
                            "overview": "Rose Tyler meets a mysterious Doctor.",
                        }
                    ]
                },
            ),
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            self.assertFalse(item.is_dual_staged)
            self.assertEqual(len(item.secondary_staged_dirs), 0)
            self.assertIn("TV Shows", str(item.staged_dir))
            self.assertNotIn("Movies", str(item.staged_dir))

    def test_compilation_per_segment_dialogue_matching(self):
        """A 90-min compilation splits into distinct episodes matching segment dialogue without duplicates."""
        fake_mkv = self.config.staging_dir / "Cartoon Show - Compilation.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2000000,
            duration_seconds=5400.0,  # 90 minutes
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[
                ChapterInfo(1, 0, "00:00:00.000", "Chapter 1"),
                ChapterInfo(2, 2700000, "00:45:00.000", "Chapter 2"),  # Split at 45 min
            ],
        )

        episodes = [
            {
                "episode_number": 5,
                "name": "Haunted Castle",
                "runtime": 45,
                "overview": "Ghost castle mystery with knights and specters.",
            },
            {
                "episode_number": 6,
                "name": "Space Station",
                "runtime": 45,
                "overview": "Astronauts explore an abandoned satellite.",
            },
        ]

        def fake_slice_srt(src, start_ms, end_ms, dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("1\n00:00:01,000 --> 00:00:05,000\nSample text", encoding="utf-8")
            return True

        def fake_extract_samples(srt_path):
            if "0" in str(srt_path):
                return {"opening": "haunted castle ghost knight", "all": "specters in the castle"}
            return {"opening": "space station satellite astronaut", "all": "orbiting space station"}

        split_part1 = (
            self.config.staging_dir
            / "TV Shows"
            / "Cartoon Show (2010)"
            / "Season 01"
            / "Cartoon Show (2010) - S01E05"
            / "p1.mkv"
        )
        split_part2 = (
            self.config.staging_dir
            / "TV Shows"
            / "Cartoon Show (2010)"
            / "Season 01"
            / "Cartoon Show (2010) - S01E06"
            / "p2.mkv"
        )

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(self.pipeline.sub_mgr, "slice_srt", side_effect=fake_slice_srt),
            patch.object(self.pipeline.sub_mgr, "extract_dialogue_samples", side_effect=fake_extract_samples),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 10, "name": "Cartoon Show", "first_air_date": "2010-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.splitter, "split_compilation", return_value=[split_part1, split_part2]),
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            self.assertEqual(item.match_result.episode_num, 5)
            self.assertEqual(len(item.secondary_staged_dirs), 1)
            self.assertIn("S01E06", str(item.secondary_staged_dirs[0]))

    def test_double_ocr_prevention(self):
        """extract_full_suite skips calling extract_track_to_srt if Master.srt already exists."""
        sub_mgr = SubtitleManager(self.config)
        dest_dir = self.config.staging_dir / "ocr_test"
        dest_dir.mkdir(parents=True, exist_ok=True)
        master_srt = dest_dir / "Master.srt"
        master_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nAlready Extracted", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=Path("dummy.mkv"),
            filename="dummy.mkv",
            size_bytes=1000,
            duration_seconds=1000.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "S_HDMV/PGS", "en", "English", is_hearing_impaired=True)],
            chapters=[],
        )

        with patch.object(sub_mgr, "extract_track_to_srt") as mock_extract:
            roles = sub_mgr.extract_full_suite(Path("dummy.mkv"), mock_probe, dest_dir)
            # extract_track_to_srt should not be called for Master.srt since it already exists
            mock_extract.assert_not_called()
            self.assertIn("Master.srt", roles)

    def test_cross_season_fallback_when_s_match_is_none(self):
        """When season number is not in filename and Season 1 has low match, inspects Season 2."""
        fake_mkv = self.config.staging_dir / "Sample_Show_t02.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=2700.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[],
        )

        s1_episodes = [{"episode_number": 1, "name": "S1 Ep", "runtime": 45, "overview": "unrelated pilot plot"}]
        s2_episodes = [
            {"episode_number": 3, "name": "The Great Match", "runtime": 45, "overview": "treasure island pirate gold"}
        ]

        with (
            patch.object(self.pipeline.prober, "probe", return_value=mock_probe),
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr,
                "extract_dialogue_samples",
                return_value={
                    "opening": "The Great Match treasure island pirate gold",
                    "all": "The Great Match treasure island pirate gold",
                },
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 50, "name": "Adventure Series", "first_air_date": "2015-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(
                self.pipeline.tmdb,
                "get_tv_details",
                return_value={"seasons": [{"season_number": 1}, {"season_number": 2}]},
            ),
            patch.object(
                self.pipeline.tmdb,
                "get_tv_season",
                side_effect=lambda sid, snum: {"episodes": s1_episodes} if snum == 1 else {"episodes": s2_episodes},
            ),
            patch.object(self.pipeline, "safe_link_or_copy"),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.config.staging_dir)

            self.assertIsNotNone(item)
            self.assertEqual(item.match_result.season_num, 2)
            self.assertEqual(item.match_result.episode_num, 3)
            self.assertGreaterEqual(item.match_result.confidence, 0.90)

    def test_asr_extract_audio_segment_duration_none(self):
        """asr.extract_audio_segment with duration_seconds=None does not pass '-t' flag."""
        asr = LocalASREngine(self.config)
        mkv_path = Path("fake_rip.mkv")
        out_wav = self.config.staging_dir / "test_out.wav"

        def fake_run_cmd(cmd, stdout=None, stderr=None):
            out_wav.write_bytes(b"RIFF" + b"\x00" * 2000)
            mock_res = MagicMock()
            mock_res.returncode = 0
            return mock_res

        with patch.object(self.config, "run_cmd", side_effect=fake_run_cmd):
            # None duration
            res1 = asr.extract_audio_segment(mkv_path, start_seconds=0.0, duration_seconds=None, output_wav=out_wav)
            self.assertTrue(res1)

            # Check last call
            with patch.object(self.config, "run_cmd") as mock_spy:

                def spy_run_cmd(cmd, stdout=None, stderr=None):
                    out_wav.write_bytes(b"RIFF" + b"\x00" * 2000)
                    mock_res = MagicMock()
                    mock_res.returncode = 0
                    return mock_res

                mock_spy.side_effect = spy_run_cmd

                asr.extract_audio_segment(mkv_path, start_seconds=0.0, duration_seconds=None, output_wav=out_wav)
                called_args1 = mock_spy.call_args[0][0]
                self.assertNotIn("-t", called_args1)

                asr.extract_audio_segment(mkv_path, start_seconds=0.0, duration_seconds=120.0, output_wav=out_wav)
                called_args2 = mock_spy.call_args[0][0]
                self.assertIn("-t", called_args2)
                idx = called_args2.index("-t")
                self.assertEqual(called_args2[idx + 1], "120.0")

    def test_batch_antigravity_bridge(self):
        """build_batch_micro_prompt and consult_batch handle multiple items and avoid duplicate assignments."""
        bridge = AntigravityBridge(self.config)
        items = [
            {
                "key": "disc1_t01.mkv",
                "hint": "Space Quest",
                "filename": "disc1_t01.mkv",
                "runtime_seconds": 2700.0,
                "dialogue_samples": {"opening": "rocket launch station"},
                "candidates": [
                    {"id": "S01E01", "name": "Blast Off", "runtime": 45, "overview": "rocket launch station countdown"},
                    {"id": "S01E02", "name": "Orbit", "runtime": 45, "overview": "floating in zero gravity"},
                ],
            },
            {
                "key": "disc1_t02.mkv",
                "hint": "Space Quest",
                "filename": "disc1_t02.mkv",
                "runtime_seconds": 2700.0,
                "dialogue_samples": {"opening": "floating in zero gravity"},
                "candidates": [
                    {"id": "S01E01", "name": "Blast Off", "runtime": 45, "overview": "rocket launch station countdown"},
                    {"id": "S01E02", "name": "Orbit", "runtime": 45, "overview": "floating in zero gravity"},
                ],
            },
        ]

        batch_brief = bridge.build_batch_micro_prompt(items)
        self.assertEqual(batch_brief["task"], "batch_media_disambiguation")
        self.assertEqual(len(batch_brief["items"]), 2)

        results = bridge.consult_batch(batch_brief)
        self.assertIn("disc1_t01.mkv", results)
        self.assertIn("disc1_t02.mkv", results)
        self.assertEqual(results["disc1_t01.mkv"]["matched_id"], "S01E01")
        self.assertEqual(results["disc1_t02.mkv"]["matched_id"], "S01E02")


if __name__ == "__main__":
    unittest.main()
