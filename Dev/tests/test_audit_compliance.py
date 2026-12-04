# @module: tests.test_audit_compliance
# @purpose: Audit and global engineering guardrails compliance test suite for Redroom
# @depends-on: unittest, pathlib, subprocess, tempfile, redroom
# @exports: TestAuditAndGuardrailCompliance
"""Audit & Global Engineering Guardrails Compliance Test Suite for Redroom."""

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

import redroom
from redroom.core.config import CONFIG, RedroomConfig, configure_runtime_environment
from redroom.core.shortcuts import APP_USER_MODEL_ID, ensure_windows_shortcuts
from redroom.ui.cli import app as cli_app
from redroom.ui.gui import RedroomApp
from redroom.web.daemon import get_pid_file, install_windows_autostart
from redroom.web.telemetry import _extract_unc_host

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestAuditAndGuardrailCompliance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runner = CliRunner()

    def tearDown(self):
        self.tmp.cleanup()

    def test_zero_pii_hardcoded_secrets_and_host_paths_in_python_source(self):
        """Verifies zero personal PII, hardcoded API keys, or hardcoded host paths exist in redroom/ Python source."""
        forbidden_substrings = (
            r"D:\Programs",
            r"D:\Media",
            r"F:\Scratch",
        )
        hex_secret_re = re.compile(r'_api_key\s*(?::\s*str)?\s*=\s*["\'][0-9a-fA-F]{16,}["\']')
        user_profile_re = re.compile(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+(?!Public|Default|demo|<)[A-Za-z0-9._-]+")
        cur_user = os.environ.get("USERNAME", "").strip().lower()
        generic_users = {
            "user",
            "demo",
            "admin",
            "runner",
            "runneradmin",
            "system",
            "default",
            "public",
            "operator",
            "guest",
        }

        py_files = list((REPO_ROOT / "redroom").rglob("*.py"))
        self.assertGreater(len(py_files), 20)
        for py_path in py_files:
            content = py_path.read_text(encoding="utf-8")
            content_lower = content.lower()
            rel = py_path.relative_to(REPO_ROOT)
            for bad in forbidden_substrings:
                self.assertNotIn(
                    bad.lower(),
                    content_lower,
                    f"Forbidden PII/host path/secret {bad!r} found in {rel}",
                )
            self.assertIsNone(
                user_profile_re.search(content),
                f"Hardcoded Windows user-profile path found in {rel}",
            )
            if len(cur_user) >= 4 and cur_user not in generic_users:
                for sep in ("\\", "/"):
                    self.assertNotIn(
                        f"users{sep}{cur_user}",
                        content_lower,
                        f"Runtime user profile leak found in {rel}",
                    )
            self.assertIsNone(
                hex_secret_re.search(content),
                f"Hardcoded hex API key literal found in {rel}",
            )

        self.assertEqual(APP_USER_MODEL_ID, "Redroom.MediaEngine")

    def test_no_stray_gdoc_files_in_repo_root(self):
        """Verifies zero Google Drive .gdoc pointer files exist in the project root."""
        gdocs = list(REPO_ROOT.glob("*.gdoc"))
        self.assertEqual(gdocs, [], f"Stray .gdoc files found in project root: {gdocs}")

    def test_data_dir_and_env_vars_enforce_fail_closed_data_containment(self):
        """Verifies DATA_DIR / APP_HOME / --data-dir root all runtime I/O inside data_dir and fail closed on escape."""
        isolated_data = self.root / "isolated_env" / "data"
        isolated_logs = self.root / "isolated_env" / "logs"

        with patch.dict(
            os.environ,
            {
                "DATA_DIR": str(isolated_data),
                "LOG_DIR": str(isolated_logs),
                "REDROOM_DATA_DIR": "",
                "REDROOM_CONFIG_FILE": "",
                "CONFIG_FILE": "",
                "REDROOM_LOG_DIR": "",
            },
            clear=False,
        ):
            cfg = RedroomConfig.load()
            try:
                self.assertEqual(cfg.data_dir, isolated_data)
                self.assertEqual(cfg.source_dir, isolated_data / "rips")
                self.assertEqual(cfg.staging_dir, isolated_data / "rips" / ".staging")
                self.assertEqual(cfg.processed_dir, isolated_data / "processed")
                self.assertEqual(cfg.scratch_dir, isolated_data / "scratch")
                self.assertEqual(cfg.cache_dir, isolated_data / "cache")
                self.assertEqual(cfg.config_file, isolated_data / "config.json")
                self.assertEqual(cfg.log_dir, isolated_logs)
                self.assertTrue(isolated_logs.exists())
            finally:
                cfg.close_logger()

        # Fail-closed check: if a config.json attempts to escape to an outside host path, load() MUST abort!
        escaped_cfg_path = isolated_data / "config.json"
        escaped_cfg_path.parent.mkdir(parents=True, exist_ok=True)
        outside_path = self.root / "OutsideHostMedia"
        escaped_cfg_path.write_text(
            json.dumps({"processed_dir": str(outside_path)}),
            encoding="utf-8",
        )
        with self.assertRaises(RuntimeError) as ctx:
            RedroomConfig.load(data_dir=isolated_data, log_dir=isolated_logs)
        self.assertIn("Fail-closed containment violation", str(ctx.exception))
        self.assertFalse(outside_path.exists())

    def test_empty_tmdb_key_preserves_existing_disk_key_and_loads_dotenv(self):
        """Verifies RedroomConfig().tmdb_api_key is empty by default, preserves existing disk keys, and reads .env."""
        fresh = RedroomConfig()
        self.assertEqual(fresh.tmdb_api_key, "")

        cfg_file = self.root / "cfg_preserve" / "config.json"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps({"tmdb_api_key": "persisted_user_key_9999"}), encoding="utf-8")

        # Saving an instance whose tmdb_api_key is "" must NOT wipe the persisted key on disk
        blank_instance = RedroomConfig(config_file=cfg_file, log_dir=self.root / "logs1")
        try:
            self.assertTrue(blank_instance.save(cfg_file))
        finally:
            blank_instance.close_logger()
        saved_json = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved_json["tmdb_api_key"], "persisted_user_key_9999")

        # .env fallback for TMDB_API_KEY
        dotenv_dir = self.root / "dotenv_cfg"
        dotenv_dir.mkdir(parents=True, exist_ok=True)
        (dotenv_dir / ".env").write_text("TMDB_API_KEY=dotenv_tmdb_key_4242\n", encoding="utf-8")
        with patch.dict(os.environ, {"TMDB_API_KEY": ""}, clear=False):
            loaded_env = RedroomConfig.load(
                custom_path=dotenv_dir / "config.json",
                data_dir=dotenv_dir,
            )
            try:
                self.assertEqual(loaded_env.tmdb_api_key, "dotenv_tmdb_key_4242")
            finally:
                loaded_env.close_logger()

    def test_no_host_shortcut_or_autostart_side_effects_in_isolated_test(self):
        """Verifies shortcuts, autostart, and RedroomApp init never mutate host Windows Start Menu/Startup in tests."""
        with patch("subprocess.run") as mock_subproc:
            res_lnk = ensure_windows_shortcuts()
            self.assertFalse(res_lnk.get("ok"))
            self.assertEqual(res_lnk.get("skipped"), "isolated_test")
            mock_subproc.assert_not_called()

            res_auto = install_windows_autostart()
            self.assertFalse(res_auto.get("ok"))

            cfg = RedroomConfig(
                source_dir=self.root / "rips",
                staging_dir=self.root / "rips" / ".staging",
                processed_dir=self.root / "processed",
                scratch_dir=self.root / "scratch",
                cache_dir=self.root / "cache",
                log_dir=self.root / "logs",
                config_file=self.root / "config.json",
            )
            app = RedroomApp(config=cfg)
            try:
                self.assertFalse(app.orchestrator.watcher_active)
            finally:
                cfg.close_logger()

    def test_cli_global_containment_flags_port_isolation_and_dry_runs(self):
        """Verifies CLI global containment flags (--data-dir, --log-dir, --tray-only), --dry-run, and --port."""
        sb_data = self.root / "cli_isolated" / "data"
        sb_logs = self.root / "cli_isolated" / "logs"
        (sb_data / "rips").mkdir(parents=True, exist_ok=True)
        (sb_data / "rips" / "Sample Movie (2021).mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 512)

        base_flags = [
            "--data-dir",
            str(sb_data),
            "--log-dir",
            str(sb_logs),
            "--tray-only",
        ]

        with patch.dict(os.environ, {"APP_ISOLATED_TEST": "1"}, clear=False):
            try:
                r_scan = self.runner.invoke(cli_app, [*base_flags, "scan"])
                self.assertEqual(r_scan.exit_code, 0, r_scan.output)
                self.assertIn("Found 1 MKV file(s)", r_scan.output)

                r_stage_dry = self.runner.invoke(cli_app, [*base_flags, "stage", "--clean", "--dry-run"])
                self.assertEqual(r_stage_dry.exit_code, 0, r_stage_dry.output)
                self.assertIn("[Dry-Run] Redroom Stage Preview: 1 candidate MKV file(s)", r_stage_dry.output)
                self.assertIn("Sample Movie", r_stage_dry.output)

                r_watch_dry = self.runner.invoke(cli_app, [*base_flags, "watch", "--dry-run"])
                self.assertEqual(r_watch_dry.exit_code, 0, r_watch_dry.output)
                self.assertIn("[Dry-Run] Watcher pre-flight OK", r_watch_dry.output)

                r_serve_dry = self.runner.invoke(cli_app, [*base_flags, "serve", "--port", "18199", "--dry-run"])
                self.assertEqual(r_serve_dry.exit_code, 0, r_serve_dry.output)
                self.assertIn("[Dry-Run] Redroom Web App self-check OK", r_serve_dry.output)
                self.assertIn("Auto Watcher=OFF", r_serve_dry.output)

                r_status = self.runner.invoke(cli_app, [*base_flags, "status", "--port", "18199"])
                self.assertEqual(r_status.exit_code, 0, r_status.output)
                self.assertIn(":18199", r_status.output)
            finally:
                CONFIG.close_logger()

        # Refresh global CONFIG after patch.dict restores os.environ
        configure_runtime_environment()
        CONFIG.close_logger()

        cfg = RedroomConfig(cache_dir=sb_data / "cache", log_dir=sb_logs)
        try:
            self.assertEqual(get_pid_file(cfg, port=5180).name, "redroom_web.pid")
            self.assertEqual(get_pid_file(cfg, port=18199).name, "redroom_web_18199.pid")
        finally:
            cfg.close_logger()

        self.assertEqual(_extract_unc_host(r"\\NAS-SERVER\Media\Movies"), "NAS-SERVER")
        self.assertEqual(_extract_unc_host("//nas02.local/share/tv"), "nas02.local")
        self.assertEqual(_extract_unc_host(""), "")

    def test_reproducible_installer_pipeline_and_version_current_single_exe(self):
        """Verifies Dev installer pipeline, Tier A 4-folder layout (zero legacy Installers/), and optional Releases/
        bundle.
        """
        if (REPO_ROOT / "installer" / "Redroom.Installer.csproj").exists():
            dev_root = REPO_ROOT
            releases_dir = REPO_ROOT.parent / "Releases"
            legacy_installers_dir = REPO_ROOT.parent / "Installers"
            self.assertFalse(
                legacy_installers_dir.exists(),
                f"Legacy Installers/ folder must remain retired: {legacy_installers_dir}",
            )
            self.assertTrue((dev_root / "installer" / "Program.cs").exists())
            self.assertTrue((dev_root / "installer" / "RedroomInstallerRunner.cs").exists())
            self.assertTrue((dev_root / "installer" / "installer.manifest.json").exists())
            self.assertTrue((dev_root / "scripts" / "build_installer.ps1").exists())
            self.assertTrue((dev_root / "scripts" / "pkg_release_bundle.py").exists())
            self.assertTrue((dev_root / "docs" / "OPERATIONS.md").exists())
            csproj_text = (dev_root / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
            self.assertIn(f">{redroom.__version__}</Version>", csproj_text)

            version_dir = releases_dir / f"v{redroom.__version__}"
            if version_dir.is_dir():
                exe_files = [p for p in version_dir.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
                self.assertGreaterEqual(len(exe_files), 1, f"Expected installer .exe(s) in {version_dir}")
                target_exe = sorted(exe_files, key=lambda p: p.stat().st_mtime, reverse=True)[0]
                verify_res = subprocess.run([str(target_exe), "--verify"], capture_output=True, text=True, timeout=30)
                self.assertEqual(verify_res.returncode, 0, verify_res.stderr or verify_res.stdout)

    def test_pipeline_antigravity_log_callback_forwarding(self):
        """Verifies MediaPipeline wires log_callback into AntigravityBridge so AI telemetry reaches logs."""
        from redroom.core.pipeline import MediaPipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                processed_dir=root / "processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
            )
            captured: list[str] = []
            try:
                pipeline = MediaPipeline(config=cfg, log_callback=captured.append)
                pipeline.antigravity.log("🧠 [AI Consult] Nightly telemetry forwarding check")
                self.assertTrue(
                    any("Nightly telemetry forwarding check" in line for line in captured),
                    f"Expected forwarded AntigravityBridge log in {captured}",
                )
            finally:
                cfg.close_logger()

    def test_full_season_candidates_retained_for_micro_brief(self):
        """Verifies 15-episode TV seasons retain all 15 ranked candidates across ProgressiveMatcher and
        build_micro_prompt.
        """
        from redroom.core.antigravity_bridge import AntigravityBridge
        from redroom.core.matcher import ProgressiveMatcher
        from redroom.core.prober import MediaProbeResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(cache_dir=root / "cache", log_dir=root / "logs")
            try:
                matcher = ProgressiveMatcher(cfg)
                bridge = AntigravityBridge(cfg)
                probe = MediaProbeResult(
                    path=root / "TALES FROM THE CRYPT SEASON 6 DISC 1-B4.mkv",
                    filename="TALES FROM THE CRYPT SEASON 6 DISC 1-B4.mkv",
                    duration_seconds=1560.0,
                    size_bytes=900_000_000,
                )
                episodes = [
                    {
                        "id": 179000 + idx,
                        "episode_number": idx,
                        "season_number": 6,
                        "name": f"Episode Title {idx:02d}",
                        "overview": f"Unique synopsis keywords alpha{idx} beta{idx} gamma{idx}.",
                        "runtime": 26,
                    }
                    for idx in range(1, 16)
                ]
                res = matcher.match_episode(
                    probe=probe,
                    dialogue_samples={"opening": "some unrelated dialogue lines"},
                    show_title="Tales from the Crypt",
                    year=1989,
                    season_num=6,
                    candidates=episodes,
                    file_index=1,
                )
                self.assertEqual(len(res.candidates_ranked), 15)
                brief = bridge.build_micro_prompt(
                    show_or_movie_hint="Tales from the Crypt",
                    filename=probe.filename,
                    runtime_seconds=probe.duration_seconds,
                    dialogue_samples={"opening": "some unrelated dialogue lines"},
                    candidates=res.candidates_ranked,
                )
                self.assertEqual(len(brief["candidates"]), 15)
            finally:
                cfg.close_logger()

    def test_resolve_staging_paths_retains_medium_episode_titles_and_trims_gracefully(self):
        """Verifies _resolve_staging_paths preserves 17-31 char episode titles under default 240 limit and trims
        gracefully when constrained.
        """
        from redroom.core.matcher import MatchResult
        from redroom.core.pipeline import MediaPipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                processed_dir=root / "processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
            )
            try:
                self.assertEqual(cfg.max_path_limit, 240)
                pipeline = MediaPipeline(config=cfg)
                mr = MatchResult(
                    matched=True,
                    confidence=1.0,
                    is_verified=True,
                    is_movie=False,
                    title="Tales from the Crypt",
                    year=1989,
                    season_num=7,
                    episode_num=3,
                    episode_title="A Slight Case of Murder",
                    source_type="DVD",
                    edition_tag="DVD",
                )
                short_staging = root / "staging"
                # Normalize budget relative to short_staging length (equivalent to a 22-char staging root under
                # default 240 limit)
                cfg.max_path_limit = len(str(short_staging)) + (240 - 22)
                _folder, stem, _tdir, tmkv = pipeline._resolve_staging_paths(mr, short_staging, " [work-877c56]")
                self.assertIn("A Slight Case of Murder", stem)
                self.assertLessEqual(len(str(tmkv)), cfg.max_path_limit)

                # When episode_title is ultra-long (85 chars), graceful trimming keeps a meaningful prefix while
                # staying <= max_path_limit
                mr_long = MatchResult(
                    matched=True,
                    confidence=1.0,
                    is_verified=True,
                    is_movie=False,
                    title="Tales from the Crypt",
                    year=1989,
                    season_num=7,
                    episode_num=12,
                    episode_title=(
                        "Ear Today Gone Tomorrow With An Extraordinarily Long Extended Collector Subtitle Suffix"
                    ),
                    source_type="DVD",
                    edition_tag="DVD",
                )
                _f2, stem2, _td2, tmkv2 = pipeline._resolve_staging_paths(mr_long, short_staging, " [work-3a0bf8]")
                self.assertIn("Ear Today", stem2)
                self.assertLessEqual(len(str(tmkv2)), cfg.max_path_limit)
            finally:
                cfg.close_logger()

    def test_refactored_modules_enforce_sloc_headers_comment_hygiene_and_ruff(self):
        """Enforces <=400 code SLOC, @module headers, zero PY-003/banner/narrating comments, <=110-line functions,
        and Ruff format/lint on modularized slices and scripts.
        """
        import ast
        import io
        import shutil
        import tokenize

        header_tags = ("@module:", "@purpose:", "@depends-on:", "@exports:")
        narrating_re = re.compile(
            r"^\s*#\s*(?:Pass\s+\d+\b|Step\s+\d+\b|Phase\s+\d+\b|\d+\.\s+[A-Z]|Section\s*:|Helpers?\b)",
            re.I,
        )
        directive_re = re.compile(
            r"^\s*#\s*(?:@module:|@purpose:|@depends-on:|@exports:|@loc-allow\b|noqa\b|type:\s*ignore\b|"
            r"pragma:\s*|fmt:\s*|!/)",
            re.I,
        )
        banner_re = re.compile(r"^\s*#\s*(?:={12,}|-{12,}|\*{12,}|\[AI-CONTEXT:)")

        modular_files = [
            REPO_ROOT / "redroom/core/antigravity_bridge.py",
            REPO_ROOT / "redroom/core/forensic_sandbox.py",
            REPO_ROOT / "redroom/core/integrity.py",
            REPO_ROOT / "redroom/core/matcher.py",
            REPO_ROOT / "redroom/core/pipeline.py",
            REPO_ROOT / "redroom/core/subtitles.py",
            *sorted((REPO_ROOT / "redroom/core").glob("config*.py")),
            *sorted((REPO_ROOT / "redroom/features").rglob("*.py")),
            *sorted((REPO_ROOT / "redroom/ui").glob("cli*.py")),
            *sorted((REPO_ROOT / "scripts").glob("*.py")),
        ]
        self.assertGreaterEqual(len(modular_files), 60)

        for py_path in modular_files:
            text = py_path.read_text(encoding="utf-8")
            lines = text.splitlines()
            rel = py_path.relative_to(REPO_ROOT)

            code_sloc = sum(1 for ln in lines if ln.strip() and not ln.lstrip().startswith("#"))
            self.assertLessEqual(code_sloc, 400, f"{rel} exceeded 400 code SLOC ({code_sloc})")

            if code_sloc > 15:
                hash_head = "\n".join(ln for ln in lines[:15] if ln.lstrip().startswith("#"))
                for tag in header_tags:
                    self.assertIn(tag, hash_head, f"{rel} missing {tag} in # header")

            for idx, ln in enumerate(lines, 1):
                self.assertIsNone(banner_re.match(ln), f"{rel}:{idx} has decorative banner wall")

            comments: list[str] = []
            for tok in tokenize.generate_tokens(io.StringIO(text + "\n").readline):
                if tok.type == tokenize.COMMENT:
                    txt = tok.string.strip()
                    if not directive_re.match(txt):
                        comments.append(txt)
            narrating = [c for c in comments if narrating_re.match(c)]
            self.assertLess(len(narrating), 3, f"{rel} has {len(narrating)} narrating comments")
            if code_sloc >= 40:
                self.assertLess(len(comments), 12, f"{rel} has too many non-directive comments ({len(comments)})")

            tree = ast.parse(text, filename=str(py_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    is_bare_pass = (
                        isinstance(node.body, list) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                    )
                    self.assertFalse(is_bare_pass, f"{rel}:{node.lineno} has silent except: pass (PY-003)")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and getattr(node, "end_lineno", None):
                    is_closure_factory = (
                        len(node.body) <= 3
                        and any(isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) for st in node.body)
                        and isinstance(node.body[-1], ast.Return)
                    )
                    if not is_closure_factory:
                        fn_sloc = sum(
                            1
                            for ln in lines[node.lineno - 1 : node.end_lineno]
                            if ln.strip() and not ln.lstrip().startswith("#")
                        )
                        self.assertLessEqual(
                            fn_sloc, 110, f"{rel}:{node.lineno} function {node.name} has {fn_sloc} code lines (> 110)"
                        )

        ruff_bin = Path(REPO_ROOT / ".venv" / "Scripts" / "ruff.exe")
        ruff_cmd = str(ruff_bin) if ruff_bin.is_file() else (shutil.which("ruff") or "")
        if ruff_cmd:
            fmt = subprocess.run([ruff_cmd, "format", "--check", "redroom", "scripts", "tests"], cwd=REPO_ROOT)
            self.assertEqual(fmt.returncode, 0, "ruff format --check failed on Dev/redroom scripts tests")
            chk = subprocess.run([ruff_cmd, "check", "redroom", "scripts", "tests"], cwd=REPO_ROOT)
            self.assertEqual(chk.returncode, 0, "ruff check failed on Dev/redroom scripts tests")


if __name__ == "__main__":
    unittest.main()
