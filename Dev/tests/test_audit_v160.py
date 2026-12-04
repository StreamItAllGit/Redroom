"""Comprehensive unit tests for Redroom v1.6.0 In-Depth Code Audit Remediations (AUD-01 through AUD-12)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig, sanitize_filename
from redroom.core.matcher import MatchResult, ProgressiveMatcher
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import MediaProbeResult, Prober, TrackInfo
from redroom.core.splitter import LosslessSplitter
from redroom.core.subtitles import SubtitleManager


class TestAuditV160(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="redroom_v160_test_"))
        self.source_dir = self.temp_dir / "Rips"
        self.staging_dir = self.source_dir / ".staging"
        self.processed_dir = self.temp_dir / "Processed"
        self.scratch_dir = self.temp_dir / "Scratch"
        for d in (self.source_dir, self.staging_dir, self.processed_dir, self.scratch_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.config = RedroomConfig(
            source_dir=self.source_dir,
            staging_dir=self.staging_dir,
            processed_dir=self.processed_dir,
            scratch_dir=self.scratch_dir,
            log_dir=self.temp_dir / "logs",
        )
        self.pipeline = MediaPipeline(self.config)

    def tearDown(self):
        self.config.close_logger()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # AUD-01: Pure TV compilation promotion must move ALL split episodes before deleting raw rip
    def test_promote_pure_tv_compilation_moves_all_split_segments(self):
        raw_rip = self.source_dir / "Show_Compilation.mkv"
        raw_rip.write_text("raw compilation data", encoding="utf-8")

        ep1_dir = (
            self.staging_dir / "TV Shows" / "Adventure (2020)" / "Season 01" / "Adventure (2020) - S01E01 [work-aaa111]"
        )
        ep2_dir = (
            self.staging_dir / "TV Shows" / "Adventure (2020)" / "Season 01" / "Adventure (2020) - S01E02 [work-aaa111]"
        )
        ep1_dir.mkdir(parents=True, exist_ok=True)
        ep2_dir.mkdir(parents=True, exist_ok=True)

        ep1_mkv = ep1_dir / "Adventure (2020) - S01E01 - Part 1 - DVD (Original) {edition-DVD} [work-aaa111].mkv"
        ep2_mkv = ep2_dir / "Adventure (2020) - S01E02 - Part 2 - DVD (Original) {edition-DVD} [work-aaa111].mkv"
        ep1_mkv.write_text("ep1 video", encoding="utf-8")
        ep2_mkv.write_text("ep2 video", encoding="utf-8")
        (ep1_dir / "Master.srt").write_text("ep1 subs", encoding="utf-8")
        (ep2_dir / "Master.srt").write_text("ep2 subs", encoding="utf-8")

        item = StagedItem(
            source_path=raw_rip,
            staged_dir=ep1_dir,
            staged_mkv=ep1_mkv,
            match_result=MatchResult(
                matched=True,
                confidence=0.96,
                is_verified=True,
                title="Adventure",
                year=2020,
                is_movie=False,
                season_num=1,
                episode_num=1,
                episode_title="Part 1",
            ),
            is_dual_staged=False,  # Pure TV compilation (NOT dual-staged to Movies!)
            secondary_staged_dirs=[ep2_dir],
            working_uid="aaa111",
        )

        self.pipeline.promote_staged_item(item, dest_processed_root=self.processed_dir)

        final_ep1 = (
            self.processed_dir
            / "TV Shows"
            / "Adventure (2020)"
            / "Season 01"
            / "Adventure (2020) - S01E01"
            / "Adventure (2020) - S01E01 - Part 1 - DVD (Original) {edition-DVD}.mkv"
        )
        final_ep2 = (
            self.processed_dir
            / "TV Shows"
            / "Adventure (2020)"
            / "Season 01"
            / "Adventure (2020) - S01E02"
            / "Adventure (2020) - S01E02 - Part 2 - DVD (Original) {edition-DVD}.mkv"
        )
        self.assertTrue(final_ep1.exists(), "Episode 1 must be promoted to Processed")
        self.assertTrue(
            final_ep2.exists(), "Episode 2 must ALSO be promoted to Processed even when is_dual_staged=False"
        )
        self.assertFalse(raw_rip.exists(), "Raw source rip purged after both split episodes promoted")

    # AUD-02 & AUD-05: Prober handles num_entries=0 without TypeError, exit code 1 warnings, and ffprobe chapter
    # fallback
    def test_prober_zero_chapters_and_ffprobe_chapter_fallback(self):
        prober = Prober(self.config)
        dummy_mkv = self.source_dir / "test_chapters.mkv"
        dummy_mkv.write_text("mkv bytes", encoding="utf-8")

        # Case 1: num_entries = 0 with mkvmerge exit code 1 warning -> must NOT throw TypeError
        mkvmerge_json_zero = json.dumps(
            {"container": {"properties": {"duration": 1500000000000}}, "tracks": [], "chapters": [{"num_entries": 0}]}
        )
        mock_res_zero = MagicMock(returncode=1, stdout=mkvmerge_json_zero, stderr="Warning: minor tag issue")
        with patch.object(self.config, "run_cmd", return_value=mock_res_zero):
            res = prober.probe(dummy_mkv)
            self.assertEqual(len(res.chapters), 0)
            self.assertAlmostEqual(res.duration_seconds, 1500.0)

        # Case 2: num_entries = 2 without entries -> falls back to ffprobe -show_chapters
        mkvmerge_json_two = json.dumps(
            {"container": {"properties": {"duration": 3000000000000}}, "tracks": [], "chapters": [{"num_entries": 2}]}
        )
        ffprobe_json = json.dumps(
            {
                "chapters": [
                    {"id": 0, "start_time": "0.000000", "tags": {"title": "Episode 1"}},
                    {"id": 1, "start_time": "1500.500000", "tags": {"title": "Episode 2"}},
                ]
            }
        )

        def side_effect_cmd(cmd, **kwargs):
            if "mkvmerge" in str(cmd[0]):
                return MagicMock(returncode=0, stdout=mkvmerge_json_two, stderr="")
            return MagicMock(returncode=0, stdout=ffprobe_json, stderr="")

        with patch.object(self.config, "run_cmd", side_effect=side_effect_cmd):
            res2 = prober.probe(dummy_mkv)
            self.assertEqual(len(res2.chapters), 2)
            self.assertEqual(res2.chapters[0].start_time_ms, 0)
            self.assertEqual(res2.chapters[1].start_time_ms, 1500500)
            self.assertEqual(res2.chapters[1].title, "Episode 2")

    # AUD-03: Matcher preserves overview & runtime in candidates_ranked for Antigravity escalation briefs
    def test_matcher_preserves_overview_and_runtime_for_antigravity_brief(self):
        matcher = ProgressiveMatcher(self.config)
        bridge = AntigravityBridge(self.config)
        probe = MediaProbeResult(path=Path("ep.mkv"), filename="ep.mkv", size_bytes=100, duration_seconds=1320.0)
        candidates = [
            {
                "id": 901,
                "season_number": None,  # Verify None season_number does not crash bridge formatting
                "episode_number": 4,
                "name": "Mystery of the Lighthouse",
                "runtime": 22,
                "overview": "A spooky lighthouse keeper hides smugglers gold under the spiral stairs.",
            }
        ]
        res = matcher.match_episode(
            probe=probe,
            dialogue_samples={"opening": "hello there"},
            show_title="Scooby Show",
            year=1970,
            season_num=1,
            candidates=candidates,
        )
        self.assertEqual(len(res.candidates_ranked), 1)
        ranked = res.candidates_ranked[0]
        self.assertIn("lighthouse keeper", ranked.get("overview", ""))
        self.assertEqual(ranked.get("runtime"), 22)

        single_brief = bridge.build_micro_prompt(
            "Scooby Show", "ep.mkv", 1320.0, {"opening": "hello"}, res.candidates_ranked
        )
        self.assertEqual(single_brief["candidates"][0]["expected_min"], 22)
        self.assertIn("lighthouse keeper", single_brief["candidates"][0]["synopsis_sample"])

        batch_brief = bridge.build_batch_micro_prompt(
            [
                {
                    "key": "ep.mkv#123456",
                    "filename": "ep.mkv",
                    "runtime_seconds": 1320.0,
                    "dialogue_samples": {"opening": "hello"},
                    "candidates": res.candidates_ranked,
                }
            ]
        )
        shared_cand = batch_brief["shared_candidates"]["901"]
        self.assertEqual(shared_cand["expected_min"], 22)
        self.assertIn("lighthouse keeper", shared_cand["synopsis_sample"])

    # AUD-04: Windows illegal character sanitization strips characters directly without dashes
    def test_sanitize_filename_strips_windows_illegal_chars_without_dashes(self):
        self.assertEqual(sanitize_filename("Star Trek: The Next Generation"), "Star Trek The Next Generation")
        self.assertEqual(sanitize_filename("What's New, Scooby-Doo?"), "What's New, Scooby-Doo")
        self.assertEqual(sanitize_filename(' Batman / Superman: "World\'s Finest*" '), "Batman Superman World's Finest")

        mr = MatchResult(
            matched=True,
            confidence=0.95,
            is_verified=True,
            title="Star Trek: The Next Generation",
            year=1987,
            is_movie=False,
            season_num=1,
            episode_num=1,
            episode_title="Encounter at Farpoint: Part 1?",
            edition_tag="Director's: Cut*",
        )
        for ch in '<>:"|?*':
            self.assertNotIn(ch, mr.standard_stem)
        for ch in '<>:"/|?*':
            self.assertNotIn(ch, mr.standard_folder_path.replace("\\", ""))
        self.assertIn("Star Trek The Next Generation (1987)", mr.standard_stem)
        self.assertIn("Encounter at Farpoint Part 1", mr.standard_stem)

    # AUD-05: mkvextract and mkvmerge exit code 1 (warning) succeeds when output exists
    def test_mkvtoolnix_exit_code_1_warning_succeeds(self):
        sub_mgr = SubtitleManager(self.config)
        splitter = LosslessSplitter(self.config)
        fake_mkv = self.source_dir / "warn_rip.mkv"
        fake_mkv.write_text("mkv", encoding="utf-8")
        out_srt = self.scratch_dir / "warn_out.srt"

        def mock_mkvextract(cmd, **kwargs):
            out_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nWarning ok\n", encoding="utf-8")
            return MagicMock(returncode=1, stdout="", stderr="Warning: track language undetermined")

        trk = TrackInfo(id=2, type="subtitles", codec="SubRip/SRT", language="en")
        with patch.object(self.config, "run_cmd", side_effect=mock_mkvextract):
            self.assertTrue(sub_mgr.extract_track_to_srt(fake_mkv, trk, out_srt))

        split_out = self.scratch_dir / "warn_split"
        split_out.mkdir(parents=True, exist_ok=True)
        (split_out / "seg-01.mkv").write_text("s1", encoding="utf-8")
        with patch.object(self.config, "run_cmd", return_value=MagicMock(returncode=1, stdout="", stderr="Warning")):
            res = splitter.split_by_timestamps(
                fake_mkv, [("00:00:00.000", "00:22:00.000")], split_out, output_prefix="seg"
            )
            self.assertEqual(len(res), 1)

    # AUD-06: Dual-staged TV compilation copies FULL unsliced SRTs to Movies\ and slices each episode cleanly
    def test_dual_staged_tv_compilation_preserves_full_movie_subtitles(self):
        fake_mkv = self.source_dir / "Cartoon Holiday Special (2010).mkv"
        fake_mkv.write_text("dummy video", encoding="utf-8")

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2000000,
            duration_seconds=3600.0,  # 60 minutes (2 x 30m episodes)
            subtitle_tracks=[TrackInfo(0, "subtitles", "HDMV/PGS", "en", "English SDH", is_hearing_impaired=True)],
            chapters=[],
        )

        srt_blocks = []
        for idx_b in range(1, 111):
            start_s = idx_b * 30  # 00:00:30 .. 00:55:00 across 60m compilation
            end_s = start_s + 4
            sm, ss = divmod(start_s, 60)
            em, es = divmod(end_s, 60)
            if idx_b == 10:
                text_b = "[orchestral music]\nFirst episode opening line"
            elif idx_b == 80:
                text_b = "(sighs)\nSecond episode climax line"
            else:
                text_b = f"Dialogue event {idx_b}"
            srt_blocks.append(f"{idx_b}\n00:{sm:02d}:{ss:02d},000 --> 00:{em:02d}:{es:02d},000\n{text_b}")
        full_srt_content = "\n\n".join(srt_blocks) + "\n"

        def fake_extract_track(mkv_p, track, out_srt, **kwargs):
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_text(full_srt_content, encoding="utf-8")
            return True

        def fake_split_by_timestamps(mkv_path, time_ranges, output_dir, output_prefix="seg", **kwargs):
            p1 = output_dir / f"{output_prefix}-01.mkv"
            p2 = output_dir / f"{output_prefix}-02.mkv"
            p1.write_text("seg1", encoding="utf-8")
            p2.write_text("seg2", encoding="utf-8")
            return [(p1, 0, 1800000), (p2, 1800000, 3600000)]

        episodes = [
            {
                "id": 1,
                "episode_number": 1,
                "name": "First Half",
                "runtime": 30,
                "overview": "First episode opening line",
            },
            {
                "id": 2,
                "episode_number": 2,
                "name": "Second Half",
                "runtime": 30,
                "overview": "Second episode climax line",
            },
        ]
        movies = [
            {
                "id": 99,
                "title": "Cartoon: Holiday Movie?",
                "release_date": "2010-12-01",
                "runtime": 60,
                "overview": "Unrelated",
            }
        ]

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", side_effect=fake_extract_track),
            patch.object(self.pipeline.splitter, "split_by_timestamps", side_effect=fake_split_by_timestamps),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 10, "name": "Cartoon: Show", "first_air_date": "2010-01-01"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=movies),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 123}),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir, auto_escalate=False)
            self.assertIsNotNone(item)
            self.assertTrue(item.is_dual_staged)

            # Locate Movie directory in secondary_staged_dirs
            movie_dirs = [d for d in item.secondary_staged_dirs if "Movies" in str(d)]
            ep2_dirs = [d for d in item.secondary_staged_dirs if "TV Shows" in str(d)]
            self.assertEqual(len(movie_dirs), 1)
            self.assertEqual(len(ep2_dirs), 1)

            # Movie Master.srt MUST contain BOTH Episode 1 and Episode 2 dialogue!
            movie_srt = (movie_dirs[0] / "Master.srt").read_text(encoding="utf-8")
            self.assertIn("First episode opening line", movie_srt)
            self.assertIn("Second episode climax line", movie_srt)

            # Episode 1 Master.srt has only first half; Episode 2 Master.srt has only second half!
            ep1_srt = (item.staged_dir / "Master.srt").read_text(encoding="utf-8")
            ep2_srt = (ep2_dirs[0] / "Master.srt").read_text(encoding="utf-8")
            self.assertIn("First episode opening line", ep1_srt)
            self.assertNotIn("Second episode climax line", ep1_srt)
            self.assertIn("Second episode climax line", ep2_srt)
            self.assertNotIn("First episode opening line", ep2_srt)

    # AUD-07: Failed Master.srt falls back to Whisper ASR in single pass and records user-facing subtitle failure
    # warnings
    def test_ocr_failure_falls_back_to_single_pass_asr_and_records_warnings(self):
        fake_mkv = self.source_dir / "Corrupt_PGS_Track.mkv"
        fake_mkv.write_text("dummy mkv", encoding="utf-8")

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=1400.0,
            subtitle_tracks=[
                TrackInfo(0, "subtitles", "HDMV/PGS", "en", "Broken PGS", is_hearing_impaired=True),
                TrackInfo(1, "subtitles", "HDMV/PGS", "en", "Commentary", is_commentary=True),
            ],
            chapters=[],
        )

        def fake_transcribe_rip(mkv_p, out_srt, duration_limit_seconds=None, progress_callback=None):
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_text(
                "1\n00:00:05,000 --> 00:00:10,000\nHaunted museum black knight armor\n", encoding="utf-8"
            )
            return True

        episodes = [
            {
                "id": 1,
                "episode_number": 1,
                "name": "What a Night for a Knight",
                "runtime": 23,
                "overview": "Haunted museum black knight armor",
            }
        ]

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=False),
            patch.object(self.pipeline.asr, "transcribe_rip_to_srt", side_effect=fake_transcribe_rip) as mock_full_asr,
            patch.object(self.pipeline.asr, "extract_multi_window_asr") as mock_multi_asr,
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 1051, "name": "Scooby-Doo", "first_air_date": "1969-09-13"}],
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=[]),
            patch.object(self.pipeline.tmdb, "get_tv_season", return_value={"episodes": episodes}),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 75924}),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir, auto_escalate=False)
            self.assertIsNotNone(item)
            # Single-pass ASR: transcribe_rip_to_srt called ONCE, extract_multi_window_asr called ZERO times!
            self.assertEqual(mock_full_asr.call_count, 1)
            mock_multi_asr.assert_not_called()

            # Failed tracks and ASR fallback must be recorded and serialized in .staged_meta.json
            self.assertTrue(item.asr_fallback_used)
            self.assertGreaterEqual(len(item.subtitles_failed), 1)
            self.assertTrue(any("Master.srt" in f for f in item.subtitles_failed))
            self.assertTrue(any("Commentary.srt" in f for f in item.subtitles_failed))

            restored = self.pipeline.load_staged_items(self.staging_dir)
            self.assertEqual(len(restored), 1)
            self.assertTrue(restored[0].asr_fallback_used)
            self.assertEqual(restored[0].subtitles_failed, item.subtitles_failed)

    # AUD-08: Season detection regex word boundaries do not false-lock on VHS1 / dts5 / Oceans11
    def test_season_regex_word_boundary_allows_cross_season_search(self):
        fake_mkv = self.source_dir / "Adventure_VHS1_dts5.mkv"
        fake_mkv.write_text("dummy", encoding="utf-8")

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1000000,
            duration_seconds=1500.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )
        s1_eps = [{"episode_number": 1, "name": "Pilot", "runtime": 25, "overview": "Unrelated city story"}]
        s2_eps = [
            {
                "episode_number": 4,
                "name": "Volcano Island",
                "runtime": 25,
                "overview": "Volcano eruption lava island rescue",
            }
        ]

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.prober, "probe", return_value=probe),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr,
                "extract_dialogue_samples",
                return_value={
                    "opening": "Volcano Island eruption lava rescue",
                    "all": "Volcano Island eruption lava rescue",
                },
            ),
            patch.object(
                self.pipeline.tmdb,
                "search_tv",
                return_value=[{"id": 77, "name": "Adventure", "first_air_date": "2015-01-01"}],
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
                side_effect=lambda sid, snum: {"episodes": s1_eps} if snum == 1 else {"episodes": s2_eps},
            ),
            patch.object(self.pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 500}),
        ):
            item = self.pipeline.process_file(fake_mkv, staging_root=self.staging_dir, auto_escalate=False)
            self.assertIsNotNone(item)
            self.assertEqual(item.match_result.season_num, 2)
            self.assertEqual(item.match_result.episode_num, 4)

    # AUD-09: Multi-disc identical filenames (title_t01.mkv) produce unique batch escalation keys
    def test_multi_disc_batch_keys_do_not_collide(self):
        disc1 = self.source_dir / "Show" / "Disc 1"
        disc2 = self.source_dir / "Show" / "Disc 2"
        disc1.mkdir(parents=True, exist_ok=True)
        disc2.mkdir(parents=True, exist_ok=True)
        f1 = disc1 / "title_t01.mkv"
        f2 = disc2 / "title_t01.mkv"
        f1.write_text("disc 1 content", encoding="utf-8")
        f2.write_text("disc 2 content different", encoding="utf-8")

        uid1 = self.pipeline.compute_working_uid(f1)
        uid2 = self.pipeline.compute_working_uid(f2)
        self.assertNotEqual(uid1, uid2)

        key1 = f"{f1.name}#{uid1}"
        key2 = f"{f2.name}#{uid2}"
        bridge = AntigravityBridge(self.config)
        cands = [
            {"id": "S01E01", "name": "Castle Ghost", "runtime": 22, "overview": "castle ghost armor"},
            {"id": "S01E02", "name": "Swamp Monster", "runtime": 22, "overview": "swamp monster bayou"},
        ]
        brief = bridge.build_batch_micro_prompt(
            [
                {
                    "key": key1,
                    "filename": f1.name,
                    "runtime_seconds": 1320.0,
                    "dialogue_samples": {"opening": "castle ghost armor"},
                    "candidates": cands,
                },
                {
                    "key": key2,
                    "filename": f2.name,
                    "runtime_seconds": 1320.0,
                    "dialogue_samples": {"opening": "swamp monster bayou"},
                    "candidates": cands,
                },
            ]
        )
        bridge.antigravity_bin = None
        resolved = bridge.consult_batch(brief)
        self.assertEqual(resolved[key1]["matched_id"], "S01E01")
        self.assertEqual(resolved[key2]["matched_id"], "S01E02")

    # AUD-10: ASS/SSA conversion, word-boundary CC check, Extra.srt assignment, and bitmap scratch cleanup
    def test_subtitle_ass_conversion_extra_role_and_bitmap_scratch_cleanup(self):
        sub_mgr = SubtitleManager(self.config)

        # 1. Word-boundary CC check ('English Accents' must NOT match 'cc') + Extra.srt assignment on optical disc
        # tracks
        tracks = [
            TrackInfo(0, "subtitles", "HDMV/PGS", "en", "English Accents"),
            TrackInfo(1, "subtitles", "HDMV/PGS", "en", "English SDH"),
            TrackInfo(2, "subtitles", "HDMV/PGS", "es", "Spanish"),
        ]
        roles = sub_mgr.classify_subtitle_tracks(tracks)
        self.assertEqual(roles["Master.srt"].id, 1)  # English SDH wins Master.srt, NOT English Accents!
        self.assertEqual(roles["Regular.srt"].id, 0)  # English Accents becomes Regular.srt
        self.assertEqual(roles["Extra.srt"].id, 2)  # Spanish becomes Extra.srt

        # 2. Pure-Python ASS/SSA -> SRT conversion & raw .ass scratch cleanup
        fake_mkv = self.source_dir / "Anime_Ep01.mkv"
        fake_mkv.write_text("mkv", encoding="utf-8")
        ass_track = TrackInfo(3, "subtitles", "SubStationAlpha", "en", "Styled ASS")
        out_srt = self.temp_dir / "converted_ass.srt"
        ass_sample = (
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:01:02.50,0:01:05.75,Default,,0,0,0,,{\\i1}Hello{\\i0}\\NWorld!\n"
        )

        def fake_ass_cmd(cmd, **kwargs):
            if "mkvextract" in str(cmd[0]):
                target_ass = Path(cmd[3].split(":", 1)[1])
                target_ass.write_text(ass_sample, encoding="utf-8")
                return MagicMock(returncode=0)
            # Simulate ffmpeg unavailable so pure-Python ASS parser runs
            return MagicMock(returncode=1)

        with patch.object(self.config, "run_cmd", side_effect=fake_ass_cmd):
            ok = sub_mgr.extract_track_to_srt(fake_mkv, ass_track, out_srt)
            self.assertTrue(ok)
            srt_text = out_srt.read_text(encoding="utf-8")
            self.assertIn("00:01:02,500 --> 00:01:05,750", srt_text)
            self.assertIn("Hello\nWorld!", srt_text)
            self.assertNotIn("{\\i1}", srt_text)
            self.assertEqual(list(self.scratch_dir.glob("*.ass")), [])

        # 3. VobSub (.sub/.idx) scratch cleanup in finally even when OCR fails
        vob_track = TrackInfo(4, "subtitles", "VobSub", "en", "DVD VobSub")

        def fake_vob_cmd(cmd, **kwargs):
            if "mkvextract" in str(cmd[0]):
                sub_p = Path(cmd[3].split(":", 1)[1])
                sub_p.write_text("sub", encoding="utf-8")
                sub_p.with_suffix(".idx").write_text("idx", encoding="utf-8")
                return MagicMock(returncode=0)
            return MagicMock(returncode=1)

        with (
            patch.object(self.config, "run_cmd", side_effect=fake_vob_cmd),
            patch.object(sub_mgr, "_ocr_bitmap", return_value=False),
        ):
            self.assertFalse(sub_mgr.extract_track_to_srt(fake_mkv, vob_track, self.temp_dir / "vob.srt"))
            self.assertEqual(list(self.scratch_dir.glob("*.sub")), [])
            self.assertEqual(list(self.scratch_dir.glob("*.idx")), [])

    # AUD-11: restage_item renames staged_mkv even when new_target_dir == item.staged_dir
    def test_restage_item_renames_mkv_within_same_folder(self):
        uid = "abc999"
        ep_dir = self.staging_dir / f"TV Shows\\Show (2020)\\Season 01\\Show (2020) - S01E01\\DVD [work-{uid}]"
        ep_dir.mkdir(parents=True, exist_ok=True)
        old_mkv = ep_dir / f"Show (2020) - S01E01 - Unknown - DVD (Original) {{edition-DVD}} [work-{uid}].mkv"
        old_mkv.write_text("video stream", encoding="utf-8")

        old_match = MatchResult(
            matched=True,
            confidence=0.60,
            is_verified=False,
            title="Show",
            year=2020,
            is_movie=False,
            season_num=1,
            episode_num=1,
            episode_title="Unknown",
        )
        item = StagedItem(
            source_path=self.source_dir / "rip.mkv",
            staged_dir=ep_dir,
            staged_mkv=old_mkv,
            match_result=old_match,
            working_uid=uid,
        )

        new_match = MatchResult(
            matched=True,
            confidence=0.98,
            is_verified=True,
            title="Show",
            year=2020,
            is_movie=False,
            season_num=1,
            episode_num=1,
            episode_title="Pilot",
        )
        updated = self.pipeline.restage_item(item, new_match)
        self.assertEqual(updated.staged_dir, ep_dir)
        self.assertIn("Pilot", updated.staged_mkv.name)
        self.assertTrue(updated.staged_mkv.exists())
        self.assertFalse(old_mkv.exists())


if __name__ == "__main__":
    unittest.main()
