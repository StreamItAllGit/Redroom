"""Unit tests for v1.6.2: Persistent Settings Serialization & Execution/Subprocess File Logging."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from redroom.core.config import RedroomConfig
from redroom.core.pipeline import MediaPipeline


class TestLoggingAndConfigV162(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.log_dir = self.root / "logs"
        self.cfg_path = self.root / "config.json"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_config_save_and_load_roundtrip_preserves_existing_keys(self):
        """Verifies RedroomConfig.save() persists all UI settings atomically while preserving external keys in config.json."""
        legacy_payload = {
            "asr_model_name": "nvidia/parakeet-ctc-0.6b",
            "asr_provider": "parakeet",
            "min_confidence": 0.7,
            "open_subtitles_username": "sample_subtitle_user",
            "tmdb_api_key": "synthetic_test_tmdb_key_0000"
        }
        self.cfg_path.write_text(json.dumps(legacy_payload, indent=2), encoding="utf-8")

        cfg = RedroomConfig.load(self.cfg_path)
        # Legacy min_confidence=0.7 must NOT downgrade Redroom's 0.90 threshold
        self.assertAlmostEqual(cfg.confidence_threshold, 0.90)

        custom_src = self.root / "CustomRips"
        custom_dst = self.root / "CustomProcessed"
        custom_scr = self.root / "CustomScratch"
        cfg.source_dir = custom_src
        cfg.staging_dir = custom_src / ".staging"
        cfg.processed_dir = custom_dst
        cfg.set_scratch_dir(custom_scr)
        cfg.set_log_dir(self.log_dir)
        cfg.auto_promote_default = True
        cfg.auto_watcher_default = True
        ok = cfg.save(self.cfg_path)
        cfg.close_logger()
        self.assertTrue(ok)

        # Verify external keys were preserved on disk
        raw_saved = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_saved["open_subtitles_username"], "sample_subtitle_user")
        self.assertEqual(raw_saved["asr_provider"], "parakeet")

        # Verify RedroomConfig.load() restores all custom settings instead of falling back to defaults
        reloaded = RedroomConfig.load(self.cfg_path)
        try:
            self.assertEqual(reloaded.source_dir, custom_src)
            self.assertEqual(reloaded.staging_dir, custom_src / ".staging")
            self.assertEqual(reloaded.processed_dir, custom_dst)
            self.assertEqual(reloaded.scratch_dir, custom_scr)
            self.assertEqual(reloaded.log_dir, self.log_dir)
            self.assertTrue(reloaded.auto_promote_default)
            self.assertTrue(reloaded.auto_watcher_default)
            self.assertAlmostEqual(reloaded.confidence_threshold, 0.90)
        finally:
            reloaded.close_logger()

    def test_log_files_created_and_written(self):
        """Verifies both redroom.log and redroom_YYYY-MM-DD.log are created and record INFO/WARNING/ERROR messages."""
        cfg = RedroomConfig()
        cfg.set_log_dir(self.log_dir)
        try:
            cfg.log_to_file("[Startup] Engine test initialized", level="INFO")
            cfg.log_to_file("[Warning] Sample warning entry", level="WARNING")
            cfg.log_to_file("[Error] Sample error entry", level="ERROR")
        finally:
            cfg.close_logger()

        master_log = self.log_dir / "redroom.log"
        daily_log = self.log_dir / f"redroom_{date.today().isoformat()}.log"
        self.assertTrue(master_log.exists(), "Master redroom.log was not created")
        self.assertTrue(daily_log.exists(), "Daily redroom_YYYY-MM-DD.log was not created")

        content = master_log.read_text(encoding="utf-8")
        self.assertIn("[INFO] [Startup] Engine test initialized", content)
        self.assertIn("[WARNING] [Warning] Sample warning entry", content)
        self.assertIn("[ERROR] [Error] Sample error entry", content)

    def test_pipeline_and_gui_callback_no_duplicate_file_lines(self):
        """Verifies MediaPipeline.log writes exactly once to redroom.log when connected to a GUI textbox callback."""
        cfg = RedroomConfig()
        cfg.set_log_dir(self.log_dir)
        gui_box_lines = []
        pipeline = MediaPipeline(config=cfg, log_callback=lambda m: gui_box_lines.append(m))
        try:
            pipeline.log("UniqueStageMessage_12345")
        finally:
            cfg.close_logger()

        self.assertEqual(gui_box_lines, ["UniqueStageMessage_12345"])
        master_content = (self.log_dir / "redroom.log").read_text(encoding="utf-8")
        occurrences = master_content.count("UniqueStageMessage_12345")
        self.assertEqual(occurrences, 1, f"Expected 1 occurrence in redroom.log, found {occurrences}")

    def test_run_cmd_logs_nonzero_stderr_and_timeout(self):
        """Verifies RedroomConfig.run_cmd logs non-zero exit codes (with stderr) and timeouts to redroom.log."""
        cfg = RedroomConfig()
        cfg.set_log_dir(self.log_dir)
        try:
            # 1. Non-zero exit with stderr
            res = cfg.run_cmd(
                [sys.executable, "-c", "import sys; sys.stderr.write('SimulatedToolFailureStderr\\n'); sys.exit(2)"],
                capture_output=True,
                text=True
            )
            self.assertEqual(res.returncode, 2)

            # 2. Subprocess timeout
            with self.assertRaises(subprocess.TimeoutExpired):
                cfg.run_cmd(
                    [sys.executable, "-c", "import time; time.sleep(2.0)"],
                    timeout=0.1,
                    capture_output=True
                )
        finally:
            cfg.close_logger()

        content = (self.log_dir / "redroom.log").read_text(encoding="utf-8")
        self.assertIn("[Subprocess Warning]", content)
        self.assertIn("SimulatedToolFailureStderr", content)
        self.assertIn("[Subprocess Timeout]", content)

    def test_old_daily_logs_pruned(self):
        """Verifies daily logs older than log_retention_days are pruned automatically on logger startup."""
        self.log_dir.mkdir(parents=True, exist_ok=True)
        expired_log = self.log_dir / "redroom_2020-01-01.log"
        expired_log.write_text("old log content\n", encoding="utf-8")

        cfg = RedroomConfig()
        cfg.log_retention_days = 30
        cfg.set_log_dir(self.log_dir)
        try:
            cfg.log_to_file("Trigger logger init")
        finally:
            cfg.close_logger()

        self.assertFalse(expired_log.exists(), "Expired daily log redroom_2020-01-01.log should have been pruned")
        self.assertTrue((self.log_dir / "redroom.log").exists())


if __name__ == "__main__":
    unittest.main()
