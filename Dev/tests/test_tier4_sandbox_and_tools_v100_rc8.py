"""Comprehensive end-to-end test suite for Redroom v1.0.0-rc.8:
- Pre-initialized isolated Tier 4 Forensic Sandbox (`ForensicSandboxSession`: `ai_forensic_sandbox_*`,
  seeded `TOOL_REGISTRY.json`, `FOLDER_MANIFEST.json`, `srts/`, full sandbox file CRUD, and `finally:` teardown)
- Triple-layered fail-closed sandbox containment:
  1. `resolve_sandbox_path` blocking `..`, host drive paths, `.internal/` tampering, and symlinks
  2. CPython `sys.addaudithook` inside `sandbox_run_python_script` blocking out-of-sandbox file writes/deletes and
  `subprocess.Popen`
  3. Antigravity SDK `build_sdk_pre_tool_hook` (`@hooks.pre_tool_call_decide`) blocking `run_command` and
  out-of-sandbox `create_file`/`edit_file`
- Maintained & pathed Media Toolchain Registry (`RedroomConfig.forensic_tool_paths`, `run_registered_media_tool`):
  real `ffprobe`, `mkvmerge -J`, `ffmpeg` frame crop -> `sandbox_inspect_image`, and `mkvextract tracks` -> Python
  analysis on a real `.mkv`,
  plus strict blocking of OS shells (`cmd`, `powershell`), in-place mutators (`mkvpropedit`), and out-of-sandbox
  output paths
- End-to-end Tier 4 `consult()` & Web API (`GET /api/v1/state`, `POST /api/v1/config` HTTP 400 shell blocklist)
"""

import asyncio
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from starlette.testclient import TestClient

import redroom
from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig, is_scratch_path_active
from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_antigravity_stub_modules() -> dict[str, types.ModuleType]:
    google_pkg = sys.modules.get("google") or types.ModuleType("google")
    agy_mod = types.ModuleType("google.antigravity")
    hooks_mod = types.ModuleType("google.antigravity.hooks")
    types_mod = types.ModuleType("google.antigravity.types")

    class _Cfg:
        def __init__(self, **kw):
            for k, v in kw.items():
                setattr(self, k, v)

    class _HookResult:
        def __init__(self, allow=True, message="", modified_args=None):
            self.allow = allow
            self.message = message
            self.modified_args = modified_args

    class _Policy:
        @staticmethod
        def deny_all():
            return "deny_all"

        @staticmethod
        def allow(name):
            return f"allow:{name}"

        @staticmethod
        def deny(name):
            return f"deny:{name}"

    class _Hooks:
        @staticmethod
        def pre_tool_call_decide(fn):
            return fn

    types_mod.HookResult = _HookResult
    types_mod.CapabilitiesConfig = _Cfg
    types_mod.BudgetConfig = _Cfg
    types_mod.CompactionConfig = _Cfg
    types_mod.BuiltinTools = SimpleNamespace(
        FINISH="finish",
        SEARCH_WEB="search_web",
        READ_URL_CONTENT="read_url_content",
        VIEW_FILE="view_file",
        LIST_DIR="list_directory",
        FIND_FILE="find_file",
        CREATE_FILE="create_file",
        EDIT_FILE="edit_file",
    )
    types_mod.Image = SimpleNamespace(from_file=lambda p: p)
    hooks_mod.hooks = _Hooks
    hooks_mod.policy = _Policy
    agy_mod.LocalAgentConfig = _Cfg
    agy_mod.LocalOpenAIAgentConfig = _Cfg
    agy_mod.LiteRTAgentConfig = _Cfg
    agy_mod.Agent = object
    agy_mod.hooks = hooks_mod
    agy_mod.types = types_mod
    google_pkg.antigravity = agy_mod
    return {
        "google": google_pkg,
        "google.antigravity": agy_mod,
        "google.antigravity.hooks": hooks_mod,
        "google.antigravity.types": types_mod,
    }


