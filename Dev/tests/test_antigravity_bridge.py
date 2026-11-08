"""Unit tests for the Antigravity micro-prompt builder and response parser."""
import unittest
from pathlib import Path
from redroom.core.antigravity_bridge import AntigravityBridge


class TestAntigravityBridge(unittest.TestCase):
    def setUp(self):
        self.bridge = AntigravityBridge()

    def test_build_micro_prompt_size_and_structure(self):
        dialogue = {
            "opening": "Cardiff 1869 Charles Dickens",
            "middle": "Gelth gas creatures",
            "climax": "Closing the rift"
        }
        candidates = [
            {"id": "S01E01", "name": "Rose", "runtime": 45, "overview": "Auton invasion"},
            {"id": "S01E03", "name": "The Unquiet Dead", "runtime": 45, "overview": "Dickens and Gelth in Cardiff"}
        ]
        brief = self.bridge.build_micro_prompt(
            show_or_movie_hint="Doctor Who",
            filename="dw_disc1_b3.mkv",
            runtime_seconds=2700.0,
            dialogue_samples=dialogue,
            candidates=candidates,
            disc_tag="B3"
        )

        self.assertEqual(brief["task"], "media_disambiguation")
        self.assertEqual(brief["item"]["hint"], "Doctor Who")
        self.assertEqual(brief["item"]["probed_runtime_min"], 45.0)
        self.assertEqual(len(brief["candidates"]), 2)
        # Verify compact size
        import json
        dumped = json.dumps(brief)
        # Should easily be under 2000 characters (approx 350-400 tokens)
        self.assertLess(len(dumped), 2000)

    def test_consult_fallback(self):
        self.bridge.antigravity_bin = None
        brief = {
            "task": "media_disambiguation",
            "candidates": [{"id": "S01E03", "title": "The Unquiet Dead", "runtime": 45}]
        }
        res = self.bridge.consult(brief)
        self.assertEqual(res["matched_id"], "S01E03")
        self.assertGreaterEqual(res["confidence"], 0.90)


if __name__ == "__main__":
    unittest.main()
