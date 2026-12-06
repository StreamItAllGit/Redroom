"""Unit tests for Redroom v1.4.0 enhancements:
- Subtitle desync fix via true keyframe parsing in split_by_timestamps
- split_compilation passes actual keyframe-snapped boundaries to slice_srt
- Batch micro-prompt instruction excludes reasoning to prevent JSON truncation
- consult_batch programmatically injects reasoning and title from shared pool
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.core.splitter import LosslessSplitter, timestamp_to_ms


class TestPipelineV140(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = RedroomConfig(
            source_dir=self.root / "Rips",
            staging_dir=self.root / "staging_v140_test",
            processed_dir=self.root / "processed_v140_test",
            scratch_dir=self.root,
            log_dir=self.root / "logs",
        )
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)
        self.splitter = LosslessSplitter(self.config)
        self.bridge = AntigravityBridge(self.config)

    def tearDown(self):
        self.config.close_logger()
        self.tmp.cleanup()

    def test_split_by_timestamps_parses_actual_keyframes_from_stdout(self):
        """split_by_timestamps parses 'Splitting before video keyframe at HH:MM:SS.mmm' lines from stdout."""
        mkv_path = Path("compilation.mkv")
        out_dir = self.config.staging_dir / "keyframe_split"
        out_dir.mkdir(parents=True, exist_ok=True)
        ranges = [("00:00:00.000", "00:22:00.000"), ("00:22:00.000", "00:48:00.000")]

        # Dummy files so glob picks them up
        (out_dir / "seg-01.mkv").write_text("seg 1", encoding="utf-8")
        (out_dir / "seg-02.mkv").write_text("seg 2", encoding="utf-8")

        mock_stdout = (
            "mkvmerge v80.0\n"
            "The file 'compilation.mkv' has been opened.\n"
            "Splitting before video keyframe at 00:22:04.500\n"
            "The cue entries (the index) are being written...\n"
            "Muxing took 1 second.\n"
        )

        with patch.object(self.config, "run_cmd") as mock_cmd:
            res_obj = MagicMock()
            res_obj.returncode = 0
            res_obj.stdout = mock_stdout
            res_obj.stderr = ""
            mock_cmd.return_value = res_obj

            results = self.splitter.split_by_timestamps(mkv_path, ranges, out_dir, output_prefix="seg")

            self.assertEqual(len(results), 2)
            _part1_path, part1_start, part1_end = results[0]
            _part2_path, part2_start, part2_end = results[1]

            # Keyframe was at 00:22:04.500 = 1,324,500 ms
            expected_keyframe_ms = timestamp_to_ms("00:22:04.500")
            self.assertEqual(expected_keyframe_ms, 1324500)

            # Part 1 should start at 0 and end at the true keyframe (1,324,500 ms)
            self.assertEqual(part1_start, 0)
            self.assertEqual(part1_end, expected_keyframe_ms)

            # Part 2 should start at the true keyframe (1,324,500 ms) and end at requested end (2,880,000 ms)
            self.assertEqual(part2_start, expected_keyframe_ms)
            self.assertEqual(part2_end, timestamp_to_ms("00:48:00.000"))

    def test_split_compilation_passes_actual_keyframe_to_slice_srt(self):
        """split_compilation passes the parsed actual_start_ms and actual_end_ms to slice_srt."""
        mkv_path = self.config.staging_dir / "two_ep_compilation.mkv"
        mkv_path.write_text("dummy", encoding="utf-8")

        mock_probe = MediaProbeResult(
            path=mkv_path,
            filename=mkv_path.name,
            size_bytes=1000000,
            duration_seconds=2880.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English", False, False)],
            chapters=[],
        )

        target_info = [
            {
                "stem": "Show - S01E01",
                "rel_dir": "TV Shows/Show/Season 01/Show - S01E01",
                "start_ms": 0,
                "end_ms": 1320000,
            },
            {
                "stem": "Show - S01E02",
                "rel_dir": "TV Shows/Show/Season 01/Show - S01E02",
                "start_ms": 1320000,
                "end_ms": 2880000,
            },
        ]

        dummy_seg1 = self.config.scratch_dir / "seg-01.mkv"
        dummy_seg2 = self.config.scratch_dir / "seg-02.mkv"
        dummy_seg1.write_text("seg1", encoding="utf-8")
        dummy_seg2.write_text("seg2", encoding="utf-8")

        # Mock split_by_timestamps returning true keyframe boundaries
        # Requested cut was 1,320,000 ms, but keyframe was 1,324,500 ms
        mock_split_results = [(dummy_seg1, 0, 1324500), (dummy_seg2, 1324500, 2880000)]

        # Put a Master.srt in staging_dir next to mkv_path
        master_srt = mkv_path.parent / "Master.srt"
        master_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

        with (
            patch.object(self.splitter, "split_by_timestamps", return_value=mock_split_results),
            patch.object(self.splitter.sub_mgr, "slice_srt") as mock_slice,
        ):
            staged = self.splitter.split_compilation(
                mkv_path=mkv_path,
                probe=mock_probe,
                segment_targets=target_info,
                staging_root=self.config.staging_dir,
                source_subs_dir=mkv_path.parent,
                segment_time_ranges=[(0, 1320000), (1320000, 2880000)],
            )

            self.assertEqual(len(staged), 2)
            # slice_srt should have been called for both episodes with actual_start_ms/actual_end_ms
            self.assertEqual(mock_slice.call_count, 2)

            call1 = mock_slice.call_args_list[0]
            _, start1, end1, _ = call1[0]
            self.assertEqual(start1, 0)
            self.assertEqual(end1, 1324500)  # Keyframe snapped!

            call2 = mock_slice.call_args_list[1]
            _, start2, end2, _ = call2[0]
            self.assertEqual(start2, 1324500)  # Keyframe snapped!
            self.assertEqual(end2, 2880000)

    def test_minified_batch_prompt_instruction_excludes_reasoning(self):
        """build_batch_micro_prompt excludes reasoning from requested schema."""
        items = [
            {
                "key": "disc1_t01.mkv",
                "hint": "Series",
                "filename": "disc1_t01.mkv",
                "runtime_seconds": 1500.0,
                "dialogue_samples": {"opening": "detective enters office"},
                "candidates": [{"id": "S01E01", "name": "Pilot", "runtime": 25, "overview": "Office case"}],
            }
        ]
        brief = self.bridge.build_batch_micro_prompt(items)
        instruction = brief.get("instruction", "")
        self.assertIn("ONLY a flat JSON object", instruction)
        self.assertIn("Do not include reasoning", instruction)

    def test_consult_batch_injects_reasoning_and_title_from_cli_response(self):
        """consult_batch parses flat CLI JSON and injects missing reasoning and title."""
        batch_brief = {
            "task": "batch_media_disambiguation",
            "instruction": "Disambiguate",
            "shared_candidates": {
                "S01E01": {"title": "The First Case", "expected_min": 25.0, "synopsis_sample": "First case"},
                "S01E02": {"title": "The Second Case", "expected_min": 25.0, "synopsis_sample": "Second case"},
            },
            "items": [
                {"key": "disc1_t01.mkv", "candidate_ids": ["S01E01", "S01E02"]},
                {"key": "disc1_t02.mkv", "candidate_ids": ["S01E01", "S01E02"]},
            ],
        }

        # Simulated minified LLM output without reasoning or title
        llm_raw_output = json.dumps(
            {
                "disc1_t01.mkv": {"matched_id": "S01E01", "confidence": 0.95},
                "disc1_t02.mkv": {"matched_id": "S01E02", "confidence": 0.88},
            }
        )

        mock_res = MagicMock()
        mock_res.returncode = 0
        mock_res.stdout = llm_raw_output
        mock_res.stderr = ""

        # Force bridge to think antigravity_bin exists
        fake_bin = self.config.staging_dir / "agy.exe"
        fake_bin.write_text("dummy", encoding="utf-8")
        self.bridge.antigravity_bin = fake_bin

        with patch.object(self.config, "run_cmd", return_value=mock_res):
            results = self.bridge.consult_batch(batch_brief)

            self.assertIn("disc1_t01.mkv", results)
            res1 = results["disc1_t01.mkv"]
            self.assertEqual(res1["matched_id"], "S01E01")
            self.assertEqual(res1["confidence"], 0.95)
            self.assertEqual(res1["title"], "The First Case")
            self.assertEqual(res1["reasoning"], "Resolved via batch Antigravity disambiguation")

            res2 = results["disc1_t02.mkv"]
            self.assertEqual(res2["matched_id"], "S01E02")
            self.assertEqual(res2["confidence"], 0.88)
            self.assertEqual(res2["title"], "The Second Case")
            self.assertEqual(res2["reasoning"], "Resolved via batch Antigravity disambiguation")

    def test_consult_batch_offline_fallback_includes_reasoning(self):
        """consult_batch offline fallback formats reasoning with matched candidate ID."""
        batch_brief = {
            "task": "batch_media_disambiguation",
            "instruction": "Disambiguate",
            "shared_candidates": {
                "S01E01": {"title": "The First Case", "expected_min": 25.0, "synopsis_sample": "First case"},
            },
            "items": [
                {
                    "key": "disc1_t01.mkv",
                    "filename": "disc1_t01.mkv",
                    "probed_runtime_min": 25.0,
                    "dialogue_fragments": ["first", "case"],
                    "candidate_ids": ["S01E01"],
                }
            ],
        }
        # antigravity_bin is None or not existing
        self.bridge.antigravity_bin = None
        results = self.bridge.consult_batch(batch_brief)

        self.assertIn("disc1_t01.mkv", results)
        self.assertEqual(results["disc1_t01.mkv"]["matched_id"], "S01E01")
        self.assertEqual(results["disc1_t01.mkv"]["title"], "The First Case")
        self.assertEqual(
            results["disc1_t01.mkv"]["reasoning"], "Resolved via batch Antigravity disambiguation (S01E01)"
        )

    def test_batch_micro_prompt_and_return_json_preserves_tmdb_and_tvdb_ids(self):
        """build_batch_micro_prompt and consult_batch include and preserve tmdb_id and tvdb_id."""
        items = [
            {
                "key": "scooby_t01.mkv",
                "filename": "scooby_t01.mkv",
                "hint": "Scooby-Doo",
                "runtime_seconds": 1320.0,
                "dialogue_samples": {"opening": "knight armor black knight museum"},
                "candidates": [
                    {
                        "id": "S01E01",
                        "name": "What a Night for a Knight",
                        "show_title": "Scooby-Doo, Where Are You!",
                        "tmdb_id": 1051,
                        "tvdb_id": 75924,
                        "season_number": 1,
                        "episode_number": 1,
                        "runtime": 22,
                        "overview": "The gang investigates a black knight in the museum.",
                    },
                    {
                        "id": "S01E02",
                        "name": "The Dynamic Scooby-Doo Affair",
                        "show_title": "The New Scooby-Doo Movies",
                        "tmdb_id": 1052,
                        "tvdb_id": 76066,
                        "season_number": 1,
                        "episode_number": 2,
                        "runtime": 43,
                        "overview": "Batman and Robin team up with Scooby.",
                    },
                ],
            },
            {
                "key": "scooby_t02.mkv",
                "filename": "scooby_t02.mkv",
                "hint": "Scooby-Doo",
                "runtime_seconds": 2580.0,
                "dialogue_samples": {"opening": "batman and robin batmobile caped crusaders"},
                "candidates": [
                    {
                        "id": "S01E01",
                        "name": "What a Night for a Knight",
                        "show_title": "Scooby-Doo, Where Are You!",
                        "tmdb_id": 1051,
                        "tvdb_id": 75924,
                        "season_number": 1,
                        "episode_number": 1,
                        "runtime": 22,
                        "overview": "The gang investigates a black knight in the museum.",
                    },
                    {
                        "id": "S01E02",
                        "name": "The Dynamic Scooby-Doo Affair",
                        "show_title": "The New Scooby-Doo Movies",
                        "tmdb_id": 1052,
                        "tvdb_id": 76066,
                        "season_number": 1,
                        "episode_number": 2,
                        "runtime": 43,
                        "overview": "Batman and Robin team up with Scooby.",
                    },
                ],
            },
        ]

        batch_brief = self.bridge.build_batch_micro_prompt(items)
        self.assertIn("shared_candidates", batch_brief)
        self.assertEqual(batch_brief["shared_candidates"]["S01E01"]["tmdb_id"], 1051)
        self.assertEqual(batch_brief["shared_candidates"]["S01E01"]["tvdb_id"], 75924)
        self.assertEqual(batch_brief["shared_candidates"]["S01E02"]["tmdb_id"], 1052)
        self.assertEqual(batch_brief["shared_candidates"]["S01E02"]["tvdb_id"], 76066)

        # Consult fallback handles mixed shows and returns exact tmdb_id and tvdb_id
        results = self.bridge.consult_batch(batch_brief)
        self.assertEqual(results["scooby_t01.mkv"]["matched_id"], "S01E01")
        self.assertEqual(results["scooby_t01.mkv"]["tmdb_id"], 1051)
        self.assertEqual(results["scooby_t01.mkv"]["tvdb_id"], 75924)
        self.assertEqual(results["scooby_t01.mkv"]["show_title"], "Scooby-Doo, Where Are You!")

        self.assertEqual(results["scooby_t02.mkv"]["matched_id"], "S01E02")
        self.assertEqual(results["scooby_t02.mkv"]["tmdb_id"], 1052)
        self.assertEqual(results["scooby_t02.mkv"]["tvdb_id"], 76066)
        self.assertEqual(results["scooby_t02.mkv"]["show_title"], "The New Scooby-Doo Movies")

    def test_match_result_and_staged_meta_serializes_tmdb_and_tvdb_ids(self):
        """MatchResult and StagedItem serialize and restore tmdb_id and tvdb_id."""
        from redroom.core.matcher import MatchResult
        from redroom.core.pipeline import StagedItem

        mr = MatchResult(
            matched=True,
            confidence=0.98,
            is_verified=True,
            title="The New Scooby-Doo Movies",
            year=1972,
            is_movie=False,
            season_num=1,
            episode_num=2,
            episode_title="The Dynamic Scooby-Doo Affair",
            tmdb_id=1052,
            tvdb_id=76066,
        )

        item = StagedItem(
            source_path=Path("D:/Media/Rips/scooby_t02.mkv"),
            staged_dir=self.config.staging_dir / "TV Shows" / "The New Scooby-Doo Movies (1972)" / "Season 01",
            staged_mkv=self.config.staging_dir
            / "TV Shows"
            / "The New Scooby-Doo Movies (1972)"
            / "Season 01"
            / "ep2.mkv",
            match_result=mr,
        )

        serialized = item.to_dict()
        self.assertEqual(serialized["match_result"]["tmdb_id"], 1052)
        self.assertEqual(serialized["match_result"]["tvdb_id"], 76066)

        restored = StagedItem.from_dict(serialized)
        self.assertEqual(restored.match_result.tmdb_id, 1052)
        self.assertEqual(restored.match_result.tvdb_id, 76066)
        self.assertEqual(restored.match_result.title, "The New Scooby-Doo Movies")


if __name__ == "__main__":
    unittest.main()
