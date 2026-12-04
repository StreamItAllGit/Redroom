"""Comprehensive unit & integration test suite for Redroom v1.0.0-rc.3:
- LocalASREngine automatic CUDA (missing cublas64_12.dll on init or lazy generator) -> CPU (int8) fallback
- Redundant DISC x-B1.mkv Play-All compilation fast-hold when >= 2 DISC x-C1..Cn.mkv siblings exist
- Pure-Python offline QR SVG generator & PWA icon suite generator (192, 512, maskable, 180 apple-touch-icon)
- Sister-App Tiered Auth (localhost auto-trust, PBKDF2-SHA256 Admin PIN + 30-day HMAC cookie, API token, Tailscale
header)
- Full Starlette Web Dashboard REST API, Auto Watcher strictly OFF on startup, Manual Override, Promote, Remove &
History
- Complete retirement of CustomTkinter from redroom/
"""

import ast
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from starlette.testclient import TestClient

from redroom.core.asr import LocalASREngine
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.web.icons import ensure_pwa_icons
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.qr import encode_qr_matrix, generate_qr_svg
from redroom.web.server import create_web_app


class TestRedroomWebDashboardV100RC3(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = RedroomConfig()
        self.config.source_dir = self.root / "Rips"
        self.config.staging_dir = self.config.source_dir / ".staging"
        self.config.processed_dir = self.root / "Processed"
        self.config.scratch_dir = self.root / "Scratch"
        self.config.cache_dir = self.root / "Cache"
        self.config.log_dir = self.root / "logs"
        self.config.config_file = self.root / "config.json"
        for d in (
            self.config.source_dir,
            self.config.staging_dir,
            self.config.processed_dir,
            self.config.scratch_dir,
            self.config.cache_dir,
            self.config.log_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.terminate_active_subprocesses()
        self.config.reset_abort_flag()
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_zero_customtkinter_imports_anywhere_in_redroom_package(self):
        """Verifies CustomTkinter has been completely retired across all modules in redroom/."""
        pkg_root = Path(__file__).resolve().parents[1] / "redroom"
        offending = []
        for py_file in pkg_root.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if "customtkinter" in alias.name:
                            offending.append(f"{py_file.name}:{alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module and "customtkinter" in node.module:
                    offending.append(f"{py_file.name}:{node.module}")
        self.assertEqual(offending, [], f"CustomTkinter import still present: {offending}")

    def test_asr_cuda_missing_cublas_falls_back_to_cpu_on_init_and_lazy_iteration(self):
        """Verifies LocalASREngine automatically retries on CPU (int8) when cublas64_12.dll fails on init or
        transcription.
        """
        import wave

        fake_wav = self.config.scratch_dir / "sample.wav"
        with wave.open(str(fake_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 1600)
        out_srt_1 = self.config.scratch_dir / "out1.srt"
        out_srt_2 = self.config.scratch_dir / "out2.srt"

        # Case 1: CUDA fails immediately inside WhisperModel(...) constructor
        init_calls = []

        class FakeModelInitFailOnCuda:
            def __init__(self, model_size, device="cpu", compute_type="int8", **_kw):
                init_calls.append((device, compute_type))
                if device == "cuda":
                    raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

            def transcribe(self, _wav_in, **_kw):
                segs = [SimpleNamespace(start=1.0, end=3.5, text="Welcome to the Crypt, boils and ghouls!")]
                return iter(segs), SimpleNamespace(duration=10.0)

        asr1 = LocalASREngine(self.config)
        import faster_whisper  # ensure module imported before patching sys.modules["ctranslate2"]

        _ = faster_whisper
        fake_ct2 = SimpleNamespace(get_cuda_device_count=lambda: 1, StorageView=object)
        with (
            patch.dict("sys.modules", {"ctranslate2": fake_ct2}),
            patch("faster_whisper.WhisperModel", FakeModelInitFailOnCuda),
        ):
            segs1 = asr1.transcribe_audio(fake_wav)

        self.assertEqual(len(segs1), 1)
        self.assertEqual(init_calls, [("cuda", "float16"), ("cpu", "int8")])
        self.assertEqual(asr1._device, "cpu")
        self.assertTrue(asr1._cuda_disabled)
        self.assertIn("Welcome to the Crypt", segs1[0][2])

        # Case 2: WhisperModel("cuda") constructs lazily, then raises cublas64_12.dll during segment iteration!
        lazy_calls = []

        class FakeModelLazyFailOnCuda:
            def __init__(self, model_size, device="cpu", compute_type="int8", **_kw):
                self.device = device
                lazy_calls.append((device, compute_type))

            def transcribe(self, _wav_in, **_kw):
                if self.device == "cuda":

                    def _broken_gen():
                        raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                        yield  # pragma: no cover

                    return _broken_gen(), SimpleNamespace(duration=10.0)
                segs = [SimpleNamespace(start=2.0, end=4.5, text="Recovered cleanly via CPU int8 fallback.")]
                return iter(segs), SimpleNamespace(duration=10.0)

        asr2 = LocalASREngine(self.config)
        with (
            patch.dict("sys.modules", {"ctranslate2": fake_ct2}),
            patch("faster_whisper.WhisperModel", FakeModelLazyFailOnCuda),
        ):
            segs2 = asr2.transcribe_audio(fake_wav)

        self.assertEqual(len(segs2), 1)
        self.assertEqual(lazy_calls, [("cuda", "float16"), ("cpu", "int8")])
        self.assertEqual(asr2._device, "cpu")
        self.assertTrue(asr2._cuda_disabled)
        self.assertIn("Recovered cleanly via CPU int8 fallback", segs2[0][2])

    def test_redundant_b1_playall_fast_hold_skips_ocr_and_split_when_c_siblings_exist(self):
        """Verifies DISC 1-B1.mkv skips OCR & compilation splitting when all contiguous DISC 1-C1..C5.mkv siblings are
        present.
        """
        s07_dir = self.config.source_dir / "TV Shows" / "Tales from the Crypt" / "Season 07"
        s07_dir.mkdir(parents=True, exist_ok=True)
        b1 = s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv"
        c_siblings = [s07_dir / f"TALES FROM THE CRYPT SEASON 7 DISC 1-C{i}.mkv" for i in range(1, 6)]
        c1 = c_siblings[0]
        for p in (b1, *c_siblings):
            p.write_bytes(b"fake mkv stream")

        self.assertTrue(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=5))
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1, expected_episode_count=6))
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(c1))

        # Standalone B1 on Disc 2 with NO C1..Cn siblings must NOT be treated as redundant
        b1_disc2 = s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 2-B1.mkv"
        b1_disc2.write_bytes(b"standalone compilation")
        self.assertFalse(MediaPipeline.has_individual_disc_episode_siblings(b1_disc2))

        pipeline = MediaPipeline(config=self.config)
        b1_probe = MediaProbeResult(
            path=b1,
            filename=b1.name,
            size_bytes=6_500_000_000,
            duration_seconds=131.5 * 60.0,  # ~5 episodes
            video_tracks=[TrackInfo(id=0, type="video", codec="mpeg2video", width=720, height=480)],
            audio_tracks=[TrackInfo(id=1, type="audio", codec="ac3", language="eng")],
            subtitle_tracks=[TrackInfo(id=2, type="subtitles", codec="S_VOBSUB", language="eng")],
        )
        fake_eps = [
            {"id": 100 + i, "season_number": 7, "episode_number": i, "name": f"Ep {i}", "runtime": 26}
            for i in range(1, 6)
        ]

        # Pre-seed a stale superseded folder pointing to b1 (e.g. from an earlier mis-stage) to verify Step 5 cleanup
        stale_b1_dir = (
            self.config.staging_dir
            / "TV Shows"
            / "Tales from the Cryptkeeper (1993)"
            / "Season 01"
            / "Cryptkeeper - S01E01 [work-0dbb85]"
        )
        stale_b1_dir.mkdir(parents=True, exist_ok=True)
        (stale_b1_dir / ".staged_meta.json").write_text(
            __import__("json").dumps({"source_path": str(b1), "working_uid": "0dbb85"}),
            encoding="utf-8",
        )

        def _fake_get_tv_season(tmdb_id, s_num):
            if tmdb_id == 4629:
                # Secondary franchise show with single 131m special/episode that previously tricked Step 3b (>0.35)!
                return {
                    "season_number": s_num,
                    "episodes": [
                        {
                            "id": 999,
                            "season_number": 1,
                            "episode_number": 1,
                            "name": "While the Cat's Away",
                            "runtime": 131,
                        }
                    ],
                }
            return {"season_number": 7, "episodes": fake_eps}

        with (
            patch.object(pipeline.prober, "probe", return_value=b1_probe),
            patch.object(
                pipeline.tmdb,
                "search_tv_resilient",
                return_value=[
                    {"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"},
                    {"id": 4629, "name": "Tales from the Cryptkeeper", "first_air_date": "1993-09-18"},
                ],
            ),
            patch.object(
                pipeline.tmdb,
                "search_movie_resilient",
                return_value=[],
            ),
            patch.object(
                pipeline.tmdb,
                "get_tv_external_ids",
                return_value={"tvdb_id": 70726},
            ),
            patch.object(
                pipeline.tmdb,
                "get_tv_season",
                side_effect=_fake_get_tv_season,
            ),
            patch.object(
                pipeline.sub_mgr,
                "extract_track_to_srt",
                side_effect=AssertionError("OCR must NOT run on redundant B1 Play-All!"),
            ),
            patch.object(
                pipeline.sub_mgr,
                "extract_full_suite",
                side_effect=AssertionError("Sidecar suite must NOT run on redundant B1 Play-All!"),
            ),
            patch.object(
                pipeline.splitter,
                "split_compilation",
                side_effect=AssertionError("Splitter must NOT run on redundant B1 Play-All!"),
            ),
        ):
            staged = pipeline.process_file(b1, auto_escalate=False)

        self.assertIsNotNone(staged)
        self.assertFalse(staged.match_result.is_verified)
        self.assertEqual(staged.match_result.title, "Tales from the Crypt")
        self.assertIn("Redundant Play-All Compilation", staged.match_result.method)
        self.assertEqual(staged.subtitles_generated, [])
        self.assertTrue((staged.staged_dir / ".staged_meta.json").exists())
        self.assertFalse(
            stale_b1_dir.exists(), "Superseded .staged_meta.json directory for same source_path must be cleaned up!"
        )
        self.assertEqual(len(pipeline.load_staged_items()), 1)

    def test_qr_svg_generator_and_pwa_icon_dimensions(self):
        """Verifies pure-Python ISO 18004 QR SVG output and exact PWA icon PNG dimensions."""
        for url in (
            "http://127.0.0.1:5180",
            "http://192.168.1.42:5180",
            "https://workstation.tail12345.ts.net:8580",
        ):
            matrix = encode_qr_matrix(url)
            self.assertGreaterEqual(len(matrix), 21)
            self.assertEqual(len(matrix), len(matrix[0]))
            svg = generate_qr_svg(url)
            self.assertTrue(svg.startswith("<svg"))
            self.assertIn('role="img"', svg)
            self.assertIn("<path", svg)

        icons = ensure_pwa_icons(force=True)
        for name, expected_size in (
            ("icon-192.png", (192, 192)),
            ("icon-512.png", (512, 512)),
            ("icon-maskable-192.png", (192, 192)),
            ("icon-maskable-512.png", (512, 512)),
            ("apple-touch-icon.png", (180, 180)),
            ("logo-96.png", (96, 96)),
        ):
            self.assertIn(name, icons)
            with Image.open(icons[name]) as im:
                self.assertEqual(im.size, expected_size)
        self.assertTrue(icons["favicon.ico"].exists())

    def test_tiered_auth_localhost_remote_pin_cookie_api_token_and_tailscale(self):
        """Verifies Sister-App Tiered Auth across localhost, remote LAN PIN + cookie, Bearer token, and Tailscale."""
        orch = RedroomWebOrchestrator(config=self.config)
        app = create_web_app(config=self.config, orchestrator=orch)

        with TestClient(app) as client:
            # 1. Public shell & PWA assets always load
            r_idx = client.get("/")
            self.assertEqual(r_idx.status_code, 200)
            self.assertIn("Redroom", r_idx.text)

            r_sw = client.get("/sw.js")
            self.assertEqual(r_sw.status_code, 200)
            self.assertEqual(r_sw.headers.get("service-worker-allowed"), "/")

            r_man = client.get("/manifest.webmanifest")
            self.assertEqual(r_man.status_code, 200)

            # 2. Auto Watcher MUST ALWAYS start OFF
            r_health = client.get("/api/health").json()
            self.assertTrue(r_health["ok"])
            self.assertFalse(r_health["watcher_active"])
            self.assertFalse(orch.watcher_active)

            # 3. Simulated remote IP in open LAN mode (no PIN configured yet) -> allowed
            remote_hdr = {"X-Forwarded-For": "192.168.1.88"}
            r_open = client.get("/api/v1/state", headers=remote_hdr)
            self.assertEqual(r_open.status_code, 200)
            self.assertEqual(r_open.json()["auth"]["mode"], "open_network")

            # 4. Set an Admin PIN -> localhost remains auto-trusted, remote IP now gets 401!
            r_pin = client.post("/api/v1/auth/pin", json={"pin": "7492"})
            self.assertEqual(r_pin.status_code, 200)
            self.assertTrue(r_pin.json()["pin_configured"])
            client.cookies.clear()

            # Direct localhost still authorized automatically
            r_local = client.get("/api/v1/state")
            self.assertEqual(r_local.status_code, 200)
            self.assertTrue(r_local.json()["auth"]["is_localhost"])

            # Remote IP without cookie/token -> 401
            r_rem_blocked = client.get("/api/v1/state", headers=remote_hdr)
            self.assertEqual(r_rem_blocked.status_code, 401)

            # Tailscale Serve loopback reverse-proxy header -> authorized
            r_ts = client.get(
                "/api/v1/state",
                headers={"X-Forwarded-For": "100.88.12.5", "Tailscale-User-Login": "operator@tailnet"},
            )
            self.assertEqual(r_ts.status_code, 200)
            self.assertEqual(r_ts.json()["auth"]["mode"], "tailscale_identity")

            # API Token header -> authorized from remote IP
            api_tok = self.config.api_token
            r_tok = client.get(
                "/api/v1/state",
                headers={**remote_hdr, "Authorization": f"Bearer {api_tok}"},
            )
            self.assertEqual(r_tok.status_code, 200)
            self.assertEqual(r_tok.json()["auth"]["mode"], "api_token")

            # Wrong PIN -> 401; Correct PIN -> sets 30-day rr_session cookie & unlocks remote access
            r_bad = client.post("/api/v1/auth/unlock", json={"pin": "0000"}, headers=remote_hdr)
            self.assertEqual(r_bad.status_code, 401)

            r_good = client.post("/api/v1/auth/unlock", json={"pin": "7492"}, headers=remote_hdr)
            self.assertEqual(r_good.status_code, 200)
            self.assertIn("rr_session", r_good.cookies)

            r_rem_unlocked = client.get("/api/v1/state", headers=remote_hdr)
            self.assertEqual(r_rem_unlocked.status_code, 200)
            self.assertEqual(r_rem_unlocked.json()["auth"]["mode"], "session_cookie")

    def test_web_orchestrator_override_promote_remove_history_and_browse_workflow(self):
        """Verifies end-to-end Web Dashboard staging load, Manual Match Override, Promote, History, Remove & Browse."""
        raw_ep = self.config.source_dir / "DISC1_C4.mkv"
        raw_b1 = self.config.source_dir / "DISC1_B1.mkv"
        raw_ep.write_bytes(b"episode video payload")
        raw_b1.write_bytes(b"playall video payload")

        def _stage_fixture(src: Path, uid: str, title: str, method: str) -> StagedItem:
            st_dir = self.config.staging_dir / "TV Shows" / f"{title} [work-{uid}]"
            st_dir.mkdir(parents=True, exist_ok=True)
            st_mkv = st_dir / f"{title} [work-{uid}].mkv"
            st_mkv.write_bytes(b"staged video payload")
            (st_dir / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nHello!\n", encoding="utf-8")
            it = StagedItem(
                source_path=src,
                staged_dir=st_dir,
                staged_mkv=st_mkv,
                match_result=MatchResult(
                    matched=True,
                    confidence=0.45,
                    is_verified=False,
                    requires_escalation=True,
                    is_movie=False,
                    title=title,
                    year=1989,
                    season_num=7,
                    episode_num=None,
                    method=method,
                    confidence_breakdown=ConfidenceBreakdown(final_score=0.45, verdict="HOLD"),
                ),
                subtitles_generated=["Master.srt"],
                runtime_seconds=1560.0,
                working_uid=uid,
            )
            (st_dir / ".staged_meta.json").write_text(
                __import__("json").dumps(it.to_dict(), indent=2), encoding="utf-8"
            )
            return it

        _stage_fixture(raw_ep, "aa1122", "Ambiguous Show", "Low Confidence")
        _stage_fixture(raw_b1, "bb3344", "Tales PlayAll", "Redundant Play-All Compilation")

        self.config.keep_source_on_promote = True
        orch = RedroomWebOrchestrator(config=self.config)
        app = create_web_app(config=self.config, orchestrator=orch)

        with TestClient(app) as client:
            st = client.get("/api/v1/state").json()
            self.assertEqual(st["queue"]["counts"]["staged"], 2)
            self.assertEqual(st["queue"]["counts"]["review_needed"], 2)

            ep_id = orch.compute_item_id(raw_ep)
            b1_id = orch.compute_item_id(raw_b1)

            # 1. Config update round-trip
            r_cfg = client.post(
                "/api/v1/config",
                json={"confidence_threshold": 0.95, "ui_density": "comfortable", "subtitle_mode": "primary"},
            ).json()
            self.assertTrue(r_cfg["ok"])
            self.assertEqual(r_cfg["config"]["confidence_threshold_pct"], 95)
            self.assertEqual(r_cfg["config"]["ui_density"], "comfortable")
            self.assertEqual(r_cfg["config"]["subtitle_mode"], "primary")

            # 2. Manual Match Override -> restages to 100% Verified canonical Plex episode
            r_ov = client.post(
                f"/api/v1/items/{ep_id}/override",
                json={
                    "is_movie": False,
                    "title": "Crypt",
                    "year": 1989,
                    "season_num": 7,
                    "episode_num": 4,
                    "episode_title": "Escape",
                    "tmdb_id": 2391,
                    "tvdb_id": 70726,
                    "source_type": "DVD",
                },
            ).json()
            self.assertTrue(r_ov["ok"])
            self.assertTrue(r_ov["item"]["is_verified"])
            self.assertEqual(r_ov["item"]["confidence_pct"], 100)
            self.assertIn("S07E04 - Escape", r_ov["item"]["canonical_stem"])

            # 3. Promote verified item -> moves to Processed & shows up in /api/v1/history
            r_prom = client.post(f"/api/v1/items/{ep_id}/promote", json={"force": False}).json()
            self.assertTrue(r_prom["ok"])
            self.assertTrue(raw_ep.exists())  # keep_source_on_promote=True preserved source

            r_hist = client.get("/api/v1/history").json()
            self.assertTrue(r_hist["ok"])
            self.assertEqual(len(r_hist["items"]), 1)
            self.assertIn("S07E04 - Escape", r_hist["items"][0]["stem"])
            self.assertEqual(r_hist["items"][0]["subtitles_badge"], "Master")

            # 4. Remove B1 Play-All from staging without deleting raw source rip
            r_rem = client.post(f"/api/v1/items/{b1_id}/remove", json={"delete_source": False}).json()
            self.assertTrue(r_rem["ok"])
            self.assertFalse(r_rem["source_deleted"])
            self.assertTrue(raw_b1.exists())

            # 5. Remote Server Directory Browser & Clean Temp
            r_fs = client.get(f"/api/v1/fs/browse?path={self.root}").json()
            self.assertTrue(r_fs["ok"])
            dir_names = [e["name"] for e in r_fs["entries"]]
            self.assertIn("Rips", dir_names)
            self.assertIn("Processed", dir_names)

            (self.config.scratch_dir / "leftover.sup").write_bytes(b"123456")
            r_clean = client.post("/api/v1/clean", json={"dry_run": False, "max_age_hours": 0}).json()
            self.assertTrue(r_clean["ok"])
            self.assertGreaterEqual(r_clean["scratch_files_removed"], 1)

    def test_windowless_pythonw_null_stdout_stderr_uvicorn_config_safety(self):
        """Verifies pythonw.exe windowless execution (sys.stdout=None, sys.stderr=None) never crashes Uvicorn."""
        import sys

        import uvicorn

        from redroom.web.daemon import ensure_windowless_stdio

        orch = RedroomWebOrchestrator(config=self.config)
        app = create_web_app(config=self.config, orchestrator=orch)
        orig_out, orig_err = sys.stdout, sys.stderr
        try:
            sys.stdout = None
            sys.stderr = None
            ensure_windowless_stdio()
            self.assertIsNotNone(sys.stdout)
            self.assertIsNotNone(sys.stderr)
            uv_cfg = uvicorn.Config(
                app=app, host="127.0.0.1", port=5180, log_level="warning", log_config=None, access_log=False
            )
            uv_cfg.configure_logging()
        finally:
            sys.stdout = orig_out
            sys.stderr = orig_err

    def test_auto_watcher_and_scan_preserve_finished_staged_items_and_skip_rematching(self):
        """Regression test (v1.0.0-rc.4): enabling Auto Watcher or clicking Scan & Stage MUST preserve finished staged
        items.
        """
        import json
        import time

        ep_verified = self.config.source_dir / "Coraline (2009).mkv"
        ep_review = self.config.source_dir / "DISC 1-B1.mkv"
        ep_new = self.config.source_dir / "Brand_New_Rip.mkv"
        ep_verified.write_bytes(b"verified raw mkv bytes 1111")
        ep_review.write_bytes(b"review raw mkv bytes 2222")

        def _write_staged(src: Path, uid: str, title: str, verified: bool, conf: float) -> StagedItem:
            st_dir = self.config.staging_dir / "Movies" / f"{title} [work-{uid}]"
            st_dir.mkdir(parents=True, exist_ok=True)
            st_mkv = st_dir / f"{title} [work-{uid}].mkv"
            st_mkv.write_bytes(b"staged hardlink payload")
            it = StagedItem(
                source_path=src,
                staged_dir=st_dir,
                staged_mkv=st_mkv,
                match_result=MatchResult(
                    matched=True,
                    confidence=conf,
                    is_verified=verified,
                    requires_escalation=not verified,
                    is_movie=True,
                    title=title,
                    year=2009,
                    method="Fast-Path Name+Runtime" if verified else "Redundant Play-All Compilation",
                    confidence_breakdown=ConfidenceBreakdown(
                        final_score=conf, verdict="VERIFIED" if verified else "HOLD"
                    ),
                ),
                subtitles_generated=["Master.srt"] if verified else [],
                runtime_seconds=6000.0,
                working_uid=uid,
            )
            (st_dir / ".staged_meta.json").write_text(json.dumps(it.to_dict(), indent=2), encoding="utf-8")
            return it

        _write_staged(ep_verified, "c01111", "Coraline", True, 0.99)
        _write_staged(ep_review, "b12222", "Crypt PlayAll", False, 0.35)

        self.config.file_stability_seconds = 0
        orch = RedroomWebOrchestrator(config=self.config)
        app = create_web_app(config=self.config, orchestrator=orch)

        processed_by_watcher = []

        def _fake_watcher_process(mkv_path: Path, progress_callback=None, **_kw):
            processed_by_watcher.append(Path(mkv_path).name)
            return _write_staged(Path(mkv_path), "nw3333", "Brand New Movie", True, 0.98)

        try:
            with TestClient(app) as client:
                # Initial load: 2 finished staged items (1 Verified, 1 Review Needed)
                st0 = client.get("/api/v1/state").json()["queue"]
                self.assertEqual(st0["counts"]["staged"], 2)
                self.assertEqual(st0["counts"]["verified"], 1)
                self.assertEqual(st0["counts"]["review_needed"], 1)

                # Add 1 brand-new unstaged rip to source_dir right before enabling Auto Watcher
                ep_new.write_bytes(b"brand new unstaged mkv bytes 3333")

                # Enable Auto Watcher while inspecting finished staged items
                with patch("redroom.core.pipeline.MediaPipeline.process_file", side_effect=_fake_watcher_process):
                    r_w = client.post("/api/v1/watcher", json={"enabled": True}).json()
                    self.assertTrue(r_w["ok"])
                    self.assertTrue(r_w["watcher_active"])
                    self.assertIsNotNone(orch.watcher)

                    # Wait briefly for _startup_scan to finish registering candidates
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline:
                        with orch.watcher.handler._lock:
                            if (
                                ep_new in orch.watcher.handler._candidates
                                or "Brand_New_Rip.mkv" in processed_by_watcher
                            ):
                                break
                        time.sleep(0.05)

                    # CRITICAL ASSERTION 1: Already-staged items MUST still be state == "staged" (NOT overwritten to
                    # "queued"!)
                    st_during = client.get("/api/v1/state").json()["queue"]
                    by_name = {it["source_name"]: it for it in st_during["items"]}
                    self.assertEqual(by_name["Coraline (2009).mkv"]["state"], "staged")
                    self.assertTrue(by_name["Coraline (2009).mkv"]["is_verified"])
                    self.assertEqual(by_name["Coraline (2009).mkv"]["confidence_pct"], 99)
                    self.assertEqual(by_name["DISC 1-B1.mkv"]["state"], "staged")
                    self.assertEqual(by_name["DISC 1-B1.mkv"]["confidence_pct"], 35)

                    # CRITICAL ASSERTION 2: Watcher handler MUST NOT have queued ep_verified or ep_review
                    with orch.watcher.handler._lock:
                        cand_names = {p.name for p in orch.watcher.handler._candidates}
                    self.assertNotIn("Coraline (2009).mkv", cand_names)
                    self.assertNotIn("DISC 1-B1.mkv", cand_names)

                    # Wait for debouncer loop to process Brand_New_Rip.mkv
                    deadline2 = time.monotonic() + 7.0
                    while time.monotonic() < deadline2 and "Brand_New_Rip.mkv" not in processed_by_watcher:
                        time.sleep(0.15)
                    self.assertEqual(processed_by_watcher, ["Brand_New_Rip.mkv"])

                    # CRITICAL ASSERTION 3: If an already-staged source file changes byte size (re-ripped), watcher
                    # allows re-queue!
                    ep_review.write_bytes(b"re-ripped MUCH LARGER video payload 999999999999")
                    orch.watcher.handler._register_candidate(ep_review)
                    with orch.watcher.handler._lock:
                        cand_after_rerip = {p.name for p in orch.watcher.handler._candidates}
                    self.assertIn("DISC 1-B1.mkv", cand_after_rerip)

                    # Stop watcher -> DISC 1-B1.mkv still has its valid staged_dir on disk, so it stays "staged"!
                    client.post("/api/v1/watcher", json={"enabled": False})
                st_after_stop = client.get("/api/v1/state").json()["queue"]
                self.assertEqual(st_after_stop["counts"]["staged"], 3)

                # CRITICAL ASSERTION 4: Clicking "Scan & Stage Rips" when all 3 files are already staged skips
                # re-matching!
                with patch.object(
                    orch.pipeline,
                    "process_file",
                    side_effect=AssertionError("Scan & Stage must NOT re-match already-staged items!"),
                ):
                    r_scan = client.post("/api/v1/scan").json()
                    self.assertTrue(r_scan["ok"])
                    deadline3 = time.monotonic() + 3.0
                    while time.monotonic() < deadline3 and orch.scan_running:
                        time.sleep(0.05)

                st_final = client.get("/api/v1/state").json()["queue"]
                self.assertEqual(st_final["counts"]["staged"], 3)

                # CRITICAL ASSERTION 5: Pipeline logs are written strictly ONCE to disk (no duplicate lines)
                unique_marker = "UNIQUE_SINGLE_WRITE_MARKER_RC4_98765"
                orch.pipeline.log(unique_marker)
                log_files = list(self.config.log_dir.glob("redroom_*.log"))
                self.assertEqual(len(log_files), 1)
                log_text = log_files[0].read_text(encoding="utf-8")
                self.assertEqual(log_text.count(unique_marker), 1)
        finally:
            orch.set_watcher(False)


if __name__ == "__main__":
    unittest.main()
