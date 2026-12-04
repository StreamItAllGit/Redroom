"""Unit tests for Redroom v1.5.0 Architecture & Implementation Plan:
1. NoneType format hardening in MatchResult.standard_stem and standard_folder_path
2. Watcher feedback loop elimination (_in_progress & _completed_sources) & startup backlog scan
3. Configurable NVMe scratch directory via RedroomConfig.set_scratch_dir()
4. Staging collision prevention via working_uid ([work-{uid}]) and canonical promotion with safe versioning
5. Read-only file handle safety in Prober.is_file_locked()
6. Unified telemetry & progress callbacks across pipeline, subtitles, ASR, and splitter
"""

import os
import shutil
import stat
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.config import RedroomConfig
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import MediaProbeResult, Prober, TrackInfo
from redroom.core.watcher import MediaWatcher, RipDebounceHandler


class TestPipelineV150(unittest.TestCase):
    def setUp(self):
        self.base_temp = Path("/tmp/redroom_v150_test") if os.name != "nt" else Path(r"F:\Scratch\you\v150_test")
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

    def test_nonetype_format_hardening_in_match_result(self):
        """MatchResult.standard_stem and standard_folder_path format None season/episode as S00E00 without crashing."""
        mr = MatchResult(
            matched=False,
            confidence=0.0,
            is_verified=False,
            title="Mystery Show",
            year=2024,
            is_movie=False,
            season_num=None,
            episode_num=None,
            episode_title=None,
            source_type="DVD",
        )
        self.assertIn("S00E00", mr.standard_stem)
        self.assertIn("Season 00", mr.standard_folder_path)
        self.assertIn("S00E00", mr.standard_folder_path)

    def test_watcher_ignores_in_progress_and_completed_sources(self):
        """RipDebounceHandler ignores modification events for files in _in_progress or _completed_sources."""
        handler = RipDebounceHandler(pipeline=self.pipeline)
        try:
            rip_path = self.source_dir / "Coraline (2009).mkv"
            rip_path.write_text("dummy video data", encoding="utf-8")

            # Normal registration succeeds
            handler._register_candidate(rip_path)
            self.assertIn(rip_path, handler._candidates)

            # Clear and mark as _in_progress
            handler._candidates.clear()
            handler._in_progress.add(rip_path.resolve())
            handler._register_candidate(rip_path)
            self.assertNotIn(rip_path, handler._candidates)

            # Clear _in_progress and mark as _completed_sources
            handler._in_progress.clear()
            handler._completed_sources.add(rip_path.resolve())
            handler._register_candidate(rip_path)
            self.assertNotIn(rip_path, handler._candidates)
        finally:
            handler.stop()

    def test_watcher_startup_backlog_scan_registers_existing_files(self):
        """MediaWatcher._startup_backlog_scan discovers and registers pre-existing MKV files on launch."""
        existing_mkv = self.source_dir / "Existing_Backlog_Rip.mkv"
        existing_mkv.write_text("backlog mkv content", encoding="utf-8")

        watcher = MediaWatcher(config=self.config)
        try:
            watcher._startup_backlog_scan(self.source_dir)
            self.assertIn(existing_mkv, watcher.handler._candidates)
        finally:
            watcher.handler.stop()

    def test_configurable_scratch_dir_override(self):
        """RedroomConfig.set_scratch_dir dynamically updates and creates the new NVMe working directory."""
        new_scratch = self.base_temp / "Custom_NVMe_Scratch"
        self.assertFalse(new_scratch.exists())
        self.config.set_scratch_dir(new_scratch)
        self.assertEqual(self.config.scratch_dir, new_scratch)
        self.assertTrue(new_scratch.exists())

    def test_prober_read_only_file_not_reported_as_locked(self):
        """Prober.is_file_locked returns False for existing read-only files."""
        prober = Prober(self.config)
        ro_file = self.source_dir / "ReadOnly_Rip.mkv"
        ro_file.write_text("readonly content", encoding="utf-8")
        os.chmod(ro_file, stat.S_IREAD)
        try:
            self.assertFalse(prober.is_file_locked(ro_file))
        finally:
            os.chmod(ro_file, stat.S_IWRITE | stat.S_IREAD)

    def test_working_uid_collision_prevention_and_canonical_promotion_versioning(self):
        """Two duplicate rips resolving to the same movie stage into distinct [work-{uid}] folders and version safely
        on promotion.
        """
        dir_a = self.source_dir / "DiscA"
        dir_b = self.source_dir / "DiscB"
        dir_a.mkdir(parents=True, exist_ok=True)
        dir_b.mkdir(parents=True, exist_ok=True)

        rip_a = dir_a / "title_t01.mkv"
        rip_b = dir_b / "title_t01.mkv"
        rip_a.write_text("movie cut A", encoding="utf-8")
        rip_b.write_text("movie cut B extended", encoding="utf-8")

        probe_a = MediaProbeResult(
            path=rip_a,
            filename=rip_a.name,
            size_bytes=rip_a.stat().st_size,
            duration_seconds=6000.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )
        probe_b = MediaProbeResult(
            path=rip_b,
            filename=rip_b.name,
            size_bytes=rip_b.stat().st_size,
            duration_seconds=6000.0,
            subtitle_tracks=[TrackInfo(0, "subtitles", "subrip", "en", "English")],
            chapters=[],
        )

        movie_hit = [
            {
                "id": 555,
                "title": "Coraline",
                "release_date": "2009-02-06",
                "runtime": 100,
                "overview": "Button eyes other mother door.",
            }
        ]

        progress_events = []

        with (
            patch.object(self.pipeline.prober, "is_file_locked", return_value=False),
            patch.object(self.pipeline.sub_mgr, "extract_track_to_srt", return_value=True),
            patch.object(
                self.pipeline.sub_mgr,
                "extract_dialogue_samples",
                return_value={"opening": "Button eyes other mother", "all": "Coraline button eyes"},
            ),
            patch.object(self.pipeline.tmdb, "search_movie", return_value=movie_hit),
            patch.object(self.pipeline.tmdb, "search_tv", return_value=[]),
        ):
            with patch.object(self.pipeline.prober, "probe", return_value=probe_a):
                staged_a = self.pipeline.process_file(
                    rip_a,
                    staging_root=self.staging_dir,
                    progress_callback=lambda msg, pct: progress_events.append((msg, pct)),
                )
            with patch.object(self.pipeline.prober, "probe", return_value=probe_b):
                staged_b = self.pipeline.process_file(rip_b, staging_root=self.staging_dir)

        self.assertIsNotNone(staged_a)
        self.assertIsNotNone(staged_b)
        self.assertNotEqual(staged_a.working_uid, staged_b.working_uid)
        self.assertNotEqual(staged_a.staged_dir, staged_b.staged_dir)
        self.assertTrue(staged_a.staged_mkv.exists())
        self.assertTrue(staged_b.staged_mkv.exists())
        self.assertIn(f"[work-{staged_a.working_uid}]", staged_a.staged_dir.name)
        self.assertIn(f"[work-{staged_b.working_uid}]", staged_b.staged_dir.name)

        # Verify telemetry callbacks fired through 100%
        self.assertGreaterEqual(len(progress_events), 4)
        self.assertEqual(progress_events[-1][1], 100.0)

        # Promote both items and verify [work-{uid}] is stripped and second item is safely versioned
        self.pipeline.promote_staged_item(staged_a, dest_processed_root=self.processed_dir)
        self.pipeline.promote_staged_item(staged_b, dest_processed_root=self.processed_dir)

        final_movie_dir = self.processed_dir / "Movies" / "Coraline (2009)" / "DVD"
        self.assertTrue(final_movie_dir.exists())
        promoted_mkvs = sorted(p.name for p in final_movie_dir.glob("*.mkv"))
        self.assertEqual(len(promoted_mkvs), 2)
        self.assertEqual(promoted_mkvs[0], "Coraline (2009) - DVD (Original) {edition-DVD} - Copy (2).mkv")
        self.assertEqual(promoted_mkvs[1], "Coraline (2009) - DVD (Original) {edition-DVD}.mkv")


if __name__ == "__main__":
    unittest.main()
