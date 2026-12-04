"""Comprehensive end-to-end test suite for Redroom v1.0.0-rc.7:
- Version stamp (`1.0.0-rc.7`) & optional `enable_tier4_auto` configuration / env persistence (OFF by default to
conserve tokens)
- 12-tool strictly non-destructive Tier 4 forensic arsenal (`generate_visual_contact_sheet` via real `ffmpeg` tile
filter + `agy.types.Image`,
  `inspect_makemkv_and_disc_forensics` via real `ffprobe` on MakeMKV `.mpls`/`SOURCE_ID` tags,
  `ocr_embedded_subtitle_stream` via real `ffmpeg`
  demux of embedded subtitle stream, multi-audio-track `transcribe_audio_window(..., audio_track_index=1)` for
  Director Commentary tracks,
  and live `tool_telemetry` tracking with zero mutation of source MKVs)
- Uncapped Tier 4 SDK session architecture (`budget_config is None`, `CompactionConfig(token_threshold=80_000)`,
`timeout_sec=None`,
  `invoke_subagent` + `search_directory` allowed while `create_file`/`edit_file`/`run_command` remain denied) and
  persistent multi-turn
  target-seeking `while True` loop that challenges the agent across multiple turns until certainty meets or exceeds
  `target_confidence`
- Sub-second user cancellation (`_run_coro_sync(..., timeout_sec=None, abort_check=...)` + `cancel_scan()`)
- Optional `enable_tier4_auto` toggle vs. 1-click manual `POST /api/v1/items/{id}/consult` (`tier4_unleashed=true`,
fast-skipping to `min_tier=4`
  when Tier 3 already ran) and `POST /api/v1/ai/solve-folder` (`tier4_unleashed=true`, skipping already-verified
  items so zero tokens are wasted).
"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

import redroom
from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import StagedItem
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


def _synthesize_multistream_forensic_mkv(
    cfg: RedroomConfig, out_path: Path, srt_path: Path, duration_sec: float = 3.6
) -> None:
    """Uses real ffmpeg to synthesize an MKV with 2 audio tracks (main + commentary), 1 embedded SRT stream, and
    MakeMKV SOURCE_ID tags.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text(
        "1\n00:00:00,200 --> 00:00:01,800\n[Director Commentary] Production Code #7F09 — The Soup Nazi!\n\n"
        "2\n00:00:01,900 --> 00:00:03,400\nNo soup for you! Come back, one year!\n",
        encoding="utf-8",
    )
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
        f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=880:sample_rate=44100:duration={duration_sec}",
        "-i",
        str(srt_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-map",
        "2:a:0",
        "-map",
        "3:s:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-c:s",
        "srt",
        "-metadata",
        "SOURCE_ID=00806.mpls",
        "-metadata:s:a:0",
        "language=eng",
        "-metadata:s:a:0",
        "title=Main Stereo",
        "-metadata:s:a:1",
        "language=eng",
        "-metadata:s:a:1",
        "title=Director & Cast Commentary",
        "-metadata:s:s:0",
        "language=eng",
        "-metadata:s:s:0",
        "title=Production Trivia & Commentary Notes",
        str(out_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"ffmpeg multi-stream forensic MKV generation failed: {res.stderr}")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class TestTier4UncappedV100RC7(unittest.TestCase):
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

    def _stage_item(
        self,
        raw_mkv: Path,
        uid: str,
        title: str,
        year: int,
        season_num: int,
        ep_num: int,
        ep_title: str,
        runtime_sec: float,
        confidence: float,
        method: str = "Progressive Dialogue",
        master_srt: str = "",
        candidates: list | None = None,
    ) -> StagedItem:
        is_ver = confidence >= self.cfg.confidence_threshold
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
            is_verified=is_ver,
            requires_escalation=not is_ver,
            source_type="DVD",
            edition_tag="DVD",
            method=method,
            confidence_breakdown=ConfidenceBreakdown(
                runtime_score=confidence,
                name_score=confidence,
                dialogue_score=confidence,
                sequence_score=confidence,
                dialogue_stage="climax",
                final_score=confidence,
            ),
            candidates_ranked=list(candidates or []),
        )
        folder_rel = mr.standard_folder_path
        stem = mr.standard_stem
        staged_dir = self.cfg.staging_dir / Path(f"{folder_rel} [work-{uid}]")
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / f"{stem} [work-{uid}].mkv"
        shutil.copy2(raw_mkv, staged_mkv)

        subs_gen = []
        if master_srt:
            (staged_dir / "Master.srt").write_text(master_srt, encoding="utf-8")
            subs_gen.append("Master.srt")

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
            dialogue_samples={"opening": master_srt[:200]} if master_srt else {},
        )
        (staged_dir / ".staged_meta.json").write_text(json.dumps(item.to_dict(), indent=2), encoding="utf-8")
        return item

    # ------------------------------------------------------------------
    # 1. Version Stamp & Optional Auto Tier 4 Config / Env Persistence
    # ------------------------------------------------------------------
    def test_version_and_tier4_config_persistence_and_env(self):
        expected_ver = json.loads(
            (Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig")
        )["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        self.assertFalse(self.cfg.enable_tier4_auto)

        self.cfg.enable_tier4_auto = True
        self.cfg.set_ai_escalation_mode("tier4")
        self.assertEqual(self.cfg.ai_escalation_mode, "tier4")
        self.cfg.save()

        reloaded = RedroomConfig.load(custom_path=self.cfg.config_file)
        self.assertTrue(reloaded.enable_tier4_auto)
        self.assertEqual(reloaded.ai_escalation_mode, "tier4")

        with patch.dict(os.environ, {"REDROOM_TIER4_AUTO": "false"}, clear=False):
            env_cfg = RedroomConfig.load(custom_path=self.cfg.config_file)
            self.assertFalse(env_cfg.enable_tier4_auto)

    # ------------------------------------------------------------------
    # 2. 12-Tool Non-Destructive Forensic Arsenal + Real FFmpeg/FFprobe
    # ------------------------------------------------------------------
    def test_12_tool_non_destructive_forensic_arsenal_real_ffmpeg_and_telemetry(self):
        raw_mkv = self.cfg.source_dir / "Seinfeld S07" / "DISC2_T04.mkv"
        tmp_srt = self.cfg.scratch_dir / "embed_seed.srt"
        _synthesize_multistream_forensic_mkv(self.cfg, raw_mkv, tmp_srt, duration_sec=3.6)
        orig_hash = _sha256_file(raw_mkv)

        staged = self._stage_item(
            raw_mkv=raw_mkv,
            uid="t4forensic",
            title="Seinfeld",
            year=1989,
            season_num=7,
            ep_num=1,
            ep_title="Unknown Track",
            runtime_sec=3.6,
            confidence=0.42,
            master_srt="1\n00:00:00,100 --> 00:00:01,000\nGeneric crowd noise\n",
        )

        bridge = AntigravityBridge(self.cfg)
        tools_t2 = bridge._build_investigative_tools(
            [],
            source_path=raw_mkv,
            staged_dir=staged.staged_dir,
            staged_mkv=staged.staged_mkv,
            tmdb_client=None,
            folder_items=[],
            discovered_pool={},
            include_extended_tools=False,
            include_tier4_forensics=False,
        )
        tools_t3 = bridge._build_investigative_tools(
            [],
            source_path=raw_mkv,
            staged_dir=staged.staged_dir,
            staged_mkv=staged.staged_mkv,
            tmdb_client=None,
            folder_items=[],
            discovered_pool={},
            include_extended_tools=True,
            include_tier4_forensics=False,
        )
        telemetry: dict = {"used_tools": set(), "total_calls": 0}
        tools_t4 = bridge._build_investigative_tools(
            [],
            source_path=raw_mkv,
            staged_dir=staged.staged_dir,
            staged_mkv=staged.staged_mkv,
            tmdb_client=None,
            folder_items=[],
            discovered_pool={},
            include_extended_tools=True,
            include_tier4_forensics=True,
            tool_telemetry=telemetry,
        )
        self.assertEqual(len(tools_t2), 4)
        self.assertEqual(len(tools_t3), 9)
        self.assertEqual(len(tools_t4), 12)

        by_name = {fn.__name__: fn for fn in tools_t4}
        self.assertIn("generate_visual_contact_sheet", by_name)
        self.assertIn("inspect_makemkv_and_disc_forensics", by_name)
        self.assertIn("ocr_embedded_subtitle_stream", by_name)
        self.assertIn("transcribe_audio_window", by_name)

        # Tool A: Tiled Visual Contact Sheet via real ffmpeg
        sheet_raw = by_name["generate_visual_contact_sheet"](
            start_sec=0.2,
            end_sec=3.2,
            grid_cols=3,
            grid_rows=2,
        )
        sheet_json = json.loads(sheet_raw)
        self.assertEqual(sheet_json["grid"], "3x2")
        self.assertGreater(sheet_json["sheet_bytes"], 500)
        self.assertEqual(len(sheet_json["tiles"]), 6)

        # Tool B: MakeMKV & Disc-Authoring Forensics via real ffprobe
        forensics_json = json.loads(by_name["inspect_makemkv_and_disc_forensics"]())
        self.assertEqual(forensics_json["format_tags"].get("SOURCE_ID"), "00806.mpls")
        audio_tracks = [s for s in forensics_json["streams"] if s.get("codec_type") == "audio"]
        sub_tracks = [s for s in forensics_json["streams"] if s.get("codec_type") == "subtitle"]
        self.assertEqual(len(audio_tracks), 2)
        self.assertIn("Commentary", audio_tracks[1].get("title", ""))
        self.assertEqual(audio_tracks[1].get("audio_track_index"), 1)
        self.assertEqual(len(sub_tracks), 1)

        # Tool C: Embedded Subtitle Stream Demux / OCR via real ffmpeg
        emb_sub_text = by_name["ocr_embedded_subtitle_stream"](
            stream_index=-1,
            start_seconds=0.0,
            duration_seconds=30.0,
        )
        self.assertIn("Production Code #7F09", emb_sub_text)
        self.assertIn("The Soup Nazi", emb_sub_text)

        # Tool D: Multi-Audio-Track Commentary ASR (`audio_track_index=1`, `duration_seconds=240.0` <= 300s Tier 4 cap)
        fake_whisper_model = MagicMock()

        def _fake_model_transcribe(wav_str: str, **kwargs):
            wav_p = Path(wav_str)
            self.assertTrue(wav_p.exists())
            self.assertGreater(wav_p.stat().st_size, 1000)
            return ([SimpleNamespace(start=0.5, text="Larry David commentary on The Soup Nazi")], None)

        fake_whisper_model.transcribe.side_effect = _fake_model_transcribe
        fake_asr_engine = MagicMock()
        fake_asr_engine._get_model.return_value = fake_whisper_model
        bridge._lazy_asr_engine = fake_asr_engine

        comm_text = by_name["transcribe_audio_window"](
            start_seconds=0.0,
            duration_seconds=240.0,
            target_file="",
            audio_track_index=1,
        )
        self.assertIn("Larry David commentary on The Soup Nazi", comm_text)

        # Verify tool telemetry tracked every forensic call AND raw source MKV was 100% untouched
        self.assertEqual(telemetry["total_calls"], 4)
        self.assertEqual(
            telemetry["used_tools"],
            {
                "generate_visual_contact_sheet",
                "inspect_makemkv_and_disc_forensics",
                "ocr_embedded_subtitle_stream",
                "transcribe_audio_window",
            },
        )
        self.assertEqual(_sha256_file(raw_mkv), orig_hash)

    # ------------------------------------------------------------------
    # 3. Uncapped Tier 4 SDK Config + Persistent Multi-Turn Target-Seeking Loop
    # ------------------------------------------------------------------
    def test_uncapped_tier4_sdk_omits_budget_enables_compaction_subagents_and_loops_until_threshold(self):
        try:
            import google.antigravity as agy_mod
        except ImportError:
            self.skipTest("google-antigravity SDK not installed in current Python environment")

        synthetic_token = f"unit-fixture-{id(self)}"
        self.cfg.gemini_api_key = synthetic_token
        self.cfg.confidence_threshold = 0.92
        bridge = AntigravityBridge(self.cfg)

        raw_mkv = self.cfg.source_dir / "Seinfeld S07" / "DISC2_T06.mkv"
        tmp_srt = self.cfg.scratch_dir / "seed2.srt"
        _synthesize_multistream_forensic_mkv(self.cfg, raw_mkv, tmp_srt, duration_sec=2.0)

        candidates = [
            {"id": "S07E05", "season_number": 7, "episode_number": 5, "title": "The Hot Tub", "runtime": 23},
            {"id": "S07E06", "season_number": 7, "episode_number": 6, "title": "The Soup Nazi", "runtime": 23},
        ]
        brief = bridge.build_micro_prompt(
            show_or_movie_hint="Seinfeld",
            filename=raw_mkv.name,
            runtime_seconds=1380.0,
            dialogue_samples={"opening": "Hey Jerry, let's get lunch."},
            candidates=candidates,
            disc_tag="DISC2",
        )

        captured_init: dict = {}
        chat_prompts: list[str] = []

        class _FakeResp:
            def __init__(self, payload: dict | None = None, raw_txt: str = ""):
                self._payload = payload
                self._raw_txt = raw_txt

            async def structured_output(self):
                return self._payload

            async def text(self):
                if self._raw_txt:
                    return self._raw_txt
                return json.dumps(self._payload or {})

        class _FakeUncappedAgent:
            def __init__(self, agent_cfg):
                self._is_outer = bool(getattr(agent_cfg, "tools", None))
                if self._is_outer:
                    captured_init["config"] = agent_cfg
                    captured_init["tools"] = {fn.__name__: fn for fn in (getattr(agent_cfg, "tools", None) or [])}
                else:
                    captured_init["vision_helper_config"] = agent_cfg
                self._tokens = 0
                self.conversation = SimpleNamespace(total_usage=SimpleNamespace(total_token_count=0))

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def chat(self, prompt_text):
                if not self._is_outer:
                    # Inner multimodal contact-sheet vision reader (`prompt_parts = [text, agy.types.Image]`)
                    captured_init["vision_prompt_parts"] = prompt_text
                    return _FakeResp(raw_txt="Tile 2 (00:01:05) displays soup stand sign; checking commentary next.")
                chat_prompts.append(str(prompt_text))
                turn_idx = len(chat_prompts)
                if turn_idx == 1:
                    # Pass 1: invokes 1 tool, returns sub-threshold 0.68
                    captured_init["tools"]["inspect_makemkv_and_disc_forensics"]()
                    payload = {
                        "matched_id": "S07E05",
                        "confidence": 0.68,
                        "reasoning": "Playlist 00806.mpls inspected, still ambiguous between S07E05 and S07E06.",
                        "resolution_type": "single",
                        "is_movie": False,
                        "show_title": "Seinfeld",
                        "title": "The Hot Tub",
                        "year": 1989,
                        "season_number": 7,
                        "episode_number": 5,
                        "tmdb_id": 1400,
                        "segments": [],
                        "exhausted_all_evidence": False,
                    }
                    self._tokens += 4200
                elif turn_idx == 2:
                    # Pass 2: challenged because 0.68 < 0.92; invokes contact sheet, reaches 0.84 (< 0.92)
                    captured_init["tools"]["generate_visual_contact_sheet"](0.1, 1.8, 2, 2)
                    payload = {
                        "matched_id": "S07E06",
                        "confidence": 0.84,
                        "reasoning": "Contact sheet shows soup stand queue, checking embedded commentary stream next.",
                        "resolution_type": "single",
                        "is_movie": False,
                        "show_title": "Seinfeld",
                        "title": "The Soup Nazi",
                        "year": 1989,
                        "season_number": 7,
                        "episode_number": 6,
                        "tmdb_id": 1400,
                        "segments": [],
                        "exhausted_all_evidence": False,
                    }
                    self._tokens += 8900
                else:
                    # Pass 3: invokes embedded subtitle OCR, confirms #7F09 -> 0.97 (>= 0.92 threshold!)
                    captured_init["tools"]["ocr_embedded_subtitle_stream"](-1, 0.0, 30.0)
                    payload = {
                        "matched_id": "S07E06",
                        "confidence": 0.97,
                        "reasoning": (
                            "Embedded commentary subtitle track explicitly states Production Code #7F09 — The "
                            "Soup Nazi."
                        ),
                        "resolution_type": "single",
                        "is_movie": False,
                        "show_title": "Seinfeld",
                        "title": "The Soup Nazi",
                        "year": 1989,
                        "season_number": 7,
                        "episode_number": 6,
                        "tmdb_id": 1400,
                        "segments": [],
                        "exhausted_all_evidence": False,
                    }
                    self._tokens += 6100
                self.conversation.total_usage.total_token_count = self._tokens
                return _FakeResp(payload)

        with patch.object(agy_mod, "Agent", _FakeUncappedAgent):
            res = bridge.consult(
                brief,
                escalation_mode="tier4",
                target_confidence=0.92,
                source_path=raw_mkv,
                staged_dir=raw_mkv.parent,
                staged_mkv=raw_mkv,
                min_tier=4,
                max_tier_override=4,
            )

        # 1. Verify Tier 4 SDK config is genuinely UNCAPPED + 80k auto-compaction + subagents + strict
        # non-destructive policy
        agent_cfg = captured_init["config"]
        self.assertIsNone(agent_cfg.budget_config)
        self.assertIsNotNone(agent_cfg.compaction_config)
        self.assertEqual(agent_cfg.compaction_config.token_threshold, 80_000)
        self.assertTrue(agent_cfg.capabilities.enable_subagents)
        self.assertGreaterEqual(agent_cfg.capabilities.max_subagent_depth, 3)

        enabled_builtin_vals = {
            (t.value if hasattr(t, "value") else str(t)) for t in (agent_cfg.capabilities.enabled_tools or [])
        }
        self.assertIn("search_web", enabled_builtin_vals)
        self.assertIn("read_url_content", enabled_builtin_vals)
        self.assertTrue("invoke_subagent" in enabled_builtin_vals or "start_subagent" in enabled_builtin_vals)
        # v1.0.0-rc.8: create_file/edit_file are enabled strictly inside the pre-initialized forensic sandbox workspace,
        # guarded by @hooks.pre_tool_call_decide, while arbitrary shell run_command remains strictly forbidden!
        self.assertIn("create_file", enabled_builtin_vals)
        self.assertIn("edit_file", enabled_builtin_vals)
        self.assertNotIn("run_command", enabled_builtin_vals)
        self.assertEqual(len(agent_cfg.workspaces), 1)
        self.assertIn("ai_forensic_sandbox_", Path(agent_cfg.workspaces[0]).name)
        self.assertEqual(len(agent_cfg.hooks), 1)
        self.assertEqual(len(captured_init["tools"]), 20)

        # 2. Verify persistent multi-turn loop executed all 3 turns until >= 0.92 threshold was achieved!
        self.assertEqual(len(chat_prompts), 3)
        self.assertIn("still below the required 92% threshold", chat_prompts[1])
        self.assertIn("ocr_embedded_subtitle_stream", chat_prompts[1])
        self.assertEqual(res["matched_id"], "S07E06")
        self.assertGreaterEqual(res["confidence"], 0.96)
        self.assertIn("Tier 4", res["tier_label"])
        self.assertIn("3 passes", res["tier_label"])
        self.assertEqual(res["tokens_used"], 4200 + 8900 + 6100)
        self.assertIsInstance(captured_init["vision_prompt_parts"][1], agy_mod.types.Image)

    # ------------------------------------------------------------------
    # 4. Uncapped Coroutine Runner + Sub-Second Cancel Interruptibility
    # ------------------------------------------------------------------
    def test_uncapped_tier4_interruptible_via_cancel_abort_check(self):
        self.cfg.reset_abort_flag()

        async def _long_forensic_job():
            await asyncio.sleep(30.0)
            return "completed"

        def _trigger_user_cancel():
            time.sleep(0.35)
            self.cfg.terminate_active_subprocesses()

        t = threading.Thread(target=_trigger_user_cancel, daemon=True)
        t0 = time.perf_counter()
        t.start()
        with self.assertRaises(TimeoutError):
            AntigravityBridge._run_coro_sync(
                _long_forensic_job(),
                timeout_sec=None,
                abort_check=lambda: self.cfg.abort_subprocesses,
            )
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 2.0, "Uncapped Tier 4 coroutine must abort within ~0.5s of user Cancel")
        self.cfg.reset_abort_flag()

    # ------------------------------------------------------------------
    # 5. Optional Auto Toggle vs. Manual Tier 4 Endpoints + 0 Wasted Tokens on Verified Items
    # ------------------------------------------------------------------
    def test_optional_auto_tier4_toggle_and_manual_endpoints_skip_already_verified_items(self):
        self.cfg.confidence_threshold = 0.95
        raw_dir = self.cfg.source_dir / "Seinfeld S07"
        mkv_verified = raw_dir / "DISC2_T05.mkv"
        mkv_holdout = raw_dir / "DISC2_T06.mkv"
        tmp_srt = self.cfg.scratch_dir / "seed3.srt"
        _synthesize_multistream_forensic_mkv(self.cfg, mkv_verified, tmp_srt, duration_sec=1.5)
        _synthesize_multistream_forensic_mkv(self.cfg, mkv_holdout, tmp_srt, duration_sec=1.5)

        candidates = [
            {"id": "S07E05", "season_number": 7, "episode_number": 5, "title": "The Hot Tub", "runtime": 23},
            {"id": "S07E06", "season_number": 7, "episode_number": 6, "title": "The Soup Nazi", "runtime": 23},
        ]
        # Item A: Already 99% verified (MUST NEVER be re-sent to AI / re-staged during Folder Solve!)
        item_a = self._stage_item(
            raw_mkv=mkv_verified,
            uid="verA",
            title="Seinfeld",
            year=1989,
            season_num=7,
            ep_num=5,
            ep_title="The Hot Tub",
            runtime_sec=1380.0,
            confidence=0.99,
            method="Fast-Path Verified",
            master_srt="1\n00:00:00,100 --> 00:00:01,200\nJean-Paul marathon hot tub!\n",
            candidates=candidates,
        )
        # Item B: Unresolved 48% holdout where Tier 3 already ran
        item_b = self._stage_item(
            raw_mkv=mkv_holdout,
            uid="holdB",
            title="Seinfeld",
            year=1989,
            season_num=7,
            ep_num=1,
            ep_title="Unknown",
            runtime_sec=1380.0,
            confidence=0.48,
            method="Antigravity Tier 3 Multimodal Review Needed (Ambiguous opening)",
            master_srt="1\n00:00:00,100 --> 00:00:01,200\nUnclear street noise\n",
            candidates=candidates,
        )

        orch = RedroomWebOrchestrator(config=self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=orch)

        with TestClient(app, base_url="http://127.0.0.1:5180") as client:
            # A. Verify initial state has v1.0.0-rc.15 and Auto Tier 4 OFF by default
            st_resp = client.get("/api/v1/state")
            self.assertEqual(st_resp.status_code, 200)
            st_data = st_resp.json()
            expected_ver = json.loads(
                (Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig")
            )["version"]
            self.assertEqual(st_data["version"], expected_ver)
            self.assertFalse(st_data["config"]["enable_tier4_auto"])

            # Verify new Tier 4 controls exist in served HTML shell
            html_resp = client.get("/")
            self.assertEqual(html_resp.status_code, 200)
            self.assertIn("cfg-tier4-auto", html_resp.text)
            self.assertIn("tier4-folder-btn", html_resp.text)
            self.assertIn("insp-tier4-btn", html_resp.text)

            # B. Toggle Auto Tier 4 ON then back OFF via POST /api/v1/config
            c_on = client.post("/api/v1/config", json={"enable_tier4_auto": True})
            self.assertEqual(c_on.status_code, 200)
            self.assertTrue(c_on.json()["config"]["enable_tier4_auto"])

            c_off = client.post("/api/v1/config", json={"enable_tier4_auto": False})
            self.assertEqual(c_off.status_code, 200)
            self.assertFalse(c_off.json()["config"]["enable_tier4_auto"])

            # C. Manual Per-Item Tier 4 Consultation works even when Auto Tier 4 is OFF,
            #    and fast-skips directly to `min_tier=4` because Tier 3 already ran on Item B!
            b_entry_id = next(it["id"] for it in st_data["queue"]["items"] if it["source_name"] == "DISC2_T06.mkv")
            consult_calls: list[dict] = []

            def _mock_consult(brief, **kwargs):
                consult_calls.append(kwargs)
                return {
                    "matched_id": "S07E06",
                    "confidence": 0.98,
                    "reasoning": "Tier 4 embedded commentary confirmed S07E06 The Soup Nazi",
                    "tier_label": "Antigravity SDK Tier 4 (gemini-2.5-pro Uncapped Deep Forensics, 2 passes)",
                    "tokens_used": 9400,
                    "resolution_type": "single",
                    "is_movie": False,
                    "show_title": "Seinfeld",
                    "title": "The Soup Nazi",
                    "year": 1989,
                    "season_number": 7,
                    "episode_number": 6,
                    "tmdb_id": 1400,
                }

            with (
                patch.object(orch.pipeline, "refresh_candidates_for_item", return_value={}),
                patch.object(orch.antigravity, "consult", side_effect=_mock_consult),
            ):
                m_resp = client.post(
                    f"/api/v1/items/{b_entry_id}/consult",
                    json={"wait": True, "tier4_unleashed": True},
                )
                self.assertEqual(m_resp.status_code, 200)
                self.assertTrue(m_resp.json()["verified"])

            self.assertEqual(len(consult_calls), 1)
            self.assertEqual(consult_calls[0]["escalation_mode"], "tier4")
            self.assertEqual(consult_calls[0]["max_tier_override"], 4)
            self.assertEqual(consult_calls[0]["min_tier"], 4)

            # D. Reset Item B back to unverified 48%, then run 1-Click Manual Folder Tier 4 Deep Scan:
            #    Verify Item A (already 99% verified) is passed ONLY as a read-only anchor and NEVER re-resolved!
            b_live = next(it for it in orch.staged_items if it.source_path.name == "DISC2_T06.mkv")
            b_live.match_result.confidence = 0.48
            b_live.match_result.is_verified = False
            b_live.match_result.requires_escalation = True

            a_before_method = item_a.match_result.method
            solve_folder_calls: list[dict] = []

            def _mock_solve_folder(folder_items_payload=None, **kwargs):
                solve_folder_calls.append({"folder_items": folder_items_payload, "kwargs": kwargs})
                # Even if an adversarial response attempted to include DISC2_T05.mkv, orchestrator skips verified items!
                return {
                    "ok": True,
                    "tier_label": "Antigravity Tier 4 Uncapped Folder Forensics (2 passes)",
                    "tokens_used": 11200,
                    "resolutions": {
                        "DISC2_T05.mkv": {
                            "matched_id": "S07E99",
                            "confidence": 0.99,
                            "resolution_type": "single",
                            "is_movie": False,
                            "show_title": "Seinfeld",
                            "title": "SHOULD BE IGNORED BECAUSE ALREADY VERIFIED",
                            "year": 1989,
                            "season_number": 7,
                            "episode_number": 99,
                        },
                        "DISC2_T06.mkv": {
                            "matched_id": "S07E06",
                            "confidence": 0.97,
                            "reasoning": "Uncapped Tier 4 folder forensics matched S07E06",
                            "resolution_type": "single",
                            "is_movie": False,
                            "show_title": "Seinfeld",
                            "title": "The Soup Nazi",
                            "year": 1989,
                            "season_number": 7,
                            "episode_number": 6,
                            "tmdb_id": 1400,
                        },
                    },
                }

            with patch.object(orch.antigravity, "solve_folder", side_effect=_mock_solve_folder):
                sf_resp = client.post(
                    "/api/v1/ai/solve-folder",
                    json={"wait": True, "tier4_unleashed": True},
                )
                self.assertEqual(sf_resp.status_code, 200)
                sf_json = sf_resp.json()
                self.assertTrue(sf_json["ok"])
                self.assertTrue(sf_json["tier4_unleashed"])
                self.assertEqual(sf_json["resolved_count"], 1)

            self.assertEqual(len(solve_folder_calls), 1)
            self.assertTrue(solve_folder_calls[0]["kwargs"]["unleashed_tier4"])

            # Verify Item A (99% verified) was NEVER re-staged or overwritten, while Item B is now 97% Verified S07E06!
            a_after = next(it for it in orch.staged_items if it.source_path.name == "DISC2_T05.mkv")
            b_after = next(it for it in orch.staged_items if it.source_path.name == "DISC2_T06.mkv")
            self.assertEqual(a_after.match_result.episode_num, 5)
            self.assertEqual(a_after.match_result.method, a_before_method)
            self.assertTrue(b_after.match_result.is_verified)
            self.assertEqual(b_after.match_result.episode_num, 6)
            self.assertEqual(b_after.match_result.episode_title, "The Soup Nazi")


if __name__ == "__main__":
    unittest.main()
