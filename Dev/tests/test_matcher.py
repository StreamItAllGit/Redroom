"""Unit tests for the progressive multi-window dialogue-to-synopsis matcher."""

import unittest
from pathlib import Path

from redroom.core.matcher import ProgressiveMatcher
from redroom.core.prober import MediaProbeResult


class TestMatcher(unittest.TestCase):
    def setUp(self):
        self.matcher = ProgressiveMatcher()

    def test_runtime_scoring(self):
        # 45 min probed vs 45 min expected
        s1 = self.matcher.score_runtime(2700.0, 45.0)
        self.assertEqual(s1, 1.0)

        # 46 min probed vs 45 min expected (60s delta)
        s2 = self.matcher.score_runtime(2760.0, 45.0)
        self.assertEqual(s2, 0.85)

        # 60 min probed vs 45 min expected (large delta)
        s3 = self.matcher.score_runtime(3600.0, 45.0)
        self.assertEqual(s3, 0.10)

    def test_progressive_dialogue_matching_reaches_90_percent(self):
        # Doctor Who S01E03 "The Unquiet Dead" test case
        probe = MediaProbeResult(
            path=Path("dummy.mkv"),
            filename="Doctor Who - DVD-B3.mkv",
            size_bytes=1000000,
            duration_seconds=2700.0,  # 45 min
            disc_tag="B3",
        )

        candidates = [
            {
                "episode_number": 1,
                "name": "Rose",
                "runtime": 45.0,
                "overview": (
                    "Rose Tyler meets a mysterious traveller known as the Doctor as London is invaded by living "
                    "mannequins."
                ),
            },
            {
                "episode_number": 2,
                "name": "The End of the World",
                "runtime": 45.0,
                "overview": (
                    "The Doctor takes Rose on her first voyage through time to the year 5 billion to witness "
                    "Platform One."
                ),
            },
            {
                "episode_number": 3,
                "name": "The Unquiet Dead",
                "runtime": 45.0,
                "overview": (
                    "The Doctor and Rose travel to Cardiff on Christmas Eve 1869, teaming up with Charles "
                    "Dickens against the ghostly Gelth."
                ),
            },
        ]

        # Samples partitioned into opening, middle, climax
        dialogue_samples = {
            "opening": "Welcome to Cardiff on Christmas Eve, Mr. Dickens.",
            "middle": "The Gelth are entering through the rift into the gas lamps.",
            "climax": "We must close the rift before the gaseous creatures take over London and Earth.",
            "all": (
                "Welcome to Cardiff on Christmas Eve, Mr. Dickens. The Gelth are entering through the rift into "
                "the gas lamps. We must close the rift."
            ),
        }

        result = self.matcher.match_episode(
            probe=probe,
            dialogue_samples=dialogue_samples,
            show_title="Doctor Who",
            year=2005,
            season_num=1,
            candidates=candidates,
            file_index=3,
        )

        self.assertTrue(result.matched)
        self.assertEqual(result.episode_num, 3)
        self.assertEqual(result.episode_title, "The Unquiet Dead")
        self.assertGreaterEqual(result.confidence, 0.90)
        self.assertTrue(result.is_verified)
        self.assertFalse(result.requires_escalation)


if __name__ == "__main__":
    unittest.main()
