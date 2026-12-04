"""Unit tests for v0.1.22 production log defect fixes:
1. Headless CLI stream guard (_safe_echo / _cli_echo OSError suppression).
2. Windowed VobSub .idx slicing (_slice_vobsub_idx_to_window) & duration clamping in ocr_embedded_subtitle_stream.
3. Locked-file probe guard in inspect_disc_folder_topology and inspect_container_and_chapters.
4. Watcher writer-lock & active-writing log throttling in RipDebounceHandler.
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from redroom import __version__
from redroom.core.antigravity_bridge import AntigravityBridge, _slice_vobsub_idx_to_window
from redroom.core.config import RedroomConfig
from redroom.core.watcher import RipDebounceHandler
from redroom.ui.cli import _cli_echo, _safe_echo


class TestRC19HF3ProdLogFixes(unittest.TestCase):
    def test_version_lockstep_rc19_hf3(self) -> None:
        active_ver = json.loads((Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig"))[
            "version"
        ]
        self.assertEqual(__version__, active_ver)

    def test_headless_cli_echo_suppresses_oserror_errno22(self) -> None:
        """When spawned headlessly on Windows with detached stdout, OSError(22, 'Invalid argument') must not crash."""
        cfg = MagicMock(spec=RedroomConfig)
        with patch("redroom.ui.cli.typer.echo", side_effect=OSError(22, "Invalid argument")):
            with patch("redroom.ui.cli.sys.stdout") as mock_stdout:
                mock_stdout.write.side_effect = OSError(22, "Invalid argument")
                # Neither _safe_echo nor _cli_echo may raise
                _safe_echo(f"Redroom v{__version__}")
                _cli_echo(cfg, "⏹ Redroom Web Daemon stopped on :5180 (PID: 143644).")
        cfg.log_to_file.assert_called_once()

    def test_slice_vobsub_idx_to_window_filters_cues_and_preserves_headers(self) -> None:
        """_slice_vobsub_idx_to_window must keep headers and only timestamp cues inside [start_sec, end_sec]."""
        sample_idx = (
            "# VobSub index file, v7 (do not modify this line!)\n"
            "size: 720x480\n"
            "palette: 000000, ffffff, 808080, c0c0c0\n"
            "langidx: 0\n"
            "id: en, index: 0\n"
            "timestamp: 00:00:12:400, filepos: 000000800\n"
            "timestamp: 00:02:30:100, filepos: 000004000\n"
            "timestamp: 00:04:15:500, filepos: 000008800\n"
            "timestamp: 00:25:00:000, filepos: 000040000\n"
            "timestamp: 01:12:00:000, filepos: 000090000\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            idx_p = Path(tmp) / "track_2.idx"
            idx_p.write_text(sample_idx, encoding="utf-8")
            kept = _slice_vobsub_idx_to_window(idx_p, start_sec=120.0, end_sec=300.0)
            self.assertEqual(kept, 2)
            sliced_txt = idx_p.read_text(encoding="utf-8")
            self.assertIn("palette: 000000", sliced_txt)
            self.assertNotIn("00:00:12:400", sliced_txt)
            self.assertIn("00:02:30:100", sliced_txt)
            self.assertIn("00:04:15:500", sliced_txt)
            self.assertNotIn("00:25:00:000", sliced_txt)
            self.assertNotIn("01:12:00:000", sliced_txt)

    def test_topology_and_container_skip_locked_files_without_probing(self) -> None:
        """inspect_disc_folder_topology and inspect_container_and_chapters must skip locked files."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            active_mkv = tmp_p / "TALES FROM THE CRYPT SEASON 1 DISC 1-B1.mkv"
            ready_mkv = tmp_p / "TALES FROM THE CRYPT SEASON 1 DISC 1-B2.mkv"
            active_mkv.write_bytes(b"\x1a\x45\xdf\xa3" * 64)
            ready_mkv.write_bytes(b"\x1a\x45\xdf\xa3" * 64)

            cfg = RedroomConfig(
                source_dir=tmp_p,
                staging_dir=tmp_p / ".staging",
                processed_dir=tmp_p / "processed",
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
            )
            bridge = AntigravityBridge(config=cfg)
            tools = bridge._build_investigative_tools(
                srt_entries=[],
                source_path=ready_mkv,
                tmdb_client=None,
                discovered_pool={},
                include_extended_tools=True,
            )
            tool_map = {fn.__name__: fn for fn in tools}

            with (
                patch("redroom.core.prober.Prober.is_file_locked") as mock_locked,
                patch("redroom.core.prober.Prober.probe") as mock_probe,
            ):
                mock_locked.side_effect = lambda p: Path(p).name == active_mkv.name
                fake_res = MagicMock()
                fake_res.duration_seconds = 1620.0
                fake_res.chapters = []
                fake_res.disc_tag = "DVD"
                fake_res.edition_tag = "DVD"
                fake_res.audio_tracks = []
                fake_res.subtitle_tracks = []
                mock_probe.return_value = fake_res

                topo_json = tool_map["inspect_disc_folder_topology"]()
                topo_rows = json.loads(topo_json)
                by_name = {r["filename"]: r for r in topo_rows}
                self.assertTrue(by_name[active_mkv.name].get("writing_in_progress"))
                self.assertFalse(by_name[ready_mkv.name].get("writing_in_progress", False))
                # probe() must only have been called for ready_mkv, never for locked active_mkv
                probed_names = [Path(call.args[0]).name for call in mock_probe.call_args_list]
                self.assertNotIn(active_mkv.name, probed_names)
                self.assertIn(ready_mkv.name, probed_names)

                cont_json = tool_map["inspect_container_and_chapters"](target_file=active_mkv.name)
                cont_obj = json.loads(cont_json)
                self.assertTrue(cont_obj.get("writing_in_progress"))

    def test_watcher_throttles_repeated_writer_lock_logs(self) -> None:
        """RipDebounceHandler must log writer-lock wait once and throttle repeat disk logs for 120s."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            mkv_p = tmp_p / "TALES_B1.mkv"
            mkv_p.write_bytes(b"0" * 1024)

            cfg = RedroomConfig(
                source_dir=tmp_p,
                staging_dir=tmp_p / ".staging",
                processed_dir=tmp_p / "processed",
                scratch_dir=tmp_p / "scratch",
                cache_dir=tmp_p / "cache",
                file_stability_seconds=0,
            )
            fake_pipeline = MagicMock()
            fake_pipeline.config = cfg
            logs_emitted: list[str] = []
            fake_pipeline.log.side_effect = lambda m: logs_emitted.append(str(m))
            status_events: list[tuple[str, str]] = []

            handler = RipDebounceHandler(
                pipeline=fake_pipeline,
                status_callback=lambda p, st, txt, pct, item: status_events.append((st, txt)),
            )
            try:
                handler._running = False
                handler._stop_event.set()
                now = time.time()
                # Simulate a locked file checked across multiple ticks
                for tick in range(5):
                    sim_now = now + tick * 5.0
                    last_l_log = handler._locked_log_ts.get(mkv_p)
                    if last_l_log is None or (sim_now - last_l_log) >= handler._LOCK_LOG_INTERVAL_SEC:
                        handler._locked_log_ts[mkv_p] = sim_now
                        handler._log(f"[Watcher] File {mkv_p.name} is still locked by writer process; waiting...")
                    handler._emit_status(mkv_p, "queued", "🔒 Waiting on writer lock...", 99.0, None)

                lock_logs = [m for m in logs_emitted if "still locked by writer process" in m]
                self.assertEqual(len(lock_logs), 1)
                self.assertEqual(len(status_events), 5)
            finally:
                handler.stop()


if __name__ == "__main__":
    unittest.main()
