"""Comprehensive unit & integration test suite for Redroom v1.0.0-rc.5:
- Transactional `.redroom-<pid>.part` promotion with streaming CRC32 + Matroska EBML verification
- Automatic retry & self-healing on dropped network connections and silent bit-flip corruption
- Pre-flight damaged staged MKV auto-healing from canonical raw `source_path`
- Fail-closed rollback preserving `.staging` and `source_path` when all retries fail
- Persistent `promoted_integrity.json` ledger + on-demand `/api/v1/history/verify` tamper detection
- Built-in Web Media Viewer endpoints (`/api/v1/media/info`, `/stream`, `/raw`, `/subtitles`, `/playlist.m3u`)
- Synchronized SRT -> WebVTT cue shifting (`srt_to_webvtt`), HTTP 206 byte-range streaming, folder-scoped `?st=` tokens
- Local VLC auto-subtitle launcher (`--sub-file` + `--input-slave` + `--start-time`) & live `ffmpeg` fMP4 streaming
"""

import json
import shutil
import subprocess
import tempfile
import unittest
import urllib.parse
import zlib
from pathlib import Path
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

from redroom.core.config import RedroomConfig
from redroom.core.integrity import (
    EBML_MAGIC,
    IntegrityLedger,
    PromotionIntegrityError,
    transactional_promote_item,
)
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem, strip_work_uid
from redroom.web.auth import hash_pin
from redroom.web.media import srt_to_webvtt
from redroom.web.orchestrator import RedroomWebOrchestrator
from redroom.web.server import create_web_app


def _make_fake_ebml_mkv_bytes(payload_size: int = 65536, seed_tag: bytes = b"REDROOM-RC5") -> bytes:
    """Builds deterministic binary bytes starting with valid Matroska EBML magic."""
    header = EBML_MAGIC + b"\x9f\x42\x86\x81\x01\x42\xf7\x81\x01\x42\xf2\x81\x04\x42\xf3\x81\x08\x42\x82\x88matroska"
    repeat_block = (seed_tag + b"\x01\x02\x03\x04\x88\x99\xaa\xbb\xcc\xdd\xee\xff") * 64
    chunks = [header]
    total = len(header)
    while total < payload_size:
        take = min(len(repeat_block), payload_size - total)
        chunks.append(repeat_block[:take])
        total += take
    return b"".join(chunks)


SAMPLE_MASTER_SRT = (
    "1\n"
    "00:00:02,000 --> 00:00:06,500\n"
    "[THUNDER RUMBLING]\n"
    "Welcome to Redroom Theater.\n\n"
    "2\n"
    "00:00:12,250 --> 00:00:16,750\n"
    "Every subtitle track is auto-imported!\n\n"
    "3\n"
    "00:01:30,000 --> 00:01:35,000\n"
    "Ninety-second mark dialogue cue.\n"
)

SAMPLE_REGULAR_SRT = "1\n00:00:02,000 --> 00:00:06,500\nWelcome to Redroom Theater.\n"

SAMPLE_COMMENTARY_SRT = "1\n00:00:02,000 --> 00:00:08,000\nDirector commentary: notice the practical lighting.\n"


