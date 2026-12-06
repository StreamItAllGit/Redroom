"""Comprehensive end-to-end test suite for Redroom v1.0.0-rc.6:
- Antigravity runtime & CLI discovery (`localharness.exe` verified, GUI `Antigravity.exe` excluded, custom `agy` CLI
path)
- Multi-backend SDK configuration (`LocalAgentConfig`, `LocalOpenAIAgentConfig`), `.env` key loading,
`clear_gemini_api_key`, and `/api/v1/ai/test`
- All 9 Tier 2/3 investigative sensory tools (`inspect_subtitle_transcript` 8,000c + multi-track + `[start_sec,
end_sec]` + `target_file`,
  valid-JSON 38-episode `fetch_tmdb_candidates`, `fetch_tmdb_episode_groups` DVD Order,
  `inspect_container_and_chapters`,
  `inspect_disc_folder_topology`, `transcribe_audio_window`, and `extract_video_frames_for_vision` via real `ffmpeg`)
- 5-topology resolution schema (`single`, `multi_episode`, `split_segments`, `part_continuation`, `extra_featurette`)
- End-to-end irregular cross-file split + stitch (`DISC1_T01.mkv` = `S01E01` + `S01E02 pt1`, `DISC1_T02.mkv` =
`S01E02 pt2`)
  via `POST /api/v1/ai/solve-folder` using real `mkvmerge` splitting & `mkvmerge +` concatenation, timestamp-shifted
  SRT merging,
  `.staging` reload persistence, and reference-counted raw source cleanup on promotion.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import StagedItem
from redroom.core.prober import Prober
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


def _synthesize_real_mkv(cfg: RedroomConfig, out_path: Path, duration_sec: float, freq_hz: int = 440) -> None:
    """Uses real ffmpeg to generate a fast, valid H.264 + AAC Matroska MKV with 0.5s keyframes."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = str(getattr(cfg, "ffmpeg_bin", None) or shutil.which("ffmpeg") or "ffmpeg")
    cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=160x120:rate=24:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq_hz}:sample_rate=44100:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-g",
        "12",
        "-keyint_min",
        "12",
        "-sc_threshold",
        "0",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        str(out_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"ffmpeg synthetic MKV generation failed: {res.stderr}")


