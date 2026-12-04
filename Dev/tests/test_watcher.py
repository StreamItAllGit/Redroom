"""Unit tests for the watcher debouncing, MKV filtering, and lock verification logic."""

import tempfile
import unittest
from pathlib import Path

from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.watcher import RipDebounceHandler


class TestWatcher(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source_dir = self.root / "rips"
        self.staging_dir = self.source_dir / ".staging"
        self.source_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.config = RedroomConfig(
            source_dir=self.source_dir,
            staging_dir=self.staging_dir,
            scratch_dir=self.root / "scratch",
            log_dir=self.root / "logs",
        )
        self.pipeline = MediaPipeline(config=self.config)
        self.handler = RipDebounceHandler(pipeline=self.pipeline)

    def tearDown(self):
        self.handler.stop()
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_candidate_registration(self):
        test_file = self.source_dir / "sample_rip.mkv"
        test_file.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 1024)
        self.handler._register_candidate(test_file)
        self.assertIn(test_file, self.handler._candidates)
        size, timestamp = self.handler._candidates[test_file]
        self.assertGreater(size, 0)
        self.assertGreater(timestamp, 0)

    def test_ignore_non_mkv_files(self):
        non_mkv = self.source_dir / "notes.md"
        non_mkv.write_text("# Non-MKV file\n", encoding="utf-8")
        self.handler._register_candidate(non_mkv)
        self.assertNotIn(non_mkv, self.handler._candidates)

    def test_ignore_staging_files(self):
        staging_file = self.staging_dir / "Movies" / "test.mkv"
        self.handler._register_candidate(staging_file)
        self.assertNotIn(staging_file, self.handler._candidates)


if __name__ == "__main__":
    unittest.main()
