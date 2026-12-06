"""
@module: tests.test_v0122_tvdb_alignment_multipart_and_foundation
@purpose: Automated unit tests for Redroom v0.1.22 (TheTVDB alignment, cross-slot dedup, terminal ptX, SRT
injection/rungs, and Foundation SDK).
@depends-on: unittest, tempfile, pathlib, redroom.core, redroom.web, redroom.foundation_core
@exports: TestV0122TvdbMultipartAndFoundation
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DEV_ROOT = Path(__file__).resolve().parents[1]
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from foundation_core import SDK_VERSION as foundation_py_version
from foundation_core.locks import PidSentinelLock
from foundation_core.settings import GranularSettingsStore
from redroom import __version__
from redroom.core.coexistence import acquire_directory_hklock, has_active_foreign_hklock
from redroom.core.config import RedroomConfig
from redroom.core.hashing import compute_crc32_hex, compute_sha256_hex
from redroom.core.integrity import transactional_promote_item
from redroom.core.library_index import LibraryMasterIndex
from redroom.core.library_scanner import parse_mkv_master
from redroom.core.matcher import MatchResult
from redroom.core.multipart import (
    consolidated_media_path_for_part,
    detect_and_normalize_plex_part_filename,
    group_multipart_media_files,
)
from redroom.core.pipeline import StagedItem
from redroom.core.subtitle_injector import (
    build_keep_ptx_rung_sidecar_targets,
    inject_role_srts_into_mkv,
    resolve_tier_resolution_tags,
)
from redroom.core.tvdb_alignment import (
    align_candidates_to_tvdb_aired,
    bind_ai_story_candidate,
    expand_multi_story_episodes,
    hydrate_episode_match_result,
    infer_multi_episode_end_num,
    resolve_tvdb_aired_override,
)


class TestV0122TvdbMultipartAndFoundation(unittest.TestCase):
    """Verifies T1 through T10 deliverables for Redroom v0.1.22."""

    def test_t1_version_and_config_contract(self) -> None:
        expected_ver = json.loads((DEV_ROOT.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(__version__, expected_ver)
        cfg = RedroomConfig()
        self.assertEqual(cfg.multipart_handling_mode, "merge")
        self.assertTrue(cfg.auto_stitch_parts)
        self.assertEqual(cfg.subtitle_delivery_mode, "both")
        self.assertTrue(cfg.inject_srt_into_mkv)
        self.assertEqual(cfg.tv_episode_ordering_source, "tvdb_aired")

        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_cfg_") as td:
            tmp_dir = Path(td)
            cfg.cache_dir = tmp_dir / "cache"
            cfg.log_dir = tmp_dir / "logs"
            cfg.scratch_dir = tmp_dir / "scratch"
            cfg_path = tmp_dir / "config.json"
            cfg.multipart_handling_mode = "keep_ptx"
            cfg.subtitle_delivery_mode = "inject_only"
            cfg.tv_episode_ordering_source = "tmdb"
            cfg.save(cfg_path)

            loaded = RedroomConfig.load(cfg_path)
            self.assertEqual(loaded.multipart_handling_mode, "keep_ptx")
            self.assertFalse(loaded.auto_stitch_parts)
            self.assertEqual(loaded.subtitle_delivery_mode, "inject_only")
            self.assertTrue(loaded.inject_srt_into_mkv)
            self.assertIn(loaded.tv_episode_ordering_source, ("tmdb", "tmdb_aired"))
            self.assertTrue((tmp_dir / "config" / "settings.json").exists())

    def test_t2_terminal_ptx_formatting_and_multipart_helpers(self) -> None:
        tv_match = MatchResult(
            matched=True,
            is_verified=True,
            is_movie=False,
            title="Show",
            year=1999,
            season_num=1,
            episode_num=2,
            episode_title="Pilot (Part 1)",
            source_type="DVD",
            edition_tag="DVD",
            part_num=1,
            confidence=0.99,
        )
        self.assertEqual(tv_match.standard_stem, "Show (1999) - S01E02 - Pilot - DVD (Original) {edition-DVD} pt1")

        mov_match = MatchResult(
            matched=True,
            is_verified=True,
            is_movie=True,
            title="The Fellowship of the Ring",
            year=2001,
            source_type="BR",
            edition_tag="Extended",
            part_num=2,
            confidence=0.99,
        )
        self.assertEqual(
            mov_match.standard_stem, "The Fellowship of the Ring (2001) - BR (Original) {edition-Extended} pt2"
        )

        mp_info = detect_and_normalize_plex_part_filename(
            "Show (1999) - S01E02 - Pilot (Part 1) - DVD (Original) {edition-DVD}.mkv"
        )
        self.assertIsNotNone(mp_info)
        self.assertEqual(mp_info.part_num, 1)
        self.assertTrue(mp_info.normalized_filename.endswith("{edition-DVD} pt1.mkv"))
        mp_dict = mp_info.to_dict()
        self.assertEqual(mp_dict["partNum"], 1)
        self.assertEqual(mp_dict["part_num"], 1)
        self.assertEqual(mp_dict["normalizedFilename"], mp_info.normalized_filename)
        self.assertEqual(mp_dict["normalized_filename"], mp_info.normalized_filename)
        self.assertFalse(mp_dict["isAlreadyNormalized"])
        self.assertEqual(
            consolidated_media_path_for_part(Path(mp_info.normalized_filename)).name,
            "Show (1999) - S01E02 - Pilot - DVD (Original) {edition-DVD}.mkv",
        )

        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_mp_") as td:
            d = Path(td)
            for idx in (1, 2):
                (d / f"Movie (2001) - BR (Original) {{edition-BR}} pt{idx}.mkv").write_bytes(b"\x1a\x45\xdf\xa3pt")
            self.assertEqual(len(group_multipart_media_files(d)), 1)

    def test_t3_and_t4_subtitle_injection_and_keep_ptx_rung_projection(self) -> None:
        self.assertEqual(resolve_tier_resolution_tags("DVD"), ["(Original)", "(144p)", "(240p)", "(360p)", "(480p)"])
        self.assertIn("(1080p)", resolve_tier_resolution_tags("BR"))
        self.assertIn("(4K)", resolve_tier_resolution_tags("UHD"))

        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_subs_") as td:
            d = Path(td)
            for role in ("Master.srt", "Regular.srt", "Commentary.srt"):
                (d / role).write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

            targets = build_keep_ptx_rung_sidecar_targets(
                final_dir=d / "out",
                canonical_part_stem="Show (1999) - S01E01 - Pilot - DVD (Original) {edition-DVD} pt1",
                source_type="DVD",
                role_filename="Master.srt",
            )
            target_names = [dst.name for dst in targets]
            self.assertNotIn("Master.srt", target_names)
            self.assertIn(
                "Show (1999) - S01E01 - Pilot - DVD (Original) {edition-DVD} pt1.en.sdh.auto.srt", target_names
            )
            self.assertIn("Show (1999) - S01E01 - Pilot - DVD (480p) {edition-DVD} pt1.master.srt", target_names)

            mkv_path = d / "sample.mkv"
            mkv_path.write_bytes(b"\x1a\x45\xdf\xa3" + b"0" * 1024)

            def _fake_run(cmd, *args, **kwargs):
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"\x1a\x45\xdf\xa3" + b"1" * 1200)
                return type("_Res", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            with (
                patch("redroom.core.subtitle_injector.shutil.which", return_value="mkvmerge"),
                patch("redroom.core.subtitle_injector.inspect_existing_subtitle_tracks", return_value=([2], [3])),
                patch("redroom.core.subtitle_injector.subprocess.run", side_effect=_fake_run) as mock_run,
            ):
                res = inject_role_srts_into_mkv(mkv_path, d)
                self.assertEqual(res["status"], "injected")
                called_cmd = mock_run.call_args[0][0]
                self.assertIn("--subtitle-tracks", called_cmd)
                self.assertIn("2", called_cmd)

    def test_t5_tvdb_aired_alignment_multistory_and_4digit_seasons(self) -> None:
        scooby_s1 = [{"episode_number": i, "season_number": 1, "name": f"Ep {i}", "runtime": 22} for i in range(1, 15)]
        scooby_s1[9]["name"] = "A Scooby-Doo! Christmas"
        aligned_s1 = align_candidates_to_tvdb_aired(scooby_s1, show_title="What's New, Scooby-Doo?", season_num=1)
        christmas = next(ep for ep in aligned_s1 if "Christmas" in ep["name"])
        self.assertEqual((christmas["season_number"], christmas["episode_number"]), (0, 5))
        ep11 = next(ep for ep in aligned_s1 if ep["name"] == "Ep 11")
        self.assertEqual((ep11["season_number"], ep11["episode_number"]), (1, 10))

        self.assertEqual(
            resolve_tvdb_aired_override("Schitt's Creek", 4, 13, "Merry Christmas, Johnny Rose")["season_number"], 0
        )
        self.assertEqual(resolve_tvdb_aired_override(".hack//SIGN", 0, 1, "Unison")["episode_number"], 6)
        self.assertEqual(resolve_tvdb_aired_override(".hack//SIGN", 0, 2, "Gift")["episode_number"], 7)
        self.assertEqual(resolve_tvdb_aired_override("Rugrats", 4, 1, "A Rugrats Chanukah")["season_number"], 0)
        self.assertEqual(
            resolve_tvdb_aired_override("Tales from the Crypt", 5, 2, "Food for Thought")["episode_number"], 4
        )
        self.assertEqual(
            resolve_tvdb_aired_override("Tales from the Crypt", 0, 3, "Crypt Keeper's Halloween Horrors")[
                "extra_category"
            ],
            "Featurettes",
        )

        raw_eps = [
            {
                "id": 100,
                "season_number": 6,
                "episode_number": 1,
                "name": "Let the Punishment Fit the Crime / Only Skin Deep / Whirlpool",
                "overview": "A. B. C.",
                "runtime": 27,
            },
            {
                "id": 101,
                "season_number": 6,
                "episode_number": 2,
                "name": "Operation Friendship",
                "overview": "Next.",
                "runtime": 27,
            },
        ]
        expanded = expand_multi_story_episodes(raw_eps, show_title="Tales from the Crypt")
        self.assertGreaterEqual(len(expanded), 4)
        self.assertEqual(bind_ai_story_candidate("Let the Punishment Fit the Crime", expanded)["episode_number"], 1)
        self.assertEqual(bind_ai_story_candidate("Only Skin Deep", expanded)["episode_number"], 2)
        self.assertEqual(bind_ai_story_candidate("Whirlpool", expanded)["episode_number"], 3)
        self.assertEqual(bind_ai_story_candidate("Operation Friendship", expanded)["episode_number"], 4)
        self.assertEqual(bind_ai_story_candidate("Only Skin Deep", raw_eps)["episode_number"], 1)

        multi_match = MatchResult(
            matched=True,
            is_verified=True,
            is_movie=False,
            title="Tales from the Crypt",
            year=1989,
            season_num=5,
            episode_num=1,
            episode_title="Death of Some Salesmen",
            confidence=0.95,
        )
        infer_multi_episode_end_num(
            multi_match,
            [
                {"season_number": 5, "episode_number": 1, "name": "Death of Some Salesmen", "runtime": 25},
                {"season_number": 5, "episode_number": 2, "name": "As Ye Sow", "runtime": 25},
            ],
            probed_seconds=51.0 * 60.0,
        )
        self.assertEqual(multi_match.episode_end_num, 2)

        bare_match = MatchResult(
            matched=True,
            is_verified=True,
            is_movie=False,
            title="Tales from the Crypt",
            year=1989,
            season_num=6,
            episode_num=6,
            episode_title="",
            confidence=0.95,
        )
        hydrate_episode_match_result(bare_match, [{"season_number": 6, "episode_number": 6, "name": "The Bribe"}])
        self.assertEqual(bare_match.episode_title, "The Bribe")

    def test_t6_cross_slot_repromotion_orphan_dedup_and_same_folder_stem_replace(self) -> None:
        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_prom_") as td:
            root = Path(td)
            lib_root = root / "Processed"
            old_ep_dir = (
                lib_root
                / "TV Shows"
                / "Tales from the Crypt (1989)"
                / "Season 05"
                / "Tales from the Crypt (1989) - S05E02"
                / "DVD (Original)"
            )
            old_ep_dir.mkdir(parents=True, exist_ok=True)
            old_mkv = (
                old_ep_dir
                / "Tales from the Crypt (1989) - S05E02 - Food for Thought - DVD (Original) {edition-DVD}.mkv"
            )
            payload = b"\x1a\x45\xdf\xa3" + b"food_for_thought_video_payload" * 64
            old_mkv.write_bytes(payload)

            cfg = RedroomConfig()
            cfg.processed_dir = lib_root
            cfg.media_libraries = [lib_root]
            cfg.cache_dir = root / "cache"
            cfg.log_dir = root / "logs"
            cfg.scratch_dir = root / "scratch"
            cfg.isolated_test = True
            idx = LibraryMasterIndex(cfg)
            idx.refresh(force=True)

            staged_dir = root / "staging" / "S05E04"
            staged_dir.mkdir(parents=True, exist_ok=True)
            staged_mkv = (
                staged_dir
                / "Tales from the Crypt (1989) - S05E04 - Food for Thought - DVD (Original) {edition-DVD}.mkv"
            )
            staged_mkv.write_bytes(payload)

            item = StagedItem(
                source_path=root / "raw" / "S05_D1_t01.mkv",
                staged_dir=staged_dir,
                staged_mkv=staged_mkv,
                match_result=MatchResult(
                    matched=True,
                    is_verified=True,
                    is_movie=False,
                    title="Tales from the Crypt",
                    year=1989,
                    season_num=5,
                    episode_num=4,
                    episode_title="Food for Thought",
                    source_type="DVD",
                    edition_tag="DVD",
                    confidence=0.99,
                ),
            )
            conflict = idx.check_staged_item(item)
            self.assertTrue(conflict.has_collision)
            self.assertEqual(conflict.existing_masters[0]["episode_num"], 2)

            s06e10_dir = (
                lib_root
                / "TV Shows"
                / "Tales from the Crypt (1989)"
                / "Season 06"
                / "Tales from the Crypt (1989) - S06E10"
                / "DVD (Original)"
            )
            s06e10_dir.mkdir(parents=True, exist_ok=True)
            wrong_stem_mkv = (
                s06e10_dir
                / "Tales from the Crypt (1989) - S06E10 - Doctor of Horror - DVD (Original) {edition-DVD}.mkv"
            )
            wrong_stem_mkv.write_bytes(payload)
            stale_part = s06e10_dir / ".redroom_tmp_1234.mkv.redroom-part"
            stale_part.write_bytes(b"stale")

            staged_s06 = (
                root
                / "staging"
                / "TV Shows"
                / "Tales from the Crypt (1989)"
                / "Season 06"
                / "Tales from the Crypt (1989) - S06E10"
                / "DVD (Original)"
            )
            staged_s06.mkdir(parents=True, exist_ok=True)
            correct_mkv_name = "Tales from the Crypt (1989) - S06E10 - In the Groove - DVD (Original) {edition-DVD}.mkv"
            staged_s06_mkv = staged_s06 / correct_mkv_name
            staged_s06_mkv.write_bytes(payload)

            item_s06 = StagedItem(
                source_path=root / "raw" / "S06_D2_t03.mkv",
                staged_dir=staged_s06,
                staged_mkv=staged_s06_mkv,
                match_result=MatchResult(
                    matched=True,
                    is_verified=True,
                    is_movie=False,
                    title="Tales from the Crypt",
                    year=1989,
                    season_num=6,
                    episode_num=10,
                    episode_title="In the Groove",
                    source_type="DVD",
                    edition_tag="DVD",
                    confidence=0.99,
                ),
            )
            cfg.staging_dir = root / "staging"
            cfg.keep_source_on_promote = True
            res = transactional_promote_item(
                item=item_s06,
                processed_root=lib_root,
                config=cfg,
                log_fn=lambda _: None,
                strip_work_uid_fn=lambda s: s,
                conflict_resolution="replace",
            )
            self.assertTrue(res.ok)
            self.assertFalse(stale_part.exists())
            self.assertFalse(wrong_stem_mkv.exists())
            self.assertTrue((s06e10_dir / correct_mkv_name).exists())

    def test_t7_sibling_ptx_collision_exemption_and_4digit_season_scanner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_scan_") as td:
            root = Path(td)
            ep_dir = (
                root
                / "TV Shows"
                / "Looney Tunes (1929)"
                / "Season 1978"
                / "Looney Tunes (1929) - S1978E02"
                / "DVD (Original)"
            )
            ep_dir.mkdir(parents=True, exist_ok=True)
            pt1 = ep_dir / "Looney Tunes (1929) - S1978E02 - Bugs Bunny - DVD (Original) {edition-DVD} pt1.mkv"
            pt1.write_bytes(b"\x1a\x45\xdf\xa3pt1")

            entry = parse_mkv_master(
                mkv=pt1,
                folder=ep_dir,
                lib_root=root,
                transcode_files=[],
                subtitle_files=[],
                single_master_in_folder=True,
            )
            self.assertIsNotNone(entry)
            self.assertEqual((entry.season_num, entry.episode_num, entry.part_num), (1978, 2, 1))

            cfg = RedroomConfig()
            cfg.processed_dir = root
            cfg.media_libraries = [root]
            cfg.cache_dir = root / "cache"
            cfg.isolated_test = True
            idx = LibraryMasterIndex(cfg)
            idx.refresh(force=True)
            report = idx.evaluate_candidate(
                is_movie=False,
                title="Looney Tunes",
                year=1929,
                season_num=1978,
                episode_num=2,
                part_num=2,
                edition_tag="DVD",
                source_type="DVD",
            )
            self.assertEqual((report.collision_type, report.recommended_resolution), ("none", "promote"))

    def test_t9_foundation_sdk_integration(self) -> None:
        self.assertEqual(foundation_py_version, "0.5.5")
        lib_dir = Path(__file__).resolve().parents[1] / "lib"
        self.assertTrue((lib_dir / "sdk-manifest.json").exists(), "Missing sdk-manifest.json in Dev/lib/")

        with tempfile.TemporaryDirectory(prefix="redroom_unittest_v0122_fnd_") as td:
            root = Path(td)
            sample = root / "sample.bin"
            sample.write_bytes(b"foundation_sdk_verification_payload")
            crc_hex, crc_sz = compute_crc32_hex(sample)
            sha_hex, sha_sz = compute_sha256_hex(sample)
            self.assertEqual((len(crc_hex), len(sha_hex), crc_sz), (8, 64, sha_sz))

            lock = PidSentinelLock(root / "lock_dir", app_id="redroom")
            self.assertTrue(lock.acquire())
            held, _ = PidSentinelLock.inspect_lock(lock.lock_path)
            self.assertTrue(held)
            lock.release()
            held_after, _ = PidSentinelLock.inspect_lock(lock.lock_path)
            self.assertFalse(held_after)

            with acquire_directory_hklock(root, operation="promote") as hk_path:
                self.assertTrue(hk_path.exists())
                self.assertIsNone(has_active_foreign_hklock(root))

            store = GranularSettingsStore(root / "data")
            saved_path = store.save_atomic("app.settings.json", {"port": 18180, "schemaVersion": 2})
            self.assertTrue(saved_path.exists())
            loaded_res = store.load_or_self_heal(
                "app.settings.json", default_factory=lambda: {"port": 5180, "schemaVersion": 2}
            )
            self.assertEqual(loaded_res.value["port"], 18180)


if __name__ == "__main__":
    unittest.main()
