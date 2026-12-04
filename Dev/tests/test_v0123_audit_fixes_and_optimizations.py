# @module: tests.test_v0123_audit_fixes_and_optimizations
# @purpose: Unit regression suite for Redroom v0.1.23 (audit fixes, OCR breaker, caches, GZip PII).
# @depends-on: gzip, hashlib, json, os, pathlib, subprocess, sys, tempfile, threading, time, unittest, redroom
# @exports: TestV0123AuditFixesAndOptimizations

from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

DEV_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = DEV_ROOT.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

import redroom
from redroom.core.config import RedroomConfig
from redroom.core.integrity import IntegrityLedger, transactional_promote_item
from redroom.core.library_scanner import _MAX_STAT_CACHE_ENTRIES, _put_bounded, scan_single_media_folder_fast
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import StagedItem
from redroom.core.subtitle_injector import (
    _resolve_mkvmerge_bin,
    inject_role_srts_into_mkv,
    is_mkv_srt_injection_up_to_date,
)
from redroom.core.subtitle_ocr import (
    is_lens_circuit_open,
    ocr_lens_sheet_with_retry,
    process_google_lens_sheet_batch,
    reset_lens_circuit_breaker,
)
from redroom.web.library_catalog import build_unified_library_response
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.parity import ParityServiceManager

_VALID_EBML_PAYLOAD = b"\x1a\x45\xdf\xa3" + b"MATROSKA_BASE_VIDEO_STREAM_" * 32