class TestUnleashedAIV100RC6(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = RedroomConfig()
        self.cfg.source_dir = self.root / "Rips"
        self.cfg.staging_dir = self.cfg.source_dir / ".staging"
        self.cfg.processed_dir = self.root / "Processed"
        self.cfg.scratch_dir = self.root / "Scratch"
        self.cfg.cache_dir = self.root / "Cache"
        self.cfg.log_dir = self.root / "logs"
        self.cfg.config_file = self.root / "config.json"
        self.cfg.gemini_api_key = ""
        self.cfg.ai_local_openai_url = ""
        self.cfg.ai_litert_model_path = ""
        self.cfg.antigravity_cli_path = ""
        self.cfg.verify_promotions = True
        for d in (
            self.cfg.source_dir,
            self.cfg.staging_dir,
            self.cfg.processed_dir,
            self.cfg.scratch_dir,
            self.cfg.cache_dir,
            self.cfg.log_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.cfg.terminate_active_subprocesses()
        self.cfg.close_logger()
        self.tmp.cleanup()

    def _stage_synthetic_tv_item(
        self,
        raw_mkv: Path,
        uid: str,
        title: str,
        year: int,
        season_num: int,
        ep_num: int,
        ep_title: str,
        runtime_sec: float,
        master_srt_text: str,
        extra_srts: dict | None = None,
        confidence: float = 0.45,
        candidates_ranked: list | None = None,
    ) -> StagedItem:
        mr = MatchResult(
            matched=True,
            is_movie=False,
            title=title,
            year=year,
            season_num=season_num,
            episode_num=ep_num,
            episode_title=ep_title,
            tmdb_id=1400,
            confidence=confidence,
            is_verified=confidence >= self.cfg.confidence_threshold,
            source_type="DVD",
            edition_tag="DVD",
            method="Progressive Dialogue",
            confidence_breakdown=ConfidenceBreakdown(
                runtime_score=0.5,
                name_score=0.5,
                dialogue_score=0.4,
                sequence_score=0.4,
                dialogue_stage="climax",
                final_score=confidence,
            ),
            candidates_ranked=list(candidates_ranked or []),
        )
        folder_rel = mr.standard_folder_path
        stem = mr.standard_stem
        staged_dir = self.cfg.staging_dir / Path(f"{folder_rel} [work-{uid}]")
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / f"{stem} [work-{uid}].mkv"
        shutil.copy2(raw_mkv, staged_mkv)

        subs_gen = []
        if master_srt_text:
            (staged_dir / "Master.srt").write_text(master_srt_text, encoding="utf-8")
            subs_gen.append("Master.srt")
        for s_name, s_body in (extra_srts or {}).items():
            (staged_dir / s_name).write_text(s_body, encoding="utf-8")
            subs_gen.append(s_name)

        item = StagedItem(
            source_path=raw_mkv,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            working_uid=uid,
            canonical_stem=stem,
            canonical_folder_path=folder_rel,
            match_result=mr,
            subtitles_generated=subs_gen,
            runtime_seconds=runtime_sec,
            dialogue_samples={"opening": master_srt_text[:240]},
        )
        (staged_dir / ".staged_meta.json").write_text(json.dumps(item.to_dict(), indent=2), encoding="utf-8")
        return item

    # ------------------------------------------------------------------
    # 1. Runtime & CLI Discovery + Multi-Backend Auth + /api/v1/ai/test
    # ------------------------------------------------------------------
    def test_antigravity_runtime_and_cli_discovery_excludes_gui_binaries(self):
        # GUI desktop/IDE binaries must strictly be excluded from CLI probing
        self.assertTrue(
            AntigravityBridge._is_gui_antigravity_binary(
                Path(r"C:\Users\demo\AppData\Local\Programs\antigravity\Antigravity.exe")
            )
        )
        self.assertTrue(
            AntigravityBridge._is_gui_antigravity_binary(
                Path(r"C:\Users\demo\AppData\Local\Programs\Antigravity IDE\bin\antigravity-ide.cmd")
            )
        )
        self.assertTrue(
            AntigravityBridge._is_gui_antigravity_binary(
                Path(r"C:\Users\demo\AppData\Local\Programs\antigravity\resources\bin\language_server.exe")
            )
        )
        self.assertFalse(AntigravityBridge._is_gui_antigravity_binary(Path(r"C:\Tools\agy\agy.exe")))

        with patch.dict(
            os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "ANTIGRAVITY_CLI_PATH": ""}, clear=False
        ):
            has_real_sdk = importlib.util.find_spec("google.antigravity") is not None
            rt_unauth = AntigravityBridge.discover_runtime_environment(self.cfg)
            if has_real_sdk:
                self.assertTrue(rt_unauth["sdk_installed"])
                self.assertTrue(rt_unauth["localharness_exists"])
                self.assertIn("localharness.exe", rt_unauth["localharness_path"].lower())
            else:
                self.assertFalse(rt_unauth["sdk_installed"])
            self.assertFalse(rt_unauth["ready"])
            self.assertEqual(rt_unauth["active_backend"], "offline_heuristic")

            # Unauthenticated manual consult emits explicit warning log instead of silent failure
            logs = []
            bridge = AntigravityBridge(self.cfg, log_callback=logs.append)
            out = bridge.consult(
                {"candidates": [{"id": "S01E02", "title": "Ep 2", "runtime": 22}]},
                warn_if_unauthenticated=True,
            )
            self.assertEqual(out["matched_id"], "S01E02")
            self.assertTrue(any("[AI Engine]" in line for line in logs))

            # Custom standalone headless `agy` CLI path is discovered cleanly
            fake_cli = self.root / "agy.cmd"
            fake_cli.write_text("@echo off\r\necho {}\r\n", encoding="utf-8")
            self.cfg.antigravity_cli_path = str(fake_cli)
            discovered = AntigravityBridge.discover_agy_cli_binary(self.cfg)
            self.assertEqual(discovered, fake_cli)
            rt_cli = AntigravityBridge.discover_runtime_environment(self.cfg)
            self.assertTrue(rt_cli["ready"])
            self.assertEqual(rt_cli["active_backend"], "antigravity_cli")
            self.cfg.antigravity_cli_path = ""

            # Multi-backend SDK AgentConfig construction: Gemini API Key vs Zero-Key Local OpenAI
            synthetic_token = f"unit-fixture-{id(self)}"
            self.cfg.gemini_api_key = synthetic_token
            bridge_gem = AntigravityBridge(self.cfg)
            if has_real_sdk:
                import google.antigravity as agy
            else:
                agy = types.ModuleType("google.antigravity")

                class _LocalCfg:
                    def __init__(self, **kw):
                        self.kw = kw

                class _LocalOpenAICfg:
                    def __init__(self, **kw):
                        self.kw = kw

                agy.LocalAgentConfig = _LocalCfg
                agy.LocalOpenAIAgentConfig = _LocalOpenAICfg

            sdk_cfg_gem = bridge_gem._create_sdk_agent_config(agy, api_key=synthetic_token, model="gemini-2.5-flash")
            self.assertIsInstance(sdk_cfg_gem, agy.LocalAgentConfig)

            self.cfg.clear_gemini_api_key()
            self.assertEqual(self.cfg.gemini_api_key, "")
            self.cfg.ai_local_openai_url = "http://127.0.0.1:11434/v1"
            self.cfg.ai_local_model_name = "gemma3"
            bridge_loc = AntigravityBridge(self.cfg)
            sdk_cfg_loc = bridge_loc._create_sdk_agent_config(agy, api_key="", model="gemini-2.5-flash")
            self.assertIsInstance(sdk_cfg_loc, agy.LocalOpenAIAgentConfig)
            self.cfg.ai_local_openai_url = ""

            # Web API: /api/v1/state exposes ai_runtime and /api/v1/ai/test returns structured diagnostic
            if has_real_sdk:
                rt_stub_ctx = nullcontext()
            else:
                stub_pkg_dir = self.root / "agy_stub_pkg"
                (stub_pkg_dir / "bin").mkdir(parents=True, exist_ok=True)
                stub_init = stub_pkg_dir / "__init__.py"
                stub_init.write_text("", encoding="utf-8")
                lh_bin = stub_pkg_dir / "bin" / ("localharness.exe" if os.name == "nt" else "localharness")
                lh_bin.write_bytes(b"stub")
                stub_google = sys.modules.get("google") or types.ModuleType("google")
                stub_agy = types.ModuleType("google.antigravity")
                stub_agy.__file__ = str(stub_init)
                stub_agy.__path__ = [str(stub_pkg_dir)]
                stub_google.antigravity = stub_agy
                rt_stub_ctx = patch.dict(sys.modules, {"google": stub_google, "google.antigravity": stub_agy})

            with rt_stub_ctx:
                orch = RedroomWebOrchestrator(self.cfg)
                app = create_web_app(config=self.cfg, orchestrator=orch)
                with TestClient(app) as client:
                    st = client.get("/api/v1/state").json()
                    self.assertIn("ai_runtime", st["config"])
                    self.assertTrue(st["config"]["ai_runtime"]["localharness_exists"])
                    tst = client.post("/api/v1/ai/test").json()
                    self.assertIn("runtime", tst)
                    self.assertFalse(tst["ok"])

    # ------------------------------------------------------------------
    # 2. All 9 Investigative Tools + 38-Episode Valid-JSON Guarantee
    # ------------------------------------------------------------------
    def test_all_9_investigative_sensory_tools_and_38_ep_valid_json(self):
        t1 = self.cfg.source_dir / "Track1.mkv"
        t2 = self.cfg.source_dir / "Track2.mkv"
        _synthesize_real_mkv(self.cfg, t1, duration_sec=5.0, freq_hz=440)
        _synthesize_real_mkv(self.cfg, t2, duration_sec=3.0, freq_hz=660)

        master_t1 = (
            "1\n00:00:00,500 --> 00:00:02,000\nOpening scene aboard the Bebop.\n\n"
            "2\n00:00:03,000 --> 00:00:04,800\nTitle Card: Asteroid Blues!\n"
        )
        comm_t1 = "1\n00:00:01,000 --> 00:00:04,000\nDirector Watanabe commentary track note.\n"
        master_t2 = "1\n00:00:00,400 --> 00:00:02,500\nSibling Track 2 stray dog strut opening.\n"

        item1 = self._stage_synthetic_tv_item(
            t1, "aa1101", "Cowboy Bebop", 1998, 1, 1, "Unknown", 5.0, master_t1, extra_srts={"Commentary.srt": comm_t1}
        )
        self._stage_synthetic_tv_item(t2, "aa1102", "Cowboy Bebop", 1998, 1, 2, "Unknown", 3.0, master_t2)

        orch = RedroomWebOrchestrator(self.cfg)
        orch.reload_staged_from_disk(broadcast=False)
        folder_ctx = orch._build_folder_context_payload(t1)

        mock_tmdb = MagicMock()
        mock_tmdb.search_tv.return_value = [
            {"id": 1400, "name": "Cowboy Bebop", "first_air_date": "1998-04-03", "overview": "Space bounty hunters."}
        ]
        mock_tmdb.search_tv_resilient.return_value = [
            {"id": 1400, "name": "Cowboy Bebop", "first_air_date": "1998-04-03", "overview": "Space bounty hunters."}
        ]
        mock_tmdb.get_tv_details.return_value = {"id": 1400, "name": "Cowboy Bebop", "first_air_date": "1998-04-03"}
        mock_tmdb.get_tv_external_ids.return_value = {"tvdb_id": 76885}
        # 38 episodes with long synopses that used to truncate mid-JSON at 5,500 chars!
        mock_tmdb.get_tv_season.return_value = {
            "episodes": [
                {
                    "episode_number": idx,
                    "name": f"Session #{idx}: Long Episode Title",
                    "runtime": 24,
                    "air_date": f"1998-04-{(idx % 28) + 1:02d}",
                    "overview": ("Detailed synopsis sentence with character names and plot points. " * 7).strip(),
                }
                for idx in range(1, 39)
            ]
        }
        mock_tmdb.get_tv_episode_groups.return_value = [
            {"id": "grp_dvd_1", "name": "DVD Release Order", "type": 2, "episode_count": 26, "group_count": 1}
        ]
        mock_tmdb.get_tv_episode_group_details.return_value = {
            "id": "grp_dvd_1",
            "name": "DVD Release Order",
            "groups": [
                {
                    "name": "Disc 1",
                    "order": 1,
                    "episodes": [
                        {
                            "episode_number": 10,
                            "season_number": 1,
                            "name": "Ganymede Elegy",
                            "runtime": 24,
                            "overview": "Jet visits Ganymede.",
                        }
                    ],
                }
            ],
        }

        bridge = AntigravityBridge(self.cfg)
        srt_entries = bridge._load_clean_srt_entries([item1.staged_dir / "Master.srt"])
        pool: dict = {}

        # Default 4-tuple backward compatibility check
        legacy_tools = bridge._build_investigative_tools(srt_entries, t1, mock_tmdb, pool)
        self.assertEqual(len(legacy_tools), 4)

        # Full 9-tool unleashed suite
        tools9 = bridge._build_investigative_tools(
            srt_entries,
            t1,
            mock_tmdb,
            pool,
            include_extended_tools=True,
            staged_dir=item1.staged_dir,
            staged_mkv=item1.staged_mkv,
            folder_items=folder_ctx,
        )
        self.assertEqual(len(tools9), 9)
        (
            inspect_sub,
            inspect_dir,
            search_cat,
            fetch_cands,
            inspect_chapters,
            inspect_topology,
            fetch_groups,
            transcribe_win,
            extract_frames,
        ) = tools9

        # Tool 1: Time-window, multi-track & sibling target_file subtitle inspection
        res_win = inspect_sub(section="opening", start_sec=2.5, end_sec=5.0)
        self.assertIn("Asteroid Blues", res_win)
        self.assertNotIn("aboard the Bebop", res_win)

        res_comm = inspect_sub(track_index="Commentary.srt")
        self.assertIn("Director Watanabe commentary", res_comm)

        res_sib = inspect_sub(target_file="Track2.mkv")
        self.assertIn("stray dog strut", res_sib)

        # Tool 2 & 3
        self.assertIn("Track1.mkv", inspect_dir())
        self.assertIn("Cowboy Bebop", search_cat("Cowboy Bebop", "tv"))

        # Tool 4: 38-episode season MUST parse as 100% valid JSON with all 38 episodes intact
        raw_cands_json = fetch_cands(1400, "tv", 1)
        parsed_cands = json.loads(raw_cands_json)
        self.assertEqual(len(parsed_cands), 38)
        self.assertEqual(parsed_cands[0]["id"], "S01E01")
        self.assertEqual(parsed_cands[-1]["id"], "S01E38")

        # Tool 5: Real container & chapter inspection
        chap_json = json.loads(inspect_chapters(""))
        self.assertIn(chap_json["filename"], ("Track1.mkv", item1.staged_mkv.name))
        self.assertGreater(chap_json["duration_seconds"], 4.0)
        self.assertGreaterEqual(len(chap_json["audio_tracks"]), 1)

        # Tool 6: Full disc folder topology
        topo_json = json.loads(inspect_topology())
        self.assertEqual(len(topo_json), 2)

        # Tool 7: TMDB DVD / Production Episode Groups
        grp_list = json.loads(fetch_groups(1400, ""))
        self.assertEqual(grp_list[0]["group_id"], "grp_dvd_1")
        grp_detail = json.loads(fetch_groups(1400, "grp_dvd_1"))
        self.assertEqual(grp_detail[0]["title"], "Ganymede Elegy")

        # Tool 8: Targeted audio window ASR (real ffmpeg WAV slice + mocked Whisper model)
        with patch("redroom.core.asr.LocalASREngine") as MockASR:
            mock_model = MagicMock()
            mock_model.transcribe.return_value = (
                [SimpleNamespace(start=0.2, end=1.8, text="See you space cowboy.")],
                None,
            )
            MockASR.return_value._get_model.return_value = mock_model
            asr_out = transcribe_win(start_seconds=0.5, duration_seconds=5.0, target_file="")
            self.assertIn("See you space cowboy.", asr_out)

        # Tool 9: Multimodal vision frame extraction via real ffmpeg (offline report + live SDK vision path)
        self.cfg.google_lens_path = ""
        vision_json = json.loads(extract_frames("1.0, 3.5", ""))
        self.assertIn("[work-aa1101].mkv", vision_json["file"])
        self.assertEqual(len(vision_json["frames"]), 2)
        self.assertGreater(vision_json["frames"][0]["frame_bytes"], 200)
        self.assertGreater(vision_json["frames"][1]["frame_bytes"], 200)

        def _fake_sync_coro(coro, timeout_sec=45.0):
            coro.close()
            return "Frame @ 00:00:01: SESSION #1 ASTEROID BLUES (Written by Keiko Nobumoto)"

        if importlib.util.find_spec("google.antigravity") is not None:
            vision_sdk_ctx = nullcontext()
        else:
            v_google = sys.modules.get("google") or types.ModuleType("google")
            v_agy = types.ModuleType("google.antigravity")
            v_agy.__path__ = []
            v_hooks = types.ModuleType("google.antigravity.hooks")
            v_types = types.ModuleType("google.antigravity.types")
            v_hooks.policy = SimpleNamespace(deny_all=lambda: "deny_all")
            v_types.Image = SimpleNamespace(from_file=lambda p: p)
            v_types.BuiltinTools = SimpleNamespace(FINISH="finish")
            v_types.CapabilitiesConfig = lambda **kw: SimpleNamespace(**kw)
            v_types.BudgetConfig = lambda **kw: SimpleNamespace(**kw)
            v_agy.hooks = v_hooks
            v_agy.types = v_types
            v_agy.LocalAgentConfig = lambda **kw: SimpleNamespace(**kw)
            v_agy.LocalOpenAIAgentConfig = lambda **kw: SimpleNamespace(**kw)
            v_agy.Agent = object
            v_google.antigravity = v_agy
            vision_sdk_ctx = patch.dict(
                sys.modules,
                {
                    "google": v_google,
                    "google.antigravity": v_agy,
                    "google.antigravity.hooks": v_hooks,
                    "google.antigravity.types": v_types,
                },
            )

        with (
            vision_sdk_ctx,
            patch.object(bridge, "_has_live_sdk_backend", return_value=True),
            patch.object(bridge, "_run_coro_sync", side_effect=_fake_sync_coro),
        ):
            vision_live_txt = extract_frames("1.0", "")
            self.assertIn("ASTEROID BLUES", vision_live_txt)

    # ------------------------------------------------------------------
    # 3. 5-Topology Naming & Featurette Persistence
    # ------------------------------------------------------------------
    def test_5_topology_matcher_naming_and_featurette_routing(self):
        mr_multi = MatchResult(
            matched=True,
            confidence=0.99,
            is_verified=True,
            is_movie=False,
            title="Avatar",
            year=2005,
            season_num=1,
            episode_num=19,
            episode_end_num=20,
            episode_title="Siege of the North",
            source_type="BR",
            edition_tag="BR",
        )
        self.assertIn("S01E19-E20", mr_multi.standard_stem)

        mr_part = MatchResult(
            matched=True,
            confidence=0.99,
            is_verified=True,
            is_movie=False,
            title="Avatar",
            year=2005,
            season_num=1,
            episode_num=2,
            part_num=1,
            episode_title="The Avatar Returns",
            source_type="DVD",
            edition_tag="DVD",
        )
        self.assertIn(" pt1", mr_part.standard_stem)

        mr_extra_tv = MatchResult(
            matched=True,
            confidence=0.99,
            is_verified=True,
            is_movie=False,
            title="Avatar",
            year=2005,
            episode_title="Behind the Voices",
            extra_category="Behind The Scenes",
            source_type="DVD",
            edition_tag="DVD",
        )
        self.assertEqual(mr_extra_tv.standard_folder_path, r"TV Shows\Avatar (2005)\Extras")
        self.assertEqual(mr_extra_tv.standard_stem, "Behind the Voices - DVD (Original) {edition-DVD}")

        # Verify extra_featurette AI application + reload_staged_from_disk persistence
        bonus_mkv = self.cfg.source_dir / "DISC1_BONUS.mkv"
        _synthesize_real_mkv(self.cfg, bonus_mkv, duration_sec=2.5)
        staged_bonus = self._stage_synthetic_tv_item(
            bonus_mkv,
            "bb2201",
            "Avatar",
            2005,
            1,
            99,
            "Unknown Track",
            2.5,
            "1\n00:00:00,500 --> 00:00:02,000\nCreating Avatar featurette.\n",
        )
        orch = RedroomWebOrchestrator(self.cfg)
        orch.reload_staged_from_disk(broadcast=False)

        ok = orch._apply_ai_resolution_to_item(
            staged_bonus,
            {
                "matched_id": "EXTRA",
                "resolution_type": "extra_featurette",
                "is_movie": False,
                "show_title": "Avatar",
                "year": 2005,
                "title": "Creating the Legend",
                "extra_category": "Featurettes",
                "tmdb_id": 246,
                "confidence": 0.99,
                "reasoning": "Creator interview bonus featurette.",
            },
            default_label="Antigravity Tier 3",
        )
        self.assertTrue(ok)
        self.assertEqual(staged_bonus.match_result.extra_category, "Featurettes")
        self.assertTrue(staged_bonus.match_result.is_verified)

        # Reload from disk and verify extra_category survived round-trip
        orch2 = RedroomWebOrchestrator(self.cfg)
        self.assertEqual(len(orch2.staged_items), 1)
        reloaded = orch2.staged_items[0]
        self.assertEqual(reloaded.match_result.extra_category, "Featurettes")
        self.assertTrue(reloaded.match_result.is_verified)
        self.assertIn("Extras", reloaded.match_result.standard_folder_path)

    # ------------------------------------------------------------------
    # 4. Inconsistent Cross-File Split + Stitch via POST /api/v1/ai/solve-folder
    # ------------------------------------------------------------------
    def test_inconsistent_cross_file_split_and_stitch_via_solve_folder_and_refcounted_promote(self):
        """Simulates a disc where:
        - DISC1_T01.mkv (6.0s) holds S01E01 (00:00:00..00:00:04) + S01E02 pt1 (00:00:04..00:00:06)
        - DISC1_T02.mkv (3.0s) holds S01E02 pt2 (00:00:00..00:00:03)
        Verifies `/api/v1/ai/solve-folder` splits DISC1_T01, stitches S01E02 pt1 + pt2 via real `mkvmerge +`,
        shifts & merges Master.srt timestamps, persists across disk reload, and reference-counts raw rip cleanup!
        """
        self.cfg.keep_source_on_promote = False
        raw_t1 = self.cfg.source_dir / "DISC1_T01.mkv"
        raw_t2 = self.cfg.source_dir / "DISC1_T02.mkv"
        _synthesize_real_mkv(self.cfg, raw_t1, duration_sec=6.0, freq_hz=440)
        _synthesize_real_mkv(self.cfg, raw_t2, duration_sec=3.0, freq_hz=880)

        srt_t1 = (
            "1\n00:00:00,500 --> 00:00:02,500\n[MUSIC] Episode One opening line!\n\n"
            "2\n00:00:04,300 --> 00:00:05,700\nEpisode Two Part One cliffhanger start!\n"
        )
        srt_t2 = "1\n00:00:00,400 --> 00:00:02,600\nEpisode Two Part Two conclusion line!\n"

        self._stage_synthetic_tv_item(raw_t1, "cc3301", "Mystery Show", 2021, 1, 1, "Unverified T1", 6.0, srt_t1)
        self._stage_synthetic_tv_item(raw_t2, "cc3302", "Mystery Show", 2021, 1, 2, "Unverified T2", 3.0, srt_t2)

        orch = RedroomWebOrchestrator(self.cfg)
        self.assertEqual(len(orch.staged_items), 2)

        mock_folder_solution = {
            "backend": "antigravity_sdk_gemini",
            "tokens_used": 4120,
            "resolutions": {
                "DISC1_T01.mkv#cc3301": {
                    "resolution_type": "split_segments",
                    "matched_id": "S01E01",
                    "is_movie": False,
                    "show_title": "Mystery Show",
                    "year": 2021,
                    "season_number": 1,
                    "episode_number": 1,
                    "title": "Mystery Begins",
                    "tmdb_id": 7777,
                    "confidence": 0.99,
                    "reasoning": "Mid-file split at 00:00:04 into S01E01 and S01E02 pt1.",
                    "segments": [
                        {
                            "start_timestamp": "00:00:00",
                            "end_timestamp": "00:00:04",
                            "season_number": 1,
                            "episode_number": 1,
                            "title": "Mystery Begins",
                        },
                        {
                            "start_timestamp": "00:00:04",
                            "end_timestamp": "00:00:06",
                            "season_number": 1,
                            "episode_number": 2,
                            "part_number": 1,
                            "title": "The Cliffhanger",
                        },
                    ],
                },
                "DISC1_T02.mkv#cc3302": {
                    "resolution_type": "part_continuation",
                    "matched_id": "S01E02",
                    "is_movie": False,
                    "show_title": "Mystery Show",
                    "year": 2021,
                    "season_number": 1,
                    "episode_number": 2,
                    "part_number": 2,
                    "title": "The Cliffhanger",
                    "tmdb_id": 7777,
                    "confidence": 0.99,
                    "reasoning": "Continuation part 2 of S01E02.",
                },
            },
        }

        app = create_web_app(config=self.cfg, orchestrator=orch)
        with patch.object(orch.antigravity, "solve_folder", return_value=mock_folder_solution):
            with TestClient(app) as client:
                resp = client.post("/api/v1/ai/solve-folder", json={"wait": True})
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["stitched_count"], 1)

                state_data = client.get("/api/v1/state").json()
                q_items = [it for it in state_data["queue"]["items"] if it["state"] == "staged"]
                self.assertEqual(len(q_items), 2)

                ep1_row = next(it for it in q_items if it["episode_num"] == 1)
                ep2_row = next(it for it in q_items if it["episode_num"] == 2)

                self.assertTrue(ep1_row["is_verified"])
                self.assertTrue(ep2_row["is_verified"])
                self.assertIsNone(ep2_row["part_num"])
                self.assertIn("DISC1_T02.mkv", ep2_row["additional_sources"])

                # Verify real MKV durations via Prober
                prober = Prober(self.cfg)
                dur_ep1 = prober.probe(Path(ep1_row["staged_mkv"])).duration_seconds
                dur_ep2 = prober.probe(Path(ep2_row["staged_mkv"])).duration_seconds
                self.assertAlmostEqual(dur_ep1, 4.0, delta=0.9)
                self.assertAlmostEqual(dur_ep2, 5.0, delta=1.1)

                # Verify merged & timestamp-shifted Master.srt on stitched S01E02
                ep2_srt = (Path(ep2_row["staged_dir"]) / "Master.srt").read_text(encoding="utf-8")
                self.assertIn("Episode Two Part One cliffhanger start!", ep2_srt)
                self.assertIn("Episode Two Part Two conclusion line!", ep2_srt)
                self.assertIn("00:00:02,", ep2_srt)

                # Reload from disk to ensure split + stitched items survive a server restart
                reload_resp = client.post("/api/v1/queue/reload").json()
                self.assertEqual(reload_resp["staged_count"], 2)

                # Promote S01E01 FIRST -> DISC1_T01.mkv MUST still exist because S01E02 also depends on it!
                q_after_reload = reload_resp["queue"]["items"]
                ep1_id = next(it["id"] for it in q_after_reload if it["episode_num"] == 1)
                ep2_id = next(it["id"] for it in q_after_reload if it["episode_num"] == 2)

                prom1 = client.post(f"/api/v1/items/{ep1_id}/promote", json={"force": True}).json()
                self.assertTrue(prom1["ok"])
                self.assertTrue(raw_t1.exists(), "DISC1_T01.mkv must be preserved while S01E02 still references it!")
                self.assertTrue(raw_t2.exists())

                # Promote stitched S01E02 -> passes derived-container CRC32 verification AND purges BOTH raw sources!
                prom2 = client.post(f"/api/v1/items/{ep2_id}/promote", json={"force": True}).json()
                self.assertTrue(prom2["ok"])
                self.assertFalse(
                    raw_t1.exists(), "DISC1_T01.mkv should be purged after final dependent segment promotes"
                )
                self.assertFalse(raw_t2.exists(), "DISC1_T02.mkv should be purged after stitched episode promotes")

        # Confirm both promoted episodes exist in Processed library
        promoted_mkvs = sorted(p.name for p in self.cfg.processed_dir.rglob("*.mkv"))
        self.assertEqual(len(promoted_mkvs), 2)
        self.assertTrue(any("Mystery Show (2021) - S01E01 -" in n for n in promoted_mkvs))
        self.assertTrue(any("Mystery Show (2021) - S01E02 -" in n for n in promoted_mkvs))

    # ------------------------------------------------------------------
    # 5. Deterministic Offline Folder Solver Fallback
    # ------------------------------------------------------------------
    def test_deterministic_offline_folder_solver_resolves_unique_assignment(self):
        cands = [
            {
                "id": "S02E01",
                "season_number": 2,
                "episode_number": 1,
                "title": "Galactic Heist",
                "runtime": 24,
                "overview": "Spike steals the bounty aboard the casino cruiser.",
            },
            {
                "id": "S02E02",
                "season_number": 2,
                "episode_number": 2,
                "title": "Venus Waltz",
                "runtime": 24,
                "overview": "Faye visits the floating Venus biosphere.",
            },
        ]
        t_a = self.cfg.source_dir / "DISC_TRACK_A.mkv"
        t_b = self.cfg.source_dir / "DISC_TRACK_B.mkv"
        _synthesize_real_mkv(self.cfg, t_a, duration_sec=2.0)
        _synthesize_real_mkv(self.cfg, t_b, duration_sec=2.0)

        self._stage_synthetic_tv_item(
            t_a,
            "dd4401",
            "Space Show",
            1999,
            2,
            1,
            "Guess",
            1440.0,
            "1\n00:00:01,000 --> 00:00:03,000\nWelcome to Venus Waltz in the floating Venus biosphere with Faye!\n",
            candidates_ranked=cands,
        )
        self._stage_synthetic_tv_item(
            t_b,
            "dd4402",
            "Space Show",
            1999,
            2,
            2,
            "Guess",
            1440.0,
            (
                "1\n00:00:01,000 --> 00:00:03,000\nGalactic Heist begins as Spike steals the bounty aboard the "
                "casino cruiser!\n"
            ),
            candidates_ranked=cands,
        )

        orch = RedroomWebOrchestrator(self.cfg)
        payload = orch._build_folder_context_payload(t_a)
        sol = orch.antigravity._solve_folder_offline_deterministic(payload, cands)
        res_map = sol["resolutions"]
        res_a = res_map.get("DISC_TRACK_A.mkv#dd4401") or res_map.get("DISC_TRACK_A.mkv")
        res_b = res_map.get("DISC_TRACK_B.mkv#dd4402") or res_map.get("DISC_TRACK_B.mkv")
        self.assertEqual(res_a["matched_id"], "S02E02")
        self.assertEqual(res_b["matched_id"], "S02E01")


if __name__ == "__main__":
    unittest.main()
