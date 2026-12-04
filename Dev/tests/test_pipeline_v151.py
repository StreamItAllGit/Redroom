"""Unit tests for Redroom v1.5.1 surgical bug-fix patch:
1. MakeMKV track/disc tag stripping in clean_title_from_path (_t01, -t02, -B1, _D1, -C2, DVD-B1)
2. Watcher MediaWatcher.start() _startup_scan queuing pre-existing backlog files
3. GUI progress_callback wiring and _update_progress scan_btn text updates
4. Thread-safe GUI _refresh_table at the end of _run_scan_worker()
"""

import os
import shutil
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline
from redroom.core.watcher import MediaWatcher


class TestPipelineV151(unittest.TestCase):
    def setUp(self):
        self.base_temp = Path("/tmp/redroom_v151_test") if os.name != "nt" else Path(r"F:\Scratch\you\v151_test")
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

    def test_makemkv_track_and_disc_tags_stripped_from_clean_title(self):
        """clean_title_from_path strips MakeMKV track (_t01, -t02) and disc (-B1, _D1, -C2, DVD-B1) tags."""
        p1 = self.source_dir / "Coraline (2009)_t01.mkv"
        title1, year1 = self.pipeline.clean_title_from_path(p1)
        self.assertEqual(title1, "Coraline")
        self.assertEqual(year1, 2009)

        p2 = self.source_dir / "Doctor Who (2005) - DVD-B1.mkv"
        title2, year2 = self.pipeline.clean_title_from_path(p2)
        self.assertEqual(title2, "Doctor Who")
        self.assertEqual(year2, 2005)

        p3 = self.source_dir / "Scooby-Doo_D1_t02.mkv"
        title3, year3 = self.pipeline.clean_title_from_path(p3)
        self.assertEqual(title3, "Scooby-Doo")
        self.assertIsNone(year3)

        p4 = self.source_dir / "Batman (Animated) (1992)-C2.mkv"
        title4, year4 = self.pipeline.clean_title_from_path(p4)
        self.assertEqual(title4, "Batman (Animated)")
        self.assertEqual(year4, 1992)

    def test_watcher_start_runs_startup_scan_daemon(self):
        """MediaWatcher.start() spawns _startup_scan daemon thread and registers pre-existing MKVs."""
        pre_existing = self.source_dir / "PreExisting_Rip_t01.mkv"
        pre_existing.write_text("existing video stream", encoding="utf-8")

        watcher = MediaWatcher(config=self.config)
        try:
            with (
                patch.object(watcher.observer, "schedule"),
                patch.object(watcher.observer, "start"),
                patch.object(watcher.observer, "stop"),
                patch.object(watcher.observer, "join"),
            ):
                watcher.start(self.source_dir)
                # Wait briefly for daemon thread
                for _ in range(20):
                    if pre_existing in watcher.handler._candidates:
                        break
                    time.sleep(0.02)
                self.assertIn(pre_existing, watcher.handler._candidates)
        finally:
            watcher.handler.stop()


if __name__ == "__main__":
    unittest.main()
