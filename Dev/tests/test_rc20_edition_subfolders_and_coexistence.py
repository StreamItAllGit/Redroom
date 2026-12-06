"""Unit tests for Redroom v0.1.22 (T1-T10):
- T1: Movie & TV Episode <Edition> subfolder routing
  (Movies/<Title> (<Year>)/<Edition>/ and TV Shows/<Show> (<Year>)/Season XX/.../<Edition>/).
- T2: Unified Extras\\ subfolder routing for all Movie & TV bonus/featurette content.
- T3: Multi-depth <Edition> discovery in LibraryMasterIndex + cross_edition queue hold.
- T4: Keep Both unprefixed sidecar isolation in <Edition> subfolders + Replace empty old <Edition> subfolder pruning.
- T5: .hklock directory lockfile acquisition & foreign active lock deferral.
- T6: Sister-app temporary artifact & metadata exclusions (.hk_tmp*, .sl_tmp*, .mkv.hash, .hklock).
- T7: Bidirectional .mkv.hash CRC32 sidecar bridge with IntegrityLedger.
- T8: Coexistence status, 1-click Apply Recommended Parity Settings, and System Doctor check.
- T9: "BR" folder noise filter, Movie false-compilation guard, stale secondary_staged_dirs purge on restage, and
inline EXTRA:* binding.
- T10: Secondary-dir self-heal corruption guard & fast promotion verification.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient

from redroom import __version__
from redroom.core.coexistence import (
    acquire_directory_hklock,
    has_active_foreign_hklock,
    is_sister_temp_or_meta_file,
    try_read_mkv_hash_sidecar,
    write_mkv_hash_sidecar,
)
from redroom.core.config import RedroomConfig
from redroom.core.integrity import IntegrityLedger, transactional_promote_item
from redroom.core.library_index import LibraryMasterIndex
from redroom.core.matcher import MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem, strip_work_uid
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


class TestRC20EditionSubfoldersAndCoexistence(unittest.TestCase):
    def test_version_is_rc20(self) -> None:
        dev_root = Path(__file__).resolve().parents[1]
        expected_ver = json.loads((dev_root.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(__version__, expected_ver)

    def test_t1_t2_movie_and_tv_edition_subfolders_and_unified_extras(self) -> None:
        """Movies and TV Episodes must route into <Edition> subfolders, and all extras route into Extras\\."""
        mov_br = MatchResult(
            matched=True,
            title="The Matrix",
            year=1999,
            season_num=0,
            episode_num=0,
            episode_title="The Matrix",
            confidence=0.99,
            is_verified=True,
            method="Tier 1",
            source_type="BR",
            edition_tag="BR",
            is_movie=True,
        )
        self.assertEqual(mov_br.edition_folder_name, "BR")
        self.assertEqual(Path(mov_br.standard_folder_path), Path("Movies") / "The Matrix (1999)" / "BR")

        mov_dc = MatchResult(
            matched=True,
            title="Blade Runner",
            year=1982,
            season_num=0,
            episode_num=0,
            episode_title="Blade Runner",
            confidence=0.99,
            is_verified=True,
            method="Tier 1",
            source_type="BR",
            edition_tag="Director's Cut",
            is_movie=True,
        )
        self.assertEqual(mov_dc.edition_folder_name, "Director's Cut")
        self.assertEqual(Path(mov_dc.standard_folder_path), Path("Movies") / "Blade Runner (1982)" / "Director's Cut")

        tv_dvd = MatchResult(
            matched=True,
            title="Tales from the Crypt",
            year=1989,
            season_num=2,
            episode_num=1,
            episode_title="Dead Right",
            confidence=0.99,
            is_verified=True,
            method="Tier 1",
            source_type="DVD",
            edition_tag="DVD",
            is_movie=False,
        )
        self.assertEqual(
            Path(tv_dvd.standard_folder_path),
            Path("TV Shows")
            / "Tales from the Crypt (1989)"
            / "Season 02"
            / "Tales from the Crypt (1989) - S02E01"
            / "DVD",
        )

        # T2: Extras always normalize to "Extras"
        for cat in ("Featurettes", "Behind the Scenes", "Deleted Scenes", "Interviews", "Trailers", "Shorts", "Extras"):
            m_extra = MatchResult(
                matched=True,
                title="MaXXXine",
                year=2024,
                season_num=0,
                episode_num=0,
                episode_title="Q&A Featurette",
                confidence=1.0,
                is_verified=True,
                method="Manual",
                source_type="BR",
                edition_tag="BR",
                is_movie=True,
                extra_category=cat,
            )
            self.assertEqual(Path(m_extra.standard_folder_path), Path("Movies") / "MaXXXine (2024)" / "Extras")

    def test_t3_t4_multi_depth_library_discovery_keep_both_and_replace_pruning(self) -> None:
        """LibraryMasterIndex must discover masters in both <Edition> subfolders and legacy flat folders,
        Keep Both must keep unprefixed Master.srt isolated per <Edition> subfolder, and Replace must
        purge the old edition and prune its empty <Edition> subfolder."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp).resolve()
            src_dir = tmp_p / "source"
            proc_dir = tmp_p / "processed"
            src_dir.mkdir(parents=True)
            proc_dir.mkdir(parents=True)

            cfg = RedroomConfig(
                source_dir=src_dir,
                staging_dir=src_dir / ".staging",
                processed_dir=proc_dir,
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
            )

            # 1. Existing DVD edition in Movies\The Matrix (1999)\DVD\
            dvd_dir = proc_dir / "Movies" / "The Matrix (1999)" / "DVD"
            dvd_dir.mkdir(parents=True)
            dvd_mkv = dvd_dir / "The Matrix (1999) - DVD (Original) {edition-DVD}.mkv"
            dvd_srt = dvd_dir / "Master.srt"
            dvd_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 4096)
            dvd_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nDVD Subtitle\n", encoding="utf-8")

            # Also put an extra in Movies\The Matrix (1999)\Extras\ — must NOT be indexed as a main movie master
            extras_dir = proc_dir / "Movies" / "The Matrix (1999)" / "Extras"
            extras_dir.mkdir(parents=True)
            (extras_dir / "Behind The Matrix - Featurette.mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 1024)

            idx = LibraryMasterIndex(cfg)
            entries = idx.refresh(force=True)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].title, "The Matrix")
            self.assertEqual(entries[0].normalized_edition, "DVD")
            self.assertIn(str(dvd_srt), entries[0].sidecar_subtitles)

            # 2. Stage a new BR edition of The Matrix (1999)
            raw_br = src_dir / "The Matrix (1999) BR.mkv"
            raw_br.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x11" * 4096)
            match_br = MatchResult(
                matched=True,
                title="The Matrix",
                year=1999,
                season_num=0,
                episode_num=0,
                episode_title="The Matrix",
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="BR",
                edition_tag="BR",
                is_movie=True,
                tmdb_id=603,
            )
            staged_br_dir = cfg.staging_dir / match_br.standard_folder_path
            staged_br_dir.mkdir(parents=True, exist_ok=True)
            staged_br_mkv = staged_br_dir / f"{match_br.standard_stem}.mkv"
            staged_br_srt = staged_br_dir / "Master.srt"
            staged_br_mkv.write_bytes(raw_br.read_bytes())
            staged_br_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nBR Subtitle\n", encoding="utf-8")

            item_br = StagedItem(
                source_path=raw_br,
                staged_dir=staged_br_dir,
                staged_mkv=staged_br_mkv,
                match_result=match_br,
                runtime_seconds=8160.0,
                subtitles_generated=["Master.srt"],
            )
            idx.check_staged_item(item_br)
            self.assertEqual(item_br.collision_type, "cross_edition")

            # 3. Promote with keep_both -> BR lands in Movies\The Matrix (1999)\BR\ with unprefixed Master.srt!
            res_keep = transactional_promote_item(
                config=cfg,
                item=item_br,
                processed_root=proc_dir,
                log_fn=lambda m: None,
                strip_work_uid_fn=strip_work_uid,
                conflict_resolution="keep_both",
            )
            br_dir = proc_dir / "Movies" / "The Matrix (1999)" / "BR"
            self.assertTrue((br_dir / f"{match_br.standard_stem}.mkv").exists())
            self.assertTrue((br_dir / "Master.srt").exists())
            self.assertTrue(dvd_mkv.exists())
            self.assertTrue(dvd_srt.exists())
            self.assertEqual(
                (br_dir / "Master.srt").read_text(encoding="utf-8").strip().splitlines()[-1], "BR Subtitle"
            )
            self.assertEqual(
                (dvd_dir / "Master.srt").read_text(encoding="utf-8").strip().splitlines()[-1], "DVD Subtitle"
            )
            self.assertTrue(res_keep.ok)

            # 4. Now test Replace: stage a UHD edition and replace the DVD edition -> DVD folder should be pruned!
            raw_uhd = src_dir / "The Matrix (1999) UHD.mkv"
            raw_uhd.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x22" * 4096)
            match_uhd = MatchResult(
                matched=True,
                title="The Matrix",
                year=1999,
                season_num=0,
                episode_num=0,
                episode_title="The Matrix",
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="UHD",
                edition_tag="UHD",
                is_movie=True,
                tmdb_id=603,
            )
            staged_uhd_dir = cfg.staging_dir / match_uhd.standard_folder_path
            staged_uhd_dir.mkdir(parents=True, exist_ok=True)
            staged_uhd_mkv = staged_uhd_dir / f"{match_uhd.standard_stem}.mkv"
            staged_uhd_mkv.write_bytes(raw_uhd.read_bytes())
            item_uhd = StagedItem(
                source_path=raw_uhd,
                staged_dir=staged_uhd_dir,
                staged_mkv=staged_uhd_mkv,
                match_result=match_uhd,
                runtime_seconds=8160.0,
                subtitles_generated=[],
                existing_masters=[str(dvd_mkv)],
                collision_type="cross_edition",
            )
            transactional_promote_item(
                config=cfg,
                item=item_uhd,
                processed_root=proc_dir,
                log_fn=lambda m: None,
                strip_work_uid_fn=strip_work_uid,
                conflict_resolution="replace",
            )
            self.assertFalse(dvd_mkv.exists())
            self.assertFalse(dvd_dir.exists(), "Empty old <Edition> subfolder DVD\\ must be pruned after Replace")
            self.assertTrue(
                (proc_dir / "Movies" / "The Matrix (1999)" / "UHD" / f"{match_uhd.standard_stem}.mkv").exists()
            )

    def test_t5_t6_t7_hklock_sister_exclusions_and_mkv_hash_bridge(self) -> None:
        """Verify .hklock lockfile deferral, sister-app temp/meta exclusions, and .mkv.hash <-> IntegrityLedger
        round-trip.
        """
        self.assertTrue(is_sister_temp_or_meta_file("movie.hk_tmp.1234.mp4"))
        self.assertTrue(is_sister_temp_or_meta_file("episode.sl_tmp.mkv"))
        self.assertTrue(is_sister_temp_or_meta_file("Film (2024).mkv.hash"))
        self.assertTrue(is_sister_temp_or_meta_file(".hklock"))
        self.assertFalse(is_sister_temp_or_meta_file("Film (2024) - BR (Original).mkv"))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp).resolve()
            target_dir = tmp_p / "Movies" / "Alien (1979)" / "BR"
            target_dir.mkdir(parents=True)

            # Own PID lock is not foreign
            with acquire_directory_hklock(target_dir, operation="promote") as lp:
                self.assertTrue(lp.exists())
                self.assertIsNone(has_active_foreign_hklock(target_dir))

            # Foreign active lock with current PID simulated as Housekeeping
            lock_p = target_dir / ".hklock"
            lock_p.write_text(
                json.dumps({"ownerApp": "housekeeping", "pid": os.getpid(), "operation": "remux"}),
                encoding="utf-8",
            )
            foreign = has_active_foreign_hklock(target_dir)
            self.assertIsNotNone(foreign)
            self.assertEqual(foreign["ownerApp"], "housekeeping")
            lock_p.unlink()

            # Stale dead PID lock is auto-cleaned
            lock_p.write_text(
                json.dumps({"ownerApp": "housekeeping", "pid": 99999999, "operation": "remux"}),
                encoding="utf-8",
            )
            foreign2 = has_active_foreign_hklock(target_dir)
            self.assertIsNone(foreign2)
            self.assertFalse(lock_p.exists())

            # .mkv.hash sidecar <-> IntegrityLedger round-trip
            cfg = RedroomConfig(
                source_dir=tmp_p / "src",
                staging_dir=tmp_p / "src" / ".staging",
                processed_dir=tmp_p / "Movies",
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
            )
            mkv_p = target_dir / "Alien (1979) - BR (Original) {edition-BR}.mkv"
            mkv_p.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x55" * 2048)
            st = mkv_p.stat()
            sidecar_p = write_mkv_hash_sidecar(mkv_p, "A1B2C3D4", size_bytes=st.st_size, mtime_ns=st.st_mtime_ns)
            self.assertIsNotNone(sidecar_p)
            self.assertTrue(sidecar_p.exists())

            parsed = try_read_mkv_hash_sidecar(mkv_p)
            self.assertEqual(parsed, "A1B2C3D4")

            ledger = IntegrityLedger(cfg)
            rec = ledger.get_record(mkv_p)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["crc32"], "A1B2C3D4")

    def test_t8_coexistence_endpoints_and_doctor_check(self) -> None:
        """Verify GET /api/v1/coexistence/status, POST /api/v1/coexistence/apply-recommendations, and System Doctor
        check.
        """
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp).resolve()
            cfg = RedroomConfig(
                source_dir=tmp_p / "src",
                staging_dir=tmp_p / "src" / ".staging",
                processed_dir=tmp_p / "proc",
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
                write_hash_sidecars_on_promote=False,
            )
            orch = RedroomWebOrchestrator(config=cfg, defer_initial_scan=True)
            try:
                app = create_web_app(config=cfg, orchestrator=orch)
                client = TestClient(app)

                r_status = client.get("/api/v1/coexistence/status")
                self.assertEqual(r_status.status_code, 200)
                st_data = r_status.json()
                self.assertTrue(st_data["ok"])
                self.assertGreaterEqual(len(st_data["detectedConflicts"]), 1)

                r_apply = client.post(
                    "/api/v1/coexistence/apply-recommendations",
                    json={"preset": "align_housekeeping_media_parity"},
                )
                self.assertEqual(r_apply.status_code, 200)
                ap_data = r_apply.json()
                self.assertTrue(ap_data["ok"])
                self.assertTrue(cfg.write_hash_sidecars_on_promote)
                self.assertEqual(len(ap_data["detectedConflicts"]), 0)

                r_doc = client.post("/api/v1/system/doctor/run")
                self.assertEqual(r_doc.status_code, 200)
                doc_data = r_doc.json()
                chk_ids = {c["id"] for c in doc_data.get("checks", [])}
                self.assertIn("sister_coexistence", chk_ids)
            finally:
                orch.shutdown_engine()

    def test_t9_t10_br_folder_noise_restage_secondary_cleanup_and_split_self_heal_guard(self) -> None:
        """Verify 'BR' parent folder is ignored as noise, restage_item purges stale secondary_staged_dirs,
        and transactional_promote_item never overwrites secondary split episodes with the 22 GB raw compilation."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp).resolve()
            src_dir = tmp_p / "source"
            proc_dir = tmp_p / "processed"
            src_dir.mkdir(parents=True)
            proc_dir.mkdir(parents=True)

            cfg = RedroomConfig(
                source_dir=src_dir,
                staging_dir=src_dir / ".staging",
                processed_dir=proc_dir,
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
            )
            pipeline = MediaPipeline(config=cfg)

            # 1. "BR" folder noise check
            br_folder = src_dir / "MaXXXine (2024)" / "BR"
            br_folder.mkdir(parents=True)
            raw_file = br_folder / "B1_t00.mkv"
            raw_file.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 4096)
            candidates, year_g = pipeline.extract_title_candidates_from_path(raw_file)
            self.assertTrue(len(candidates) >= 1)
            self.assertNotIn("BR", [c.upper() for c in candidates])
            self.assertIn("MaXXXine", candidates[0])
            self.assertEqual(year_g, 2024)

            # 2. Stale secondary_staged_dirs purge on restage_item when overridden to a single Movie
            stale_sec_dir = (
                cfg.staging_dir / "TV Shows" / "BR Story (2016)" / "Season 01" / "BR Story (2016) - S01E02" / "BR"
            )
            stale_sec_dir.mkdir(parents=True, exist_ok=True)
            stale_sec_mkv = stale_sec_dir / "BR Story (2016) - S01E02 - Part 2 - BR (Original).mkv"
            stale_sec_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 2048)

            prim_dir = (
                cfg.staging_dir / "TV Shows" / "BR Story (2016)" / "Season 01" / "BR Story (2016) - S01E01" / "BR"
            )
            prim_dir.mkdir(parents=True, exist_ok=True)
            prim_mkv = prim_dir / "BR Story (2016) - S01E01 - Part 1 - BR (Original).mkv"
            prim_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 4096)

            bad_match = MatchResult(
                matched=True,
                title="BR Story",
                year=2016,
                season_num=1,
                episode_num=1,
                episode_title="Part 1",
                confidence=0.80,
                is_verified=False,
                method="Heuristic",
                source_type="BR",
                edition_tag="BR",
                is_movie=False,
            )
            staged_it = StagedItem(
                source_path=raw_file,
                staged_dir=prim_dir,
                staged_mkv=prim_mkv,
                match_result=bad_match,
                runtime_seconds=6200.0,
                secondary_staged_dirs=[stale_sec_dir],
            )

            good_movie_match = MatchResult(
                matched=True,
                title="MaXXXine",
                year=2024,
                season_num=0,
                episode_num=0,
                episode_title="MaXXXine",
                confidence=1.0,
                is_verified=True,
                method="Manual Override",
                source_type="BR",
                edition_tag="BR",
                is_movie=True,
            )
            restaged = pipeline.restage_item(staged_it, good_movie_match)
            self.assertEqual(restaged.secondary_staged_dirs, [])
            self.assertFalse(
                stale_sec_dir.exists(), "Stale secondary_staged_dirs must be deleted when restaged to a single Movie"
            )
            self.assertEqual(
                restaged.staged_dir,
                cfg.staging_dir / "Movies" / "MaXXXine (2024)" / "BR",
            )

            # 3. T10: Multi-episode compilation split where raw source is 16 KB and split children are 4 KB each
            raw_comp = src_dir / "Show_Disc1_PlayAll.mkv"
            raw_comp.write_bytes(b"\x1a\x45\xdf\xa3" + b"\xaa" * 16384)
            ep1_dir = (
                cfg.staging_dir
                / "TV Shows"
                / "Sample Show (2020)"
                / "Season 01"
                / "Sample Show (2020) - S01E01"
                / "DVD"
            )
            ep2_dir = (
                cfg.staging_dir
                / "TV Shows"
                / "Sample Show (2020)"
                / "Season 01"
                / "Sample Show (2020) - S01E02"
                / "DVD"
            )
            ep1_dir.mkdir(parents=True, exist_ok=True)
            ep2_dir.mkdir(parents=True, exist_ok=True)
            ep1_mkv = ep1_dir / "Sample Show (2020) - S01E01 - Ep 1 - DVD (Original).mkv"
            ep2_mkv = ep2_dir / "Sample Show (2020) - S01E02 - Ep 2 - DVD (Original).mkv"
            ep1_bytes = b"\x1a\x45\xdf\xa3" + b"\x01" * 4096
            ep2_bytes = b"\x1a\x45\xdf\xa3" + b"\x02" * 4096
            ep1_mkv.write_bytes(ep1_bytes)
            ep2_mkv.write_bytes(ep2_bytes)

            comp_match = MatchResult(
                matched=True,
                title="Sample Show",
                year=2020,
                season_num=1,
                episode_num=1,
                episode_title="Ep 1",
                confidence=0.99,
                is_verified=True,
                method="Tier 1",
                source_type="DVD",
                edition_tag="DVD",
                is_movie=False,
            )
            comp_item = StagedItem(
                source_path=raw_comp,
                staged_dir=ep1_dir,
                staged_mkv=ep1_mkv,
                match_result=comp_match,
                runtime_seconds=2700.0,
                secondary_staged_dirs=[ep2_dir],
            )
            promo_res = transactional_promote_item(
                config=cfg,
                item=comp_item,
                processed_root=proc_dir,
                log_fn=lambda m: None,
                strip_work_uid_fn=strip_work_uid,
            )
            self.assertEqual(
                promo_res.repaired_files,
                0,
                "Split secondary dirs must NEVER trigger false-positive raw source self-heal",
            )
            prom_ep1 = (
                proc_dir
                / "TV Shows"
                / "Sample Show (2020)"
                / "Season 01"
                / "Sample Show (2020) - S01E01"
                / "DVD"
                / ep1_mkv.name
            )
            prom_ep2 = (
                proc_dir
                / "TV Shows"
                / "Sample Show (2020)"
                / "Season 01"
                / "Sample Show (2020) - S01E02"
                / "DVD"
                / ep2_mkv.name
            )
            self.assertEqual(prom_ep1.stat().st_size, len(ep1_bytes))
            self.assertEqual(prom_ep2.stat().st_size, len(ep2_bytes))


if __name__ == "__main__":
    unittest.main()