class TestV0123AuditFixesAndOptimizations(unittest.TestCase):
    """Verifies T1 through T9 deliverables and SemVer 0.1.23 lockstep."""

    def setUp(self) -> None:
        reset_lens_circuit_breaker()

    def tearDown(self) -> None:
        reset_lens_circuit_breaker()

    def _make_isolated_config(self, root: Path) -> RedroomConfig:
        cfg = RedroomConfig(
            source_dir=root / "Source",
            staging_dir=root / "Staging",
            processed_dir=root / "Processed",
            scratch_dir=root / "Scratch",
            cache_dir=root / "Cache",
            log_dir=root / "Logs",
            config_file=root / "config.json",
        )
        for d in (cfg.source_dir, cfg.staging_dir, cfg.processed_dir, cfg.scratch_dir, cfg.cache_dir, cfg.log_dir):
            d.mkdir(parents=True, exist_ok=True)
        return cfg

    # T1: Subtitle Injection Preservation & Up-To-Date Skip Guard
    def test_t1_promotion_preserves_injected_mkv_and_heals_corrupted_header(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_t1_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = self._make_isolated_config(root)
            cfg.inject_srt_into_mkv = False
            cfg.keep_source_on_promote = True

            raw_mkv = cfg.source_dir / "DISC1_T00.mkv"
            raw_mkv.write_bytes(_VALID_EBML_PAYLOAD)

            staged_dir = cfg.staging_dir / "Crypt_S01E01"
            staged_dir.mkdir(parents=True, exist_ok=True)
            injected_bytes = _VALID_EBML_PAYLOAD + b"__INJECTED_REDROOM_UTF8_SRT_TRACKS__"
            staged_mkv = staged_dir / "Tales from the Crypt - S01E01 - The Man Who Was Death - DVD (Original).mkv"
            staged_mkv.write_bytes(injected_bytes)
            (staged_dir / "Master.srt").write_text(
                "1\n00:00:01,000 --> 00:00:03,000\nHello kiddies!\n", encoding="utf-8"
            )

            mr = MatchResult(
                matched=True,
                title="Tales from the Crypt",
                year=1989,
                season_num=1,
                episode_num=1,
                episode_title="The Man Who Was Death",
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="DVD",
                is_movie=False,
            )
            item = StagedItem(
                source_path=raw_mkv,
                staged_dir=staged_dir,
                staged_mkv=staged_mkv,
                match_result=mr,
                subtitles_generated=["Master.srt"],
                canonical_stem=staged_mkv.stem,
                canonical_folder_path="TV Shows\\Tales from the Crypt (1989)\\Season 01\\Tales from the Crypt - S01E01",
            )
            report = transactional_promote_item(
                item, cfg.processed_dir, cfg, lambda _m: None, lambda s: s, refresh_index=False
            )
            mkv_recs = [r for r in report.files if r.target_path.suffix.lower() == ".mkv"]
            self.assertEqual(len(mkv_recs), 1)
            self.assertFalse(mkv_recs[0].repaired, "Injected MKV size divergence must NOT trigger raw overwrite")
            self.assertEqual(mkv_recs[0].target_path.read_bytes(), injected_bytes)

            staged_dir2 = cfg.staging_dir / "Crypt_S01E02"
            staged_dir2.mkdir(parents=True, exist_ok=True)
            corrupt_mkv = staged_dir2 / "Tales from the Crypt - S01E02 - And All Through the House - DVD (Original).mkv"
            corrupt_mkv.write_bytes(b"\x00" * 512)
            mr2 = MatchResult(
                matched=True,
                title="Tales from the Crypt",
                year=1989,
                season_num=1,
                episode_num=2,
                episode_title="And All Through the House",
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="DVD",
                is_movie=False,
            )
            item2 = StagedItem(
                source_path=raw_mkv,
                staged_dir=staged_dir2,
                staged_mkv=corrupt_mkv,
                match_result=mr2,
                subtitles_generated=[],
                canonical_stem=corrupt_mkv.stem,
                canonical_folder_path="TV Shows\\Tales from the Crypt (1989)\\Season 01\\Tales from the Crypt - S01E02",
            )
            report2 = transactional_promote_item(
                item2, cfg.processed_dir, cfg, lambda _m: None, lambda s: s, refresh_index=False
            )
            mkv_recs2 = [r for r in report2.files if r.target_path.suffix.lower() == ".mkv"]
            self.assertTrue(mkv_recs2[0].repaired, "Zero-filled staged MKV header MUST self-heal from raw rip")
            self.assertEqual(mkv_recs2[0].target_path.read_bytes(), _VALID_EBML_PAYLOAD)

    def test_t1_is_mkv_srt_injection_up_to_date_mtime_and_tracks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_uptodate_", ignore_cleanup_errors=True) as tmp:
            d = Path(tmp)
            srt = d / "Master.srt"
            mkv = d / "Movie (2020).mkv"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            mkv.write_bytes(_VALID_EBML_PAYLOAD)
            now = time.time()
            os.utime(srt, (now - 20.0, now - 20.0))
            os.utime(mkv, (now, now))

            probe_json = json.dumps(
                {"tracks": [{"id": 2, "type": "subtitles", "properties": {"track_name": "Redroom Master (SDH)"}}]}
            )
            fake_res = SimpleNamespace(returncode=0, stdout=probe_json, stderr="")
            with (
                patch("redroom.core.subtitle_injector.shutil.which", return_value="mkvmerge"),
                patch("redroom.core.subtitle_injector.subprocess.run", return_value=fake_res) as mock_run,
            ):
                self.assertTrue(is_mkv_srt_injection_up_to_date(mkv, d))
                if os.name == "nt":
                    self.assertEqual(mock_run.call_args.kwargs.get("creationflags"), subprocess.CREATE_NO_WINDOW)
                os.utime(srt, (now + 20.0, now + 20.0))
                self.assertFalse(is_mkv_srt_injection_up_to_date(mkv, d))

    # T2: Scheduled Maintenance Handlers & Standard 18 UTC Audit Contract
    def test_t2_scheduler_clean_scratch_and_audit_library_integrity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_t2_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = self._make_isolated_config(root)
            orch = RedroomWebOrchestrator(config=cfg)
            try:
                stale_file = cfg.scratch_dir / "old_chunk.tmp"
                stale_file.write_bytes(b"stale")
                old_ts = time.time() - (24 * 3600)
                os.utime(stale_file, (old_ts, old_ts))

                clean_res = orch.clean_scratch(max_age_hours=1.0)
                self.assertTrue(clean_res["ok"])
                self.assertFalse(stale_file.exists())

                healthy_mkv = cfg.processed_dir / "Movies" / "Healthy (2020)" / "Healthy (2020).mkv"
                corrupt_mkv = cfg.processed_dir / "Movies" / "Corrupt (2020)" / "Corrupt (2020).mkv"
                missing_mkv = cfg.processed_dir / "Movies" / "Missing (2020)" / "Missing (2020).mkv"
                healthy_mkv.parent.mkdir(parents=True, exist_ok=True)
                corrupt_mkv.parent.mkdir(parents=True, exist_ok=True)
                healthy_mkv.write_bytes(_VALID_EBML_PAYLOAD)
                corrupt_mkv.write_bytes(b"\x00" * 256)

                ledger_payload = {
                    orch.integrity_ledger._norm_key(healthy_mkv): {
                        "path": str(healthy_mkv),
                        "crc32": "11111111",
                        "verified": True,
                    },
                    orch.integrity_ledger._norm_key(corrupt_mkv): {
                        "path": str(corrupt_mkv),
                        "crc32": "22222222",
                        "verified": True,
                    },
                    orch.integrity_ledger._norm_key(missing_mkv): {
                        "path": str(missing_mkv),
                        "crc32": "33333333",
                        "verified": True,
                    },
                }
                orch.integrity_ledger.ledger_path.write_text(json.dumps(ledger_payload), encoding="utf-8")

                audit_res = orch.audit_library_integrity()
                self.assertFalse(audit_res["ok"])
                self.assertEqual(audit_res["total_item_count"], 3)
                self.assertEqual(audit_res["totalItemCount"], 3)
                self.assertEqual(audit_res["verified_count"], 1)
                self.assertEqual(audit_res["missing_count"], 1)
                self.assertEqual(audit_res["corrupt_count"], 1)
                self.assertRegex(audit_res["verified_at_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
                self.assertEqual(audit_res["verified_at_utc"], audit_res["verifiedAtUtc"])

                orch._execute_scheduled_job(
                    {"id": "weekly_scratch_clean", "name": "Scratch Clean", "task_priority": "low"}
                )
                orch._execute_scheduled_job(
                    {"id": "daily_integrity_audit", "name": "Integrity Audit", "task_priority": "low"}
                )
            finally:
                orch.shutdown_engine()

    # T3: Literal-Safe PowerShell Manifest Write & CREATE_NO_WINDOW
    def test_t3_literal_safe_manifest_write_in_bracket_folder_and_no_window_flags(self) -> None:
        subtitles_src = (DEV_ROOT / "redroom" / "core" / "subtitles.py").read_text(encoding="utf-8")
        self.assertNotIn("Set-Content -Path (Join-Path $outDir 'manifest.json')", subtitles_src)
        self.assertIn("[System.IO.File]::WriteAllText((Join-Path $outDir 'manifest.json')", subtitles_src)
        parity_src = (DEV_ROOT / "redroom" / "web" / "parity.py").read_text(encoding="utf-8")
        self.assertIn("CREATE_NO_WINDOW", parity_src)

        with tempfile.TemporaryDirectory(prefix="rr_v0123_ps_", ignore_cleanup_errors=True) as tmp:
            bracket_dir = Path(tmp) / "Movie [BluRay] {edition-4K]"
            bracket_dir.mkdir(parents=True, exist_ok=True)
            ps_cmd = (
                f"$outDir = '{str(bracket_dir).replace(chr(39), chr(39) * 2)}'; "
                "$manifest = @(@{ sheet = 'sheet_001.png'; bands = @() }); "
                "[System.IO.File]::WriteAllText((Join-Path $outDir 'manifest.json'), "
                "($manifest | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((bracket_dir / "manifest.json").exists())

            fake_mkv = bracket_dir / "Sample.mkv"
            fake_mkv.write_bytes(_VALID_EBML_PAYLOAD)
            (bracket_dir / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nTest\n", encoding="utf-8")
            with (
                patch("redroom.core.subtitle_injector.shutil.which", return_value="mkvmerge"),
                patch(
                    "redroom.core.subtitle_injector.subprocess.run",
                    return_value=SimpleNamespace(returncode=1, stdout="", stderr="mock fail"),
                ) as mock_sub,
            ):
                inject_role_srts_into_mkv(fake_mkv, bracket_dir)
                if os.name == "nt":
                    for call in mock_sub.call_args_list:
                        self.assertEqual(call.kwargs.get("creationflags"), subprocess.CREATE_NO_WINDOW)

    # T4: Google Lens Deterministic Crash Fast-Abort & Circuit Breaker
    def test_t4_lens_deterministic_crash_fast_abort_and_batch_circuit_breaker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_lens_", ignore_cleanup_errors=True) as tmp:
            d = Path(tmp)
            fake_lens = d / "chrome-lens-cli.exe"
            fake_lens.write_bytes(b"MZ")
            sheet1 = d / "sheet_001.png"
            sheet1.write_bytes(b"PNG")

            cfg = MagicMock()
            cfg.run_cmd.return_value = SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=(
                    "Traceback (most recent call last):\n  File 'cli.py', line 4\nModuleNotFoundError: No module "
                    "named 'PIL'"
                ),
            )
            with patch("redroom.core.subtitle_ocr.time.sleep") as mock_sleep:
                out = ocr_lens_sheet_with_retry(
                    config=cfg,
                    lens_bin=fake_lens,
                    sheet_path=sheet1,
                    ocr_env={},
                    sheet_idx=1,
                    total_sheets=10,
                    done_subs=0,
                    total_subs=100,
                    sheet_pct=32.0,
                    bitmap_name="track2.sup",
                    max_retries=2,
                    retry_delay=1.5,
                )
                self.assertIsNone(out)
                self.assertEqual(cfg.run_cmd.call_count, 1)
                mock_sleep.assert_not_called()
                self.assertTrue(is_lens_circuit_open())

            manifest_10 = [
                {"sheet": str(d / f"sheet_{i:03d}.png"), "bands": [{"start_ms": 0, "end_ms": 1000}]}
                for i in range(1, 11)
            ]
            cfg.run_cmd.reset_mock()
            entries, succ, fail = process_google_lens_sheet_batch(
                config=cfg,
                lens_bin=fake_lens,
                manifest_list=manifest_10,
                sheets_dir=d,
                bitmap_name="track3.sup",
                map_coords_fn=lambda w, b: [],
            )
            self.assertEqual((entries, succ, fail), ([], 0, 10))
            cfg.run_cmd.assert_not_called()

            reset_lens_circuit_breaker()
            with patch("redroom.core.subtitle_ocr.ocr_lens_sheet_with_retry", return_value=None) as mock_ocr:
                entries2, succ2, fail2 = process_google_lens_sheet_batch(
                    config=cfg,
                    lens_bin=fake_lens,
                    manifest_list=manifest_10,
                    sheets_dir=d,
                    bitmap_name="track4.sup",
                    map_coords_fn=lambda w, b: [],
                )
                self.assertEqual((entries2, succ2, fail2), ([], 0, 10))
                self.assertEqual(mock_ocr.call_count, 2)
                self.assertTrue(is_lens_circuit_open())

    # T5: Hot-Path Caching, Zero Path.resolve(), & Multipart Rung Grouping
    def test_t5_ledger_cache_zero_resolve_and_multipart_rung_grouping(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_t5_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = self._make_isolated_config(root)
            IntegrityLedger.clear_cache()
            ledger = IntegrityLedger(cfg)
            mkv_p = (
                cfg.processed_dir
                / "Movies"
                / "Blade (1998)"
                / "UHD"
                / "Blade (1998) - UHD (Original) {edition-4K} pt1.mkv"
            )
            mkv_p.parent.mkdir(parents=True, exist_ok=True)
            mkv_p.write_bytes(_VALID_EBML_PAYLOAD)
            (mkv_p.parent / "Blade (1998) - UHD (1080p) {edition-4K} pt1.mkv").write_bytes(b"rung1")
            (mkv_p.parent / "Blade (1998) - UHD (Original) {edition-4K} pt2.mkv").write_bytes(_VALID_EBML_PAYLOAD)
            (mkv_p.parent / "Blade (1998) - UHD (1080p) {edition-4K} pt2.mkv").write_bytes(b"rung2")

            ledger.ledger_path.write_text(
                json.dumps({ledger._norm_key(mkv_p): {"path": str(mkv_p), "crc32": "CAFEBABE", "verified": True}}),
                encoding="utf-8",
            )
            first = ledger.load_all()
            self.assertEqual(len(first), 1)
            with patch.object(Path, "read_text", side_effect=AssertionError("Should hit _mem_cache")):
                self.assertEqual(first, ledger.load_all())

            masters = scan_single_media_folder_fast(mkv_p.parent, cfg.processed_dir)
            by_pt = {m.part_num: m for m in masters}
            self.assertEqual(set(by_pt.keys()), {1, 2})
            self.assertEqual(
                [Path(p).name for p in by_pt[1].companion_transcodes],
                ["Blade (1998) - UHD (1080p) {edition-4K} pt1.mkv"],
            )
            self.assertEqual(
                [Path(p).name for p in by_pt[2].companion_transcodes],
                ["Blade (1998) - UHD (1080p) {edition-4K} pt2.mkv"],
            )

            dummy_cache = {f"k{i}": i for i in range(_MAX_STAT_CACHE_ENTRIES)}
            _put_bounded(dummy_cache, "new_key", 999)
            self.assertLessEqual(len(dummy_cache), _MAX_STAT_CACHE_ENTRIES)

            orch = MagicMock()
            orch._lock = threading.RLock()
            orch._unified_library_cache = (0.0, [])
            orch.config = cfg
            orch.pipeline.library_index.load_from_cache_or_refresh.return_value = masters
            orch.list_promoted_history.side_effect = AssertionError(
                "list_promoted_history must be skipped when proc_root is indexed"
            )

            with patch.object(
                Path, "resolve", side_effect=AssertionError("Path.resolve() forbidden in library_catalog")
            ):
                resp = build_unified_library_response(orch, lambda subs: "None")
            self.assertEqual(resp["total"], 2)

    # T6 & T7: Installer GZip PII Hygiene, Static Assets & Version Lockstep
    def test_t6_and_t7_gzip_pii_hygiene_static_assets_and_0123_lockstep(self) -> None:
        active_state = json.loads((PROJECT_ROOT / "active.state").read_text(encoding="utf-8-sig"))
        expected_ver = active_state["version"]
        self.assertEqual(redroom.__version__, expected_ver)

        prog_cs = (DEV_ROOT / "installer" / "Program.cs").read_text(encoding="utf-8")
        self.assertNotIn(r"D:\Programs", prog_cs)
        self.assertIn("GZipStream", prog_cs)
        self.assertIn(".dll.gz", prog_cs)

        foundation_dll = DEV_ROOT / "lib" / "Foundation.Core.dll"
        raw_bytes = foundation_dll.read_bytes()
        gz_bytes = gzip.compress(raw_bytes, compresslevel=9)
        self.assertNotIn(b"D:\\Programs", gz_bytes)
        self.assertNotIn("D:\\Programs".encode("utf-16le"), gz_bytes)
        self.assertEqual(hashlib.sha256(gzip.decompress(gz_bytes)).hexdigest(), hashlib.sha256(raw_bytes).hexdigest())

        lib_js = (DEV_ROOT / "redroom" / "web" / "static" / "library-parity.js").read_text(encoding="utf-8")
        self.assertNotIn(".ex" + "ec(", lib_js)
        sw_js = (DEV_ROOT / "redroom" / "web" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"redroom-shell-v{expected_ver}", sw_js)
        self.assertIn(".catch(", sw_js)

        agents_bytes = (DEV_ROOT / "AGENTS.md").read_bytes()
        self.assertLess(len(agents_bytes), 2000)
        self.assertLessEqual(len(agents_bytes.decode("utf-8").splitlines()), 40)

    # T9: mkvmerge_path Resolution, Fail-Closed inject_only Sidecars & Backup Ledger Sync
    def test_t9_mkvmerge_path_inject_only_fallback_and_backup_ledger(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v0123_t9_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            cfg = self._make_isolated_config(root)
            fake_mkvmerge = root / "custom_mkvmerge.exe"
            fake_mkvmerge.write_bytes(b"MZ")
            cfg.mkvmerge_path = str(fake_mkvmerge)

            with patch("redroom.core.subtitle_injector.shutil.which", return_value=None):
                raw_bin, resolved_bin = _resolve_mkvmerge_bin(cfg)
                self.assertEqual((raw_bin, resolved_bin), (str(fake_mkvmerge), str(fake_mkvmerge)))

                missing_cfg = self._make_isolated_config(root / "missing")
                missing_cfg.mkvmerge_path = str(root / "does_not_exist_mkvmerge.exe")
                missing_cfg.subtitle_delivery_mode = "inject_only"
                missing_cfg.inject_srt_into_mkv = True
                missing_cfg.keep_source_on_promote = True
                self.assertIsNone(_resolve_mkvmerge_bin(missing_cfg)[1])

                raw_mkv = missing_cfg.source_dir / "DISC1_T00.mkv"
                raw_mkv.write_bytes(_VALID_EBML_PAYLOAD)
                staged_d1 = missing_cfg.staging_dir / "Film_Fallback"
                staged_d1.mkdir(parents=True, exist_ok=True)
                staged_mkv1 = staged_d1 / "Darkman (1990) - BR (Original).mkv"
                staged_mkv1.write_bytes(_VALID_EBML_PAYLOAD)
                (staged_d1 / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nFallback!\n", encoding="utf-8")
                mr = MatchResult(
                    matched=True,
                    title="Darkman",
                    year=1990,
                    confidence=0.99,
                    is_verified=True,
                    method="Tier 1",
                    source_type="BR",
                    is_movie=True,
                )
                item1 = StagedItem(
                    source_path=raw_mkv,
                    staged_dir=staged_d1,
                    staged_mkv=staged_mkv1,
                    match_result=mr,
                    subtitles_generated=["Master.srt"],
                    canonical_stem=staged_mkv1.stem,
                    canonical_folder_path="Movies\\Darkman (1990)\\BR",
                )
                logs1: list[str] = []
                rep1 = transactional_promote_item(
                    item1, missing_cfg.processed_dir, missing_cfg, logs1.append, lambda s: s, refresh_index=False
                )
                self.assertTrue(
                    any(r.target_path.name == "Master.srt" for r in rep1.files),
                    "Fail-closed inject_only MUST preserve .srt when mkvmerge is unavailable",
                )
                self.assertTrue(any("preserving external .srt sidecar" in line for line in logs1))

            # When MKV track injection succeeds under inject_only, external .srt sidecar is omitted
            staged_d2 = cfg.staging_dir / "Film_Injected"
            staged_d2.mkdir(parents=True, exist_ok=True)
            staged_mkv2 = staged_d2 / "Darkman II (1995) - BR (Original).mkv"
            staged_mkv2.write_bytes(_VALID_EBML_PAYLOAD)
            (staged_d2 / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nMuxed!\n", encoding="utf-8")
            raw_mkv2 = cfg.source_dir / "DISC2_T00.mkv"
            raw_mkv2.write_bytes(_VALID_EBML_PAYLOAD)
            cfg.subtitle_delivery_mode = "inject_only"
            cfg.keep_source_on_promote = True
            mr2 = MatchResult(
                matched=True,
                title="Darkman II",
                year=1995,
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="BR",
                is_movie=True,
            )
            item2 = StagedItem(
                source_path=raw_mkv2,
                staged_dir=staged_d2,
                staged_mkv=staged_mkv2,
                match_result=mr2,
                subtitles_generated=["Master.srt"],
                canonical_stem=staged_mkv2.stem,
                canonical_folder_path="Movies\\Darkman II (1995)\\BR",
            )
            with patch("redroom.core.subtitle_injector.is_mkv_srt_injection_up_to_date", return_value=True):
                rep2 = transactional_promote_item(
                    item2, cfg.processed_dir, cfg, lambda _m: None, lambda s: s, refresh_index=False
                )
            self.assertFalse(any(r.target_path.suffix.lower() == ".srt" for r in rep2.files))

            # ParityServiceManager.create_backup_archive must include promoted_integrity.json
            cfg.config_file.write_text("{}", encoding="utf-8")
            parity_mgr = ParityServiceManager(cfg, lambda *_a: None)
            bak_res = parity_mgr.create_backup_archive()
            self.assertTrue(bak_res["ok"])
            self.assertIn("promoted_integrity.json", bak_res["files_included"])


if __name__ == "__main__":
    unittest.main()
