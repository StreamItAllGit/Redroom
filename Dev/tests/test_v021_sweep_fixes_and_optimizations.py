"""Regression and optimization verification tests for Redroom v0.2.1."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from redroom.core.config import RedroomConfig
from redroom.core.library_index import LibraryMasterIndex
from redroom.core.library_scanner import normalize_edition_token, normalize_lookup_title
from redroom.core.prober import MediaProbeResult
from redroom.web import media as web_media


class TestV021SweepFixesAndOptimizations(unittest.TestCase):
    """Covers v0.2.1 LRU probe cache, atomic compact library cache, and lookup memoization."""

    def test_01_probe_cache_lru_evicts_oldest_only(self) -> None:
        web_media._PROBE_CACHE.clear()
        with tempfile.TemporaryDirectory(prefix="rr_v021_probe_") as td:
            root = Path(td)
            files: list[Path] = []
            for idx in range(web_media._MAX_PROBE_CACHE_ENTRIES + 5):
                p = root / f"clip_{idx:03d}.mkv"
                p.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 32)
                files.append(p)

            cfg = RedroomConfig(
                source_dir=root,
                staging_dir=root / ".staging",
                processed_dir=root,
                scratch_dir=root,
                cache_dir=root / "cache",
                log_dir=root / "logs",
            )
            try:

                def _fake_probe(_self, path: Path) -> MediaProbeResult:
                    return MediaProbeResult(path=path, filename=path.name, size_bytes=36, duration_seconds=12.0)

                with patch.object(web_media.Prober, "probe", _fake_probe):
                    for p in files[:10]:
                        web_media.probe_cached(cfg, p)
                    # Touch clip_000 so it becomes most-recently-used before overflow
                    web_media.probe_cached(cfg, files[0])
                    for p in files[10:]:
                        web_media.probe_cached(cfg, p)

                self.assertEqual(len(web_media._PROBE_CACHE), web_media._MAX_PROBE_CACHE_ENTRIES)
                keys = [k[0] for k in web_media._PROBE_CACHE.keys()]
                self.assertIn(os.path.normcase(str(files[0])), keys)
                self.assertNotIn(os.path.normcase(str(files[1])), keys)
            finally:
                web_media._PROBE_CACHE.clear()
                cfg.close_logger()

    def test_02_library_index_atomic_compact_save_cache(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rr_v021_cache_") as td:
            root = Path(td)
            cfg = RedroomConfig(
                source_dir=root / "rips",
                staging_dir=root / "rips" / ".staging",
                processed_dir=root / "processed",
                scratch_dir=root / "scratch",
                cache_dir=root / "cache",
                log_dir=root / "logs",
            )
            try:
                idx = LibraryMasterIndex(cfg)
                idx._save_cache({"sample": {"mtime_ns": 123, "entries": []}})
                raw_text = idx.cache_path.read_text(encoding="utf-8")
                self.assertNotIn("\n", raw_text)
                parsed = json.loads(raw_text)
                self.assertEqual(parsed["version"], 2)
                self.assertIn("sample", parsed["folders"])
                leftovers = list((root / "cache").glob(".lib_cache_*.tmp"))
                self.assertEqual(leftovers, [])
            finally:
                cfg.close_logger()

    def test_03_scanner_lookup_memoization_equivalence(self) -> None:
        normalize_lookup_title.cache_clear()
        normalize_edition_token.cache_clear()
        self.assertEqual(normalize_lookup_title("The Matrix (1999) {edition-4K}"), "the matrix")
        self.assertEqual(normalize_lookup_title("The Matrix (1999) {edition-4K}"), "the matrix")
        self.assertEqual(normalize_edition_token(filename="Movie (2020) - BluRay.mkv"), "BR")
        self.assertGreaterEqual(normalize_lookup_title.cache_info().hits, 1)


if __name__ == "__main__":
    unittest.main()
