"""Unit and integration tests for Redroom v1.0.0-rc.15:
- Phase 1: Unique temp-file promotion + serialized _promotion_lock + decoupled Watcher stabilization queue
- Phase 2: Dynamic size-proportional mkvmerge split timeouts + real-time progress + Google Lens OCR retry &
per-sheet Tesseract fallback
- Phase 3: Multi-story TMDB episode unrolling + title-precedence candidate re-binding +
standalone-before-compilations ordering
- Phase 4: Sister-App UI/UX shell (#sidebar-rail, zero #sister-strip), mother.manifest.json, ParityServiceManager
REST APIs
- Phase 5: WinForms dark Setup Wizard (InstallerWizardForm.cs, Redroom.Installer.csproj) & zero bare catch blocks
"""

import json
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from starlette.testclient import TestClient

import redroom
from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.config import RedroomConfig
from redroom.core.integrity import transactional_promote_item
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import (
    MediaPipeline,
    StagedItem,
    _expand_multi_story_episodes,
    _order_standalone_before_compilations,
)
from redroom.core.splitter import LosslessSplitter
from redroom.core.subtitle_ocr import process_google_lens_sheet_batch
from redroom.core.watcher import RipDebounceHandler
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app
from redroom.web.tray import _build_ico_bytes, is_managed_by_mother


