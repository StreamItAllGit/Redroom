"""Unit tests for v1.6.1: MKVExtract v103 Syntax Fix, Google Lens Composite Sheet OCR, Tesseract Fallback & Live
Telemetry.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from redroom.core.asr import LocalASREngine
from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.core.splitter import LosslessSplitter
from redroom.core.subtitles import SubtitleManager


class TestLiveProgressAndSubtitles(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = RedroomConfig()
        self.config.scratch_dir = self.root / "scratch"
        self.config.staging_dir = self.root / ".staging"
        self.config.processed_dir = self.root / "Processed"
        self.config.source_dir = self.root / "Rips"
        for d in (self.config.scratch_dir, self.config.staging_dir, self.config.processed_dir, self.config.source_dir):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_run_cmd_heartbeat_callback_fires(self):
        """Verifies RedroomConfig.run_cmd invokes heartbeat_callback with elapsed seconds while process runs."""
        ticks = []
        cmd = [sys.executable, "-c", "import time; time.sleep(0.35)"]
        res = self.config.run_cmd(
            cmd, heartbeat_callback=lambda el: ticks.append(el), heartbeat_interval=0.1, capture_output=True, text=True
        )
        self.assertEqual(res.returncode, 0)
        self.assertGreaterEqual(len(ticks), 2, f"Expected >=2 heartbeat ticks, got {ticks}")
        self.assertTrue(all(t > 0 for t in ticks))

    def test_mkvextract_argument_order_all_codecs(self):
        """Verifies mkvextract passes <mkv_path> BEFORE 'tracks' across SubRip, ASS, VobSub, and PGS."""
        mgr = SubtitleManager(self.config)
        fake_mkv = self.root / "Coraline (2009).mkv"
        fake_mkv.write_bytes(b"fake mkv")

        codecs_to_test = [
            ("subrip", "S_TEXT/UTF8"),
            ("ass", "S_TEXT/ASS"),
            ("vobsub", "S_VOBSUB"),
            ("hdmv_pgs_subtitle", "S_HDMV/PGS"),
        ]

        for idx, (codec_name, codec_id) in enumerate(codecs_to_test):
            trk = TrackInfo(id=idx + 2, type="subtitles", codec=codec_name, language="eng", track_name="English")
            out_srt = self.root / f"out_{idx}.srt"
            captured_cmds = []

            def _fake_run_cmd(cmd, _captured=captured_cmds, _cid=codec_id, **kwargs):
                _captured.append(list(cmd))
                # Create expected extracted output so the method proceeds cleanly
                if str(cmd[0]).endswith("mkvextract.exe") or "mkvextract" in str(cmd[0]):
                    target_arg = cmd[3]
                    extracted_path = Path(target_arg.split(":", 1)[1])
                    extracted_path.parent.mkdir(parents=True, exist_ok=True)
                    extracted_path.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello world\n\n", encoding="utf-8")
                    if _cid == "S_VOBSUB":
                        extracted_path.with_suffix(".idx").write_text("# VobSub index", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with (
                patch.object(self.config, "run_cmd", side_effect=_fake_run_cmd),
                patch.object(
                    mgr,
                    "_ocr_bitmap",
                    side_effect=lambda b_path, s_path, **kw: (
                        s_path.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello\n\n", encoding="utf-8") or True
                    ),
                ),
                patch.object(
                    mgr,
                    "_convert_styled_text_to_srt",
                    side_effect=lambda r_path, s_path, **kw: (
                        s_path.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello\n\n", encoding="utf-8") or True
                    ),
                ),
            ):
                ok = mgr.extract_track_to_srt(fake_mkv, trk, out_srt)
                self.assertTrue(ok, f"Failed for codec {codec_name}")
                self.assertTrue(captured_cmds, f"No command executed for {codec_name}")
                mkvextract_cmd = captured_cmds[0]
                self.assertEqual(
                    mkvextract_cmd[1], str(fake_mkv), f"mkvextract arg[1] must be <mkv_path>, got {mkvextract_cmd}"
                )
                self.assertEqual(
                    mkvextract_cmd[2], "tracks", f"mkvextract arg[2] must be 'tracks', got {mkvextract_cmd}"
                )

    def test_google_lens_coord_mapping_and_punctuation_cleanup(self):
        """Verifies _map_lens_coords_to_bands and _clean_ocr_punctuation accurately reconstruct multi-line SRT."""
        mgr = SubtitleManager(self.config)
        bands = [
            {"index": 1, "start_ms": 1000, "end_ms": 3500, "y_min": 0.0, "y_max": 0.40},
            {"index": 2, "start_ms": 4000, "end_ms": 6500, "y_min": 0.48, "y_max": 0.88},
        ]
        # Simulate Google Lens word boxes across 2 bands (Band 1 has 2 lines; Band 2 has 1 line)
        word_entries = [
            {"Hello": {"center_x": 0.30, "center_y": 0.10, "width": 0.10, "height": 0.05}},
            {"Coraline": {"center_x": 0.45, "center_y": 0.10, "width": 0.14, "height": 0.05}},
            {",": {"center_x": 0.53, "center_y": 0.10, "width": 0.02, "height": 0.05}},
            {"I": {"center_x": 0.35, "center_y": 0.25, "width": 0.03, "height": 0.05}},
            {"'m": {"center_x": 0.40, "center_y": 0.25, "width": 0.05, "height": 0.05}},
            {"home": {"center_x": 0.50, "center_y": 0.25, "width": 0.10, "height": 0.05}},
            {"!": {"center_x": 0.56, "center_y": 0.25, "width": 0.02, "height": 0.05}},
            # Band 2 (center_y = 0.60)
            {"Wait": {"center_x": 0.40, "center_y": 0.60, "width": 0.10, "height": 0.05}},
            {"for": {"center_x": 0.52, "center_y": 0.60, "width": 0.08, "height": 0.05}},
            {"me": {"center_x": 0.62, "center_y": 0.60, "width": 0.08, "height": 0.05}},
            {".": {"center_x": 0.67, "center_y": 0.60, "width": 0.02, "height": 0.05}},
        ]

        mapped = mgr._map_lens_coords_to_bands(word_entries, bands)
        self.assertEqual(len(mapped), 2)
        self.assertEqual(mapped[0][0], 1000)
        self.assertEqual(mapped[0][2], "Hello Coraline,\nI'm home!")
        self.assertEqual(mapped[1][0], 4000)
        self.assertEqual(mapped[1][2], "Wait for me.")

    def test_ocr_bitmap_falls_back_to_tesseract_when_lens_fails(self):
        """Verifies _ocr_bitmap falls back to Subtitle Edit Tesseract ('srt', '/ocrengine:tesseract', '/overwrite')
        when Lens returns False.
        """
        mgr = SubtitleManager(self.config)
        fake_sup = self.root / "test_track.sup"
        fake_sup.write_bytes(b"fake sup")
        out_srt = self.root / "final_master.srt"
        captured_se_cmd = []

        def _fake_run_cmd(cmd, **kwargs):
            captured_se_cmd.append(list(cmd))
            # SubtitleEdit writes <bitmap_stem>.srt in outputfolder
            gen_srt = fake_sup.parent / f"{fake_sup.stem}.srt"
            gen_srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nFallback Tesseract Line\n\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with (
            patch.object(mgr, "_ocr_with_google_lens", return_value=False),
            patch("redroom.core.subtitles.Path.exists", return_value=True),
            patch.object(self.config, "run_cmd", side_effect=_fake_run_cmd),
        ):
            ok = mgr._ocr_bitmap(fake_sup, out_srt)
            self.assertTrue(ok)
            self.assertTrue(out_srt.exists())
            self.assertIn("Fallback Tesseract Line", out_srt.read_text(encoding="utf-8"))
            self.assertEqual(len(captured_se_cmd), 1)
            cmd = captured_se_cmd[0]
            self.assertIn("srt", cmd)
            self.assertIn("/ocrengine:tesseract", cmd)
            self.assertIn("/overwrite", cmd)

    def test_asr_transcribe_audio_emits_segment_duration_progress(self):
        """Verifies LocalASREngine.transcribe_audio emits segment-by-segment duration ratio telemetry."""
        asr = LocalASREngine(self.config)
        fake_wav = self.root / "sample.wav"
        fake_wav.write_bytes(b"RIFF....WAVE")

        fake_segments = [
            SimpleNamespace(start=0.0, end=30.0, text="Opening line one."),
            SimpleNamespace(start=30.0, end=90.0, text="Second segment line."),
            SimpleNamespace(start=90.0, end=120.0, text="Final line."),
        ]
        fake_info = SimpleNamespace(duration=120.0)
        fake_model = MagicMock()
        fake_model.transcribe.return_value = (iter(fake_segments), fake_info)

        asr._model = fake_model
        events = []
        with patch.object(asr, "_init_model"):
            text = asr.transcribe_audio(fake_wav, progress_callback=lambda msg, pct: events.append((msg, pct)))

        self.assertTrue(any("Opening line one." in seg[2] for seg in text))
        self.assertGreaterEqual(len(events), 3)
        self.assertTrue(any("ASR Transcribing:" in msg and "120s" in msg for msg, _ in events), f"Got events: {events}")

    def test_splitter_split_compilation_monotonic_progress_88_to_96(self):
        """Verifies LosslessSplitter.split_compilation scales progress monotonically within [88.0, 96.0]."""
        splitter = LosslessSplitter(self.config)
        fake_mkv = self.root / "comp.mkv"
        fake_mkv.write_bytes(b"fake mkv")
        probe = MediaProbeResult(path=fake_mkv, filename="comp.mkv", size_bytes=100, duration_seconds=2700.0)
        segment_targets = [
            {
                "rel_dir": "TV Shows\\Show (2000)\\Season 01\\Show - S01E01",
                "stem": "Show - S01E01",
                "start_ms": 0,
                "end_ms": 1350000,
                "ep_num": 1,
                "ep_name": "Ep1",
                "s_num": 1,
            },
            {
                "rel_dir": "TV Shows\\Show (2000)\\Season 01\\Show - S01E02",
                "stem": "Show - S01E02",
                "start_ms": 1350000,
                "end_ms": 2700000,
                "ep_num": 2,
                "ep_name": "Ep2",
                "s_num": 1,
            },
        ]

        def _fake_split_by_ts(mkv_path, time_ranges, output_dir, output_prefix, progress_callback=None):
            out = []
            for idx in range(len(time_ranges)):
                p = output_dir / f"{output_prefix}_part-{idx + 1:03d}.mkv"
                p.write_bytes(b"split part")
                out.append(p)
            if progress_callback:
                progress_callback("mkvmerge splitting compilation (1s elapsed)...", 50.0)
            return out

        pcts = []
        with patch.object(splitter, "split_by_timestamps", side_effect=_fake_split_by_ts):
            res = splitter.split_compilation(
                mkv_path=fake_mkv,
                probe=probe,
                segment_chapter_splits=None,
                segment_targets=segment_targets,
                staging_root=self.config.staging_dir,
                source_subs_dir=None,
                segment_time_ranges=[(0, 1350000), (1350000, 2700000)],
                progress_callback=lambda msg, pct: pcts.append(pct),
                base_pct=88.0,
                max_pct=96.0,
            )
        self.assertEqual(len(res), 2)
        self.assertTrue(pcts, "Expected progress percentages from split_compilation")
        self.assertTrue(all(88.0 <= p <= 96.0 for p in pcts), f"Percentages out of [88, 96] range: {pcts}")
        self.assertEqual(pcts, sorted(pcts), f"Percentages were not monotonic: {pcts}")

    def test_pipeline_cooperative_cancel_aborts_cleanly(self):
        """Verifies MediaPipeline.process_file aborts immediately when cancel_requested is True."""
        pipeline = MediaPipeline(self.config)
        fake_mkv = self.config.source_dir / "Test (2020).mkv"
        fake_mkv.write_bytes(b"fake mkv")
        pipeline.cancel_requested = True

        res = pipeline.process_file(fake_mkv)
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
