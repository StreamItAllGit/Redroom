"""Unit tests for Redroom v1.7.0 features:
1. Liveness & Activity Watchdog (stall detection vs active I/O / stdout / file growth)
2. Live Progress Streaming & Throughput Ticker (mkvextract parsing & I/O percentage)
3. Python 3.13 Faster-Whisper `metadata_errors` immunity & wave float32 fallback
4. Failed Subtitle Track Blacklisting across Step 2 and Step 4 (`extract_full_suite`)
5. Console & Terminal Timestamps (`format_console_log`, `format_console_timestamp`)
6. Confidence Evidence Breakdown & Configurable Threshold (CLI/GUI/persisted JSON)
7. Automatic Lifecycle Cleanup (`clean_scratch_and_orphans` & `process_file` finally block)
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from redroom.core.asr import LocalASREngine
from redroom.core.config import (
    RedroomConfig,
    clean_scratch_and_orphans,
    format_console_log,
    format_console_timestamp,
    get_process_io_bytes,
)
from redroom.core.matcher import (
    ConfidenceBreakdown,
    ConfidenceFactor,
    MatchResult,
    ProgressiveMatcher,
)
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.core.subtitles import SubtitleManager
from redroom.core.types import (
    ConfidenceBreakdown as ExportedBreakdown,
    ConfidenceFactor as ExportedFactor,
    MatchResult as ExportedMatchResult,
)


class TestV170Features(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = RedroomConfig(
            source_dir=self.root / "Rips",
            staging_dir=self.root / "Rips" / ".staging",
            processed_dir=self.root / "Processed",
            scratch_dir=self.root / "Scratch",
            cache_dir=self.root / "Cache",
            log_dir=self.root / "logs",
            config_file=self.root / "config.json",
        )
        self.config.source_dir.mkdir(parents=True, exist_ok=True)
        self.config.staging_dir.mkdir(parents=True, exist_ok=True)
        self.config.scratch_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_types_reexport(self):
        """Verifies redroom.core.types exports ConfidenceBreakdown, ConfidenceFactor, and MatchResult."""
        self.assertIs(ExportedBreakdown, ConfidenceBreakdown)
        self.assertIs(ExportedFactor, ConfidenceFactor)
        self.assertIs(ExportedMatchResult, MatchResult)

    def test_console_timestamp_formatting(self):
        """Verifies format_console_log and format_console_timestamp produce [HH:MM:SS] prefixes."""
        formatted = format_console_log("Probing file...", level="INFO")
        self.assertRegex(formatted, r"^\[\d{2}:\d{2}:\d{2}\] \[INFO\] Probing file\.\.\.$")
        # Idempotency check
        self.assertEqual(format_console_log(formatted, level="INFO"), formatted)

        gui_ts = format_console_timestamp("Stage 1 complete")
        self.assertRegex(gui_ts, r"^\[\d{2}:\d{2}:\d{2}\] Stage 1 complete$")
        self.assertEqual(format_console_timestamp(gui_ts), gui_ts)

    def test_win32_process_io_counters_live_pid(self):
        """Verifies get_process_io_bytes returns non-negative integers for the current Python process."""
        read_b, write_b = get_process_io_bytes(os.getpid())
        self.assertIsInstance(read_b, int)
        self.assertIsInstance(write_b, int)
        self.assertGreaterEqual(read_b, 0)
        self.assertGreaterEqual(write_b, 0)

    def test_liveness_watchdog_kills_truly_stalled_process(self):
        """Verifies run_cmd with stall_timeout terminates a process producing zero stdout, file growth, or I/O."""
        cmd = [sys.executable, "-c", "import time; time.sleep(10)"]
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.config.run_cmd(cmd, stall_timeout=1.2)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 6.0)

    def test_liveness_watchdog_survives_slow_active_process(self):
        """Verifies run_cmd does NOT timeout when a process runs longer than stall_timeout while emitting activity."""
        out_file = self.config.scratch_dir / "growing.bin"
        script = (
            "import time, pathlib\n"
            f"p = pathlib.Path(r'{out_file}')\n"
            "for i in range(4):\n"
            "    with open(p, 'ab') as f:\n"
            "        f.write(b'x' * 4096)\n"
            "        f.flush()\n"
            "    print(f'Progress: {(i+1)*25}%', flush=True)\n"
            "    time.sleep(0.5)\n"
        )
        lines = []
        telemetry_events = []
        res = self.config.run_cmd(
            [sys.executable, "-c", script],
            stall_timeout=1.1,
            watched_paths=[out_file],
            line_callback=lambda l: lines.append(l),
            telemetry_callback=lambda info: telemetry_events.append(info),
        )
        self.assertEqual(res.returncode, 0)
        self.assertTrue(any("Progress: 100%" in l for l in lines))
        self.assertGreaterEqual(len(telemetry_events), 1)

    def test_mkvextract_progress_parser(self):
        """Verifies SubtitleManager.parse_mkvextract_progress extracts percentage from mkvextract stdout."""
        self.assertEqual(SubtitleManager.parse_mkvextract_progress("Progress: 0%"), 0)
        self.assertEqual(SubtitleManager.parse_mkvextract_progress("Progress: 47%"), 47)
        self.assertEqual(SubtitleManager.parse_mkvextract_progress("Progress: 100%"), 100)
        self.assertIsNone(SubtitleManager.parse_mkvextract_progress("Extracting track 2 with the CodecID 'S_VOBSUB'"))

    def test_failed_subtitle_track_blacklisting_in_extract_full_suite(self):
        """Verifies that a subtitle track ID that fails once is never retried for other roles on the same file."""
        sub_mgr = SubtitleManager(self.config)
        probe = MediaProbeResult(
            path=self.root / "movie.mkv",
            filename="movie.mkv",
            size_bytes=1024 * 1024,
            duration_seconds=3600.0,
            subtitle_tracks=[
                TrackInfo(id=2, type="subtitles", codec="S_HDMV/PGS", language="eng"),
            ],
        )
        extract_calls = []

        def fake_extract(mkv_path, track, output_srt, progress_callback=None, current_pct=25.0):
            extract_calls.append(track.id)
            return False

        sub_mgr.extract_track_to_srt = fake_extract
        # Track #2 gets assigned to Master.srt, Regular.srt, and SDH.srt when it's the only track.
        # If it fails on Master.srt (or was already in skip_track_ids), it must not be retried 2 more times!
        written = sub_mgr.extract_full_suite(
            self.root / "movie.mkv",
            probe,
            self.config.staging_dir,
            skip_track_ids=set(),
        )
        self.assertEqual(written, [])
        self.assertEqual(len(extract_calls), 1, "Failed track #2 should only be attempted once, not 3 times!")
        self.assertIn(2, sub_mgr.last_failed_track_ids)

        # Now test when Step 2 already blacklisted track #2 via skip_track_ids={2}
        extract_calls.clear()
        written_2 = sub_mgr.extract_full_suite(
            self.root / "movie.mkv",
            probe,
            self.config.staging_dir,
            skip_track_ids={2},
        )
        self.assertEqual(written_2, [])
        self.assertEqual(len(extract_calls), 0, "Track #2 in skip_track_ids must not be re-extracted in Step 4!")

    def test_python313_faster_whisper_metadata_errors_immunity(self):
        """Verifies LocalASREngine loads 16kHz mono PCM WAV into float32 ndarray and survives metadata_errors
        TypeError.
        """
        wav_path = self.config.scratch_dir / "test_16k.wav"
        sample_rate = 16000
        samples = (np.sin(np.linspace(0, 2 * np.pi * 440, sample_rate)) * 16384).astype(np.int16)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(samples.tobytes())

        arr = LocalASREngine._load_wav_to_float32_ndarray(wav_path)
        self.assertIsNotNone(arr)
        self.assertEqual(arr.dtype, np.float32)
        self.assertEqual(len(arr), sample_rate)

        engine = LocalASREngine(self.config)
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.start = 0.0
        mock_seg.end = 1.5
        mock_seg.text = "Hello Coraline"

        # Simulate faster-whisper raising TypeError when given a string path, but succeeding when given ndarray
        def transcribe_side_effect(audio_input, **kwargs):
            if isinstance(audio_input, str):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
            return [mock_seg], MagicMock(duration=1.5)

        mock_model.transcribe.side_effect = transcribe_side_effect
        engine._model = mock_model

        segs = engine.transcribe_audio(wav_path)
        self.assertEqual(segs, [(0, 1500, "Hello Coraline")])
        self.assertEqual(mock_model.transcribe.call_count, 2)

    def test_confidence_breakdown_and_configurable_threshold(self):
        """Verifies ConfidenceBreakdown generation, summary_str(), JSON round-trip, and thresholds."""
        self.config.set_confidence_threshold(0.85, persist=True)
        self.assertAlmostEqual(self.config.confidence_threshold, 0.85)
        reloaded = RedroomConfig.load(self.config.config_file)
        self.assertAlmostEqual(reloaded.confidence_threshold, 0.85)

        matcher = ProgressiveMatcher(self.config)
        self.assertAlmostEqual(matcher.threshold, 0.85)

        probe = MediaProbeResult(
            path=self.root / "Coraline (2009).mkv",
            filename="Coraline (2009).mkv",
            size_bytes=1024 * 1024,
            duration_seconds=100 * 60.0,
        )
        candidates = [
            {
                "id": 14836,
                "title": "Coraline",
                "release_date": "2009-02-06",
                "runtime": 100,
                "overview": "Coraline Jones discovers a secret door to an Other World with button eyes.",
            }
        ]
        res = matcher.match_movie(
            probe=probe,
            dialogue_samples={
                "opening": "Coraline Jones discovers a secret door",
                "middle": "button eyes",
                "climax": "",
                "all": "",
            },
            candidate_movies=candidates,
            clean_title_hint="Coraline",
        )
        self.assertIsNotNone(res.confidence_breakdown)
        self.assertGreaterEqual(res.confidence, 0.85)
        self.assertTrue(res.is_verified)
        summary = res.confidence_breakdown.summary_str()
        self.assertIn("Title:", summary)
        self.assertIn("Run:", summary)

        # Raise threshold to 99% -> when dialogue is empty and runtime is off by 15 min, should require escalation
        self.config.set_confidence_threshold(0.99, persist=False)
        probe_short = MediaProbeResult(
            path=self.root / "Coraline (2009).mkv",
            filename="Coraline (2009).mkv",
            size_bytes=1024 * 1024,
            duration_seconds=85 * 60.0,
        )
        res_strict = matcher.match_movie(
            probe=probe_short,
            dialogue_samples={"opening": "", "middle": "", "climax": "", "all": ""},
            candidate_movies=candidates,
            clean_title_hint="Coraline",
        )
        self.assertFalse(res_strict.is_verified)
        self.assertTrue(res_strict.requires_escalation)
        self.assertIn("ESCALATE", res_strict.confidence_breakdown.verdict)

        # Verify StagedItem serialization preserves confidence_breakdown
        staged = StagedItem(
            source_path=probe.path,
            staged_dir=self.config.staging_dir / "Movies" / "Coraline (2009) [work-123456]",
            staged_mkv=self.config.staging_dir / "Movies" / "Coraline (2009) [work-123456]" / "Coraline.mkv",
            match_result=res,
            working_uid="123456",
        )
        dumped = json.loads(json.dumps(staged.to_dict()))
        restored = StagedItem.from_dict(dumped)
        self.assertIsNotNone(restored.match_result.confidence_breakdown)
        self.assertEqual(restored.match_result.confidence_breakdown.summary_str(), summary)

    def test_automatic_cleanup_preserves_valid_staged_items_and_purges_orphans(self):
        """Verifies clean_scratch_and_orphans deletes scratch leftovers and unindexed [work-*] dirs while preserving
        valid staged items.
        """
        # Create leftover scratch files
        stale_wav = self.config.scratch_dir / "temp_asr_1_0.wav"
        stale_sup = self.config.scratch_dir / "temp_sub_2.sup"
        stale_wav.write_bytes(b"RIFF0000")
        stale_sup.write_bytes(b"")

        # Create orphaned work dir (no .staged_meta.json)
        orphan_dir = self.config.staging_dir / "Movies" / "Coraline (2009) [work-dead00]"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / "Coraline.mkv").write_bytes(b"fake_mkv_bytes")

        # Create valid staged work dir (with .staged_meta.json)
        valid_dir = self.config.staging_dir / "Movies" / "Good Movie (2020) [work-beef99]"
        valid_dir.mkdir(parents=True, exist_ok=True)
        (valid_dir / ".staged_meta.json").write_text("{}", encoding="utf-8")
        (valid_dir / "Good Movie.mkv").write_bytes(b"valid_mkv")

        stats = clean_scratch_and_orphans(
            self.config.scratch_dir,
            self.config.staging_dir,
            max_age_hours=0.0,
            dry_run=False,
        )
        self.assertEqual(stats["scratch_files_removed"], 2)
        self.assertEqual(stats["orphan_dirs_removed"], 1)
        self.assertFalse(stale_wav.exists())
        self.assertFalse(stale_sup.exists())
        self.assertFalse(orphan_dir.exists())
        self.assertTrue(valid_dir.exists())
        self.assertTrue((valid_dir / ".staged_meta.json").exists())

    def test_terminal_status_tracker(self):
        """Verifies TerminalStatus updates in-place via carriage return and clears safely."""
        import io

        from redroom.core.terminal import TerminalStatus

        fake_stdout = io.StringIO()
        fake_stdout.isatty = lambda: True

        with patch("sys.stdout", fake_stdout):
            TerminalStatus.update("Progress 50%")
            out1 = fake_stdout.getvalue()
            self.assertIn("\rProgress 50%", out1)

            TerminalStatus.clear()
            out2 = fake_stdout.getvalue()
            self.assertTrue(out2.endswith("\r"))

            TerminalStatus.update("Progress 100%")
            TerminalStatus.finish()
            out3 = fake_stdout.getvalue()
            self.assertTrue(out3.endswith("\n"))

    def test_verify_sdh_compliance(self):
        """Verifies verify_sdh_compliance enforces SDH cues, >=100 event count on full-length media, and duration
        bounds.
        """
        mgr = SubtitleManager(self.config)
        sdh_srt = self.root / "sdh.srt"
        non_sdh_srt = self.root / "non_sdh.srt"
        truncated_sdh_srt = self.root / "truncated_sdh.srt"
        out_of_bounds_srt = self.root / "out_of_bounds_sdh.srt"

        # 1. Valid SDH subtitle (115 events across 00:00:35 .. 01:07:05 on 4200s movie)
        sdh_blocks = []
        for i in range(1, 116):
            start_s = i * 35
            end_s = start_s + 3
            sh, rem_s = divmod(start_s, 3600)
            sm, ss = divmod(rem_s, 60)
            eh, erem_s = divmod(end_s, 3600)
            em, es = divmod(erem_s, 60)
            cue = "[dramatic music playing!]" if i == 5 else ("(DOOR SLAMS)" if i == 10 else f"Line {i}")
            sdh_blocks.append(f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\n{cue}")
        sdh_srt.write_text("\n\n".join(sdh_blocks), encoding="utf-8")

        # 2. Plain dialogue subtitle (115 events, no SDH markers)
        plain_blocks = []
        for i in range(1, 116):
            start_s = i * 35
            end_s = start_s + 3
            sh, rem_s = divmod(start_s, 3600)
            sm, ss = divmod(rem_s, 60)
            eh, erem_s = divmod(end_s, 3600)
            em, es = divmod(erem_s, 60)
            plain_blocks.append(
                f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\nHello, how are you today?"
            )
        non_sdh_srt.write_text("\n\n".join(plain_blocks), encoding="utf-8")

        # 3. Truncated OCR output (only 15 events on a 70-minute movie) -> must FAIL Master.srt verification
        truncated_sdh_srt.write_text("\n\n".join(sdh_blocks[:15]), encoding="utf-8")

        # 4. Mismatched timestamps (115 events starting after 02:30:00 on a 70-minute movie) -> must FAIL
        oob_blocks = []
        for i in range(1, 116):
            start_s = 9000 + i * 20
            end_s = start_s + 3
            sh, rem_s = divmod(start_s, 3600)
            sm, ss = divmod(rem_s, 60)
            eh, erem_s = divmod(end_s, 3600)
            em, es = divmod(erem_s, 60)
            oob_blocks.append(
                f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\n[sighs] Late line {i}"
            )
        out_of_bounds_srt.write_text("\n\n".join(oob_blocks), encoding="utf-8")

        self.assertTrue(mgr.verify_sdh_compliance(sdh_srt, duration_seconds=4200))
        self.assertFalse(mgr.verify_sdh_compliance(non_sdh_srt, duration_seconds=4200))
        self.assertFalse(mgr.verify_sdh_compliance(truncated_sdh_srt, duration_seconds=4200))
        self.assertFalse(mgr.verify_sdh_compliance(out_of_bounds_srt, duration_seconds=4200))

    def test_generate_regular_from_sdh_preserves_speaker_labels(self):
        """Verifies generate_regular_from_sdh strips [music]/(sighs)/(DOOR SLAMS), drops orphaned speakers, and keeps
        spoken parentheticals.
        """
        mgr = SubtitleManager(self.config)
        src_srt = self.root / "master_in.srt"
        reg_srt = self.root / "regular_out.srt"

        content = (
            "1\n00:00:01,000 --> 00:00:03,000\n[suspenseful music]\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nSARAH: (whispering) Did you hear that?\n\n"
            "3\n00:00:07,000 --> 00:00:09,000\nJOHN: I told him (and his brother) it was the wind. [door creaks!]\n\n"
            "4\n00:00:10,000 --> 00:00:12,000\n♪ [jazz playing] ♪\n\n"
            "5\n00:00:13,000 --> 00:00:15,000\nSARAH: [sighs]\n\n"
            "6\n00:00:16,000 --> 00:00:18,000\n(DOOR SLAMS) Watch out!\n"
        )
        src_srt.write_text(content, encoding="utf-8")

        ok = mgr.generate_regular_from_sdh(src_srt, reg_srt)
        self.assertTrue(ok)
        self.assertTrue(reg_srt.exists())
        reg_text = reg_srt.read_text(encoding="utf-8")

        self.assertNotIn("[suspenseful music]", reg_text)
        self.assertNotIn("(whispering)", reg_text)
        self.assertNotIn("[door creaks!]", reg_text)
        self.assertNotIn("jazz playing", reg_text)
        self.assertNotIn("(DOOR SLAMS)", reg_text)
        # Orphaned "SARAH:" from block 5 must NOT survive without dialogue
        self.assertNotRegex(reg_text, r"(?m)^SARAH:\s*$")
        # Speaker tags AND lowercase spoken parentheticals MUST be preserved
        self.assertIn("SARAH: Did you hear that?", reg_text)
        self.assertIn("JOHN: I told him (and his brother) it was the wind.", reg_text)
        self.assertIn("Watch out!", reg_text)

    def test_classify_subtitle_tracks_specification(self):
        """Verifies subtitle track classification respects on-disc bitmap vs non-disc Auto.srt and all 8 roles."""
        mgr = SubtitleManager(self.config)

        tracks = [
            TrackInfo(
                id=0,
                type="subtitles",
                codec="HDMV PGS",
                language="en",
                track_name="English (SDH)",
                is_hearing_impaired=True,
            ),
            TrackInfo(id=1, type="subtitles", codec="HDMV PGS", language="en", track_name="English"),
            TrackInfo(id=2, type="subtitles", codec="SubRip/SRT", language="en", track_name="Web English"),
            TrackInfo(id=3, type="subtitles", codec="HDMV PGS", language="en", track_name="Signs and Translation"),
            TrackInfo(
                id=4, type="subtitles", codec="HDMV PGS", language="en", track_name="Forced Dialogue", is_forced=True
            ),
            TrackInfo(
                id=5,
                type="subtitles",
                codec="HDMV PGS",
                language="en",
                track_name="Director's Commentary",
                is_commentary=True,
            ),
            TrackInfo(id=6, type="subtitles", codec="HDMV PGS", language="ja", track_name="Japanese"),
            TrackInfo(id=7, type="subtitles", codec="HDMV PGS", language="fr", track_name="French"),
        ]

        role_map = mgr.classify_subtitle_tracks(tracks, primary_audio_lang="ja")

        self.assertIn("Master.srt", role_map)
        self.assertEqual(role_map["Master.srt"].id, 0)  # On-disc SDH

        self.assertIn("Regular.srt", role_map)
        self.assertEqual(role_map["Regular.srt"].id, 1)  # On-disc non-SDH

        self.assertIn("Auto.srt", role_map)
        self.assertEqual(role_map["Auto.srt"].id, 2)  # Non-disc SubRip/SRT

        self.assertIn("Translation.srt", role_map)
        self.assertEqual(role_map["Translation.srt"].id, 3)

        self.assertIn("Forced.srt", role_map)
        self.assertEqual(role_map["Forced.srt"].id, 4)

        self.assertIn("Commentary.srt", role_map)
        self.assertEqual(role_map["Commentary.srt"].id, 5)

        self.assertIn("JPN.srt", role_map)
        self.assertEqual(role_map["JPN.srt"].id, 6)

        self.assertIn("Extra.srt", role_map)
        self.assertEqual(role_map["Extra.srt"].id, 7)

    def test_scan_button_decoupled_from_progress(self):
        """Verifies RedroomApp._update_progress does not mutate the scan button text."""
        from redroom.ui.gui import RedroomApp

        app = RedroomApp(config=self.config)
        try:
            app.scan_btn.configure(text="Processing...")
            app._update_progress("Extracting PGS stream #2 (15%) | 42.1 MB/s", 50.0)
            # Scan button text must remain static "Processing..."
            self.assertEqual(app.scan_btn.cget("text"), "Processing...")
            # Progress label should reflect the telemetry
            self.assertIn("Extracting PGS stream #2", app.progress_label.cget("text"))
        finally:
            app.destroy()

    def test_non_disc_embedded_subrip_only_stays_auto_srt_in_pipeline(self):
        """Verifies an MKV containing ONLY embedded SubRip/SRT (even with SDH tags) stays strictly Auto.srt without
        Master.srt.
        """
        pipeline = MediaPipeline(self.config)
        fake_mkv = self.config.source_dir / "Coraline (2009).mkv"
        fake_mkv.write_bytes(b"fake mkv data")

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=2048,
            duration_seconds=6000.0,
            audio_tracks=[TrackInfo(id=1, type="audio", codec="AC3", language="eng")],
            subtitle_tracks=[
                TrackInfo(
                    id=2,
                    type="subtitles",
                    codec="SubRip/SRT",
                    language="eng",
                    track_name="English SDH",
                    is_hearing_impaired=True,
                )
            ],
        )

        srt_lines = []
        for idx_b in range(1, 120):
            s_sec = idx_b * 40
            e_sec = s_sec + 3
            sh, sr = divmod(s_sec, 3600)
            sm, ss = divmod(sr, 60)
            eh, er = divmod(e_sec, 3600)
            em, es = divmod(er, 60)
            body = "[eerie music] Coraline discovers a secret door" if idx_b == 5 else f"Button eyes line {idx_b}"
            srt_lines.append(f"{idx_b}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\n{body}")
        sample_srt = "\n\n".join(srt_lines) + "\n"

        extract_count = {"calls": 0}

        def fake_extract(mkv_p, trk, out_srt, **kwargs):
            extract_count["calls"] += 1
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_text(sample_srt, encoding="utf-8")
            return True

        movies = [
            {
                "id": 14836,
                "title": "Coraline",
                "release_date": "2009-02-06",
                "runtime": 100,
                "overview": "Coraline discovers a secret door to an alternate world with button eyes.",
            }
        ]

        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.sub_mgr, "extract_track_to_srt", side_effect=fake_extract),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(pipeline.tmdb, "search_movie", return_value=movies),
        ):
            item = pipeline.process_file(fake_mkv, auto_escalate=False)

        self.assertIsNotNone(item)
        self.assertEqual(extract_count["calls"], 1, "Track #2 must be extracted once in Step 2 and reused in Step 7!")
        self.assertEqual(item.subtitles_generated, ["Auto.srt"])
        self.assertTrue((item.staged_dir / "Auto.srt").exists())
        self.assertFalse((item.staged_dir / "Master.srt").exists())
        self.assertFalse((item.staged_dir / "Regular.srt").exists())

    def test_on_disc_non_sdh_pgs_single_extraction_and_regular_reclassification(self):
        """Verifies a non-SDH on-disc PGS rip is OCR'd ONCE (no double OCR), leaves Master.srt absent, and reports
        ['Regular.srt'].
        """
        pipeline = MediaPipeline(self.config)
        fake_mkv = self.config.source_dir / "Alien (1979).mkv"
        fake_mkv.write_bytes(b"fake bluray mkv")

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=4096,
            duration_seconds=7000.0,
            audio_tracks=[TrackInfo(id=1, type="audio", codec="DTS-HD MA", language="eng")],
            subtitle_tracks=[
                TrackInfo(id=4, type="subtitles", codec="S_HDMV/PGS", language="eng", track_name="English")
            ],
        )

        # 120 plain dialogue lines (zero SDH cues)
        plain_lines = []
        for idx_b in range(1, 121):
            s_sec = idx_b * 45
            e_sec = s_sec + 3
            sh, sr = divmod(s_sec, 3600)
            sm, ss = divmod(sr, 60)
            eh, er = divmod(e_sec, 3600)
            em, es = divmod(er, 60)
            body = "Nostromo crew encounters an extraterrestrial organism" if idx_b == 4 else f"Spoken dialogue {idx_b}"
            plain_lines.append(f"{idx_b}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},000\n{body}")
        plain_srt = "\n\n".join(plain_lines) + "\n"

        ocr_calls = {"count": 0}

        def fake_ocr_extract(mkv_p, trk, out_srt, **kwargs):
            ocr_calls["count"] += 1
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_text(plain_srt, encoding="utf-8")
            return True

        movies = [
            {
                "id": 348,
                "title": "Alien",
                "release_date": "1979-05-25",
                "runtime": 117,
                "overview": "The commercial vessel Nostromo crew encounters a deadly extraterrestrial organism.",
            }
        ]

        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.sub_mgr, "extract_track_to_srt", side_effect=fake_ocr_extract),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(pipeline.tmdb, "search_movie", return_value=movies),
        ):
            item = pipeline.process_file(fake_mkv, auto_escalate=False)

        self.assertIsNotNone(item)
        self.assertEqual(
            ocr_calls["count"], 1, "PGS track #4 must NOT be OCR'd twice when reclassified to Regular.srt!"
        )
        self.assertEqual(item.subtitles_generated, ["Regular.srt"])
        self.assertTrue((item.staged_dir / "Regular.srt").exists())
        self.assertFalse((item.staged_dir / "Master.srt").exists())

    def test_untitled_dual_pgs_regular_then_sdh_promotes_second_track_to_master(self):
        """Verifies MakeMKV discs with two untitled English PGS tracks (Track 0 = Regular, Track 1 = SDH) populate both
        Regular.srt and Master.srt.
        """
        mgr = SubtitleManager(self.config)
        dest_dir = self.root / "dual_untitled_pgs"
        probe = MediaProbeResult(
            path=self.root / "disc.mkv",
            filename="disc.mkv",
            size_bytes=4096,
            duration_seconds=3600.0,
            audio_tracks=[TrackInfo(id=1, type="audio", codec="AC3", language="eng")],
            subtitle_tracks=[
                TrackInfo(id=2, type="subtitles", codec="S_HDMV/PGS", language="eng", track_name=""),
                TrackInfo(id=3, type="subtitles", codec="S_HDMV/PGS", language="eng", track_name=""),
            ],
        )

        def _make_srt(with_sdh: bool) -> str:
            blocks = []
            for i in range(1, 110):
                s_sec = i * 25
                e_sec = s_sec + 2
                sm, ss = divmod(s_sec, 60)
                em, es = divmod(e_sec, 60)
                txt = "[door creaks] RIPLEY: Who is there?" if (with_sdh and i == 5) else f"Spoken line {i}"
                blocks.append(f"{i}\n00:{sm:02d}:{ss:02d},000 --> 00:{em:02d}:{es:02d},000\n{txt}")
            return "\n\n".join(blocks) + "\n"

        def fake_extract(mkv_p, trk, out_srt, **kwargs):
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_text(_make_srt(with_sdh=(trk.id == 3)), encoding="utf-8")
            return True

        with patch.object(mgr, "extract_track_to_srt", side_effect=fake_extract):
            roles = mgr.extract_full_suite(probe.path, probe, dest_dir)

        self.assertIn("Master.srt", roles)
        self.assertIn("Regular.srt", roles)
        self.assertTrue((dest_dir / "Master.srt").exists())
        self.assertTrue((dest_dir / "Regular.srt").exists())
        self.assertIn("[door creaks]", (dest_dir / "Master.srt").read_text(encoding="utf-8"))
        self.assertNotIn("[door creaks]", (dest_dir / "Regular.srt").read_text(encoding="utf-8"))

    def test_foreign_audio_anime_plain_english_pgs_classifies_as_translation(self):
        """Verifies plain non-SDH English disc tracks on Japanese anime rips become Translation.srt."""
        mgr = SubtitleManager(self.config)
        # Single plain English PGS track on Japanese-audio anime
        sub_only = [TrackInfo(id=2, type="subtitles", codec="HDMV PGS", language="eng", track_name="English")]
        roles_single = mgr.classify_subtitle_tracks(sub_only, primary_audio_lang="jpn")
        self.assertEqual(roles_single["Translation.srt"].id, 2)
        self.assertNotIn("Master.srt", roles_single)

        # Dual-audio anime disc: Track 2 = English SDH (dub captions), Track 3 = English (pre-dubbed translation)
        dual_anime = [
            TrackInfo(
                id=2,
                type="subtitles",
                codec="HDMV PGS",
                language="eng",
                track_name="English SDH",
                is_hearing_impaired=True,
            ),
            TrackInfo(id=3, type="subtitles", codec="HDMV PGS", language="eng", track_name="English"),
        ]
        roles_dual = mgr.classify_subtitle_tracks(dual_anime, primary_audio_lang="jpn")
        self.assertEqual(roles_dual["Master.srt"].id, 2)
        self.assertEqual(roles_dual["Translation.srt"].id, 3)

    def test_splitter_preserves_subtitle_provenance_without_auto_master_crosscopy(self):
        """Verifies LosslessSplitter.split_compilation slices existing roles without cross-copying Auto.srt <->
        Master.srt.
        """
        from redroom.core.splitter import LosslessSplitter

        splitter = LosslessSplitter(self.config)
        fake_mkv = self.root / "comp_auto.mkv"
        fake_mkv.write_bytes(b"fake mkv")
        subs_src = self.root / "subs_src"
        subs_src.mkdir(parents=True, exist_ok=True)
        (subs_src / "Auto.srt").write_text(
            "1\n00:01:00,000 --> 00:01:05,000\nPart one auto line\n\n"
            "2\n00:25:00,000 --> 00:25:05,000\nPart two auto line\n",
            encoding="utf-8",
        )
        probe = MediaProbeResult(path=fake_mkv, filename=fake_mkv.name, size_bytes=100, duration_seconds=2700.0)
        targets = [
            {"rel_dir": "TV Shows\\Show\\Season 01\\S01E01", "stem": "Show - S01E01", "start_ms": 0, "end_ms": 1350000},
            {
                "rel_dir": "TV Shows\\Show\\Season 01\\S01E02",
                "stem": "Show - S01E02",
                "start_ms": 1350000,
                "end_ms": 2700000,
            },
        ]

        def fake_split_ts(mkv_path, time_ranges, output_dir, output_prefix="seg", **kwargs):
            p1 = output_dir / "seg1.mkv"
            p2 = output_dir / "seg2.mkv"
            p1.write_bytes(b"1")
            p2.write_bytes(b"2")
            return [(p1, 0, 1350000), (p2, 1350000, 2700000)]

        with patch.object(splitter, "split_by_timestamps", side_effect=fake_split_ts):
            staged_mkvs = splitter.split_compilation(
                mkv_path=fake_mkv,
                probe=probe,
                segment_targets=targets,
                staging_root=self.config.staging_dir,
                source_subs_dir=subs_src,
                segment_time_ranges=[(0, 1350000), (1350000, 2700000)],
            )

        self.assertEqual(len(staged_mkvs), 2)
        for seg_mkv in staged_mkvs:
            self.assertTrue((seg_mkv.parent / "Auto.srt").exists())
            self.assertFalse((seg_mkv.parent / "Master.srt").exists(), "Auto.srt must NEVER be copied to Master.srt!")

    def test_gui_subtitle_badge_and_watcher_progress_wiring(self):
        """Verifies GUI Subtitle Suite column badge formatting for non-Master suites and MediaWatcher progress_callback
        wiring.
        """
        from redroom.core.watcher import MediaWatcher
        from redroom.ui.gui import format_subtitle_suite_badge

        self.assertEqual(format_subtitle_suite_badge([]), "None")
        self.assertEqual(format_subtitle_suite_badge(["Regular.srt"]), "Regular")
        self.assertEqual(format_subtitle_suite_badge(["Auto.srt"]), "Auto")
        self.assertEqual(format_subtitle_suite_badge(["Master.srt", "Regular.srt"]), "Master, Regular")
        self.assertEqual(
            format_subtitle_suite_badge(["Master.srt", "Regular.srt", "Forced.srt", "Commentary.srt"]),
            "Master, Regular +2",
        )

        cb_events = []
        watcher = MediaWatcher(
            config=self.config,
            progress_callback=lambda msg, pct: cb_events.append((msg, pct)),
        )
        try:
            self.assertIsNotNone(watcher.handler.progress_callback)
            watcher.handler.progress_callback("Debouncing test.mkv", 50.0)
            self.assertEqual(cb_events, [("Debouncing test.mkv", 50.0)])
        finally:
            watcher.handler.stop()


if __name__ == "__main__":
    unittest.main()
