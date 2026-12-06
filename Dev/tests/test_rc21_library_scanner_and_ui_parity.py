"""
@module: tests.test_rc21_library_scanner_and_ui_parity
@purpose: Unit tests for v0.1.22 fast os.scandir() library scanner, .mkv rung grouping, config self-healing, and UI
parity.
@depends-on: json, tempfile, threading, unittest, pathlib.Path, redroom.core.config, redroom.core.library_scanner,
redroom.core.library_index
@exports: TestRC21LibraryScannerAndUiParity
"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom import __version__
from redroom.core.config import RedroomConfig
from redroom.core.config_self_heal import (
    heal_polluted_temp_paths_if_needed,
    is_ephemeral_unittest_temp_path,
    resolve_safe_save_target,
)
from redroom.core.library_index import LibraryMasterIndex
from redroom.core.library_scanner import (
    iter_media_leaf_folders_fast,
    scan_single_media_folder_fast,
)
from redroom.web.library_catalog import build_unified_library_response


class TestRC21LibraryScannerAndUiParity(unittest.TestCase):
    """Verifies T1-T9 deliverables for Redroom v0.1.22."""

    def test_version_and_suite_manifest_schema_v2(self) -> None:
        dev_root = Path(__file__).resolve().parent.parent
        expected_ver = json.loads((dev_root.parent / "active.state").read_text(encoding="utf-8-sig"))["version"]
        self.assertEqual(__version__, expected_ver)
        self.assertFalse(
            (dev_root / "mother.manifest.json").exists(), "Legacy mother.manifest.json must remain retired."
        )
        manifest = json.loads((dev_root / "suite.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("schemaVersion"), 2)
        self.assertEqual(manifest.get("version"), expected_ver)
        self.assertEqual(manifest.get("sdkVersion"), "0.5.5")
        self.assertEqual(manifest.get("gatewayBasePath"), "/app/redroom")
        self.assertIsInstance(manifest.get("residency"), dict)
        self.assertEqual(manifest["residency"].get("defaultMode"), "warm")
        self.assertIn("suite-tab", manifest.get("displayModes", []))
        self.assertIn("mobile-pwa", manifest.get("presentationModes", []))

    def test_fast_scandir_walker_skips_non_video_folders_and_prioritizes_video_roots(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_rc21_walk_") as tmp:
            root = Path(tmp)
            for skip_name in ("Music", "Photos", "Books", "$RECYCLE.BIN"):
                skip_dir = root / skip_name / "Subfolder"
                skip_dir.mkdir(parents=True, exist_ok=True)
                (skip_dir / "ignored.mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)

            mov_dir = root / "Movies" / "The Matrix (1999)" / "BR"
            tv_dir = root / "TV Shows" / "Death Note (2006)" / "Death Note - S01E35 - Malice"
            mov_dir.mkdir(parents=True, exist_ok=True)
            tv_dir.mkdir(parents=True, exist_ok=True)
            (mov_dir / "The Matrix (1999) - BR (Original).mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)
            (tv_dir / "Death Note - S01E35 - Malice - BR (Original).mkv").write_bytes(
                b"\x1a\x45\xdf\xa3" + b"\x00" * 64
            )

            leaves, timed_out = iter_media_leaf_folders_fast(root)
            self.assertFalse(timed_out)
            leaf_paths = {str(p) for p in leaves}
            self.assertIn(str(mov_dir), leaf_paths)
            self.assertIn(str(tv_dir), leaf_paths)
            for p in leaf_paths:
                self.assertNotIn("Music", p)
                self.assertNotIn("Photos", p)
                self.assertNotIn("Books", p)

    def test_housekeeping_mkv_transcode_rungs_grouped_and_master_srt_attached(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_rc21_rungs_") as tmp:
            root = Path(tmp)
            mov_dir = root / "Movies" / "A Silent Voice (2016)"
            mov_dir.mkdir(parents=True, exist_ok=True)
            (mov_dir / "A Silent Voice (2016) - BR (Original).mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 128)
            for rung in ("144p", "240p", "360p", "480p", "720p", "1080p"):
                (mov_dir / f"A Silent Voice (2016) - BR ({rung}).mkv").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 32)
            (mov_dir / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            (mov_dir / "Translation.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")

            entries = scan_single_media_folder_fast(mov_dir, str(root))
            self.assertEqual(len(entries), 1, "All 6 .mkv rungs must group under the single (Original).mkv master")
            master = entries[0]
            self.assertTrue(master.is_movie)
            self.assertEqual(master.title, "A Silent Voice")
            self.assertEqual(master.year, 2016)
            self.assertEqual(len(master.companion_transcodes), 6)
            sub_names = {Path(s).name for s in master.companion_subtitles}
            self.assertIn("Master.srt", sub_names)
            self.assertIn("Translation.srt", sub_names)

    def test_flat_tv_folder_extracts_show_title_and_year(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_rc21_tv_") as tmp:
            root = Path(tmp)
            ep_dir = root / "TV Shows" / "Death Note (2006)" / "Death Note - S01E35 - Malice"
            ep_dir.mkdir(parents=True, exist_ok=True)
            (ep_dir / "Death Note - S01E35 - Malice - BR (Original).mkv").write_bytes(
                b"\x1a\x45\xdf\xa3" + b"\x00" * 64
            )
            (ep_dir / "Master.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nCue\n", encoding="utf-8")

            entries = scan_single_media_folder_fast(ep_dir, str(root))
            self.assertEqual(len(entries), 1)
            ep = entries[0]
            self.assertFalse(ep.is_movie)
            self.assertEqual(ep.title, "Death Note")
            self.assertEqual(ep.year, 2006)
            self.assertEqual(ep.season_num, 1)
            self.assertEqual(ep.episode_num, 35)
            self.assertEqual(len(ep.companion_subtitles), 1)

    def test_config_self_heal_and_unittest_save_guard(self) -> None:
        tmp_sub = Path(tempfile.gettempdir()) / "tmp9kr7bryb" / "scratch"
        self.assertTrue(is_ephemeral_unittest_temp_path(tmp_sub))
        self.assertFalse(is_ephemeral_unittest_temp_path(Path(r"D:\Media\Scratch")))

        with tempfile.TemporaryDirectory(prefix="rr_rc21_cfg_") as tmp:
            base = Path(tmp)
            cfg_file = base / "config.json"
            cfg = RedroomConfig(
                scratch_dir=Path(tempfile.gettempdir()) / "tmp9kr7bryb" / "scratch",
                cache_dir=Path(tempfile.gettempdir()) / "tmp9kr7bryb" / "cache",
                log_dir=Path(tempfile.gettempdir()) / "tmp9kr7bryb" / "logs",
            )
            with patch("redroom.core.config_self_heal._is_test_runner_active", return_value=False):
                changed = heal_polluted_temp_paths_if_needed(
                    cfg,
                    cfg_file,
                    None,
                    lambda: base / "default_scratch",
                    lambda: base / "default_cache",
                    base / "default_logs",
                )
                self.assertTrue(changed)
                self.assertEqual(cfg.scratch_dir, base / "default_scratch")
                self.assertEqual(cfg.cache_dir, base / "default_cache")
                self.assertEqual(cfg.log_dir, base / "default_logs")

            # Verify unittest save guard redirects home config.json to temp
            cfg_home = RedroomConfig()
            safe_target = resolve_safe_save_target(cfg_home, None)
            self.assertNotEqual(
                safe_target.resolve(),
                (Path.home() / ".mkv-episode-matcher" / "config.json").resolve(),
            )

    def test_library_index_decoupled_deadlines_and_unified_catalog_filter_sort(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_rc21_idx_") as tmp:
            base = Path(tmp).resolve()
            lib_a = base / "LibA"
            lib_b = base / "LibB"
            cache_dir = base / "cache"
            (lib_a / "Movies" / "Inception (2010)").mkdir(parents=True, exist_ok=True)
            (lib_a / "Movies" / "Inception (2010)" / "Inception (2010) - BR (Original).mkv").write_bytes(
                b"\x1a\x45\xdf\xa3" + b"\x00" * 64
            )
            (lib_b / "Movies" / "Interstellar (2014)").mkdir(parents=True, exist_ok=True)
            (lib_b / "Movies" / "Interstellar (2014)" / "Interstellar (2014) - BR (Original).mkv").write_bytes(
                b"\x1a\x45\xdf\xa3" + b"\x00" * 64
            )

            cfg = RedroomConfig(
                source_dir=base / "src",
                processed_dir=lib_a,
                scratch_dir=base / "scratch",
                cache_dir=cache_dir,
                log_dir=base / "logs",
                media_libraries=[str(lib_a), str(lib_b)],
            )
            idx = LibraryMasterIndex(cfg)
            entries = idx.load_from_cache_or_refresh()
            self.assertEqual(len(entries), 2)
            roots_indexed = {Path(e.library_root).resolve() for e in entries}
            self.assertIn(lib_a.resolve(), roots_indexed)
            self.assertIn(lib_b.resolve(), roots_indexed)

            class DummyOrch:
                def __init__(self) -> None:
                    self.config = cfg
                    self._lock = threading.Lock()
                    self._unified_library_cache = (0.0, [])
                    self.pipeline = type("P", (), {"library_index": idx})()

                def _publish_library_progress(self, *args: object, **kwargs: object) -> None:
                    pass

                def list_promoted_history(self, limit: int = 2000) -> list:
                    return []

            orch = DummyOrch()
            res_all = build_unified_library_response(
                orch,
                lambda subs: f"{len(subs or [])} subs",
                sort_by="name",
                sort_dir="asc",
            )
            self.assertEqual(res_all["total"], 2)
            self.assertIn("Inception", res_all["items"][0]["stem"])

            res_b = build_unified_library_response(
                orch,
                lambda subs: f"{len(subs or [])} subs",
                library_root_filter=str(lib_b),
            )
            self.assertEqual(res_b["total"], 1)
            self.assertIn("Interstellar", res_b["items"][0]["stem"])


if __name__ == "__main__":
    unittest.main()