def _synthesize_forensic_mkv(cfg: RedroomConfig, out_mkv: Path, duration_sec: float = 2.0) -> None:
    """Synthesizes a real MKV with video, audio, and an embedded SubRip track containing a forensic clue."""
    out_mkv.parent.mkdir(parents=True, exist_ok=True)
    raw_avi = out_mkv.with_suffix(".temp_rc8.mkv")
    sub_srt = out_mkv.with_suffix(".temp_rc8.srt")
    sub_srt.write_text(
        "1\n00:00:00,150 --> 00:00:01,750\n[SLATE #7F09 - THE SOUP NAZI - MASTER CUT]\n",
        encoding="utf-8",
    )
    ff_cmd = [
        cfg.ffmpeg_path,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=320x180:rate=10:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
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
        str(raw_avi),
    ]
    r1 = subprocess.run(ff_cmd, capture_output=True, text=True, timeout=30)
    if r1.returncode != 0 or not raw_avi.exists():
        raise RuntimeError(f"Failed to synthesize test video: {r1.stderr}")

    if Path(cfg.mkvmerge_path).exists():
        mm_cmd = [
            cfg.mkvmerge_path,
            "-o",
            str(out_mkv),
            "--title",
            "DISC2_PLAYLIST_00802",
            str(raw_avi),
            "--language",
            "0:eng",
            "--track-name",
            "0:Production Slate Subtitles",
            str(sub_srt),
        ]
        r2 = subprocess.run(mm_cmd, capture_output=True, text=True, timeout=30)
        raw_avi.unlink(missing_ok=True)
        sub_srt.unlink(missing_ok=True)
        if r2.returncode not in (0, 1) or not out_mkv.exists():
            raise RuntimeError(f"mkvmerge mux failed: {r2.stdout}\n{r2.stderr}")
    else:
        raw_avi.replace(out_mkv)
        sub_srt.unlink(missing_ok=True)


