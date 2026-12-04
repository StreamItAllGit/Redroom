import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import CREATE_NO_WINDOW, RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import StagedItem
from redroom.web.orchestrator import RedroomWebOrchestrator


def _make_isolated_config(root: Path) -> RedroomConfig:
    data_dir = root / "data"
    log_dir = root / "logs"
    source_dir = root / "rips"
    processed_dir = root / "processed"
    scratch_dir = root / "scratch"
    for d in (data_dir, log_dir, source_dir, processed_dir, scratch_dir):
        d.mkdir(parents=True, exist_ok=True)
    return RedroomConfig(
        data_dir=data_dir,
        log_dir=log_dir,
        source_dir=source_dir,
        staging_dir=source_dir / ".staging",
        processed_dir=processed_dir,
        scratch_dir=scratch_dir,
        cache_dir=data_dir / "cache",
        confidence_threshold=0.95,
    )


class TestRc10QolAndCliFixes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = _make_isolated_config(self.root)

    def tearDown(self):
        self.config.close_logger()
        self._tmp.cleanup()

    def test_run_cmd_sets_create_no_window_and_tracks_active_subprocesses(self):
        observed_active = []
        captured_flags = []

        real_popen = subprocess.Popen

        def _spy_popen(args, **kwargs):
            captured_flags.append(int(kwargs.get("creationflags", 0)))
            return real_popen(args, **kwargs)

        def _hb(_elapsed: float):
            observed_active.extend(self.config.get_active_subprocesses())

        with patch("redroom.core.config.subprocess.Popen", side_effect=_spy_popen):
            res = self.config.run_cmd(
                [
                    os.environ.get("PYTHON_EXE") or os.sys.executable,
                    "-c",
                    "import time; time.sleep(0.18); print('ok')",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                heartbeat_interval=0.05,
                heartbeat_callback=_hb,
            )

        self.assertEqual(res.returncode, 0)
        if os.name == "nt":
            self.assertTrue(captured_flags)
            self.assertNotEqual(captured_flags[0] & CREATE_NO_WINDOW, 0)
        self.assertTrue(len(observed_active) >= 1)
        self.assertEqual(self.config.get_active_subprocesses(), [])

        detail = RedroomConfig._summarize_cmd_detail(
            ["agy.exe", "--disable-slash-commands", "--output-format", "text", "-p", "X" * 5000]
        )
        self.assertIn("<prompt 5000 chars>", detail)
        self.assertNotIn("XXXXX", detail)

    def test_invoke_agy_cli_uses_headless_print_flag_devnull_and_spill_file(self):
        logs = []
        bridge = AntigravityBridge(self.config, log_callback=logs.append)
        fake_agy = self.root / "agy.exe"
        fake_agy.write_text("stub", encoding="utf-8")
        bridge.antigravity_bin = fake_agy

        recorded_calls = []

        def _fake_run_cmd(cmd, **kwargs):
            recorded_calls.append((list(cmd), dict(kwargs)))
            cp = MagicMock()
            cp.returncode = 0
            cp.stdout = '{"status":"ok"}'
            cp.stderr = ""
            return cp

        with patch.object(self.config, "run_cmd", side_effect=_fake_run_cmd):
            bridge._invoke_agy_cli('{"hello":"world"}', tier_label="Test Tier 1 CLI", timeout=30.0)
            huge_prompt = "HUGE_BRIEF:" + ("A" * 20000)
            bridge._invoke_agy_cli(huge_prompt, tier_label="Test Tier 4 CLI", timeout=None)

        self.assertEqual(len(recorded_calls), 2)
        cmd1, kw1 = recorded_calls[0]
        self.assertNotIn("run", cmd1)
        self.assertNotIn("--prompt", cmd1)
        self.assertEqual(cmd1[1:4], ["--disable-slash-commands", "--output-format", "text"])
        self.assertEqual(cmd1[-2], "-p")
        self.assertEqual(cmd1[-1], '{"hello":"world"}')
        self.assertIs(kw1.get("stdin"), subprocess.DEVNULL)

        cmd2, kw2 = recorded_calls[1]
        self.assertIn("--add-dir", cmd2)
        self.assertEqual(cmd2[-2], "-p")
        self.assertIn("agy_cli_brief_", cmd2[-1])
        self.assertIs(kw2.get("stdin"), subprocess.DEVNULL)
        # Ensure spilled brief file was cleaned up
        leftover_briefs = list(self.config.scratch_dir.glob("agy_cli_brief_*.txt"))
        self.assertEqual(leftover_briefs, [])
        self.assertTrue(any("Launching agy.exe" in ln for ln in logs))

    def test_consult_tiers_1_3_4_cli_works_without_srt_sidecars(self):
        logs = []
        bridge = AntigravityBridge(self.config, log_callback=logs.append)
        fake_agy = self.root / "agy.exe"
        fake_agy.write_text("stub", encoding="utf-8")
        bridge.antigravity_bin = fake_agy

        src_mkv = self.config.source_dir / "TALES FROM THE CRYPT SEASON 7 DISC 3-D2.mkv"
        src_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 128)

        brief = bridge.build_micro_prompt(
            show_or_movie_hint="Tales from the Crypt",
            filename=src_mkv.name,
            runtime_seconds=570.0,
            dialogue_samples={},
            candidates=[
                {
                    "id": "S07E11",
                    "tmdb_id": 2391,
                    "show_title": "Tales from the Crypt",
                    "season_number": 7,
                    "episode_number": 11,
                    "title": "Confession",
                    "expected_min": 27.0,
                    "overview": "A detective investigates a murder.",
                }
            ],
            disc_tag="D3",
        )

        cli_outputs = [
            # Tier 1 uncertain
            (
                '{"matched_id":"Unknown","resolution_type":"unknown",'
                '"confidence":0.30,"reasoning":"Runtime 9.5m too short for episode"}'
            ),
            # Tier 3 still below 95%
            (
                '{"matched_id":"EXTRA:Featurette","resolution_type":"extra_featurette",'
                '"extra_category":"Featurettes","title":"Crypt Keeper Season 7 Promo",'
                '"confidence":0.85,"reasoning":"Likely bonus promo"}'
            ),
            # Tier 4 reaches 98%
            (
                '{"matched_id":"EXTRA:Featurette","resolution_type":"extra_featurette",'
                '"extra_category":"Featurettes","title":"A Spine-Tingling Look at Season 7",'
                '"confidence":0.98,"reasoning":"9.5m DVD Disc 3 featurette"}'
            ),
        ]
        call_tiers = []

        def _fake_invoke(prompt, **kwargs):
            call_tiers.append(kwargs.get("tier_label", ""))
            cp = MagicMock()
            cp.returncode = 0
            cp.stdout = cli_outputs.pop(0)
            cp.stderr = ""
            return cp

        with (
            patch.object(bridge, "_resolve_gemini_api_key", return_value=""),
            patch.object(bridge, "_has_live_sdk_backend", return_value=False),
            patch.object(bridge, "_invoke_agy_cli", side_effect=_fake_invoke),
        ):
            res = bridge.consult(
                brief,
                escalation_mode="tier4",
                target_confidence=0.95,
                source_path=src_mkv,
            )

        self.assertEqual(len(call_tiers), 3)
        self.assertTrue(any("Tier 1" in t for t in call_tiers))
        self.assertTrue(any("Tier 3" in t for t in call_tiers))
        self.assertTrue(any("Tier 4" in t for t in call_tiers))
        self.assertEqual(res.get("tier_used"), 4)
        self.assertEqual(res.get("resolution_type"), "extra_featurette")
        self.assertGreaterEqual(float(res.get("confidence", 0.0)), 0.98)

    def test_solve_folder_uses_standalone_agy_cli_when_no_gemini_key(self):
        logs = []
        bridge = AntigravityBridge(self.config, log_callback=logs.append)
        fake_agy = self.root / "agy.exe"
        fake_agy.write_text("stub", encoding="utf-8")
        bridge.antigravity_bin = fake_agy

        cp = MagicMock()
        cp.returncode = 0
        cp.stdout = (
            '{"resolutions":[{"key":"DISC 3-D2.mkv","matched_id":"EXTRA:Featurette",'
            '"resolution_type":"extra_featurette","extra_category":"Featurettes",'
            '"title":"Crypt Keeper Featurette","confidence":0.99,"reasoning":"Disc 3 bonus track"}]}'
        )
        cp.stderr = ""

        with (
            patch.object(bridge, "_resolve_gemini_api_key", return_value=""),
            patch.object(bridge, "_has_live_sdk_backend", return_value=False),
            patch.object(bridge, "_invoke_agy_cli", return_value=cp) as mock_cli,
        ):
            out = bridge.solve_folder(
                folder_items_payload=[
                    {
                        "key": "DISC 3-C1.mkv",
                        "filename": "DISC 3-C1.mkv",
                        "is_verified": True,
                        "claimed_match": "S07E11",
                        "runtime_seconds": 1620.0,
                    },
                    {
                        "key": "DISC 3-D2.mkv",
                        "filename": "DISC 3-D2.mkv",
                        "is_verified": False,
                        "claimed_match": "",
                        "runtime_seconds": 570.0,
                    },
                ],
                shared_candidates=[],
                target_confidence=0.95,
                unleashed_tier4=True,
            )

        mock_cli.assert_called_once()
        self.assertEqual(out.get("backend"), "antigravity_cli")
        self.assertIn("DISC 3-D2.mkv", out.get("resolutions", {}))
        self.assertEqual(out["resolutions"]["DISC 3-D2.mkv"]["resolution_type"], "extra_featurette")

    def test_test_ai_connection_never_logs_none_backend_label(self):
        orch = RedroomWebOrchestrator(self.config)
        fake_agy = self.root / "agy.exe"
        fake_agy.write_text("stub", encoding="utf-8")
        orch.antigravity.antigravity_bin = fake_agy

        # Toggling Auto Watcher ON -> OFF must never leave abort_subprocesses=True (returncode=-2)
        orch.set_watcher(True)
        orch.set_watcher(False)
        self.assertFalse(self.config.abort_subprocesses)

        cp = MagicMock(returncode=0, stdout="1.4.12\n", stderr="")
        with (
            patch.object(orch.antigravity, "_resolve_gemini_api_key", return_value=""),
            patch.object(orch.antigravity, "_has_live_sdk_backend", return_value=False),
            patch.object(self.config, "run_cmd", return_value=cp),
        ):
            res = orch.test_ai_connection()

        self.assertTrue(res.get("ok"))
        self.assertTrue(res.get("backend_label"))
        self.assertNotEqual(res.get("backend_label"), "None")
        snap = orch.get_snapshot(include_logs=True, max_logs=50)
        joined_logs = "\n".join(l["text"] for l in snap["logs"])
        self.assertIn("[AI Connection Test]", joined_logs)
        self.assertNotIn("[AI Connection Test] None", joined_logs)

        # Also verify %LOCALAPPDATA%\agy\bin\agy.exe auto-discovery when PATH lacks agy
        fake_localappdata = self.root / "localappdata"
        canonical_win_agy = fake_localappdata / "agy" / "bin" / "agy.exe"
        canonical_win_agy.parent.mkdir(parents=True, exist_ok=True)
        canonical_win_agy.write_text("stub", encoding="utf-8")
        with (
            patch("redroom.core.antigravity_bridge.shutil.which", return_value=None),
            patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(fake_localappdata), "ANTIGRAVITY_CLI_PATH": ""},
                clear=False,
            ),
        ):
            if os.name == "nt":
                discovered = AntigravityBridge.discover_agy_cli_binary(self.config)
                self.assertEqual(discovered, canonical_win_agy)

    def test_consult_item_force_recheck_runs_live_ai_on_verified_item_and_compacts_candidates(self):
        orch = RedroomWebOrchestrator(self.config)
        src = self.config.source_dir / "DISC 2-C1.mkv"
        src.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)
        st_dir = self.config.staging_dir / "work-test1"
        st_dir.mkdir(parents=True, exist_ok=True)
        st_mkv = st_dir / "Tales from the Crypt (1989) - S07E06 - Cold War.mkv"
        st_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)

        mr = MatchResult(
            matched=True,
            is_movie=False,
            title="Tales from the Crypt",
            year=1989,
            season_num=7,
            episode_num=6,
            episode_title="Cold War",
            tmdb_id=2391,
            confidence=1.0,
            is_verified=True,
            method="Multi-SignalVerified",
            confidence_breakdown=ConfidenceBreakdown(runtime_score=1.0, final_score=1.0),
            candidates_ranked=[
                {
                    "id": "S07E06",
                    "tmdb_id": 2391,
                    "season_number": 7,
                    "episode_number": 6,
                    "title": "Cold War",
                    "expected_min": 26.0,
                    "overview": "Two vampires in London.",
                    "crew": [{"name": "Bloated Crew Array"}] * 40,
                    "guest_stars": [{"name": "Bloated Guest Array"}] * 40,
                }
            ],
        )
        item = StagedItem(
            source_path=src,
            staged_dir=st_dir,
            staged_mkv=st_mkv,
            canonical_stem="Tales from the Crypt (1989) - S07E06 - Cold War",
            canonical_folder_path="TV Shows\\Tales from the Crypt (1989)\\Season 07",
            match_result=mr,
            runtime_seconds=1512.0,
            working_uid="work-test1",
        )
        orch.staged_items.append(item)
        orch._update_entry_status(
            src, "staged", orch._staged_status_badge(item), 100.0, staged_item=item, working_uid="work-test1"
        )
        item_id = orch.compute_entry_id(src, "work-test1")

        # Verify compacted candidates strip crew & guest_stars
        snap_before = orch.get_snapshot(include_logs=True, max_logs=200)
        self.assertIn("active_activity", snap_before["queue"])
        row0 = snap_before["queue"]["items"][0]
        self.assertNotIn("crew", row0["candidates_ranked"][0])
        self.assertNotIn("guest_stars", row0["candidates_ranked"][0])

        with (
            patch.object(
                orch.pipeline,
                "refresh_candidates_for_item",
                return_value={
                    "match_result": mr,
                    "candidates": mr.candidates_ranked,
                    "clean_title": "Tales from the Crypt",
                },
            ),
            patch.object(
                orch.antigravity,
                "consult",
                return_value={
                    "matched_id": "S07E06",
                    "resolution_type": "single",
                    "title": "Cold War",
                    "show_title": "Tales from the Crypt",
                    "tmdb_id": 2391,
                    "season_number": 7,
                    "episode_number": 6,
                    "confidence": 0.99,
                    "tier_label": "Antigravity Tier 1 CLI Micro-Brief",
                    "reasoning": "Verified Cold War dialogue & runtime.",
                },
            ) as mock_consult,
            patch.object(orch.pipeline, "restage_item", return_value=item),
        ):
            out = orch.consult_item(item_id, wait=True, force_recheck=True)

        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("verified"))
        mock_consult.assert_called_once()
        snap_after = orch.get_snapshot(include_logs=True, max_logs=200)
        log_texts = "\n".join(l["text"] for l in snap_after["logs"])
        self.assertIn("Starting evaluation on 'DISC 2-C1.mkv'", log_texts)
        self.assertIn("bypassing 0-token cache per manual request", log_texts)

    def test_frontend_static_assets_expose_resizers_watcher_sync_and_unlocked_ai_buttons(self):
        static_dir = Path(__file__).resolve().parent.parent / "redroom" / "web" / "static"
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        css = (static_dir / "styles.css").read_text(encoding="utf-8")
        js = (static_dir / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="drawer-resize-handle"', html)
        self.assertIn('id="term-filters-bar"', html)
        self.assertIn('id="drawer-activity-pill"', html)
        self.assertIn('id="terminal-drawer"', html)
        self.assertIn("scrollbar-color:", css)
        self.assertIn("@supports not (scrollbar-color: auto)", css)
        self.assertNotIn("item.consulting || item.is_redundant_playall", js)
        self.assertIn("scheduleSSEReconnect", js)
        self.assertIn("force_recheck: true", js)


if __name__ == "__main__":
    unittest.main()
