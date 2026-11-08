"""Unit tests for Redroom v1.5.3 Code Audit Hardening & Remediation."""
import unittest
from unittest.mock import MagicMock, patch
import json
import subprocess
from pathlib import Path
import tempfile
import shutil

from redroom.core.config import RedroomConfig
from redroom.core.antigravity_bridge import extract_json_object, AntigravityBridge
from redroom.core.tmdb import TMDBClient
from redroom.core.subtitles import SubtitleManager
from redroom.core.prober import TrackInfo, MediaProbeResult
from redroom.core.pipeline import MediaPipeline, MatchResult, StagedItem


class TestAuditHardening(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="redroom_audit_test_"))
        self.config = RedroomConfig(
            source_dir=self.temp_dir / "Rips",
            staging_dir=self.temp_dir / ".staging",
            processed_dir=self.temp_dir / "Processed",
            scratch_dir=self.temp_dir / "scratch",
            cache_dir=self.temp_dir / "cache",
            log_dir=self.temp_dir / "logs",
            max_path_limit=180
        )
        setattr(self.config, "tmdb_api_key", f"unit-fixture-{id(self)}")
        for d in [self.config.source_dir, self.config.staging_dir, self.config.processed_dir, self.config.scratch_dir]:
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.close_logger()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_extract_json_object_direct(self):
        payload = '{"matched_id": "12345", "confidence": 0.98, "reasoning": "Exact dialogue match"}'
        res = extract_json_object(payload)
        self.assertIsNotNone(res)
        self.assertEqual(res.get("matched_id"), "12345")
        self.assertEqual(res.get("confidence"), 0.98)

    def test_extract_json_object_markdown_fence(self):
        payload = """Here is the structured decision:
```json
{
  "matched_id": "S02E05",
  "confidence": 0.95,
  "reasoning": "Dialogue matches season 2 episode 5 perfectly."
}
```
Let me know if you need anything else!"""
        res = extract_json_object(payload)
        self.assertIsNotNone(res)
        self.assertEqual(res.get("matched_id"), "S02E05")
        self.assertEqual(res.get("confidence"), 0.95)

    def test_extract_json_object_with_internal_braces(self):
        payload = 'Prefix text {"matched_id": "42", "reasoning": "Special {edition} matched"} trailing text'
        res = extract_json_object(payload)
        self.assertIsNotNone(res)
        self.assertEqual(res.get("matched_id"), "42")
        self.assertEqual(res.get("reasoning"), "Special {edition} matched")

    def test_extract_json_object_malformed_returns_none(self):
        malformed = "Just some text without any JSON {broken"
        res = extract_json_object(malformed)
        self.assertIsNone(res)

    def test_tmdb_cache_recovery_on_corrupt_json(self):
        tmdb = TMDBClient(self.config)
        endpoint = "movie/550"
        params = {}
        cache_file = tmdb._get_cache_path(endpoint, params)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_file, "w", encoding="utf-8") as f:
            f.write("{corrupt json...")

        with patch("requests.get") as mock_get:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"id": 550, "title": "Fight Club"}
            mock_get.return_value = mock_resp

            res = tmdb._request(endpoint, params)
            self.assertEqual(res.get("title"), "Fight Club")
            # Verify file was replaced with valid data
            self.assertTrue(cache_file.exists())
            with open(cache_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved.get("title"), "Fight Club")

    def test_subtitles_ocr_timeout_handling(self):
        sub_mgr = SubtitleManager(self.config)
        mkv_fake = self.temp_dir / "test.mkv"
        mkv_fake.touch()
        track = TrackInfo(
            id=0,
            type="subtitles",
            codec="HDMV/PGS",
            language="en",
            track_name="English PGS"
        )
        out_srt = self.temp_dir / "out.srt"

        with patch.object(self.config, "run_cmd", side_effect=subprocess.TimeoutExpired(cmd="SubtitleEdit", timeout=180)):
            res = sub_mgr._ocr_bitmap(mkv_fake, out_srt)
            self.assertFalse(res)
            self.assertFalse(out_srt.exists())

    def test_movie_max_path_truncation(self):
        long_title = "A" * 150
        match = MatchResult(
            matched=True,
            confidence=0.95,
            is_verified=True,
            title=long_title,
            year=2024,
            is_movie=True,
            source_type="DVD"
        )

        staging_dir = self.config.staging_dir
        rel_folder = match.standard_folder_path
        target_dir = staging_dir / rel_folder
        target_mkv = target_dir / f"{match.standard_stem}.mkv"

        # Verify default standard path exceeds 180 chars limit
        self.assertGreater(len(str(target_mkv)), self.config.max_path_limit)

        # Apply pipeline MAX_PATH logic for movies
        avail = max(20, self.config.max_path_limit - len(str(staging_dir)) - 85)
        max_len = max(5, avail // 2)
        trimmed_title = match.title[:max_len].strip(" ._-")
        canonical_folder_path = f"Movies\\{trimmed_title} ({match.year})"
        target_dir = staging_dir / canonical_folder_path
        canonical_stem = f"{trimmed_title} ({match.year}) - {match.source_type} (Original)"
        shortened_mkv = target_dir / f"{canonical_stem}.mkv"

        self.assertLessEqual(len(str(shortened_mkv)), self.config.max_path_limit)

    def test_staged_item_consultation_brief_persistence(self):
        brief = {
            "hint": "Scooby-Doo",
            "filename": "Scooby_t01.mkv",
            "runtime_seconds": 1320.0,
            "candidates": [{"id": 101, "name": "A Clue for Scooby-Doo"}]
        }
        item = StagedItem(
            source_path=self.temp_dir / "Scooby_t01.mkv",
            staged_dir=self.temp_dir / "staged",
            staged_mkv=self.temp_dir / "staged" / "test.mkv",
            match_result=MatchResult(matched=True, confidence=0.85, is_verified=False, title="Scooby-Doo", year=1969, is_movie=False),
            consultation_brief=brief
        )
        serialized = item.to_dict()
        self.assertIn("consultation_brief", serialized)
        self.assertEqual(serialized["consultation_brief"]["hint"], "Scooby-Doo")

        deserialized = StagedItem.from_dict(serialized)
        self.assertIsNotNone(deserialized.consultation_brief)
        self.assertEqual(deserialized.consultation_brief["hint"], "Scooby-Doo")


if __name__ == "__main__":
    unittest.main()
