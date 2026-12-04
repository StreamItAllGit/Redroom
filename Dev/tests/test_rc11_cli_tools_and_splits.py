"""Comprehensive regression & integration suite for Redroom v1.0.0-rc.11:
- LocalASREngine `transcribe_wav_window()`, `transcribe_wav_file()`, `_get_model()`, CUDA->CPU fallback, and
`transcribe_audio_window()`
- Ephemeral `ForensicLoopbackBridge` + real subprocess `run_forensic_tool.py` CLI tool execution (Tier 3 12
read-only tools vs. Tier 4 20 full sandbox tools)
- `_invoke_agy_cli()` `--mode auto --dangerously-skip-permissions`, live line streaming, and 5-second thinking heartbeat
- `_is_valid_topology_resolution()` & `_extract_segment_bounds_sec()` validation across `start_sec`/`end_sec` and
`start_timestamp`/`end_timestamp`
- Tier 4 CLI multi-pass uncapped loop recovering automatically when Pass #1 returns malformed `split_segments`
timestamps
- `_execute_ai_split_segments()` `{start_sec, end_sec}` support, missing-episode deduplication across verified
staged items AND promoted library files, mid-file keyframe SRT slicing, 100%-redundant Play-All hold, and
`force_split=True` override
- Smart `MediaPipeline.has_individual_disc_episode_siblings()` missing-`C1` gap & `expected_episode_count` detection
- Direct `min_tier=4` jump on `tier4_unleashed=True` and fast cached `inspect_disc_folder_topology()` without
redundant sibling probing.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.asr import LocalASREngine
from redroom.core.config import RedroomConfig
from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import Prober
from redroom.web.orchestrator import RedroomWebOrchestrator


def _synthesize_real_mkv(cfg: RedroomConfig, out_path: Path, duration_sec: float, freq_hz: int = 440) -> None:
    """Uses real ffmpeg to generate a fast, valid H.264 + AAC Matroska MKV with 0.5s keyframes."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = str(getattr(cfg, "ffmpeg_path", None) or shutil.which("ffmpeg") or "ffmpeg")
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