class TestRC15QueueParityAndInstaller(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rr_rc15_test_")
        self.root = Path(self._tmp.name)
        self.cfg = RedroomConfig(data_dir=self.root / "data")
        for d in (
            self.cfg.source_dir,
            self.cfg.staging_dir,
            self.cfg.processed_dir,
            self.cfg.scratch_dir,
            self.cfg.cache_dir,
            self.cfg.log_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self.cfg.save()

    def tearDown(self) -> None:
        self.cfg.close_logger()
        self._tmp.cleanup()

    def _create_staged_episode(self, name: str, ep_num: int, title: str) -> StagedItem:
        uid = f"rc15ep{ep_num:02d}"
        folder_name = "Tales from the Crypt (1989)"
        season_folder = "Season 05"
        canonical_stem = f"Tales from the Crypt (1989) - S05E{ep_num:02d} - {title}"
        staged_folder = self.cfg.staging_dir / "TV Shows" / folder_name / f"{season_folder} [work-{uid}]"
        staged_folder.mkdir(parents=True, exist_ok=True)

        raw_src = self.cfg.source_dir / f"{name}_raw.mkv"
        payload = f"MKV_ASCII_FIXTURE_{name}_{ep_num}\n".encode() * 32
        raw_src.write_bytes(payload)

        mkv = staged_folder / f"{canonical_stem}.mkv"
        mkv.write_bytes(payload)
        srt = staged_folder / "Master.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello world\n", encoding="utf-8")

        match = MatchResult(
            matched=True,
            confidence=0.98,
            is_verified=True,
            requires_escalation=False,
            is_movie=False,
            title="Tales from the Crypt",
            year=1989,
            season_num=5,
            episode_num=ep_num,
            episode_title=title,
            tmdb_id=1000 + ep_num,
            method="Stage 2 Fast-Path",
            confidence_breakdown=ConfidenceBreakdown(
                base_score=0.98,
                final_score=0.98,
                runtime_score=1.0,
                name_score=1.0,
                dialogue_score=1.0,
                sequence_score=1.0,
                verdict="AUTO_PROMOTE",
            ),
        )
        item = StagedItem(
            source_path=raw_src,
            staged_dir=staged_folder,
            staged_mkv=mkv,
            match_result=match,
            subtitles_generated=["Master.srt"],
            runtime_seconds=1600.0,
            working_uid=uid,
            canonical_stem=canonical_stem,
            canonical_folder_path=f"TV Shows\\{folder_name}\\{season_folder}",
        )
        pipeline = MediaPipeline(self.cfg)
        pipeline.library_index.evaluate_staged_item(item, refresh=True)
        pipeline._save_staged_meta(staged_folder, item)
        return item

    # ------------------------------------------------------------------
    # Phase 1: Unique Temp Promotion, Serialized Lock & Decoupled Watcher
    # ------------------------------------------------------------------
    def test_phase1_unique_temp_promotion_and_concurrent_lock_safety(self) -> None:
        item0 = self._create_staged_episode("Crypt_S05E00", 0, "Pilot Intro")
        seen_parts: list[Path] = []

        def spy_fault(attempt: int, part_path: Path) -> None:
            seen_parts.append(part_path)
            if attempt == 1:
                raise OSError("Simulated transient write drop on attempt 1")

        report = transactional_promote_item(
            item=item0,
            processed_root=self.cfg.processed_dir,
            config=self.cfg,
            log_fn=lambda _m: None,
            strip_work_uid_fn=lambda s: re.sub(r"\s*\[work-[^\]]+\]", "", s),
            retry_delays=(0.01, 0.01),
            _fault_injector=spy_fault,
        )
        self.assertTrue(report.ok)
        self.assertGreaterEqual(len(seen_parts), 2)
        for p in seen_parts:
            self.assertRegex(p.name, r"^\.redroom_tmp_[0-9a-f]{8}_")
        # Attempt 1 and Attempt 2 for the same target must generate distinct random hex8 temp names
        self.assertNotEqual(seen_parts[0].name, seen_parts[1].name)

        # Clean item0 staging dir before testing concurrent orchestrator promotion
        shutil_mod = __import__("shutil")
        shutil_mod.rmtree(item0.staged_dir, ignore_errors=True)

        # Concurrent orchestrator promotion serialization test
        item1 = self._create_staged_episode("Crypt_S05E01", 1, "Death of Some Salesmen")
        item2 = self._create_staged_episode("Crypt_S05E02", 2, "As Ye Sow")
        orch = RedroomWebOrchestrator(config=self.cfg)
        orch.reload_staged_from_disk()

        results: list[dict] = []

        def run_promote_all() -> None:
            results.append(orch.promote_all_verified())

        t1 = threading.Thread(target=run_promote_all)
        t2 = threading.Thread(target=run_promote_all)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertTrue(orch.wait_for_promotions(timeout=10.0))

        total_promoted = sum(r.get("promoted_count", 0) for r in results)
        total_failed = sum(r.get("failed_count", 0) for r in results)
        self.assertEqual(total_promoted, 2)
        self.assertEqual(total_failed, 0)
        self.assertFalse(item1.staged_dir.exists())
        self.assertFalse(item2.staged_dir.exists())

    def test_phase1_watcher_decoupled_stabilization_queue(self) -> None:
        events: list[str] = []
        processed: list[str] = []
        gate = threading.Event()
        started = threading.Event()

        class FakePipeline:
            def __init__(self, cfg: RedroomConfig) -> None:
                self.config = cfg

            def _order_standalone_before_compilations(self, paths: list[Path]) -> list[Path]:
                return _order_standalone_before_compilations(paths)

            def process_file(self, path: Path, progress_callback=None):
                started.set()
                gate.wait(timeout=3.0)
                processed.append(path.name)
                return []

        handler = RipDebounceHandler(
            pipeline=FakePipeline(self.cfg),  # type: ignore[arg-type]
            status_callback=lambda p, st, msg, pct, it: events.append(f"{p.name}:{st}:{msg}"),
        )
        try:
            f_hold = self.cfg.source_dir / "SHOW_S1_D1-C0.mkv"
            f_comp = self.cfg.source_dir / "SHOW_S1_D1-B1.mkv"
            f_ep1 = self.cfg.source_dir / "SHOW_S1_D1-C1.mkv"
            for f in (f_hold, f_comp, f_ep1):
                f.write_bytes(b"DATA" * 16)
            with handler._lock:
                handler._ready_queue.append(f_hold)
            handler._ready_event.set()
            self.assertTrue(started.wait(timeout=2.0))

            # Enqueue B1 compilation and C1 standalone while worker is busy on C0
            handler._emit_status(f_comp, "queued", "⏳ Queued (Ready)", 100.0, None)
            handler._emit_status(f_ep1, "queued", "⏳ Queued (Ready)", 100.0, None)
            with handler._lock:
                handler._ready_queue.extend([f_comp, f_ep1])
                handler._ready_queue = handler.pipeline._order_standalone_before_compilations(handler._ready_queue)
                queued_names = [p.name for p in handler._ready_queue]
            self.assertEqual(queued_names, ["SHOW_S1_D1-C1.mkv", "SHOW_S1_D1-B1.mkv"])
            self.assertTrue(any("⏳ Queued (Ready)" in e for e in events))
        finally:
            gate.set()
            handler.stop()

    # ------------------------------------------------------------------
    # Phase 2: Dynamic Split Timeout, Progress & Google Lens OCR Fallback
    # ------------------------------------------------------------------
    def test_phase2_dynamic_split_timeout_and_google_lens_sheet_fallback(self) -> None:
        with patch("pathlib.Path.stat") as mock_stat:
            mock_stat.return_value.st_size = 13 * (1024**3)  # 13 GiB
            timeout_13gb = LosslessSplitter.compute_split_timeout(Path("dummy_13gb.mkv"))
        self.assertGreaterEqual(timeout_13gb, 2340)

        small_mkv = self.cfg.scratch_dir / "small.mkv"
        small_mkv.write_bytes(b"12345")
        self.assertEqual(LosslessSplitter.compute_split_timeout(small_mkv), 900)

        # Google Lens 3-sheet batch where sheet #2 fails Lens twice and falls back to Tesseract
        sheet1 = self.cfg.scratch_dir / "sheet1.png"
        sheet2 = self.cfg.scratch_dir / "sheet2.png"
        sheet3 = self.cfg.scratch_dir / "sheet3.png"
        for s in (sheet1, sheet2, sheet3):
            s.write_bytes(b"PNG_STUB")

        manifest_list = [
            {"sheet": str(sheet1), "bands": [{"start_ms": 1000, "end_ms": 2000}]},
            {"sheet": str(sheet2), "bands": [{"start_ms": 3000, "end_ms": 4000}]},
            {"sheet": str(sheet3), "bands": [{"start_ms": 5000, "end_ms": 6000}]},
        ]
        with (
            patch("redroom.core.subtitle_ocr.ocr_lens_sheet_with_retry") as mock_lens,
            patch("redroom.core.subtitle_ocr.isolated_sheet_tesseract_fallback") as mock_tess,
        ):
            mock_lens.side_effect = [
                [{"text": "Dialogue from Lens 1"}],
                None,
                [{"text": "Dialogue from Lens 3"}],
            ]
            mock_tess.return_value = [(3000, 4000, "Recovered by Tesseract fallback")]
            entries, succ, fail = process_google_lens_sheet_batch(
                config=self.cfg,
                lens_bin=Path("chrome-lens-ocr"),
                manifest_list=manifest_list,
                sheets_dir=self.cfg.scratch_dir,
                bitmap_name="track0.sup",
                map_coords_fn=lambda words, bands: [(bands[0]["start_ms"], bands[0]["end_ms"], words[0]["text"])],
                max_retries=2,
                retry_delay=0.01,
            )
        self.assertEqual((succ, fail), (2, 1))
        self.assertEqual(len(entries), 3)
        by_start = {s_ms: text for s_ms, _, text in entries}
        self.assertEqual(by_start[1000], "Dialogue from Lens 1")
        self.assertEqual(by_start[3000], "Recovered by Tesseract fallback")
        self.assertEqual(by_start[5000], "Dialogue from Lens 3")

    # ------------------------------------------------------------------
    # Phase 3: Multi-Story Unrolling & Title Precedence Over matched_id
    # ------------------------------------------------------------------
    def test_phase3_multi_story_unrolling_and_title_precedence(self) -> None:
        raw_eps = [
            {
                "id": 179329,
                "episode_number": 1,
                "name": "Death of Some Salesmen / As Ye Sow / Forever Ambergris",
                "overview": "First story. Second story. Third story.",
                "runtime": 90,
            },
            {
                "id": 179330,
                "episode_number": 2,
                "name": "Food for Thought",
                "overview": "Circus mind reader.",
                "runtime": 30,
            },
        ]
        expanded = _expand_multi_story_episodes(raw_eps)
        self.assertEqual(len(expanded), 4)
        self.assertEqual([e["episode_number"] for e in expanded], [1, 2, 3, 4])
        self.assertEqual(expanded[1]["name"], "As Ye Sow")
        self.assertEqual(expanded[1]["runtime"], 30)
        self.assertTrue(expanded[1]["_unrolled_multi_story"])
        self.assertEqual(expanded[2]["name"], "Forever Ambergris")

        bridge = AntigravityBridge(self.cfg)
        candidates = [
            {
                "id": str(ep["id"]),
                "tmdb_id": 2527,
                "show_title": "Tales from the Crypt",
                "season_number": 5,
                "episode_number": ep["episode_number"],
                "title": ep["name"],
                "name": ep["name"],
                "runtime": ep["runtime"],
            }
            for ep in expanded
        ]
        pool = {c["id"]: c for c in candidates}
        matched = bridge._lookup_candidate_in_pool(
            pool=pool,
            candidates=candidates,
            matched_id="179329",
            tmdb_id=2527,
            season_num=5,
            episode_num=1,
            title_hint="As Ye Sow",
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["episode_number"], 2)
        self.assertEqual(matched["title"], "As Ye Sow")

        # Verify standalone-first ordering
        files = [
            Path("TALES_FROM_THE_CRYPT_S5_D1-B1.mkv"),
            Path("TALES_FROM_THE_CRYPT_S5_D1-C2.mkv"),
            Path("TALES_FROM_THE_CRYPT_S5_D1-C1.mkv"),
        ]
        ordered = _order_standalone_before_compilations(files)
        self.assertEqual(
            [p.name for p in ordered],
            [
                "TALES_FROM_THE_CRYPT_S5_D1-C1.mkv",
                "TALES_FROM_THE_CRYPT_S5_D1-C2.mkv",
                "TALES_FROM_THE_CRYPT_S5_D1-B1.mkv",
            ],
        )

    # ------------------------------------------------------------------
    # Phase 4 & 5: Sister-App Parity REST APIs, Mother Manifest & C# Wizard
    # ------------------------------------------------------------------
    def test_phase4_and_5_sister_app_parity_endpoints_and_installer_wizard(self) -> None:
        dev_root = Path(__file__).resolve().parents[1]
        expected_ver = json.loads((dev_root.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(redroom.__version__, expected_ver)

        manifest = json.loads((dev_root / "suite.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["appId"], "redroom")
        self.assertEqual(manifest["internalPort"], 5180)
        self.assertFalse(
            (dev_root / "mother.manifest.json").exists(), "Legacy mother.manifest.json must remain retired."
        )
        with patch.dict("os.environ", {"REDROOM_MANAGED_BY_MOTHER": "1"}):
            self.assertTrue(is_managed_by_mother())
        for state_name in ("idle", "busy", "error"):
            self.assertGreater(len(_build_ico_bytes(state_name)), 200)

        self._create_staged_episode("Crypt_S05E01", 1, "Death of Some Salesmen")
        orch = RedroomWebOrchestrator(config=self.cfg)
        orch.reload_staged_from_disk()
        app = create_web_app(config=self.cfg, orchestrator=orch)

        with TestClient(app, base_url="http://127.0.0.1:5180") as client:
            html = client.get("/").text
            self.assertIn('id="sidebar-rail"', html)
            self.assertNotIn('id="sister-strip"', html)
            self.assertIn('id="omni-search-dialog"', html)
            self.assertIn('closedby="any"', html)

            self.assertTrue(client.get("/api/v1/doctor").json()["ok"])
            self.assertGreaterEqual(len(client.get("/api/v1/scheduler/status").json()["schedules"]), 3)
            self.assertTrue(
                client.post(
                    "/api/v1/notifications/test", json={"title": "RC15 Test", "message": "Toast verified"}
                ).json()["ok"]
            )
            self.assertTrue(client.post("/api/v1/config/snapshots", json={"reason": "unit_test"}).json()["ok"])
            self.assertGreaterEqual(len(client.get("/api/v1/config/snapshots").json()["snapshots"]), 1)
            self.assertIn("source_dir:", client.get("/api/v1/config/export?format=yaml").text)
            self.assertEqual(client.post("/api/v1/engine/dry-run").json()["count"], 1)
            self.assertTrue(client.post("/api/v1/engine/suspend", json={"suspended": False}).json()["ok"])

        csproj_txt = (dev_root / "installer" / "Redroom.Installer.csproj").read_text(encoding="utf-8")
        self.assertIn("<OutputType>WinExe</OutputType>", csproj_txt)
        self.assertIn("<UseWindowsForms>true</UseWindowsForms>", csproj_txt)
        self.assertIn(expected_ver, csproj_txt)

        runner_cs = (dev_root / "installer" / "RedroomInstallerRunner.cs").read_text(encoding="utf-8")
        hooks_cs = (dev_root / "installer" / "RedroomInstallerHooks.cs").read_text(encoding="utf-8")
        prog_cs = (dev_root / "installer" / "Program.cs").read_text(encoding="utf-8")
        self.assertIn("StandardInstallerHost", runner_cs)
        self.assertFalse((dev_root / "installer" / "InstallerWizardForm.cs").exists())
        self.assertIsNone(re.search(r"\bcatch\s*\{", runner_cs))
        self.assertIsNone(re.search(r"\bcatch\s*\{", hooks_cs))
        self.assertIsNone(re.search(r"\bcatch\s*\{", prog_cs))


if __name__ == "__main__":
    unittest.main()