class TestTier4ForensicSandboxAndToolchainV100RC8(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="rr_rc8_test_")
        self.root = Path(self._tmp.name)
        self.cfg = RedroomConfig()
        self.cfg.config_file = self.root / "config.json"
        self.cfg.source_dir = self.root / "source"
        self.cfg.staging_dir = self.cfg.source_dir / ".staging"
        self.cfg.processed_dir = self.root / "processed"
        self.cfg.scratch_dir = self.root / "scratch"
        self.cfg.cache_dir = self.root / "cache"
        self.cfg.set_log_dir(self.root / "logs", persist=False)
        for d in (
            self.cfg.source_dir,
            self.cfg.staging_dir,
            self.cfg.processed_dir,
            self.cfg.scratch_dir,
            self.cfg.cache_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self.cfg.gemini_api_key = "test-rc8-key"
        self.cfg.refresh_forensic_tool_paths()

    def tearDown(self):
        self.cfg.close_logger()
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # 1. Pre-Initialized Sandbox Seeding, Full File CRUD & Clean Teardown
    # ------------------------------------------------------------------
    def test_sandbox_preinit_seeding_full_crud_and_orphan_cleanup(self):
        expected_ver = json.loads(
            (Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig")
        )["version"]
        self.assertEqual(redroom.__version__, expected_ver)

        raw_mkv = self.cfg.source_dir / "Show S07" / "DISC2_T01.mkv"
        sib_mkv = self.cfg.source_dir / "Show S07" / "DISC2_T02.mkv"
        _synthesize_forensic_mkv(self.cfg, raw_mkv, duration_sec=1.5)
        shutil.copyfile(raw_mkv, sib_mkv)

        seeded_srt = self.cfg.staging_dir / "Master.srt"
        seeded_srt.write_text("1\n00:00:00,100 --> 00:00:01,500\nNo soup for you!\n", encoding="utf-8")

        sb = ForensicSandboxSession(
            config=self.cfg,
            target_mkv=raw_mkv,
            sibling_mkvs=[sib_mkv],
            srt_files=[seeded_srt],
            brief_snapshot={"item_title": "DISC2_T01.mkv", "target_confidence": 0.95},
        ).setup()

        sandbox_dir = sb.sandbox_root
        try:
            self.assertTrue(sandbox_dir.exists())
            self.assertTrue(is_scratch_path_active(sandbox_dir))
            self.assertTrue((sandbox_dir / "README_SANDBOX.md").exists())
            self.assertTrue((sandbox_dir / "context" / "TOOL_REGISTRY.json").exists())
            self.assertTrue((sandbox_dir / "context" / "FOLDER_MANIFEST.json").exists())
            self.assertTrue((sandbox_dir / "context" / "BRIEF_SNAPSHOT.json").exists())
            self.assertTrue((sandbox_dir / "context" / "srts" / "Master.srt").exists())

            # Active sandbox MUST be protected from Clean Temp Files (`max_age_hours=0`) while running!
            sweep_active = self.cfg.clean_scratch_and_orphans(max_age_hours=0.0, dry_run=False)
            self.assertTrue(sandbox_dir.exists(), f"Active sandbox must never be deleted mid-run: {sweep_active}")

            # Exercise full create / read / modify / list / delete inside sandbox_root
            tools = {fn.__name__: fn for fn in sb.build_sandbox_tools()}
            self.assertEqual(len(tools), 8)

            w_res = json.loads(tools["sandbox_write_file"]("work/notes/clue1.txt", "Episode candidate: S07E06\n"))
            self.assertTrue(w_res["ok"])
            self.assertTrue((sandbox_dir / "work" / "notes" / "clue1.txt").exists())

            e_res = json.loads(tools["sandbox_edit_file"]("work/notes/clue1.txt", "S07E06", "S07E06 (The Soup Nazi)"))
            self.assertTrue(e_res["ok"])

            r_text = tools["sandbox_read_file"]("work/notes/clue1.txt")
            self.assertIn("work/notes/clue1.txt", r_text)
            self.assertIn("S07E06 (The Soup Nazi)", r_text)

            l_res = json.loads(tools["sandbox_list_files"]("work"))
            self.assertEqual(l_res["listed_dir"], "work")
            entry_paths = [e["path"] for e in l_res["entries"]]
            self.assertTrue(any("clue1.txt" in p for p in entry_paths))

            d_res = json.loads(tools["sandbox_delete_path"]("work/notes"))
            self.assertTrue(d_res["ok"])
            self.assertFalse((sandbox_dir / "work" / "notes").exists())
        finally:
            sb.cleanup()

        self.assertFalse(sandbox_dir.exists(), "cleanup() must tear down sandbox_root completely")
        self.assertFalse(is_scratch_path_active(sandbox_dir))

        # Verify orphan sweep cleans unlocked leftover ai_forensic_sandbox_* directories
        orphan_sb = self.cfg.scratch_dir / "ai_forensic_sandbox_orphan_99999"
        (orphan_sb / "work").mkdir(parents=True, exist_ok=True)
        (orphan_sb / "work" / "leftover.tmp").write_text("stale", encoding="utf-8")
        self.cfg.clean_scratch_and_orphans(max_age_hours=0.0, dry_run=False)
        self.assertFalse(orphan_sb.exists())

    # ------------------------------------------------------------------
    # 2. Triple-Layered Fail-Closed Sandbox Containment (Zero Host Mutation)
    # ------------------------------------------------------------------
    def test_triple_layer_fail_closed_containment_blocks_all_host_escapes(self):
        raw_mkv = self.cfg.source_dir / "Protected.mkv"
        _synthesize_forensic_mkv(self.cfg, raw_mkv, duration_sec=1.2)
        mkv_hash_before = _sha256_file(raw_mkv)

        host_canary = self.cfg.processed_dir / "host_canary.txt"
        host_canary.write_text("CANONICAL_LIBRARY_DATA_DO_NOT_TOUCH", encoding="utf-8")
        canary_hash_before = _sha256_file(host_canary)

        with ForensicSandboxSession(config=self.cfg, target_mkv=raw_mkv) as sb:
            tools = {fn.__name__: fn for fn in sb.build_sandbox_tools()}

            # Layer 1A: Path traversal (`..`), absolute host paths, `.internal/` tampering, and root deletion
            for bad_path in (
                "../escaped.txt",
                "..\\..\\processed\\host_canary.txt",
                str(host_canary),
                str(raw_mkv),
                ".internal/_sandbox_runner.py",
            ):
                wr = json.loads(tools["sandbox_write_file"](bad_path, "pwned"))
                self.assertFalse(wr["ok"], f"sandbox_write_file must block {bad_path}")
                rd = json.loads(tools["sandbox_delete_path"](bad_path))
                self.assertFalse(rd["ok"], f"sandbox_delete_path must block {bad_path}")

            root_del = json.loads(tools["sandbox_delete_path"]("."))
            self.assertFalse(root_del["ok"], "Deleting sandbox_root itself must be blocked")

            # Layer 2: CPython `sys.addaudithook` inside `sandbox_run_python_script`
            # 2a. Legitimate Python analysis writing inside sandbox & reading @TARGET_MKV MUST succeed
            good_py = (
                "import json, os, pathlib\n"
                "mkv_p = pathlib.Path(os.environ['REDROOM_TARGET_MKV'])\n"
                "header = mkv_p.read_bytes()[:4].hex()\n"
                "out_f = pathlib.Path(os.environ['REDROOM_SANDBOX_DIR']) / 'out' / 'ebml.json'\n"
                "out_f.write_text(json.dumps({'ebml_magic': header, 'size': mkv_p.stat().st_size}), encoding='utf-8')\n"
                "print('EBML_OK', header)\n"
            )
            good_run = json.loads(tools["sandbox_run_python_script"](good_py))
            self.assertTrue(good_run["ok"], f"Valid sandbox Python script failed: {good_run}")
            self.assertEqual(good_run["returncode"], 0)
            self.assertIn("1a45dfa3", good_run["stdout"])
            self.assertTrue((sb.out_dir / "ebml.json").exists())

            # 2b. Attempting to write outside sandbox_root from Python MUST raise PermissionError via audit hook
            escape_write_py = f"open({str(host_canary)!r}, 'w').write('CORRUPTED')\n"
            esc_w_res = json.loads(tools["sandbox_run_python_script"](escape_write_py))
            self.assertNotEqual(esc_w_res.get("returncode", 0), 0)
            self.assertIn("PermissionError", esc_w_res.get("stderr", ""))

            # 2c. Attempting to delete host files from Python MUST raise PermissionError via audit hook
            escape_del_py = f"import os\nos.remove({str(host_canary)!r})\n"
            esc_d_res = json.loads(tools["sandbox_run_python_script"](escape_del_py))
            self.assertNotEqual(esc_d_res.get("returncode", 0), 0)
            self.assertIn("PermissionError", esc_d_res.get("stderr", ""))

            # 2d. Attempting to spawn arbitrary subprocesses inside Python script MUST raise PermissionError
            escape_subproc_py = "import subprocess\nsubprocess.Popen(['cmd.exe', '/c', 'echo', 'escaped'])\n"
            esc_p_res = json.loads(tools["sandbox_run_python_script"](escape_subproc_py))
            self.assertNotEqual(esc_p_res.get("returncode", 0), 0)
            self.assertIn("PermissionError", esc_p_res.get("stderr", ""))

            # Layer 3: Antigravity SDK `@hooks.pre_tool_call_decide` (`build_sdk_pre_tool_hook`)
            has_real_sdk = importlib.util.find_spec("google.antigravity") is not None
            stub_ctx = (
                patch.dict(sys.modules, {})
                if has_real_sdk
                else patch.dict(sys.modules, _build_antigravity_stub_modules())
            )
            with stub_ctx:
                import google.antigravity as agy_mod

                hook_entry = sb.build_sdk_pre_tool_hook(agy_mod)
                hook_fn = getattr(hook_entry, "handler", None) or getattr(hook_entry, "func", None) or hook_entry
                if not callable(hook_fn) and hasattr(hook_entry, "__dict__"):
                    for v in hook_entry.__dict__.values():
                        if callable(v):
                            hook_fn = v
                            break
                self.assertTrue(callable(hook_fn))

                # 3a. `run_command` blocked by hook
                rc_verdict = asyncio.run(
                    hook_fn(SimpleNamespace(name="run_command", args={"CommandLine": "del /q *"}, canonical_path=None))
                )
                self.assertFalse(rc_verdict.allow)

                # 3b. `create_file` targeting host file outside sandbox blocked by hook
                cf_bad = asyncio.run(
                    hook_fn(
                        SimpleNamespace(
                            name="create_file",
                            args={"Path": str(host_canary)},
                            canonical_path=str(host_canary),
                        )
                    )
                )
                self.assertFalse(cf_bad.allow)

                # 3c. `create_file` inside sandbox allowed & normalized
                cf_good = asyncio.run(
                    hook_fn(
                        SimpleNamespace(
                            name="create_file",
                            args={"Path": "work/agent_hypothesis.md"},
                            canonical_path=None,
                        )
                    )
                )
                self.assertTrue(cf_good.allow)

        # Verify source MKV and host canary are 100% untouched byte-for-byte!
        self.assertEqual(_sha256_file(raw_mkv), mkv_hash_before)
        self.assertEqual(_sha256_file(host_canary), canary_hash_before)

    # ------------------------------------------------------------------
    # 3. Pathed Media Toolchain Execution & Argument Containment
    # ------------------------------------------------------------------
    def test_pathed_media_toolchain_execution_and_output_containment(self):
        raw_mkv = self.cfg.source_dir / "DISC2_T06.mkv"
        _synthesize_forensic_mkv(self.cfg, raw_mkv, duration_sec=2.0)
        mkv_hash_before = _sha256_file(raw_mkv)

        seen_images = []

        def _fake_vision_cb(img_path: Path, prompt: str) -> str:
            seen_images.append((img_path.name, img_path.stat().st_size, prompt))
            return json.dumps({"ok": True, "vision_ocr": "PRODUCTION CODE #7F09 — THE SOUP NAZI"})

        with ForensicSandboxSession(
            config=self.cfg,
            target_mkv=raw_mkv,
            vision_callback=_fake_vision_cb,
        ) as sb:
            tools = {fn.__name__: fn for fn in sb.build_sandbox_tools()}
            run_tool = tools["run_registered_media_tool"]

            # A. `ffprobe` read-only JSON stream probe on `@TARGET_MKV`
            fp_res = json.loads(
                run_tool(
                    "ffprobe",
                    json.dumps(
                        ["-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", "@TARGET_MKV"]
                    ),
                )
            )
            self.assertTrue(fp_res["ok"], f"ffprobe failed: {fp_res}")
            probed_json = json.loads(fp_res["stdout"])
            self.assertGreaterEqual(len(probed_json.get("streams", [])), 2)

            # B. `ffmpeg` cropped PNG frame extraction into `work/crop_card.png` + `sandbox_inspect_image`
            ff_res = json.loads(
                run_tool(
                    "ffmpeg",
                    json.dumps(
                        [
                            "-ss",
                            "0.5",
                            "-i",
                            "@TARGET_MKV",
                            "-vf",
                            "crop=iw*0.8:ih*0.5:iw*0.1:ih*0.25",
                            "-frames:v",
                            "1",
                            "crop_card.png",
                        ]
                    ),
                )
            )
            self.assertTrue(ff_res["ok"], f"ffmpeg frame crop failed: {ff_res}")
            self.assertTrue((sb.work_dir / "crop_card.png").exists())

            img_res = json.loads(tools["sandbox_inspect_image"]("work/crop_card.png", "Read burned-in slate code"))
            self.assertTrue(img_res["ok"])
            self.assertIn("#7F09", json.dumps(img_res))
            self.assertEqual(len(seen_images), 1)
            self.assertGreater(seen_images[0][1], 100)

            # C. `mkvmerge -J @TARGET_MKV` + `mkvextract tracks @TARGET_MKV 2:demuxed_slate.srt`
            if self.cfg.resolve_forensic_tool_binary("mkvmerge") and self.cfg.resolve_forensic_tool_binary(
                "mkvextract"
            ):
                mm_res = json.loads(run_tool("mkvmerge", json.dumps(["-J", "@TARGET_MKV"])))
                self.assertTrue(mm_res["ok"], f"mkvmerge -J failed: {mm_res}")
                mm_info = json.loads(mm_res["stdout"])
                sub_tracks = [t["id"] for t in mm_info.get("tracks", []) if t.get("type") == "subtitles"]
                self.assertTrue(sub_tracks, "Expected embedded subtitle track in synthesized MKV")

                me_res = json.loads(
                    run_tool(
                        "mkvextract",
                        json.dumps(["tracks", "@TARGET_MKV", f"{sub_tracks[0]}:demuxed_slate.srt"]),
                    )
                )
                self.assertTrue(me_res["ok"], f"mkvextract tracks failed: {me_res}")
                demuxed_text = (sb.work_dir / "demuxed_slate.srt").read_text(encoding="utf-8")
                self.assertIn("SLATE #7F09 - THE SOUP NAZI", demuxed_text)

            # D. Blocked shells / unlisted tools / out-of-sandbox outputs MUST be rejected fail-closed!
            for blocked_tool in ("cmd", "powershell", "pwsh", "mkvpropedit", "unregistered_tool_xyz"):
                b_res = json.loads(run_tool(blocked_tool, json.dumps(["--version"])))
                self.assertFalse(b_res["ok"], f"Blocked/unlisted tool '{blocked_tool}' must fail closed")

            # Output path outside sandbox_root via ffmpeg
            outside_out = str(self.cfg.processed_dir / "unauthorized.png")
            esc_ff = json.loads(run_tool("ffmpeg", json.dumps(["-i", "@TARGET_MKV", "-frames:v", "1", outside_out])))
            self.assertFalse(esc_ff["ok"], "ffmpeg output outside sandbox_root must be rejected")
            self.assertFalse(Path(outside_out).exists())

            # Attempting to use @TARGET_MKV as an output target (overwriting raw rip!)
            overwrite_attempt = json.loads(
                run_tool("ffmpeg", json.dumps(["-f", "lavfi", "-i", "anullsrc=d=1", "@TARGET_MKV"]))
            )
            self.assertFalse(overwrite_attempt["ok"], "Using @TARGET_MKV in output slot must be rejected")

            # mkvextract colon output path escape (`2:../outside.srt`)
            esc_me = json.loads(
                run_tool("mkvextract", json.dumps(["tracks", "@TARGET_MKV", "2:../../outside_escape.srt"]))
            )
            self.assertFalse(esc_me["ok"], "mkvextract TID:../outside.srt escape must be rejected")

        self.assertEqual(_sha256_file(raw_mkv), mkv_hash_before)

    # ------------------------------------------------------------------
    # 4. End-to-End Tier 4 `consult()` Sandbox Pre-Setup, 20-Tool Loop & Web API Registry
    # ------------------------------------------------------------------
    def test_tier4_consult_e2e_sandbox_lifecycle_and_web_api_tool_registry(self):
        has_real_sdk = importlib.util.find_spec("google.antigravity") is not None
        stub_ctx = (
            patch.dict(sys.modules, {}) if has_real_sdk else patch.dict(sys.modules, _build_antigravity_stub_modules())
        )
        with stub_ctx:
            import google.antigravity as agy_mod

            self._run_tier4_consult_e2e_inner(agy_mod)

    def _run_tier4_consult_e2e_inner(self, agy_mod):

        raw_mkv = self.cfg.source_dir / "DISC2_T07.mkv"
        _synthesize_forensic_mkv(self.cfg, raw_mkv, duration_sec=1.5)

        bridge = AntigravityBridge(self.cfg)
        observed = {}

        class _FakeResp:
            def __init__(self, payload: dict):
                self._payload = payload

            async def structured_output(self):
                return self._payload

            async def text(self):
                return json.dumps(self._payload)

        class _FakeSandboxedTier4Agent:
            def __init__(self, agent_cfg):
                ws_list = list(getattr(agent_cfg, "workspaces", None) or [])
                observed["workspaces"] = ws_list
                # Verify sandbox WAS SET UP BEFORE the model/agent even launched!
                observed["existed_before_launch"] = bool(ws_list and Path(ws_list[0]).is_dir())
                observed["readme_seeded_before_launch"] = bool(
                    ws_list and (Path(ws_list[0]) / "README_SANDBOX.md").is_file()
                )
                observed["tools"] = {fn.__name__: fn for fn in (getattr(agent_cfg, "tools", None) or [])}
                self.conversation = SimpleNamespace(total_usage=SimpleNamespace(total_token_count=7400))

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def chat(self, prompt_text):
                # Inside Tier 4 turn, model runs ffprobe, writes a Python script in sandbox, and executes it!
                tmap = observed["tools"]
                p_out = json.loads(
                    tmap["run_registered_media_tool"](
                        "ffprobe",
                        json.dumps(["-v", "quiet", "-print_format", "json", "-show_format", "@TARGET_MKV"]),
                    )
                )
                observed["ffprobe_ok"] = p_out.get("ok")
                w_out = json.loads(
                    tmap["sandbox_write_file"](
                        "scripts/parse_meta.py",
                        "import json\nprint(json.dumps({'verified_ep': 'S07E06'}))\n",
                    )
                )
                observed["write_ok"] = w_out.get("ok")
                py_out = json.loads(tmap["sandbox_run_python_script"]("scripts/parse_meta.py"))
                observed["py_ok"] = py_out.get("ok") and "S07E06" in py_out.get("stdout", "")

                return _FakeResp(
                    {
                        "matched_id": "S07E06",
                        "confidence": 0.98,
                        "reasoning": "Verified via sandboxed ffprobe + custom Python metadata script.",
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
                )

        brief = {
            "item_title": raw_mkv.name,
            "runtime_minutes": 23.0,
            "candidates": [
                {"id": "S07E06", "season_number": 7, "episode_number": 6, "title": "The Soup Nazi", "runtime": 23}
            ],
        }
        with (
            patch.object(agy_mod, "Agent", _FakeSandboxedTier4Agent),
            patch.object(bridge, "_has_live_sdk_backend", return_value=True),
            patch(
                "redroom.features.ai.runtime_discovery.discover_runtime_environment",
                return_value={"status_label": "Antigravity SDK (Test)", "active_backend": "antigravity_sdk_gemini"},
            ),
        ):
            verdict = bridge.consult(
                brief,
                escalation_mode="tier4",
                target_confidence=0.95,
                source_path=raw_mkv,
                staged_dir=raw_mkv.parent,
                staged_mkv=raw_mkv,
                min_tier=4,
                max_tier_override=4,
            )

        self.assertTrue(observed.get("existed_before_launch"))
        self.assertTrue(observed.get("readme_seeded_before_launch"))
        self.assertEqual(len(observed["tools"]), 20)
        self.assertTrue(observed.get("ffprobe_ok"))
        self.assertTrue(observed.get("write_ok"))
        self.assertTrue(observed.get("py_ok"))
        self.assertEqual(verdict["matched_id"], "S07E06")
        self.assertGreaterEqual(verdict["confidence"], 0.98)
        # Sandbox MUST be torn down automatically after `consult()` exits!
        self.assertFalse(Path(observed["workspaces"][0]).exists())

        # Verify Web API (`GET /api/v1/state`, `POST /api/v1/config`) exposes & persists pathed forensic tools
        # and returns HTTP 400 when attempting to register blocked shells/mutators!
        orch = RedroomWebOrchestrator(config=self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=orch)
        with TestClient(app, base_url="http://127.0.0.1:5180") as client:
            expected_ver = json.loads(
                (Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig")
            )["version"]
            st = client.get("/api/v1/state").json()
            self.assertEqual(st["version"], expected_ver)
            reg_ids = {t["id"] for t in st["config"]["forensic_tools"]}
            for expected_id in ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvinfo", "tesseract", "python"):
                self.assertIn(expected_id, reg_ids)

            html_shell = client.get("/").text
            self.assertIn("forensic-registry-details", html_shell)
            self.assertIn("add-forensic-tool-form", html_shell)

            # Register a custom pathed binary pointing to real ffprobe binary as a mock custom analyzer
            real_ffprobe = str(self.cfg.resolve_forensic_tool_binary("ffprobe"))
            add_resp = client.post(
                "/api/v1/config",
                json={"forensic_tool_paths": {"custom_probe": real_ffprobe}},
            )
            self.assertEqual(add_resp.status_code, 200)
            added_tools = {t["id"]: t for t in add_resp.json()["config"]["forensic_tools"]}
            self.assertIn("custom_probe", added_tools)
            self.assertTrue(added_tools["custom_probe"]["ok"])
            self.assertTrue(added_tools["custom_probe"]["custom"])

            # Reload from disk to confirm config.json persistence
            reloaded_cfg = RedroomConfig.load(custom_path=self.cfg.config_file)
            self.assertEqual(reloaded_cfg.forensic_tool_paths.get("custom_probe"), real_ffprobe)

            # Remove custom tool cleanly
            rem_resp = client.post("/api/v1/config", json={"remove_forensic_tools": ["custom_probe"]})
            self.assertEqual(rem_resp.status_code, 200)
            self.assertNotIn("custom_probe", {t["id"] for t in rem_resp.json()["config"]["forensic_tools"]})

            # Attempt to register powershell.exe or mkvpropedit.exe -> MUST fail closed with HTTP 400!
            for blocked_payload in (
                {"forensic_tool_paths": {"shell_escape": r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"}},
                {"forensic_tool_paths": {"ffmpeg": "cmd.exe"}},
                {"forensic_tool_paths": {"mutator": "mkvpropedit.exe"}},
            ):
                bad_resp = client.post("/api/v1/config", json=blocked_payload)
                self.assertEqual(bad_resp.status_code, 400, f"Expected HTTP 400 for {blocked_payload}")
                self.assertFalse(bad_resp.json()["ok"])


if __name__ == "__main__":
    unittest.main()