class TestIntegrityAndViewerV100RC5(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = RedroomConfig()
        self.cfg.source_dir = self.root / "Rips"
        self.cfg.staging_dir = self.cfg.source_dir / ".staging"
        self.cfg.processed_dir = self.root / "Processed"
        self.cfg.scratch_dir = self.root / "Scratch"
        self.cfg.cache_dir = self.root / "Cache"
        self.cfg.log_dir = self.root / "logs"
        self.cfg.config_file = self.root / "config.json"
        self.cfg.keep_source_on_promote = True
        self.cfg.verify_promotions = True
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
        self.orch: RedroomWebOrchestrator | None = None

    def tearDown(self):
        if self.orch is not None:
            self.orch.set_watcher(False)
        self.cfg.terminate_active_subprocesses()
        self.cfg.close_logger()
        self.tmp.cleanup()

    def _stage_movie_fixture(
        self,
        raw_name: str = "Coraline_t00.mkv",
        title: str = "Coraline",
        year: int = 2009,
        mkv_bytes: bytes | None = None,
    ) -> tuple[Path, Path, Path, str]:
        """Creates a raw rip + staged movie folder with Master.srt, Regular.srt & Commentary.srt."""
        payload = mkv_bytes if mkv_bytes is not None else _make_fake_ebml_mkv_bytes(70000, raw_name.encode("utf-8"))
        expected_crc = f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}"

        raw_p = self.cfg.source_dir / raw_name
        raw_p.write_bytes(payload)

        stem = f"{title} ({year}) - BR (Original) {{edition-BR}}"
        st_dir = self.cfg.staging_dir / "Movies" / f"{title} ({year}) [work-a1b2c3]"
        st_dir.mkdir(parents=True, exist_ok=True)
        st_mkv = st_dir / f"{stem} [work-a1b2c3].mkv"
        st_mkv.write_bytes(payload)
        (st_dir / "Master.srt").write_text(SAMPLE_MASTER_SRT, encoding="utf-8")
        (st_dir / "Regular.srt").write_text(SAMPLE_REGULAR_SRT, encoding="utf-8")
        (st_dir / "Commentary.srt").write_text(SAMPLE_COMMENTARY_SRT, encoding="utf-8")

        meta = {
            "source_path": str(raw_p),
            "staged_dir": str(st_dir),
            "staged_mkv": str(st_mkv),
            "canonical_folder_path": f"Movies\\{title} ({year})",
            "canonical_stem": stem,
            "subtitles_generated": ["Master.srt", "Regular.srt", "Commentary.srt"],
            "runtime_seconds": 6000.0,
            "match_result": {
                "is_movie": True,
                "title": title,
                "year": year,
                "season_num": None,
                "episode_num": None,
                "episode_title": None,
                "tmdb_id": 14836,
                "tvdb_id": None,
                "confidence": 0.99,
                "method": "fast_path_name_runtime",
                "source_type": "BR",
                "edition_tag": "BR",
                "is_verified": True,
                "evidence_summary": "Fast-Path Name + Runtime 99%",
            },
        }
        (st_dir / ".staged_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return raw_p, st_dir, st_mkv, expected_crc

    def _build_staged_item_obj(
        self, raw_p: Path, st_dir: Path, st_mkv: Path, title: str = "Coraline", year: int = 2009
    ) -> StagedItem:
        mr = MatchResult(
            matched=True,
            is_movie=True,
            title=title,
            year=year,
            season_num=None,
            episode_num=None,
            episode_title=None,
            tmdb_id=14836,
            tvdb_id=None,
            confidence=0.99,
            method="fast_path_name_runtime",
            source_type="BR",
            edition_tag="BR",
            is_verified=True,
            confidence_breakdown=ConfidenceBreakdown(final_score=0.99),
        )
        return StagedItem(
            source_path=raw_p,
            staged_dir=st_dir,
            staged_mkv=st_mkv,
            match_result=mr,
            canonical_folder_path=f"Movies\\{title} ({year})",
            canonical_stem=f"{title} ({year}) - BR (Original) {{edition-BR}}",
            subtitles_generated=["Master.srt", "Regular.srt", "Commentary.srt"],
            runtime_seconds=6000.0,
        )

    def test_crc32_promotion_records_ledger_and_supports_on_demand_verification_and_tamper_detection(self):
        """Verifies promotion computes exact CRC32, keeps Processed clean of non-media files, and detects
        post-promotion bit-rot.
        """
        _raw_p, _st_dir, _st_mkv, expected_crc = self._stage_movie_fixture()
        self.orch = RedroomWebOrchestrator(self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=self.orch)

        with TestClient(app) as client:
            st = client.get("/api/v1/state").json()
            item_id = st["queue"]["items"][0]["id"]

            prom = client.post(f"/api/v1/items/{item_id}/promote", json={"force": True})
            self.assertEqual(prom.status_code, 200)
            p_data = prom.json()
            self.assertTrue(p_data["ok"])
            self.assertEqual(p_data["crc32"], expected_crc)

            dest_dir = self.cfg.processed_dir / "Movies" / "Coraline (2009)"
            dest_mkv = dest_dir / "Coraline (2009) - BR (Original) {edition-BR}.mkv"
            self.assertTrue(dest_mkv.exists())
            self.assertTrue((dest_dir / "Master.srt").exists())
            # Zero extra JSON/part clutter inside Plex/Jellyfin destination folder (only .mkv, .srt, and .mkv.hash
            # sidecar)
            non_plex_files = [f.name for f in dest_dir.iterdir() if f.suffix.lower() not in (".mkv", ".srt", ".hash")]
            self.assertEqual(non_plex_files, [])

            # History endpoint reports verified CRC32 from cache_dir/promoted_integrity.json
            hist = client.get("/api/v1/history").json()
            self.assertEqual(len(hist["items"]), 1)
            h_item = hist["items"][0]
            self.assertEqual(h_item["crc32"], expected_crc)
            self.assertTrue(h_item["crc_verified"])

            # On-demand CRC32 re-verification succeeds and matches ledger
            ver_ok = client.post("/api/v1/history/verify", json={"relative_path": h_item["relative_path"]})
            self.assertEqual(ver_ok.status_code, 200)
            self.assertEqual(ver_ok.json()["status"], "verified")
            self.assertEqual(ver_ok.json()["crc32"], expected_crc)

            # Simulate post-promotion silent disk bit-flip inside the promoted MKV
            corrupted = bytearray(dest_mkv.read_bytes())
            corrupted[1024] ^= 0xFF
            dest_mkv.write_bytes(bytes(corrupted))

            ver_bad = client.post("/api/v1/history/verify", json={"relative_path": h_item["relative_path"]})
            self.assertEqual(ver_bad.status_code, 400)
            bad_json = ver_bad.json()
            self.assertFalse(bad_json["ok"])
            self.assertEqual(bad_json["status"], "mismatch")
            self.assertIn("CRC32 mismatch", bad_json["error"])

    def test_dropped_connection_and_bitflip_corruption_auto_heal_during_promotion(self):
        """Simulates mid-transfer SMB socket drop (Attempt 1) + silent bit-flip CRC32 mismatch (Attempt 2) ->
        auto-heals on Attempt 3.
        """
        raw_p, st_dir, st_mkv, expected_crc = self._stage_movie_fixture()
        item = self._build_staged_item_obj(raw_p, st_dir, st_mkv)
        logs: list[str] = []
        mkv_faults = {"count": 0}

        def _fault_injector(_attempt: int, part_path: Path) -> None:
            if ".mkv." not in part_path.name.lower():
                return
            mkv_faults["count"] += 1
            if mkv_faults["count"] == 1:
                raise ConnectionResetError("[WinError 64] The specified network name is no longer available")
            if mkv_faults["count"] == 2:
                # Flip a byte in the middle of the transferred .part file to trigger CRC32 mismatch!
                buf = bytearray(part_path.read_bytes())
                buf[len(buf) // 2] ^= 0x5A
                part_path.write_bytes(bytes(buf))

        report = transactional_promote_item(
            item=item,
            processed_root=self.cfg.processed_dir,
            config=self.cfg,
            log_fn=logs.append,
            strip_work_uid_fn=strip_work_uid,
            retry_delays=(0.01, 0.01, 0.01),
            _fault_injector=_fault_injector,
        )

        self.assertTrue(report.ok)
        self.assertGreaterEqual(report.repaired_files, 1)
        self.assertEqual(mkv_faults["count"], 3)

        dest_dir = self.cfg.processed_dir / "Movies" / "Coraline (2009)"
        dest_mkv = dest_dir / "Coraline (2009) - BR (Original) {edition-BR}.mkv"
        self.assertTrue(dest_mkv.exists())
        actual_crc = f"{zlib.crc32(dest_mkv.read_bytes()) & 0xFFFFFFFF:08X}"
        self.assertEqual(actual_crc, expected_crc)
        self.assertEqual(list(dest_dir.glob("*.part")), [])
        self.assertTrue(any("[Integrity Auto-Heal]" in line for line in logs))

    def test_damaged_staged_mkv_auto_heals_from_canonical_raw_source_rip(self):
        """Verifies pre-flight detection of a truncated/corrupted staged MKV automatically repairs from canonical
        `source_path`.
        """
        raw_p, st_dir, st_mkv, expected_crc = self._stage_movie_fixture()
        # Corrupt/truncate the staged MKV copy while canonical raw rip in Rips/ remains healthy
        st_mkv.write_bytes(b"\x00\x00\x00\x00CORRUPTED_PARTIAL_STAGED_FILE")

        item = self._build_staged_item_obj(raw_p, st_dir, st_mkv)
        logs: list[str] = []
        pipeline = MediaPipeline(self.cfg, log_callback=logs.append)
        pipeline.promote_staged_item(item, self.cfg.processed_dir)

        dest_mkv = (
            self.cfg.processed_dir / "Movies" / "Coraline (2009)" / "Coraline (2009) - BR (Original) {edition-BR}.mkv"
        )
        self.assertTrue(dest_mkv.exists())
        actual_crc = f"{zlib.crc32(dest_mkv.read_bytes()) & 0xFFFFFFFF:08X}"
        self.assertEqual(actual_crc, expected_crc)
        self.assertTrue(any("[Integrity Self-Heal]" in line for line in logs))

        rec = IntegrityLedger(self.cfg).get_record(dest_mkv)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["crc32"], expected_crc)
        self.assertTrue(rec["repaired"])

    def test_exhausted_retries_fail_closed_rolling_back_part_files_and_preserving_staging_and_source(self):
        """Verifies unrecoverable network drop rolls back `.part` files and leaves `.staging` + raw `source_path` 100%
        intact.
        """
        raw_p, st_dir, st_mkv, _crc = self._stage_movie_fixture()
        item = self._build_staged_item_obj(raw_p, st_dir, st_mkv)

        def _always_drop(_attempt: int, _part_path: Path) -> None:
            raise OSError("[WinError 59] An unexpected network error occurred")

        with self.assertRaises(PromotionIntegrityError):
            transactional_promote_item(
                item=item,
                processed_root=self.cfg.processed_dir,
                config=self.cfg,
                log_fn=lambda _m: None,
                strip_work_uid_fn=strip_work_uid,
                retry_delays=(0.01, 0.01),
                _fault_injector=_always_drop,
            )

        # Zero partial or committed files in Processed
        leaked_files = [p for p in self.cfg.processed_dir.rglob("*") if p.is_file()]
        self.assertEqual(leaked_files, [])

        # Both raw source rip AND `.staging` (.staged_meta.json, staged MKV, Master.srt) remain 100% intact!
        self.assertTrue(raw_p.exists())
        self.assertTrue((st_dir / ".staged_meta.json").exists())
        self.assertTrue(st_mkv.exists())
        self.assertTrue((st_dir / "Master.srt").exists())

    def test_srt_to_webvtt_conversion_and_seek_offset_synchronization(self):
        """Verifies SRT -> WebVTT cue conversion and negative timestamp shifting for mid-stream seeks."""
        vtt_zero = srt_to_webvtt(SAMPLE_MASTER_SRT, offset_seconds=0.0)
        self.assertTrue(vtt_zero.startswith("WEBVTT"))
        self.assertIn("00:00:02.000 --> 00:00:06.500", vtt_zero)
        self.assertIn("Welcome to Redroom Theater.", vtt_zero)

        # Seek to t=10.0s: Cue 1 (2.0..6.5s) dropped; Cue 2 (12.25..16.75s) shifted to (02.25..06.75s)
        vtt_shifted = srt_to_webvtt(SAMPLE_MASTER_SRT, offset_seconds=10.0)
        self.assertNotIn("Welcome to Redroom Theater.", vtt_shifted)
        self.assertIn("00:00:02.250 --> 00:00:06.750", vtt_shifted)
        self.assertIn("Every subtitle track is auto-imported!", vtt_shifted)

        # Seek straddling middle of Cue 2 (t=14.0s): clamped cleanly to 00:00:00.000 --> 00:00:02.750
        vtt_straddle = srt_to_webvtt(SAMPLE_MASTER_SRT, offset_seconds=14.0)
        self.assertIn("00:00:00.000 --> 00:00:02.750", vtt_straddle)

    def test_media_viewer_endpoints_byte_range_streaming_folder_scoped_tokens_and_m3u(self):
        """Verifies `/api/v1/media/info`, `/subtitles`, `/playlist.m3u`, HTTP 206 `/raw`, and folder-scoped `?st=`
        tokens.
        """
        raw_a, _st_dir_a, _st_mkv_a, _crc_a = self._stage_movie_fixture("Coraline_t00.mkv", "Coraline", 2009)
        _raw_b, _st_dir_b, _st_mkv_b, _crc_b = self._stage_movie_fixture("ParaNorman_t00.mkv", "ParaNorman", 2012)
        expected_bytes_a = raw_a.read_bytes()

        # Enable Remote Admin PIN to test signed `?st=` stream token access for external VLC apps
        self.cfg.admin_pin_hash = hash_pin("8426")
        self.cfg.save()

        self.orch = RedroomWebOrchestrator(self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=self.orch)

        with TestClient(app) as local_client:
            items = local_client.get("/api/v1/state").json()["queue"]["items"]
            id_a = next(it["id"] for it in items if "Coraline" in it["display_title"])
            id_b = next(it["id"] for it in items if "ParaNorman" in it["display_title"])

            info_res = local_client.get(f"/api/v1/media/info?item_id={id_a}")
            self.assertEqual(info_res.status_code, 200)
            info = info_res.json()
            self.assertTrue(info["ok"])
            # Master.srt is prioritized first with default=True
            sub_names = [s["filename"] for s in info["subtitles"]]
            self.assertEqual(sub_names, ["Master.srt", "Regular.srt", "Commentary.srt"])
            self.assertTrue(info["subtitles"][0]["default"])
            self.assertIn("S.subtitles_location=", info["launch"]["vlc_android_intent_url"])
            self.assertIn("sub=", info["launch"]["vlc_ios_url"])

            # Extract folder-scoped `?st=` token minted for Coraline's staging folder
            parsed_raw = urllib.parse.urlparse(info["launch"]["raw_url"])
            qs = urllib.parse.parse_qs(parsed_raw.query)
            st_token_a = qs["st"][0]
            raw_path_a = parsed_raw.path

            # Test M3U playlist bundle (default Master.srt + explicit Commentary.srt override)
            m3u_default = local_client.get(f"/api/v1/media/playlist.m3u?item_id={id_a}")
            self.assertEqual(m3u_default.status_code, 200)
            self.assertIn("#EXTM3U", m3u_default.text)
            self.assertIn("#EXTVLCOPT:sub-file=", m3u_default.text)
            self.assertIn("name=Master.srt", m3u_default.text)

            m3u_comm = local_client.get(f"/api/v1/media/playlist.m3u?item_id={id_a}&sub=Commentary.srt")
            self.assertEqual(m3u_comm.status_code, 200)
            self.assertIn("name=Commentary.srt", m3u_comm.text)

        # Remote external player client (no session cookie, PIN configured)
        with TestClient(app, client=("100.88.1.9", 54100)) as remote_player:
            # Blocked without `?st=` token
            unauth = remote_player.get(f"{raw_path_a}?item_id={id_a}&variant=0")
            self.assertEqual(unauth.status_code, 401)

            # Allowed with valid `?st=` token + HTTP 206 Partial Content Range request (uncorrupted by GZip!)
            range_res = remote_player.get(
                f"{raw_path_a}?item_id={id_a}&variant=0&st={urllib.parse.quote(st_token_a)}",
                headers={"Range": "bytes=16-63", "Accept-Encoding": "gzip"},
            )
            self.assertEqual(range_res.status_code, 206)
            self.assertEqual(range_res.headers.get("accept-ranges"), "bytes")
            self.assertEqual(range_res.headers.get("content-range"), f"bytes 16-63/{len(expected_bytes_a)}")
            self.assertEqual(range_res.content, expected_bytes_a[16:64])

            # Subtitle VTT & SRT also authorized via `?st=` token
            vtt_res = remote_player.get(
                f"/api/v1/media/subtitles?item_id={id_a}&variant=0&name=Master.srt&format=vtt&start=10&st={urllib.parse.quote(st_token_a)}"
            )
            self.assertEqual(vtt_res.status_code, 200)
            self.assertIn("Every subtitle track is auto-imported!", vtt_res.text)

            # Replaying Coraline's `?st=` token against ParaNorman's folder MUST fail closed with 403!
            cross_folder = remote_player.get(
                f"/api/v1/media/subtitles?item_id={id_b}&variant=0&name=Master.srt&format=srt&st={urllib.parse.quote(st_token_a)}"
            )
            self.assertEqual(cross_folder.status_code, 403)

    def test_local_player_launcher_passes_auto_imported_subtitles_and_blocks_remote_callers(self):
        """Verifies `/api/v1/media/launch-local` passes `--sub-file`, `--input-slave`, and `--start-time` to VLC on
        localhost only.
        """
        self._stage_movie_fixture()
        self.orch = RedroomWebOrchestrator(self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=self.orch)

        fake_vlc = {
            "found": True,
            "name": "VLC Media Player",
            "kind": "vlc",
            "exe": r"C:\Program Files\VideoLAN\VLC\vlc.exe",
        }

        with (
            patch("redroom.web.media.detect_local_media_player", return_value=fake_vlc),
            patch("redroom.web.media.subprocess.Popen") as mock_popen,
        ):
            mock_popen.return_value = MagicMock(pid=42424)

            with TestClient(app) as local_client:
                item_id = local_client.get("/api/v1/state").json()["queue"]["items"][0]["id"]
                res = local_client.post(
                    "/api/v1/media/launch-local",
                    json={"item_id": item_id, "variant": "0", "sub": "Master.srt", "start_seconds": 125},
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["subtitles_loaded"], ["Master.srt", "Regular.srt", "Commentary.srt"])

                mock_popen.assert_called_once()
                spawn_cmd = mock_popen.call_args[0][0]
                self.assertEqual(spawn_cmd[0], fake_vlc["exe"])
                self.assertTrue(any(arg.startswith("--sub-file=") and arg.endswith("Master.srt") for arg in spawn_cmd))
                self.assertTrue(
                    any(
                        arg.startswith("--input-slave=") and "Regular.srt" in arg and "Commentary.srt" in arg
                        for arg in spawn_cmd
                    )
                )
                self.assertIn("--start-time=125", spawn_cmd)

            # Remote caller must be denied with 403 and zero extra Popen calls
            with TestClient(app, client=("100.88.1.9", 54101)) as remote_client:
                denied = remote_client.post(
                    "/api/v1/media/launch-local",
                    json={"item_id": item_id, "variant": "0", "sub": "Master.srt", "start_seconds": 10},
                )
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(mock_popen.call_count, 1)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires ffmpeg on PATH")
    def test_live_ffmpeg_fmp4_stream_transcodes_mpeg2_mkv_to_browser_playable_mp4(self):
        """Generates a real 1.2s DVD-style MPEG-2 + AC-3 MKV and verifies `/api/v1/media/stream` outputs fragmented
        MP4.
        """
        real_mkv_tmp = self.root / "synth_dvd.mkv"
        gen = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=160x120:rate=15:duration=1.2",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1.2",
                "-c:v",
                "mpeg2video",
                "-c:a",
                "ac3",
                str(real_mkv_tmp),
            ],
            capture_output=True,
            timeout=25,
        )
        self.assertEqual(gen.returncode, 0, f"ffmpeg fixture generation failed: {gen.stderr.decode(errors='replace')}")

        self._stage_movie_fixture("DVD_Feature_t00.mkv", "SynthFeature", 2024, mkv_bytes=real_mkv_tmp.read_bytes())
        self.orch = RedroomWebOrchestrator(self.cfg)
        app = create_web_app(config=self.cfg, orchestrator=self.orch)

        with TestClient(app) as client:
            item_id = client.get("/api/v1/state").json()["queue"]["items"][0]["id"]
            real_info = client.get(f"/api/v1/media/info?item_id={item_id}&variant=0")
            self.assertEqual(real_info.status_code, 200)
            r_json = real_info.json()
            self.assertEqual(r_json["video"]["width"], 160)
            self.assertEqual(len(r_json["audio_tracks"]), 1)

            stream_res = client.get(
                f"/api/v1/media/stream?item_id={item_id}&variant=0&start=0.1",
                headers={"Accept-Encoding": "gzip"},
            )
            self.assertEqual(stream_res.status_code, 200)
            self.assertEqual(stream_res.headers.get("content-type"), "video/mp4")
            mp4_bytes = stream_res.content
            self.assertGreater(len(mp4_bytes), 1024)
            # ISO Base Media File Format header (`ftyp`) + fragmented movie box (`moof`)
            self.assertIn(b"ftyp", mp4_bytes[:64])
            self.assertIn(b"moof", mp4_bytes)


if __name__ == "__main__":
    unittest.main()
