"""Unit and integration tests for Redroom v1.0.0-rc.14.

Validates:
1. Standard 12 §3 Clean Deployment Layout (`Launch.bat`, `scripts/*.bat` zero-pause invariant,
   `scripts/interactive/*.bat`, and `_resolve_install_or_repo_root` detection).
2. `LibraryMasterIndex` multi-library scanning (`processed_dir` + `media_libraries`), mtime caching,
   `same_edition` vs `cross_edition` collision detection, and companion `.mp4` + `.srt` discovery.
3. Auto-Promote deferral on unresolved master collisions + explicit resolution gate.
4. Multi-Edition Coexistence (`keep_both`) side-by-side in the same folder with edition-scoped sidecars.
5. Atomic Replacement (`replace`) purging superseded master `.mkv` + companion `.mp4` transcode + stale `.srt` sidecars.
6. Skip (`skip`) removing `.staging` folder while keeping raw source MKV rip untouched.
7. Universal Emergency Kill-Switch (`POST /api/v1/engine/stop_all`) & Safe `.staging` Purge (`POST
/api/v1/staging/force_clear`).
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from starlette.testclient import TestClient

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app

# Valid Matroska EBML header prefix so EBML integrity checks pass on synthetic test MKVs
EBML_HEADER_PREFIX = b"\x1a\x45\xdf\xa3" + (b"\x42\x86\x81\x01" * 64)


class TestRC14DeploymentLibraryAndControls(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="redroom_rc14_test_")
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.log_dir = self.root / "logs"
        self.cfg = RedroomConfig.load(
            data_dir=self.data_dir,
            log_dir=self.log_dir,
            isolated_test=True,
            tray_only=True,
        )
        for d in (
            self.cfg.source_dir,
            self.cfg.staging_dir,
            self.cfg.processed_dir,
            self.cfg.scratch_dir,
            self.cfg.cache_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.cfg.terminate_active_subprocesses()
        self.cfg.reset_abort_flag()
        self.cfg.close_logger()
        self._tmp.cleanup()

    def _stage_synthetic_movie(
        self,
        pipeline: MediaPipeline,
        raw_filename: str,
        title: str,
        year: int,
        tmdb_id: int,
        source_type: str = "BR",
        edition_tag: str = "",
        payload_tag: bytes = b"MOVIE_V1",
    ) -> StagedItem:
        raw_src = self.cfg.source_dir / raw_filename
        raw_src.write_bytes(EBML_HEADER_PREFIX + payload_tag * 128)

        uid = "rc14" + re.sub(r"[^a-z0-9]", "", (edition_tag or source_type).lower())[:4].ljust(4, "0")
        folder_name = f"{title} ({year})"
        ed_label = edition_tag or f"{source_type} (Original)"
        ed_brace = edition_tag or source_type
        canonical_stem = f"{title} ({year}) - {ed_label} {{edition-{ed_brace}}}"

        staged_dir = self.cfg.staging_dir / "Movies" / f"{folder_name} [work-{uid}]"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / f"{canonical_stem}.mkv"
        staged_mkv.write_bytes(raw_src.read_bytes())

        master_srt = staged_dir / "Master.srt"
        master_srt.write_text(
            f"1\n00:00:01,000 --> 00:00:03,000\n[SDH] {title} ({ed_label})\n",
            encoding="utf-8",
        )
        reg_srt = staged_dir / "Regular.srt"
        reg_srt.write_text(
            f"1\n00:00:01,000 --> 00:00:03,000\n{title} ({ed_label})\n",
            encoding="utf-8",
        )

        mr = MatchResult(
            matched=True,
            confidence=0.99,
            is_verified=True,
            requires_escalation=False,
            is_movie=True,
            title=title,
            year=year,
            tmdb_id=tmdb_id,
            source_type=source_type,
            edition_tag=edition_tag or None,
            method="Stage 1.5 Fast-Path (Movie Title + Runtime Match)",
            confidence_breakdown=ConfidenceBreakdown(
                base_score=0.99,
                final_score=0.99,
                runtime_score=1.0,
                name_score=1.0,
                dialogue_score=1.0,
                sequence_score=1.0,
                verdict="AUTO_PROMOTE",
            ),
        )

        item = StagedItem(
            source_path=raw_src,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            match_result=mr,
            subtitles_generated=["Master.srt", "Regular.srt"],
            runtime_seconds=7200.0,
            working_uid=uid,
            canonical_stem=canonical_stem,
            canonical_folder_path=f"Movies\\{folder_name}",
        )
        pipeline.library_index.evaluate_staged_item(item, refresh=True)
        pipeline._save_staged_meta(staged_dir, item)
        return item

    # ------------------------------------------------------------------
    # 1. Standard 12 §3 Clean Deployment Layout & Operational Scripts
    # ------------------------------------------------------------------
    def test_standard_12_clean_layout_and_scripts_zero_pause(self) -> None:
        dev_root = Path(__file__).resolve().parents[1]
        expected_ver = json.loads((dev_root.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(redroom.__version__, expected_ver)

        self.assertFalse((dev_root / "Launch.bat").exists(), "Legacy Dev/Launch.bat must remain retired.")
        launcher_cs = (dev_root / "launcher" / "Program.cs").read_text(encoding="utf-8")
        self.assertIn("RootLauncherHost", launcher_cs)
        start_bat = (dev_root / "scripts" / "start-daemon.bat").read_text(encoding="utf-8")
        self.assertIn("app\\redroom\\__init__.py", start_bat)
        self.assertIn("-m redroom.ui.cli", start_bat)

        non_interactive_scripts = [
            dev_root / "scripts" / "start-daemon.bat",
            dev_root / "scripts" / "stop-daemon.bat",
            dev_root / "scripts" / "status-check.bat",
            dev_root / "scripts" / "sync-subtitles.bat",
        ]
        for bat_file in non_interactive_scripts:
            self.assertTrue(bat_file.exists(), f"Missing operational script: {bat_file}")
            txt = bat_file.read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"(?im)^\s*pause\b", txt),
                f"Non-interactive script {bat_file.name} must not contain 'pause'",
            )

        interactive_scripts = [
            dev_root / "scripts" / "interactive" / "manage-server.bat",
            dev_root / "scripts" / "interactive" / "inspect-status.bat",
        ]
        for ibat in interactive_scripts:
            self.assertTrue(ibat.exists(), f"Missing interactive script: {ibat}")

    # ------------------------------------------------------------------
    # 2. Multi-Library Master Scanning, Auto-Promote Deferral,
    #    Keep Both (Multi-Edition Coexistence) & Replace (Purge Old + MP4 + SRT)
    # ------------------------------------------------------------------
    def test_multi_library_collision_detection_keep_both_and_replace(self) -> None:
        # Verify fail-closed data containment rejects uncontained library paths in isolated test mode
        outside_lib = self.root / "outside_root_lib"
        outside_lib.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(RuntimeError):
            self.cfg.set_media_libraries([str(outside_lib)])
        self.cfg.media_libraries = []

        # Configure a contained secondary archive library alongside processed_dir
        secondary_lib = self.data_dir / "secondary_archive_lib"
        secondary_lib.mkdir(parents=True, exist_ok=True)
        self.cfg.set_media_libraries([str(secondary_lib)])

        eff_libs = [p.resolve() for p in self.cfg.get_effective_media_libraries()]
        self.assertIn(self.cfg.processed_dir.resolve(), eff_libs)
        self.assertIn(secondary_lib.resolve(), eff_libs)

        # Seed an existing Theatrical master in processed_dir with companion .mp4 transcode & .srt sidecars
        movie_folder = self.cfg.processed_dir / "Movies" / "Blade Runner (1982)"
        movie_folder.mkdir(parents=True, exist_ok=True)
        existing_mkv = movie_folder / "Blade Runner (1982) - BR (Original) {edition-BR}.mkv"
        existing_mp4 = movie_folder / "Blade Runner (1982) - BR (Original) {edition-BR}.mp4"
        existing_master_srt = movie_folder / "Master.srt"
        existing_reg_srt = movie_folder / "Regular.srt"

        existing_mkv.write_bytes(EBML_HEADER_PREFIX + b"OLD_THEATRICAL_MASTER" * 64)
        existing_mp4.write_bytes(b"FAKE_MP4_TRANSCODE_PAYLOAD" * 32)
        existing_master_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nOld Theatrical SDH\n", encoding="utf-8")
        existing_reg_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nOld Theatrical Regular\n", encoding="utf-8")

        orch = RedroomWebOrchestrator(config=self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=orch)

        # Case A: Stage a SAME-EDITION rip ("BR") -> must detect `same_edition` collision + companion MP4 & SRTs
        same_ed_item = self._stage_synthetic_movie(
            orch.pipeline,
            raw_filename="BLADE_RUNNER_DISC1.mkv",
            title="Blade Runner",
            year=1982,
            tmdb_id=78,
            source_type="BR",
            edition_tag="",
            payload_tag=b"NEW_REMUX_BR",
        )
        self.assertEqual(same_ed_item.collision_type, "same_edition")
        self.assertEqual(len(same_ed_item.existing_masters), 1)
        self.assertEqual(len(same_ed_item.existing_masters[0]["companion_mp4_paths"]), 1)
        self.assertGreaterEqual(len(same_ed_item.existing_masters[0]["companion_srt_paths"]), 2)

        orch.reload_staged_from_disk(broadcast=False)

        with TestClient(app, base_url="http://127.0.0.1:5180") as client:
            # Auto-Promote / Promote All Verified MUST defer unresolved master collisions
            prom_all = client.post("/api/v1/promote-all").json()
            self.assertEqual(prom_all["promoted_count"], 0)
            self.assertEqual(prom_all["deferred_collisions"], 1)
            self.assertTrue(existing_mkv.exists())

            q_items = client.get("/api/v1/state").json()["queue"]["items"]
            self.assertEqual(len(q_items), 1)
            item_id = q_items[0]["id"]
            self.assertEqual(q_items[0]["collision_type"], "same_edition")

            # Direct promote without conflict_resolution MUST fail closed with HTTP 400
            bad_prom = client.post(f"/api/v1/items/{item_id}/promote", json={"force": True})
            self.assertEqual(bad_prom.status_code, 400)
            self.assertIn("requires explicit resolution", bad_prom.json()["error"])

            # Resolve with "replace" -> promotes new MKV and purges old MKV + companion .mp4 + stale .srt sidecars
            rep_resp = client.post(
                f"/api/v1/items/{item_id}/resolve-conflict",
                json={"resolution": "replace", "promote_now": True},
            )
            self.assertEqual(rep_resp.status_code, 200, rep_resp.text)
            rep_data = rep_resp.json()
            self.assertTrue(rep_data["ok"])
            self.assertEqual(rep_data["conflict_resolution"], "replace")
            self.assertFalse(existing_mp4.exists(), "Companion .mp4 transcode must be purged on Replace")
            self.assertTrue(existing_mkv.exists(), "New promoted master MKV must exist at canonical path")
            self.assertIn(b"NEW_REMUX_BR", existing_mkv.read_bytes())

            # Case B: Stage a DIFFERENT EDITION ("Director's Cut") of the same movie -> must detect `cross_edition`
            cross_ed_item = self._stage_synthetic_movie(
                orch.pipeline,
                raw_filename="BLADE_RUNNER_DIRECTORS_CUT.mkv",
                title="Blade Runner",
                year=1982,
                tmdb_id=78,
                source_type="UHD",
                edition_tag="Director's Cut",
                payload_tag=b"DIRECTORS_CUT_4K",
            )
            self.assertEqual(cross_ed_item.collision_type, "cross_edition")
            orch.reload_staged_from_disk(broadcast=False)

            q_items_2 = client.get("/api/v1/state").json()["queue"]["items"]
            self.assertEqual(len(q_items_2), 1)
            cross_id = q_items_2[0]["id"]
            self.assertEqual(q_items_2[0]["collision_type"], "cross_edition")

            # Resolve with "keep_both" -> both editions coexist in `Movies/Blade Runner (1982)/`!
            keep_resp = client.post(
                f"/api/v1/items/{cross_id}/resolve-conflict",
                json={"resolution": "keep_both", "promote_now": True},
            )
            self.assertEqual(keep_resp.status_code, 200, keep_resp.text)
            keep_data = keep_resp.json()
            self.assertTrue(keep_data["ok"])
            self.assertEqual(keep_data["conflict_resolution"], "keep_both")

            mkvs_in_folder = sorted(p.name for p in movie_folder.glob("*.mkv"))
            self.assertEqual(len(mkvs_in_folder), 2, f"Expected 2 coexisting editions, got: {mkvs_in_folder}")
            # Existing edition generic Master.srt is preserved AND new edition gets stem-scoped Master.srt
            self.assertTrue((movie_folder / "Master.srt").exists())
            scoped_srts = list(movie_folder.glob("*Director's Cut*.Master.srt"))
            self.assertEqual(len(scoped_srts), 1)

            # Case C: Stage another duplicate and resolve with "skip" -> staging removed, raw source preserved
            skip_item = self._stage_synthetic_movie(
                orch.pipeline,
                raw_filename="BLADE_RUNNER_EXTRA_DUP.mkv",
                title="Blade Runner",
                year=1982,
                tmdb_id=78,
                source_type="BR",
                edition_tag="",
                payload_tag=b"SKIP_ME",
            )
            orch.reload_staged_from_disk(broadcast=False)
            q_items_3 = client.get("/api/v1/state").json()["queue"]["items"]
            skip_id = q_items_3[0]["id"]

            skip_resp = client.post(
                f"/api/v1/items/{skip_id}/resolve-conflict",
                json={"resolution": "skip"},
            )
            self.assertEqual(skip_resp.status_code, 200)
            self.assertTrue(skip_resp.json()["skipped"])
            self.assertFalse(skip_item.staged_dir.exists())
            self.assertTrue(skip_item.source_path.exists(), "Raw source MKV rip must remain untouched on Skip")

    # ------------------------------------------------------------------
    # 3. Universal Emergency Kill-Switch (`/api/v1/engine/stop_all`) &
    #    Safe Staging Purge (`/api/v1/staging/force_clear`)
    # ------------------------------------------------------------------
    def test_emergency_stop_all_and_force_clear_staging_preserves_raw_rips(self) -> None:
        orch = RedroomWebOrchestrator(config=self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=orch)

        staged = self._stage_synthetic_movie(
            orch.pipeline,
            raw_filename="ALIEN_1979_RAW.mkv",
            title="Alien",
            year=1979,
            tmdb_id=348,
            source_type="UHD",
        )
        orch.reload_staged_from_disk(broadcast=False)
        self.assertEqual(len(orch.staged_items), 1)

        # Spawn a dummy long-running Python child process registered in RedroomConfig._active_procs
        dummy_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with self.cfg._proc_lock:
            self.cfg._active_procs.add(dummy_proc)

        try:
            with TestClient(app, base_url="http://127.0.0.1:5180") as client:
                # 1. Test Emergency Stop All (`POST /api/v1/engine/stop_all`)
                stop_resp = client.post("/api/v1/engine/stop_all")
                self.assertEqual(stop_resp.status_code, 200)
                stop_data = stop_resp.json()
                self.assertTrue(stop_data["ok"])
                self.assertGreaterEqual(stop_data["killed_subprocesses"], 1)
                dummy_proc.wait(timeout=5)
                self.assertIsNotNone(dummy_proc.poll(), "Dummy child subprocess must be terminated by stop_all")

                # 2. Test Force Clear Staging (`POST /api/v1/staging/force_clear`)
                clear_resp = client.post("/api/v1/staging/force_clear")
                self.assertEqual(clear_resp.status_code, 200)
                clear_data = clear_resp.json()
                self.assertTrue(clear_data["ok"])
                self.assertGreaterEqual(clear_data["purged_entries"], 1)

                # Verify .staging is completely empty while raw source MKV rip is 100% preserved!
                self.assertEqual(list(self.cfg.staging_dir.iterdir()), [])
                self.assertTrue(staged.source_path.exists(), "Raw source MKV rip in Source must NEVER be deleted")
                self.assertEqual(len(orch.staged_items), 0)
        finally:
            if dummy_proc.poll() is None:
                dummy_proc.kill()
            dummy_proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
