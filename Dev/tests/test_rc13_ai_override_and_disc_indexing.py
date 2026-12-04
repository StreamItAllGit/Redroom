import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.web.orchestrator import RedroomWebOrchestrator


class TestRc13AiOverrideAndDiscIndexing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src_dir = self.root / "Rips"
        self.staging_dir = self.root / "Rips" / ".staging"
        self.proc_dir = self.root / "Processed"
        self.scratch_dir = self.root / "Scratch"
        self.log_dir = self.root / "Logs"
        self.cache_dir = self.root / "Cache"
        for d in (self.src_dir, self.staging_dir, self.proc_dir, self.scratch_dir, self.log_dir, self.cache_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.cfg = RedroomConfig(
            source_dir=self.src_dir,
            staging_dir=self.staging_dir,
            processed_dir=self.proc_dir,
            scratch_dir=self.scratch_dir,
            log_dir=self.log_dir,
            cache_dir=self.cache_dir,
            config_file=self.root / "config.json",
            isolated_test=True,
            tray_only=True,
            subtitle_mode="off",
            confidence_threshold=0.90,
        )

    def tearDown(self):
        self.cfg.close_logger()
        self.tmp.cleanup()

    def test_b_tracks_episodes_c1_playall_disc_indexing(self):
        """MakeMKV discs with B1..B3 as individual episodes and C1 as Play-All index B1..B3 as 1..3 and C1 as -1."""
        b1 = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-B1.mkv"
        b2 = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-B2.mkv"
        b3 = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-B3.mkv"
        c1 = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-C1.mkv"

        b1.write_bytes(b"x" * 100_000)
        b2.write_bytes(b"x" * 100_000)
        b3.write_bytes(b"x" * 100_000)
        c1.write_bytes(b"x" * 600_000)

        self.assertEqual(MediaPipeline.infer_disc_episode_index(b1), 1)
        self.assertEqual(MediaPipeline.infer_disc_episode_index(b2), 2)
        self.assertEqual(MediaPipeline.infer_disc_episode_index(b3), 3)
        self.assertEqual(MediaPipeline.infer_disc_episode_index(c1), -1)

        self.assertTrue(MediaPipeline.has_individual_disc_episode_siblings(c1, expected_episode_count=3))
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=3))

    def test_explicit_season_prevents_movie_override(self):
        """When filename has an explicit SEASON N tag and tv_results exist, _call_match_movie does not hijack the
        match.
        """
        from redroom.core.prober import MediaProbeResult

        mkv = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-B1.mkv"
        mkv.write_bytes(b"\x00" * 4096)

        pipeline = MediaPipeline(self.cfg)
        pipeline.prober.probe = MagicMock(
            return_value=MediaProbeResult(
                path=mkv,
                filename=mkv.name,
                size_bytes=4096,
                duration_seconds=1644.0,
                disc_tag="Disc 1",
                source_hint="DVD",
            )
        )
        pipeline.tmdb.search_tv_resilient = MagicMock(
            return_value=[{"id": 2281, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}]
        )
        pipeline.tmdb.search_movie_resilient = MagicMock(
            return_value=[{"id": 11586, "title": "Tales from the Crypt", "release_date": "1972-03-08", "runtime": 92}]
        )
        pipeline.tmdb.get_tv_external_ids = MagicMock(return_value={"tvdb_id": 70698})
        pipeline.tmdb.get_movie_details = MagicMock(return_value={"id": 11586, "runtime": 92})
        pipeline.tmdb.get_tv_season = MagicMock(
            return_value={
                "season_number": 6,
                "episodes": [
                    {
                        "id": 601,
                        "episode_number": 1,
                        "season_number": 6,
                        "name": "Let the Punishment Fit the Crime",
                        "runtime": 27,
                        "overview": "A corrupt lawyer faces a small town court.",
                    },
                    {
                        "id": 602,
                        "episode_number": 2,
                        "season_number": 6,
                        "name": "Only Skin Deep",
                        "runtime": 27,
                        "overview": "A vain man meets a masked woman.",
                    },
                ],
            }
        )
        pipeline.antigravity.consult = MagicMock(
            return_value={
                "matched_id": "Unknown",
                "resolution_type": "single",
                "title": "Let the Punishment Fit the Crime",
                "show_title": "Tales from the Crypt",
                "season_number": 6,
                "episode_number": 1,
                "confidence": 1.0,
                "reasoning": "Matched S06E01 'Let the Punishment Fit the Crime' via dialogue.",
                "tier_used": 1,
                "tier_label": "Antigravity Tier 1 CLI Micro-Brief",
            }
        )

        staged = pipeline.process_file(mkv)
        self.assertIsNotNone(staged)
        self.assertFalse(staged.match_result.is_movie)
        self.assertEqual(staged.match_result.title, "Tales from the Crypt")
        self.assertEqual(staged.match_result.season_num, 6)
        self.assertEqual(staged.match_result.episode_num, 1)
        self.assertEqual(staged.match_result.episode_title, "Let the Punishment Fit the Crime")
        self.assertTrue(staged.match_result.is_verified)
        self.assertGreaterEqual(staged.match_result.confidence, 0.99)
        self.assertTrue(staged.match_result.candidates_ranked)
        self.assertTrue(staged.match_result.candidates_ranked[0].get("ai_recommended"))

    def test_tier1_unknown_matched_id_escalates_or_resolves_by_title(self):
        """Tier 1 matched_id='Unknown' resolves via title_hint when candidate is present or escalates/fetches TMDB when
        off-list.
        """
        bridge = AntigravityBridge(self.cfg)

        # Case A: Candidate pool contains TV Season 6 episodes; _lookup_candidate_in_pool resolves via title_hint
        pool = {}
        cands = [
            {
                "id": "S06E01",
                "title": "Let the Punishment Fit the Crime / Only Skin Deep / Whirlpool",
                "show_title": "Tales from the Crypt",
                "tmdb_id": 2281,
                "season_number": 6,
                "episode_number": 1,
                "runtime": 27,
            }
        ]
        for c in cands:
            bridge._register_candidate_in_pool(pool, c)

        hit = bridge._lookup_candidate_in_pool(
            pool,
            cands,
            "Unknown",
            tmdb_id=None,
            season_num=None,
            episode_num=2,
            title_hint="Only Skin Deep",
        )
        self.assertIsNotNone(hit)
        self.assertEqual(hit["id"], "S06E01")

        # Case B: Off-list Tier 1 result with matched_id="Unknown", no season_number, and no matched_candidate
        # must NOT short-circuit _is_valid_topology_resolution at Tier 1.
        unverified_t1 = {
            "matched_id": "Unknown",
            "resolution_type": "single",
            "title": "Only Skin Deep",
            "episode_number": 2,
            "confidence": 0.99,
            "tier_used": 1,
        }
        self.assertFalse(bridge._is_valid_topology_resolution(unverified_t1, 0.90))

        # Once Tier >= 2 has full TV coordinates (or matched_candidate is populated), it is valid:
        verified_t2 = {
            "matched_id": "Unknown",
            "resolution_type": "single",
            "show_title": "Tales from the Crypt",
            "season_number": 6,
            "episode_number": 2,
            "title": "Only Skin Deep",
            "confidence": 0.99,
            "tier_used": 2,
        }
        self.assertTrue(bridge._is_valid_topology_resolution(verified_t2, 0.90))

        # Case C: Live consult() where brief has Movie candidates, Tier 1 CLI returns matched_id="Unknown" +
        # title="Only Skin Deep",
        # and tmdb_client dynamically supplies Season 6 episodes so _evaluate_candidate_hit resolves S06E02!
        mock_tmdb = MagicMock()
        mock_tmdb.search_tv.return_value = [{"id": 2281, "name": "Tales from the Crypt"}]
        mock_tmdb.get_tv_season.return_value = {
            "episodes": [
                {"episode_number": 1, "name": "Let the Punishment Fit the Crime", "runtime": 27, "overview": ""},
                {"episode_number": 2, "name": "Only Skin Deep", "runtime": 27, "overview": ""},
                {"episode_number": 3, "name": "Whirlpool", "runtime": 27, "overview": ""},
            ]
        }
        brief = {
            "item": {
                "filename": "TALES FROM THE CRYPT SEASON 6 DISC 1-B2.mkv",
                "probed_runtime_min": 26.8,
                "dialogue_fragments": ["Only skin deep"],
            },
            "candidates": [
                {"id": "11586", "title": "Tales from the Crypt", "year": 1972, "is_movie": True, "runtime": 92}
            ],
        }
        with (
            patch.object(bridge, "_has_live_sdk_backend", return_value=True),
            patch.object(
                bridge,
                "_consult_via_sdk",
                return_value={
                    "matched_id": "Unknown",
                    "resolution_type": "single_episode",
                    "title": "Only Skin Deep",
                    "episode_number": 2,
                    "confidence": 0.99,
                    "reasoning": "Identified S06E02 'Only Skin Deep'",
                },
            ),
        ):
            res = bridge.consult(brief, tmdb_client=mock_tmdb, max_tier_override=1)
            self.assertEqual(res["matched_id"], "S06E02")
            self.assertEqual(res["season_number"], 6)
            self.assertEqual(res["episode_number"], 2)
            self.assertEqual(res["resolution_type"], "single")
            self.assertIsNotNone(res.get("matched_candidate"))

    def test_single_episode_resolution_type_normalized_at_tier3(self):
        """Tier 3 returning resolution_type='single_episode' is normalized to 'single' and satisfies
        _is_valid_topology_resolution.
        """
        self.assertEqual(AntigravityBridge._normalize_resolution_type("single_episode"), "single")
        self.assertEqual(AntigravityBridge._normalize_resolution_type("episode"), "single")
        self.assertEqual(AntigravityBridge._normalize_resolution_type("double_episode"), "multi_episode")
        self.assertEqual(AntigravityBridge._normalize_resolution_type("featurette"), "extra_featurette")
        self.assertEqual(AntigravityBridge._normalize_resolution_type("split"), "split_segments")

        t3_res = {
            "matched_id": "179383",
            "resolution_type": "single_episode",
            "title": "Smoke Wrings",
            "show_title": "Tales from the Crypt",
            "season_number": 7,
            "episode_number": 9,
            "confidence": 0.99,
            "tier_used": 3,
        }
        self.assertTrue(AntigravityBridge._is_valid_topology_resolution(t3_res, 0.90))

    def test_ai_tv_override_flips_movie_match_and_pins_candidate(self):
        """Orchestrator _apply_ai_resolution_to_item flips false Movie match to TV S06E01."""
        src = self.src_dir / "TALES FROM THE CRYPT SEASON 6 DISC 1-B1.mkv"
        src.write_bytes(b"\x00" * 2048)
        st_dir = self.staging_dir / "Tales_1972"
        st_dir.mkdir(parents=True, exist_ok=True)
        st_mkv = st_dir / "Tales from the Crypt (1972).mkv"
        st_mkv.write_bytes(b"\x00" * 2048)

        mr = MatchResult(
            matched=True,
            is_movie=True,
            title="Tales from the Crypt",
            year=1972,
            tmdb_id=11586,
            confidence=0.718,
            is_verified=False,
            requires_escalation=True,
            method="Movie Fallback",
            candidates_ranked=[
                {"id": "11586", "title": "Tales from the Crypt", "year": 1972, "is_movie": True, "score": 0.718}
            ],
            confidence_breakdown=ConfidenceBreakdown(final_score=0.718, verdict="ESCALATE"),
        )
        item = StagedItem(
            source_path=src,
            staged_dir=st_dir,
            staged_mkv=st_mkv,
            canonical_stem="Tales from the Crypt (1972)",
            runtime_seconds=1644.0,
            match_result=mr,
        )

        orch = RedroomWebOrchestrator(self.cfg)
        try:
            orch.pipeline.tmdb.search_tv = MagicMock(
                return_value=[{"id": 2281, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}]
            )
            orch.pipeline.tmdb.get_tv_season = MagicMock(
                return_value={
                    "episodes": [
                        {
                            "id": 601,
                            "episode_number": 1,
                            "season_number": 6,
                            "name": "Let the Punishment Fit the Crime",
                            "runtime": 27,
                            "overview": "Courtroom justice.",
                        }
                    ]
                }
            )

            ai_res = {
                "matched_id": "Unknown",
                "resolution_type": "single_episode",
                "show_title": "Tales from the Crypt",
                "season_number": 6,
                "episode_number": 1,
                "title": "Let the Punishment Fit the Crime",
                "confidence": 1.0,
                "reasoning": "Dialogue confirms S06E01 Let the Punishment Fit the Crime.",
                "tier_used": 1,
                "tier_label": "Antigravity Tier 1 CLI Micro-Brief",
            }

            ok = orch._apply_ai_resolution_to_item(item, ai_res, default_label="Manual Consult")
            self.assertTrue(ok)
            self.assertFalse(item.match_result.is_movie)
            self.assertEqual(item.match_result.title, "Tales from the Crypt")
            self.assertEqual(item.match_result.season_num, 6)
            self.assertEqual(item.match_result.episode_num, 1)
            self.assertEqual(item.match_result.episode_title, "Let the Punishment Fit the Crime")
            self.assertTrue(item.match_result.is_verified)
            self.assertTrue(item.match_result.candidates_ranked)
            top_cand = item.match_result.candidates_ranked[0]
            self.assertTrue(top_cand.get("ai_recommended"))
            compacted = orch._compact_candidate(top_cand)
            self.assertTrue(compacted.get("ai_recommended"))
            self.assertIn("score", compacted)
        finally:
            orch.shutdown_engine()


if __name__ == "__main__":
    unittest.main()