class TestRC11CLIToolsAndSplits(unittest.TestCase):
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
        self.cfg.enable_asr_fallback = False
        self.cfg.confidence_threshold = 0.98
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
        srt_text: str = "",
        is_verified: bool = False,
        confidence: float = 0.35,
        method: str = "Redundant Play-All Compilation",
    ) -> StagedItem:
        mr = MatchResult(
            matched=True,
            confidence=confidence,
            is_verified=is_verified,
            requires_escalation=not is_verified,
            is_movie=False,
            title=title,
            year=year,
            season_num=season_num,
            episode_num=ep_num,
            episode_title=ep_title,
            tmdb_id=2391,
            tvdb_id=71181,
            source_type="DVD",
            edition_tag="Original",
            method=method,
            candidates_ranked=[],
            confidence_breakdown=ConfidenceBreakdown(
                base_score=confidence,
                final_score=confidence,
                verdict="AUTO_MATCH" if is_verified else "ESCALATE",
            ),
        )
        ep_part = f"S{season_num:02d}E{ep_num:02d} - {ep_title}" if ep_num > 0 else f"S{season_num:02d}E00"
        can_stem = f"{title} ({year}) - {ep_part} - DVD (Original)"
        can_rel = str(Path("TV Shows") / f"{title} ({year})" / f"Season {season_num:02d}")
        target_dir = self.cfg.staging_dir / can_rel / f"{can_stem} [work-{uid}]"
        target_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = target_dir / f"{can_stem} [work-{uid}].mkv"
        shutil.copy2(raw_mkv, staged_mkv)
        subs = []
        if srt_text:
            (target_dir / "Master.srt").write_text(srt_text, encoding="utf-8")
            subs.append("Master.srt")
        st = StagedItem(
            source_path=raw_mkv,
            staged_dir=target_dir,
            staged_mkv=staged_mkv,
            match_result=mr,
            subtitles_generated=subs,
            runtime_seconds=runtime_sec,
            dialogue_samples={},
            working_uid=uid,
            canonical_stem=can_stem,
            canonical_folder_path=can_rel,
        )
        (target_dir / ".staged_meta.json").write_text(json.dumps(st.to_dict(), indent=2), encoding="utf-8")
        return st

    def test_01_local_asr_engine_window_and_bridge_tool(self):
        """Verifies LocalASREngine.transcribe_wav_window(), _get_model(), CUDA->CPU fallback, and bridge
        transcribe_audio_window().
        """
        mkv_p = self.cfg.source_dir / "asr_window_test.mkv"
        _synthesize_real_mkv(self.cfg, mkv_p, duration_sec=4.0)

        asr = LocalASREngine(self.cfg)
        mock_gpu_model = MagicMock()
        mock_gpu_model.transcribe.side_effect = RuntimeError("Library cublas64_12.dll is not found")
        mock_cpu_model = MagicMock()
        mock_cpu_model.transcribe.return_value = (
            [SimpleNamespace(start=0.5, end=2.2, text=" Welcome back kiddies to Tales from the Crypt! ")],
            SimpleNamespace(language="en"),
        )

        with patch("ctranslate2.get_cuda_device_count", return_value=1):
            with patch("faster_whisper.WhisperModel", side_effect=[mock_gpu_model, mock_cpu_model]):
                self.assertIs(asr._get_model(), mock_gpu_model)
                bridge = AntigravityBridge(self.cfg)
                bridge._lazy_asr_engine = asr
                tools = bridge._build_investigative_tools(
                    srt_entries=[],
                    source_path=mkv_p,
                    tmdb_client=None,
                    discovered_pool={},
                    include_extended_tools=True,
                )
                t_map = {fn.__name__: fn for fn in tools}
                out_txt = t_map["transcribe_audio_window"](start_seconds=1.0, duration_seconds=2.5)

        self.assertNotIn("has no attribute '_get_model'", out_txt)
        self.assertIn("Welcome back kiddies to Tales from the Crypt!", out_txt)
        self.assertIn("[00:00:02]", out_txt)  # 1.0s offset + 0.5s -> ~1.5s -> 00:00:02

    def test_02_loopback_ipc_bridge_tier3_readonly_vs_tier4_full(self):
        """Verifies real subprocess `run_forensic_tool.py`, Tier 3/4 tool split, and token auth."""
        mkv_p = self.cfg.source_dir / "TALES DISC 1-B1.mkv"
        _synthesize_real_mkv(self.cfg, mkv_p, duration_sec=3.0)
        logs: list[str] = []
        bridge = AntigravityBridge(self.cfg, log_callback=logs.append)
        py_exe = self.cfg.resolve_forensic_tool_binary("python") or Path(sys.executable)
        self.assertFalse(str(py_exe).lower().endswith("pythonw.exe"))

        # 1. Tier 3 Read-Only Sandbox (12 investigative tools, zero write/script/binary sandbox tools)
        with ForensicSandboxSession(
            self.cfg,
            target_mkv=mkv_p,
            log_callback=logs.append,
            sandbox_mode="tier3_readonly",
        ) as t3_sb:
            t3_tools = bridge._build_investigative_tools(
                srt_entries=[],
                source_path=mkv_p,
                tmdb_client=None,
                discovered_pool={},
                include_extended_tools=True,
                include_tier4_forensics=True,
                forensic_sandbox=None,
                vision_artifact_dir=t3_sb.out_dir,
            )
            self.assertEqual(len(t3_tools), 12)
            ipc3 = t3_sb.attach_cli_tool_bridge(t3_tools, tier=3)
            runner3 = t3_sb.context_dir / "run_forensic_tool.py"
            self.assertTrue(runner3.exists())

            # Unauthenticated request must fail with 403
            req_unauth = urllib.request.Request(f"{ipc3.url}/tools", method="GET")
            with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                urllib.request.urlopen(req_unauth, timeout=5)
            self.assertEqual(ctx_err.exception.code, 403)

            # `--list` via real subprocess
            r_list = subprocess.run([str(py_exe), str(runner3), "--list"], capture_output=True, text=True, timeout=15)
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            self.assertIn("inspect_container_and_chapters", r_list.stdout)
            self.assertNotIn("sandbox_write_file", r_list.stdout)

            # Valid read-only tool call
            r_ch = subprocess.run(
                [str(py_exe), str(runner3), "inspect_container_and_chapters"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(r_ch.returncode, 0, r_ch.stderr)
            ch_json = json.loads(r_ch.stdout)
            self.assertEqual(ch_json["filename"], "TALES DISC 1-B1.mkv")
            self.assertEqual(ipc3.call_count, 1)

            # Frame extraction saves viewable image inside sandbox/out in CLI mode
            r_vis = subprocess.run(
                [str(py_exe), str(runner3), "extract_video_frames_for_vision", "--timestamps_csv", "0.5"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(r_vis.returncode, 0, r_vis.stderr)
            vis_json = json.loads(r_vis.stdout)
            saved_img = Path(vis_json["frames"][0]["saved_image_path"])
            self.assertTrue(saved_img.exists())

            # Calling Tier 4 write tool in Tier 3 must be rejected cleanly
            r_blocked = subprocess.run(
                [str(py_exe), str(runner3), "sandbox_write_file", "--rel_path", "x.txt", "--content", "nope"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r_blocked.returncode, 1)
            self.assertIn("not available in Tier 3", r_blocked.stderr)

        self.assertTrue(any("🔧 [AI Tool (CLI)] Calling inspect_container_and_chapters" in ln for ln in logs))

        # 2. Tier 4 Full Sandbox (all 20 tools including `--args_json` without flag collision)
        with ForensicSandboxSession(
            self.cfg,
            target_mkv=mkv_p,
            log_callback=logs.append,
            sandbox_mode="tier4_full",
        ) as t4_sb:
            t4_tools = bridge._build_investigative_tools(
                srt_entries=[],
                source_path=mkv_p,
                tmdb_client=None,
                discovered_pool={},
                include_extended_tools=True,
                include_tier4_forensics=True,
                forensic_sandbox=t4_sb,
            )
            self.assertEqual(len(t4_tools), 20)
            t4_sb.attach_cli_tool_bridge(t4_tools, tier=4)
            runner4 = t4_sb.work_dir / "run_forensic_tool.py"

            r_wr = subprocess.run(
                [
                    str(py_exe),
                    str(runner4),
                    "sandbox_write_file",
                    "--path",
                    "@WORK/probe.txt",
                    "--content",
                    "forensic-ok",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r_wr.returncode, 0, r_wr.stderr)
            self.assertEqual((t4_sb.work_dir / "probe.txt").read_text(encoding="utf-8"), "forensic-ok")

            r_py = subprocess.run(
                [str(py_exe), str(runner4), "sandbox_run_python_script", "--code", "print(6 * 7)"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r_py.returncode, 0, r_py.stderr)
            self.assertIn("42", r_py.stdout)

            r_ff = subprocess.run(
                [
                    str(py_exe),
                    str(runner4),
                    "run_registered_media_tool",
                    "--tool_name",
                    "ffprobe",
                    "--args_json",
                    '["-version"]',
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r_ff.returncode, 0, r_ff.stderr)
            self.assertIn("ffprobe", r_ff.stdout.lower())

    def test_03_invoke_agy_cli_flags_streaming_and_5s_thinking_heartbeat(self):
        """Verifies `--mode auto --dangerously-skip-permissions`, live CLI line streaming, and 5s thinking heartbeat."""
        fake_cli_py = self.root / "fake_agy.py"
        fake_cli_py.write_text(
            textwrap.dedent(
                """\
                import json, sys, time
                assert "--mode" in sys.argv and "auto" in sys.argv, f"missing --mode auto: {sys.argv}"
                assert "--dangerously-skip-permissions" in sys.argv, f"missing skip-perms: {sys.argv}"
                print("Inspecting container chapters in sandbox...", flush=True)
                time.sleep(5.4)
                payload = {
                    "matched_id": "179292",
                    "resolution_type": "single",
                    "confidence": 0.99,
                    "title": "Fatal Caper",
                    "reasoning": "ok",
                }
                print(json.dumps(payload), flush=True)
                """
            ),
            encoding="utf-8",
        )
        fake_cmd = self.root / "fake_agy.cmd"
        py_exe = self.cfg.resolve_forensic_tool_binary("python") or Path(sys.executable)
        fake_cmd.write_text(f'@"{py_exe}" "{fake_cli_py}" %*\r\n', encoding="utf-8")

        logs: list[str] = []
        bridge = AntigravityBridge(self.cfg, log_callback=logs.append)
        bridge.antigravity_bin = fake_cmd

        res = bridge._invoke_agy_cli(
            "Test prompt",
            tier_label="AI Tier 4/4 Uncapped CLI",
            timeout=30.0,
            enable_agent_tools=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(any("💬 [AI Tier 4/4 Uncapped CLI] Inspecting container chapters" in ln for ln in logs), logs)
        self.assertTrue(any("⏳ [AI Tier 4/4 Uncapped CLI]" in ln and "thinking (" in ln for ln in logs), logs)

    def test_04_topology_validation_and_tier4_multipass_recovery(self):
        """Verifies `_is_valid_topology_resolution()` rejects degenerate `split_segments` and Tier 4 CLI loops to Pass
        #2.
        """
        # Missing timestamps
        self.assertFalse(
            AntigravityBridge._is_valid_topology_resolution(
                {
                    "matched_id": "179292",
                    "resolution_type": "split_segments",
                    "confidence": 1.0,
                    "segments": [{"episode_number": 1}, {"episode_number": 2}],
                },
                0.98,
            )
        )
        # Degenerate identical spans (0..7917 repeated)
        self.assertFalse(
            AntigravityBridge._is_valid_topology_resolution(
                {
                    "matched_id": "179292",
                    "resolution_type": "split_segments",
                    "confidence": 1.0,
                    "segments": [
                        {"start_sec": 0.0, "end_sec": 7917.1, "episode_number": 1},
                        {"start_sec": 0.0, "end_sec": 7917.1, "episode_number": 2},
                    ],
                },
                0.98,
            )
        )
        # Valid `start_sec`/`end_sec` multi-segment split
        self.assertTrue(
            AntigravityBridge._is_valid_topology_resolution(
                {
                    "matched_id": "179292",
                    "resolution_type": "split_segments",
                    "confidence": 0.99,
                    "segments": [
                        {"start_sec": 0.0, "end_sec": 1574.5, "episode_number": 1},
                        {"start_sec": 1574.5, "end_sec": 3120.0, "episode_number": 2},
                    ],
                },
                0.98,
            )
        )
        # Pydantic default `start_timestamp="00:00:00"` overridden by explicit `start_sec=1574.5`
        s_b, e_b = AntigravityBridge._extract_segment_bounds_sec(
            {"start_timestamp": "00:00:00", "end_timestamp": "", "start_sec": 1574.5, "end_sec": 3120.25}
        )
        self.assertAlmostEqual(s_b, 1574.5)
        self.assertAlmostEqual(e_b, 3120.25)

        # Tier 4 CLI multi-pass loop: Pass #1 returns malformed `split_segments` without timestamps; Pass #2 fixes it
        mkv_p = self.cfg.source_dir / "DISC 1-B1.mkv"
        _synthesize_real_mkv(self.cfg, mkv_p, duration_sec=3.0)
        fake_bin = self.root / "dummy_agy.cmd"
        fake_bin.write_text("@echo off\r\n", encoding="utf-8")

        bridge = AntigravityBridge(self.cfg)
        bridge.antigravity_bin = fake_bin
        brief = {
            "item": {"filename": mkv_p.name, "probed_runtime_min": 52.0},
            "candidates": [
                {
                    "id": "101",
                    "tmdb_id": 2391,
                    "show_title": "Tales from the Crypt",
                    "year": 1989,
                    "season_number": 7,
                    "episode_number": 1,
                    "title": "Fatal Caper",
                    "expected_min": 26.0,
                },
                {
                    "id": "102",
                    "tmdb_id": 2391,
                    "show_title": "Tales from the Crypt",
                    "year": 1989,
                    "season_number": 7,
                    "episode_number": 2,
                    "title": "Last Respects",
                    "expected_min": 26.0,
                },
            ],
        }
        pass_prompts: list[str] = []

        def _mock_cli(prompt: str, **kwargs):
            pass_prompts.append(prompt)
            if len(pass_prompts) == 1:
                bad = {
                    "matched_id": "101",
                    "resolution_type": "split_segments",
                    "confidence": 1.0,
                    "segments": [
                        {"matched_id": "101", "season_number": 7, "episode_number": 1},
                        {"matched_id": "102", "season_number": 7, "episode_number": 2},
                    ],
                    "reasoning": "Forgot timestamps on pass 1",
                }
                return subprocess.CompletedProcess(["agy"], 0, stdout=json.dumps(bad), stderr="")
            good = {
                "matched_id": "101",
                "resolution_type": "split_segments",
                "confidence": 0.99,
                "segments": [
                    {
                        "start_sec": 0.0,
                        "end_sec": 1560.25,
                        "matched_id": "101",
                        "season_number": 7,
                        "episode_number": 1,
                        "title": "Fatal Caper",
                    },
                    {
                        "start_sec": 1560.25,
                        "end_sec": 3120.5,
                        "matched_id": "102",
                        "season_number": 7,
                        "episode_number": 2,
                        "title": "Last Respects",
                    },
                ],
                "reasoning": "Verified chapter boundaries on pass 2",
            }
            return subprocess.CompletedProcess(["agy"], 0, stdout=json.dumps(good), stderr="")

        with patch.object(bridge, "_invoke_agy_cli", side_effect=_mock_cli):
            out_res = bridge.consult(
                brief,
                escalation_mode="tier4",
                target_confidence=0.98,
                source_path=mkv_p,
                allow_compilation_split=True,
                max_tier_override=4,
                min_tier=4,
            )

        self.assertEqual(len(pass_prompts), 2)
        self.assertIn("failed timestamp validation", pass_prompts[1])
        self.assertEqual(out_res["tier_used"], 4)
        self.assertIn("2 passes", out_res["tier_label"])
        self.assertEqual(out_res["segments"][0]["start_timestamp"], "00:00:00.000")
        self.assertEqual(out_res["segments"][1]["start_timestamp"], "00:26:00.250")

    def test_05_split_segments_start_sec_deduplication_and_force_split(self):
        """Verifies `{start_sec, end_sec}` splitting, deduplication against staged + promoted episodes, 100%-redundant
        hold, and `force_split=True`.
        """
        comp_mkv = self.cfg.source_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv"
        _synthesize_real_mkv(self.cfg, comp_mkv, duration_sec=9.0)
        ep1_mkv = self.cfg.source_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-C1.mkv"
        _synthesize_real_mkv(self.cfg, ep1_mkv, duration_sec=3.0)

        master_srt = textwrap.dedent(
            """\
            1
            00:00:00,600 --> 00:00:02,200
            Dialogue inside Episode One Fatal Caper.

            2
            00:00:03,700 --> 00:00:05,300
            Dialogue inside Episode Two Last Respects.

            3
            00:00:06,700 --> 00:00:08,400
            Dialogue inside Episode Three A Slight Case of Murder.
            """
        )

        # S07E01 is already verified in staging
        self._stage_item(
            ep1_mkv,
            uid="ep1ver",
            title="Tales from the Crypt",
            year=1989,
            season_num=7,
            ep_num=1,
            ep_title="Fatal Caper",
            runtime_sec=3.0,
            is_verified=True,
            confidence=1.0,
            method="Verified C1",
        )
        # S07E03 is ALREADY PROMOTED in `processed_dir / TV Shows / Tales from the Crypt (1989) / Season 07`!
        prom_season_dir = self.cfg.processed_dir / "TV Shows" / "Tales from the Crypt (1989)" / "Season 07"
        prom_season_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            ep1_mkv, prom_season_dir / "Tales from the Crypt (1989) - S07E03 - A Slight Case of Murder - DVD.mkv"
        )

        comp_item = self._stage_item(
            comp_mkv,
            uid="b1comp",
            title="Tales from the Crypt",
            year=1989,
            season_num=7,
            ep_num=0,
            ep_title="Play-All Compilation",
            runtime_sec=9.0,
            srt_text=master_srt,
            is_verified=False,
            confidence=0.35,
        )

        orch = RedroomWebOrchestrator(self.cfg)

        # Verify `_build_folder_context_payload` surfaces the promoted S07E03 anchor!
        dossier = orch._build_folder_context_payload(comp_mkv)
        promoted_anchors = [r for r in dossier if r.get("is_promoted_anchor")]
        self.assertEqual(len(promoted_anchors), 1)
        self.assertEqual(promoted_anchors[0]["episode_number"], 3)

        # 1. Deduplicated split (`force_split=False`): skips S07E01 (staged) & S07E03 (promoted), extracts ONLY
        # mid-file S07E02 (3.0..6.0s)!
        live_comp = next(it for it in orch.staged_items if it.working_uid == "b1comp")
        ai_res = {
            "matched_id": "179292",
            "resolution_type": "split_segments",
            "show_title": "Tales from the Crypt",
            "year": 1989,
            "tmdb_id": 2391,
            "season_number": 7,
            "confidence": 0.99,
            "reasoning": "3-episode compilation split via start_sec/end_sec",
            "segments": [
                {"start_sec": 0.0, "end_sec": 3.0, "season_number": 7, "episode_number": 1, "title": "Fatal Caper"},
                {"start_sec": 3.0, "end_sec": 6.0, "season_number": 7, "episode_number": 2, "title": "Last Respects"},
                {
                    "start_sec": 6.0,
                    "end_sec": 9.0,
                    "season_number": 7,
                    "episode_number": 3,
                    "title": "A Slight Case of Murder",
                },
            ],
        }
        applied = orch._apply_ai_resolution_to_item(
            live_comp, ai_res, default_label="Tier 4 Uncapped", force_split=False
        )
        self.assertTrue(applied)

        ep2_items = [it for it in orch.staged_items if it.match_result.episode_num == 2]
        self.assertEqual(len(ep2_items), 1)
        self.assertTrue(ep2_items[0].match_result.is_verified)
        self.assertTrue(ep2_items[0].staged_mkv.exists())
        ep2_srt = (ep2_items[0].staged_dir / "Master.srt").read_text(encoding="utf-8")
        self.assertIn("Episode Two Last Respects", ep2_srt)
        self.assertNotIn("Episode One Fatal Caper", ep2_srt)
        self.assertNotIn("Episode Three A Slight Case of Murder", ep2_srt)
        # Ensure S07E01 wasn't duplicated and S07E03 wasn't re-staged
        self.assertEqual(len([it for it in orch.staged_items if it.match_result.episode_num == 1]), 1)
        self.assertEqual(len([it for it in orch.staged_items if it.match_result.episode_num == 3]), 0)

        # 2. 100%-redundant Play-All (`E01`, `E02`, `E03` are now all verified or promoted!): holds cleanly without
        # extracting duplicates
        comp2_mkv = self.cfg.source_dir / "TALES FROM THE CRYPT SEASON 7 DISC 2-B1.mkv"
        shutil.copy2(comp_mkv, comp2_mkv)
        comp2_item = self._stage_item(
            comp2_mkv,
            uid="b2comp",
            title="Tales from the Crypt",
            year=1989,
            season_num=7,
            ep_num=0,
            ep_title="Play-All Compilation",
            runtime_sec=9.0,
            srt_text=master_srt,
            is_verified=False,
            confidence=0.35,
        )
        orch.staged_items.append(comp2_item)
        ai_res_all_dup = dict(ai_res)
        applied_dup = orch._apply_ai_resolution_to_item(
            comp2_item, ai_res_all_dup, default_label="Tier 4 Uncapped", force_split=False
        )
        self.assertTrue(applied_dup)
        self.assertTrue(ai_res_all_dup.get("_deduped_all_redundant"))
        self.assertIn("already verified/promoted", comp2_item.match_result.method.lower())

        # 3. Explicit `force_split=True` (`✂️ Run AI Split Solver`) extracts all requested segments anyway
        ai_res_forced = dict(ai_res)
        ai_res_forced.pop("_deduped_all_redundant", None)
        applied_forced = orch._apply_ai_resolution_to_item(
            comp2_item, ai_res_forced, default_label="Manual Split Solver", force_split=True
        )
        self.assertTrue(applied_forced)
        forced_children = [it for it in orch.staged_items if it.source_path == comp2_mkv]
        self.assertEqual(len(forced_children), 3)

    def test_06_smart_playall_missing_c1_detection(self):
        """Verifies `has_individual_disc_episode_siblings` detects missing `C1` gaps and partial track counts."""
        disc_dir = self.cfg.source_dir / "Tales_S07"
        disc_dir.mkdir(parents=True, exist_ok=True)
        b1 = disc_dir / "TALES SEASON 7 DISC 1-B1.mkv"
        b1.write_bytes(b"b1")
        for c_no in (2, 3, 4, 5):  # Missing C1!
            (disc_dir / f"TALES SEASON 7 DISC 1-C{c_no}.mkv").write_bytes(b"cx")

        # Missing C1 -> NOT redundant!
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1))
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=5))

        # Add C1 -> now C1..C5 contiguous!
        (disc_dir / "TALES SEASON 7 DISC 1-C1.mkv").write_bytes(b"c1")
        self.assertTrue(MediaPipeline.has_individual_disc_episode_siblings(b1))
        self.assertTrue(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=5))
        # If compilation actually held 6 episodes, 5 C-tracks is still incomplete -> False
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=6))

    def test_07_direct_tier4_jump_and_fast_cached_folder_topology(self):
        """Verifies `tier4_unleashed=True` sets `min_tier=4` directly and `inspect_disc_folder_topology` skips probing
        cached verified siblings.
        """
        raw_target = self.cfg.source_dir / "TALES DISC 3-B2.mkv"
        _synthesize_real_mkv(self.cfg, raw_target, duration_sec=2.0)

        # Create 10 verified 25m siblings on disk + in `folder_items`
        folder_items = []
        for idx in range(1, 11):
            sib_p = self.cfg.source_dir / f"TALES DISC 2-C{idx}.mkv"
            sib_p.write_bytes(b"cached-verified-mkv")
            folder_items.append(
                {
                    "filename": sib_p.name,
                    "source_path": str(sib_p),
                    "runtime_seconds": 1500.0,
                    "is_verified": True,
                    "claimed_match": f"Tales from the Crypt (1989) - S07E{idx:02d}",
                }
            )

        bridge = AntigravityBridge(self.cfg)
        tools = bridge._build_investigative_tools(
            srt_entries=[],
            source_path=raw_target,
            tmdb_client=None,
            discovered_pool={},
            include_extended_tools=True,
            folder_items=folder_items,
        )
        t_map = {fn.__name__: fn for fn in tools}

        real_probe = Prober.probe
        probed_paths: list[str] = []

        def _spy_probe(prober_self, path_arg):
            probed_paths.append(Path(path_arg).name)
            return real_probe(prober_self, path_arg)

        with patch.object(Prober, "probe", autospec=True, side_effect=_spy_probe):
            topo_json = json.loads(t_map["inspect_disc_folder_topology"]())

        # Must probe ONLY `TALES DISC 3-B2.mkv` (0 probes on the 10 cached verified 25m siblings!)
        self.assertEqual(probed_paths, ["TALES DISC 3-B2.mkv"])
        self.assertEqual(len(topo_json), 11)

        # Verify `consult_item(..., tier4_unleashed=True, wait=True)` jumps straight to `min_tier=4`
        st_target = self._stage_item(
            raw_target,
            uid="t3b2",
            title="Tales from the Crypt",
            year=1989,
            season_num=7,
            ep_num=0,
            ep_title="Unknown Featurette",
            runtime_sec=510.0,
            is_verified=False,
            confidence=0.25,
            method="Redundant Play-All Compilation",
        )
        orch = RedroomWebOrchestrator(self.cfg)
        item_id = orch.compute_entry_id(st_target.source_path, st_target.working_uid)

        captured_kwargs = {}

        def _fake_consult(brief, **kwargs):
            captured_kwargs.update(kwargs)
            return {
                "matched_id": "EXTRA:Featurette",
                "resolution_type": "extra_featurette",
                "extra_category": "Featurettes",
                "show_title": "Tales from the Crypt",
                "year": 1989,
                "title": "Crypt Keeper Season 7 Promo",
                "confidence": 0.99,
                "tier_used": 4,
                "tier_label": "Antigravity Tier 4 Uncapped Forensics",
                "reasoning": "Direct Tier 4 pass classified short bonus track",
            }

        with patch.object(orch.pipeline, "refresh_candidates_for_item", return_value={"candidates": []}):
            with patch.object(orch.antigravity, "consult", side_effect=_fake_consult):
                res_out = orch.consult_item(item_id, wait=True, tier4_unleashed=True, force_recheck=True)

        self.assertTrue(res_out["ok"])
        self.assertTrue(res_out["verified"])
        self.assertEqual(captured_kwargs.get("min_tier"), 4)
        self.assertEqual(captured_kwargs.get("max_tier_override"), 4)


if __name__ == "__main__":
    unittest.main()
