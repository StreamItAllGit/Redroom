"""Unit tests for subtitle classification, slicing, and root role naming."""

import tempfile
import unittest
from pathlib import Path

from redroom.core.prober import TrackInfo
from redroom.core.subtitles import SubtitleManager, ms_to_timestamp, timestamp_to_ms


class TestSubtitles(unittest.TestCase):
    def setUp(self):
        self.sub_mgr = SubtitleManager()

    def test_timestamp_conversions(self):
        # ms to string
        ts = ms_to_timestamp(65432)
        self.assertEqual(ts, "00:01:05,432")

        # string to ms
        ms = timestamp_to_ms("01:23:45,678")
        self.assertEqual(ms, (1 * 3600 + 23 * 60 + 45) * 1000 + 678)

        # dot format
        ms2 = timestamp_to_ms("00:02:10.500")
        self.assertEqual(ms2, (2 * 60 + 10) * 1000 + 500)

    def test_classify_subtitle_tracks(self):
        # On-disc optical bitmap tracks (HDMV PGS / VobSub)
        tracks = [
            TrackInfo(id=2, type="subtitles", codec="S_HDMV/PGS", language="eng", is_hearing_impaired=True),
            TrackInfo(id=3, type="subtitles", codec="S_HDMV/PGS", language="eng", is_forced=True),
            TrackInfo(id=4, type="subtitles", codec="S_HDMV/PGS", language="eng", track_name="Director's Commentary"),
            TrackInfo(id=5, type="subtitles", codec="S_HDMV/PGS", language="jpn"),
            TrackInfo(id=6, type="subtitles", codec="S_HDMV/PGS", language="eng"),
        ]
        role_map = self.sub_mgr.classify_subtitle_tracks(tracks)
        self.assertEqual(role_map["Master.srt"].id, 2)
        self.assertEqual(role_map["Forced.srt"].id, 3)
        self.assertEqual(role_map["Commentary.srt"].id, 4)
        self.assertEqual(role_map["JPN.srt"].id, 5)
        self.assertEqual(role_map["Regular.srt"].id, 6)

        # Non-disc text tracks (SubRip/SRT) strictly classify as Auto.srt even when no bitmap track exists
        text_only_tracks = [
            TrackInfo(id=1, type="subtitles", codec="subrip", language="eng", is_hearing_impaired=True),
        ]
        text_roles = self.sub_mgr.classify_subtitle_tracks(text_only_tracks)
        self.assertEqual(text_roles["Auto.srt"].id, 1)
        self.assertNotIn("Master.srt", text_roles)
        self.assertNotIn("Regular.srt", text_roles)

    def test_slice_srt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sample_srt = tmp_dir / "test_slice_sample.srt"
            output_srt = tmp_dir / "test_slice_output.srt"
            content = (
                "1\n00:00:10,000 --> 00:00:15,000\nLine 1\n\n"
                "2\n00:01:00,000 --> 00:01:05,000\nLine 2 (Split Segment)\n\n"
                "3\n00:02:00,000 --> 00:02:05,000\nLine 3\n"
            )
            sample_srt.parent.mkdir(parents=True, exist_ok=True)
            with open(sample_srt, "w", encoding="utf-8") as f:
                f.write(content)

            # Slice between 00:00:50 (50,000 ms) and 00:01:30 (90,000 ms)
            success = self.sub_mgr.slice_srt(sample_srt, 50_000, 90_000, output_srt)
            self.assertTrue(success)
            self.assertTrue(output_srt.exists())

            with open(output_srt, encoding="utf-8") as f:
                sliced = f.read()

            # Should only contain Line 2, offset by 50,000 ms -> 00:00:10,000 --> 00:00:15,000
            self.assertIn("Line 2 (Split Segment)", sliced)
            self.assertNotIn("Line 1", sliced)
            self.assertNotIn("Line 3", sliced)
            self.assertIn("00:00:10,000 --> 00:00:15,000", sliced)

    def test_deprecated_project_sidecars_returns_empty_and_writes_no_files(self):
        # Verify project_sidecars_for_mkv produces no *.en.sdh.auto.srt sidecars
        with tempfile.TemporaryDirectory() as tmp:
            test_dir = Path(tmp) / "test_sidecars_deprecate"
            test_dir.mkdir(parents=True, exist_ok=True)
            master_srt = test_dir / "Master.srt"
            master_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            dummy_mkv = test_dir / "MyMovie (2020).mkv"
            dummy_mkv.write_text("dummy", encoding="utf-8")

            result = self.sub_mgr.project_sidecars_for_mkv(dummy_mkv, test_dir)
            self.assertEqual(result, [])
            # Ensure no *.en.sdh.auto.srt was created
            auto_sdh = test_dir / "MyMovie (2020).en.sdh.auto.srt"
            self.assertFalse(auto_sdh.exists())


if __name__ == "__main__":
    unittest.main()
