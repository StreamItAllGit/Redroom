"""Unit tests for Redroom v1.7.0-rc.4 features:
- Subprocess priority unthrottling (NORMAL_PRIORITY_CLASS default + configurable priority)
- Win32 reader-safe CreateFileW file lock detection (concurrent readers vs exclusive/write locks)
- Fast-Path (Name + Vague Runtime) matching for Movies and TV Episodes + Deep Scan override
- EMA-smoothed demux ETA & single-percentage telemetry formatting
- Subtitle Mode ('full', 'primary', 'off'), ASR Fallback toggle, Auto-Split toggle, Keep Source on Promote
- Custom Redroom logo/ico assets & Live Processing Queue GUI state transitions
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from redroom.core.config import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    BELOW_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    RedroomConfig,
)
from redroom.core.matcher import ProgressiveMatcher
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import MediaProbeResult, Prober, TrackInfo
from redroom.core.shortcuts import get_icon_ico_path, get_logo_png_path
from redroom.core.subtitles import SubtitleManager


class TestRC4Features(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = RedroomConfig()
        self.config.scratch_dir = self.root / "scratch"
        self.config.staging_dir = self.root / ".staging"
        self.config.processed_dir = self.root / "Processed"
        self.config.source_dir = self.root / "Rips"
        self.config.config_file = self.root / "config.json"
        for d in (self.config.scratch_dir, self.config.staging_dir, self.config.processed_dir, self.config.source_dir):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_default_priority_is_normal_and_configurable(self):
        """Verifies RedroomConfig defaults to NORMAL_PRIORITY_CLASS and persists priority changes."""
        self.assertEqual(self.config.process_priority, NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.config.process_priority_name, "normal")

        self.config.set_process_priority("below_normal", persist=True)
        self.assertEqual(self.config.process_priority, BELOW_NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.config.process_priority_name, "below_normal")

        self.config.set_process_priority("high", persist=True)
        self.assertEqual(self.config.process_priority, ABOVE_NORMAL_PRIORITY_CLASS)
        self.assertEqual(self.config.process_priority_name, "high")

        loaded = RedroomConfig.load(self.config.config_file)
        self.assertEqual(loaded.process_priority_name, "high")
        self.assertEqual(loaded.process_priority, ABOVE_NORMAL_PRIORITY_CLASS)
        loaded.close_logger()

    def test_reader_safe_file_lock_allows_concurrent_readers(self):
        """Verifies Prober.is_file_locked returns False when another reader holds an open read handle."""
        test_mkv = self.config.source_dir / "Coraline (2009).mkv"
        test_mkv.write_bytes(b"fake mkv content")
        prober = Prober(self.config)

        # Open a concurrent read-only handle (simulating Backblaze / GoogleDriveFS reading the file)
        with open(test_mkv, "rb") as reader_handle:
            _ = reader_handle.read(4)
            self.assertFalse(
                prober.is_file_locked(test_mkv, retries=1, retry_delay=0.01),
                "Concurrent read-only handle must NOT cause Prober.is_file_locked to report locked!",
            )

    def test_fast_path_movie_match_and_deep_scan_override(self):
        """Verifies Fast-Path matches a properly named movie without Step 2 OCR unless deep_scan=True."""
        rip_path = self.config.source_dir / "Coraline (2009) - BR (Original) {edition-BR}.mkv"
        rip_path.write_bytes(b"fake bluray movie")

        probe = MediaProbeResult(
            path=rip_path,
            filename=rip_path.name,
            size_bytes=15_000_000_000,
            duration_seconds=100.0 * 60.0,  # 100 min
            video_tracks=[TrackInfo(id=0, type="video", codec="h264", width=1920, height=1080)],
            audio_tracks=[TrackInfo(id=1, type="audio", codec="dts", language="eng")],
            subtitle_tracks=[TrackInfo(id=4, type="subtitles", codec="S_HDMV/PGS", language="eng")],
            chapters=[],
            edition_tag="BR",
            source_hint="BR",
        )

        pipeline = MediaPipeline(config=self.config)
        self.config.subtitle_mode = "off"  # Skip Step 4 subs to verify zero subtitle extraction calls

        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(
                pipeline.tmdb,
                "search_movie",
                return_value=[
                    {
                        "id": 14836,
                        "title": "Coraline",
                        "release_date": "2009-02-05",
                        "runtime": 100,
                        "overview": "Coraline Jones discovers a secret door.",
                    }
                ],
            ),
            patch.object(pipeline.sub_mgr, "extract_track_to_srt") as mock_extract_sub,
        ):
            staged = pipeline.process_file(rip_path)
            self.assertIsNotNone(staged)
            self.assertTrue(staged.match_result.is_verified)
            self.assertIn("Fast-Path", staged.match_result.method)
            self.assertEqual(staged.subtitles_generated, [])
            mock_extract_sub.assert_not_called()

        # Now enable deep_scan=True and verify Step 2 extract_track_to_srt IS called
        self.config.deep_scan = True
        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(
                pipeline.tmdb,
                "search_movie",
                return_value=[
                    {
                        "id": 14836,
                        "title": "Coraline",
                        "release_date": "2009-02-05",
                        "runtime": 100,
                        "overview": "Coraline Jones discovers a secret door.",
                    }
                ],
            ),
            patch.object(
                pipeline.sub_mgr,
                "extract_track_to_srt",
                side_effect=lambda m, t, out, **kw: (
                    out.write_text(
                        "1\n00:01:00,000 --> 00:01:05,000\nCoraline Jones discovers a secret door.\n\n",
                        encoding="utf-8",
                    )
                    or True
                ),
            ) as mock_extract_deep,
        ):
            staged_deep = pipeline.process_file(rip_path)
            self.assertIsNotNone(staged_deep)
            self.assertNotIn("Fast-Path", staged_deep.match_result.method)
            self.assertTrue(mock_extract_deep.called)

    def test_fast_path_tv_episode_requires_explicit_episode_tag(self):
        """Verifies TV Fast-Path triggers on S07E01 + vague runtime, but NOT on generic DISC 1-C1_t00."""
        matcher = ProgressiveMatcher(self.config)
        candidates = [
            {
                "episode_number": 1,
                "name": "Fatal Caper",
                "overview": "A wealthy lord schemes with his sons.",
                "runtime": 26,
                "season_number": 7,
                "show_title": "Tales from the Crypt",
                "year": 1989,
                "tmdb_id": 2291,
            }
        ]

        # 1. Explicit S07E01 filename -> Fast-Matches!
        probe_explicit = MediaProbeResult(
            path=self.config.source_dir / "Tales From The Crypt (1989) - S07E01.mkv",
            filename="Tales From The Crypt (1989) - S07E01.mkv",
            size_bytes=500_000_000,
            duration_seconds=25.5 * 60.0,
        )
        fast_ep = matcher.try_fast_match_episode(
            probe=probe_explicit,
            show_title="Tales from the Crypt",
            year=1989,
            season_num=7,
            candidates=candidates,
        )
        self.assertIsNotNone(fast_ep)
        self.assertTrue(fast_ep.is_verified)
        self.assertEqual(fast_ep.episode_num, 1)
        self.assertIn("Fast-Path", fast_ep.method)

        # 2. Raw disc track filename (DISC 1-C1_t00.mkv) -> Returns None so dialogue matching runs!
        probe_disc = MediaProbeResult(
            path=self.config.source_dir / "Tales From The Crypt (1989) S7 DISC 1-C1_t00.mkv",
            filename="Tales From The Crypt (1989) S7 DISC 1-C1_t00.mkv",
            size_bytes=500_000_000,
            duration_seconds=25.5 * 60.0,
        )
        fast_disc = matcher.try_fast_match_episode(
            probe=probe_disc,
            show_title="Tales from the Crypt",
            year=1989,
            season_num=7,
            candidates=candidates,
        )
        self.assertIsNone(fast_disc)

    def test_ema_demux_telemetry_single_percentage_and_waiting_io_detection(self):
        """Verifies _run_mkvextract_with_telemetry formats single-percentage progress and detects disk I/O waits."""
        mgr = SubtitleManager(self.config)
        fake_mkv = self.root / "Kubo (2016).mkv"
        fake_mkv.write_bytes(b"x" * (200 * 1024 * 1024))  # 200 MB
        trk = TrackInfo(id=5, type="subtitles", codec="S_HDMV/PGS", language="eng")
        out_sup = self.root / "out.sup"
        messages = []

        def _fake_run_cmd(cmd, **kwargs):
            telem_cb = kwargs.get("telemetry_callback")
            if telem_cb:
                # 1. Normal fast read at 50 MB/s (100 MB read = 50%)
                telem_cb({"elapsed": 2.0, "read_bytes": 100 * 1024 * 1024, "read_mbps": 50.0})
                # 2. 5 consecutive low-I/O ticks (<0.35 MB/s) -> triggers 'waiting on disk I/O...' instead of
                # infinite ETA
                for i in range(5):
                    telem_cb({"elapsed": 3.0 + i, "read_bytes": 100 * 1024 * 1024, "read_mbps": 0.05})
            out_sup.write_bytes(b"sup")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.object(self.config, "run_cmd", side_effect=_fake_run_cmd):
            mgr._run_mkvextract_with_telemetry(
                cmd=["mkvextract", str(fake_mkv), "tracks", f"5:{out_sup}"],
                mkv_path=fake_mkv,
                track=trk,
                watched_paths=[out_sup],
                label_prefix="Demuxing PGS stream #5",
                progress_callback=lambda msg, pct: messages.append((msg, pct)),
                current_pct=35.0,
                progress_span=4.0,
            )

        self.assertGreaterEqual(len(messages), 2)
        first_msg, first_pct = messages[0]
        self.assertIn("50% demuxed", first_msg)
        self.assertIn("ETA ~2s", first_msg)
        self.assertAlmostEqual(first_pct, 37.0, places=1)

        last_msg, _ = messages[-1]
        self.assertIn("waiting on disk I/O...", last_msg)

    def test_subtitle_mode_primary_and_off_and_keep_source_on_promote(self):
        """Verifies subtitle_mode ('primary' vs 'off') and keep_source_on_promote behavior."""
        mgr = SubtitleManager(self.config)
        fake_mkv = self.config.source_dir / "Sample Movie (2021).mkv"
        fake_mkv.write_bytes(b"movie bytes")
        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=1024,
            duration_seconds=120.0,
            audio_tracks=[TrackInfo(id=1, type="audio", codec="ac3", language="eng")],
            subtitle_tracks=[
                TrackInfo(id=2, type="subtitles", codec="subrip", language="eng", track_name="English"),
                TrackInfo(
                    id=3, type="subtitles", codec="subrip", language="eng", track_name="Commentary", is_commentary=True
                ),
            ],
        )

        # 1. Mode = 'off'
        self.config.set_subtitle_mode("off", persist=False)
        dest_off = self.root / "dest_off"
        roles_off = mgr.extract_full_suite(fake_mkv, probe, dest_off)
        self.assertEqual(roles_off, [])

        # 2. Mode = 'primary' -> only extracts Auto.srt, skips Commentary.srt
        self.config.set_subtitle_mode("primary", persist=False)
        dest_prim = self.root / "dest_prim"
        with patch.object(
            mgr,
            "extract_track_to_srt",
            side_effect=lambda m, t, out, **kw: (
                out.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n\n", encoding="utf-8") or True
            ),
        ):
            roles_prim = mgr.extract_full_suite(fake_mkv, probe, dest_prim)
        self.assertEqual(roles_prim, ["Auto.srt"])
        self.assertFalse((dest_prim / "Commentary.srt").exists())

        # 3. keep_source_on_promote = True preserves fake_mkv on promote
        pipeline = MediaPipeline(config=self.config)
        self.config.keep_source_on_promote = True
        staged_dir = self.config.staging_dir / "Movies" / "Sample Movie (2021) [work-123456]"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / "Sample Movie (2021) - DVD (Original) [work-123456].mkv"
        staged_mkv.write_bytes(b"movie bytes")
        from redroom.core.matcher import MatchResult
        from redroom.core.pipeline import StagedItem

        item = StagedItem(
            source_path=fake_mkv,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            match_result=MatchResult(
                matched=True, confidence=0.95, is_verified=True, title="Sample Movie", year=2021, is_movie=True
            ),
            is_dual_staged=False,
            working_uid="123456",
            canonical_stem="Sample Movie (2021) - DVD (Original)",
            canonical_folder_path=r"Movies\Sample Movie (2021)",
        )
        pipeline.promote_staged_item(item, dest_processed_root=self.config.processed_dir)
        self.assertTrue(fake_mkv.exists(), "Raw source rip must be preserved when keep_source_on_promote=True")

    def test_custom_logo_and_ico_assets_exist(self):
        """Verifies redroom_logo.png and multi-size redroom.ico exist and are non-empty."""
        logo = get_logo_png_path()
        ico = get_icon_ico_path()
        self.assertTrue(logo.exists(), f"Missing logo PNG at {logo}")
        self.assertTrue(ico.exists(), f"Missing icon ICO at {ico}")
        self.assertGreater(logo.stat().st_size, 10_000)
        self.assertGreater(ico.stat().st_size, 10_000)

    def test_watcher_status_callback_emits_queued_processing_and_staged(self):
        """Verifies Auto Watcher emits status_callback events so the GUI Queue populates and updates live."""
        from redroom.core.matcher import MatchResult
        from redroom.core.pipeline import StagedItem
        from redroom.core.watcher import RipDebounceHandler

        self.config.file_stability_seconds = 0
        pipeline = MediaPipeline(config=self.config)
        fake_mkv = self.config.source_dir / "Coraline (2009).mkv"
        fake_mkv.write_bytes(b"coraline rip")

        staged_dir = self.config.staging_dir / "Movies" / "Coraline (2009) [work-abc123]"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / "Coraline (2009) - BR (Original) [work-abc123].mkv"
        staged_mkv.write_bytes(b"coraline rip")
        fake_item = StagedItem(
            source_path=fake_mkv,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            match_result=MatchResult(
                matched=True, confidence=0.99, is_verified=True, title="Coraline", year=2009, is_movie=True
            ),
            is_dual_staged=False,
            working_uid="abc123",
        )

        statuses = []

        def _fake_process_file(path, progress_callback=None, **kw):
            if progress_callback:
                progress_callback("Demuxing PGS stream #5: 25% demuxed (4.0/16.0 GB @ 95.0 MB/s)", 76.0)
            return fake_item

        handler = RipDebounceHandler(
            pipeline=pipeline,
            status_callback=lambda p, st, txt, pct, it: statuses.append((p.name, st, txt, pct, it is not None)),
        )
        try:
            handler.stop()  # Stop background loop so we can drive registration & processing deterministically
            handler._register_candidate(fake_mkv)
            self.assertTrue(any(s[1] == "queued" and "Queued" in s[2] for s in statuses))

            # Drive a single ready-file pass
            with patch.object(pipeline, "process_file", side_effect=_fake_process_file):
                handler._emit_status(fake_mkv, "processing", "🔍 Probing...", 5.0, None)
                staged = pipeline.process_file(
                    fake_mkv,
                    progress_callback=lambda msg, pct: handler._emit_status(fake_mkv, "processing", msg, pct, None),
                )
                handler._emit_status(fake_mkv, "staged", "✅ Staged (Verified)", 100.0, staged)

            states_seen = [s[1] for s in statuses]
            self.assertIn("queued", states_seen)
            self.assertIn("processing", states_seen)
            self.assertIn("staged", states_seen)
        finally:
            handler.stop()


if __name__ == "__main__":
    unittest.main()
