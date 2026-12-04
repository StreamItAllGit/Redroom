"""Comprehensive unit & integration test suite for Redroom v1.0.0-rc.1:
- SemVer v1.0.0-rc.1 manifest & CLI --version / watch --source staging sync
- Post-spawn Win32 priority enforcement defeating mkvextract self-downgrade to BELOW_NORMAL
- Active subprocess registry & immediate termination on cancel / stop
- .in_progress.lock live-PID staging protection & active scratch protection during Clean Temp Files
- Single-pass multi-track batch demuxing (batch_demux_tracks) in SubtitleManager.extract_full_suite
- Explicit [Step 2/5 • ID Dialogue] vs [Step 4/5 • Sidecar <Role>] telemetry & live match preview
- Size-aware responsive GUI layout calculators & real CustomTkinter multi-resolution resize smoke test
"""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from typer.testing import CliRunner

import redroom
from redroom.core.config import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    BELOW_NORMAL_PRIORITY_CLASS,
    RedroomConfig,
    register_active_scratch,
    safe_unlink,
    unregister_active_scratch,
)
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.core.subtitles import SubtitleManager
from redroom.ui.cli import app as cli_app
from redroom.ui.gui import (
    RedroomApp,
    compute_options_grid_columns,
    compute_table_columns,
    elide_text_to_width,
)


class TestV100RC1ReleaseSuite(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.config = RedroomConfig()
        self.config.source_dir = self.root / "Rips"
        self.config.staging_dir = self.config.source_dir / ".staging"
        self.config.processed_dir = self.root / "Processed"
        self.config.scratch_dir = self.root / "Scratch"
        self.config.log_dir = self.root / "logs"
        self.config.config_file = self.root / "config.json"
        for d in (
            self.config.source_dir,
            self.config.staging_dir,
            self.config.processed_dir,
            self.config.scratch_dir,
            self.config.log_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.config.terminate_active_subprocesses()
        self.config.reset_abort_flag()
        self.config.close_logger()
        self.temp_dir.cleanup()

    def test_version_is_1_0_0_rc7_and_cli_version_flag(self):
        """Verifies __version__ matches active.state and CLI --version reports it cleanly."""
        expected_ver = json.loads(
            (Path(__file__).resolve().parents[2] / "active.state").read_text(encoding="utf-8-sig")
        )["version"]
        self.assertEqual(redroom.__version__, expected_ver)
        runner = CliRunner()
        res = runner.invoke(cli_app, ["--version"])
        self.assertEqual(res.exit_code, 0)
        self.assertIn(f"Redroom v{expected_ver}", res.stdout)

    @unittest.skipUnless(os.name == "nt", "Win32 priority enforcement test requires Windows")
    def test_post_spawn_priority_enforcement_overrides_child_self_downgrade(self):
        """Verifies run_cmd overrides a child process that lowers itself to BELOW_NORMAL back to ABOVE_NORMAL."""
        self.config.set_process_priority("high", persist=False)
        self.assertEqual(self.config.process_priority, ABOVE_NORMAL_PRIORITY_CLASS)

        child_script = (
            "import ctypes, time; "
            "k32 = ctypes.windll.kernel32; "
            "k32.GetCurrentProcess.restype = ctypes.c_void_p; "
            "k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]; "
            "k32.GetPriorityClass.argtypes = [ctypes.c_void_p]; "
            "k32.GetPriorityClass.restype = ctypes.c_uint32; "
            "h = k32.GetCurrentProcess(); "
            "k32.SetPriorityClass(h, 0x00004000); "  # Child downgrades itself to BELOW_NORMAL like mkvextract.exe
            "[(time.sleep(0.05)) for _ in range(30) if k32.GetPriorityClass(h) == 0x00004000]; "
            "print(k32.GetPriorityClass(h))"
        )
        res = self.config.run_cmd([sys.executable, "-c", child_script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)
        reported_prio = int(res.stdout.strip().splitlines()[-1])
        self.assertNotEqual(
            reported_prio,
            BELOW_NORMAL_PRIORITY_CLASS,
            "Post-spawn priority enforcement must defeat child BELOW_NORMAL self-downgrade!",
        )
        self.assertEqual(reported_prio, ABOVE_NORMAL_PRIORITY_CLASS)

    def test_terminate_active_subprocesses_stops_running_child_immediately(self):
        """Verifies Cancel Scan / Watcher Stop terminates active run_cmd child processes cleanly."""
        started_evt = threading.Event()
        outcome = {}

        def _worker():
            def _hb(_elapsed):
                started_evt.set()

            t0 = time.monotonic()
            try:
                res = self.config.run_cmd(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    heartbeat_callback=_hb,
                )
                outcome["returncode"] = res.returncode
            except Exception as exc:
                outcome["error"] = str(exc)
            outcome["elapsed"] = time.monotonic() - t0

        th = threading.Thread(target=_worker, daemon=True)
        th.start()
        # Wait briefly until subprocess registers in _active_procs
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            with self.config._proc_lock:
                if self.config._active_procs:
                    break
            time.sleep(0.03)

        killed = self.config.terminate_active_subprocesses()
        self.assertGreaterEqual(killed, 1)
        th.join(timeout=4.0)
        self.assertFalse(
            th.is_alive(), "run_cmd worker thread must exit promptly after terminate_active_subprocesses()"
        )
        self.assertLess(outcome.get("elapsed", 99.0), 4.0)
        self.config.reset_abort_flag()

    def test_clean_temp_files_protects_live_pid_locks_and_active_scratch(self):
        """Verifies Clean Temp Files (max_age_hours=0) preserves active jobs while purging dead/unlocked orphans."""
        # 1. Active [work-live01] folder with live PID in .in_progress.lock
        live_work = self.config.staging_dir / "Movies" / "Kubo (2016) [work-live01]"
        live_work.mkdir(parents=True, exist_ok=True)
        (live_work / "Kubo.mkv").write_bytes(b"active hardlink")
        (live_work / ".in_progress.lock").write_text(
            json.dumps({"pid": os.getpid(), "started_at": time.time()}),
            encoding="utf-8",
        )

        # 2. Stale [work-dead02] folder with dead PID in .in_progress.lock and no .staged_meta.json
        dead_work = self.config.staging_dir / "Movies" / "OldOrphan (2010) [work-dead02]"
        dead_work.mkdir(parents=True, exist_ok=True)
        (dead_work / "OldOrphan.mkv").write_bytes(b"dead orphan")
        (dead_work / ".in_progress.lock").write_text(
            json.dumps({"pid": 99999991, "started_at": time.time() - 3600}),
            encoding="utf-8",
        )

        # 3. Completed [work-done03] folder with .staged_meta.json
        done_work = self.config.staging_dir / "Movies" / "Coraline (2009) [work-done03]"
        done_work.mkdir(parents=True, exist_ok=True)
        (done_work / ".staged_meta.json").write_text("{}", encoding="utf-8")

        # 4. Active registered scratch file vs unregistered leftover scratch file
        active_sup = self.config.scratch_dir / "active_stream.sup"
        stale_sup = self.config.scratch_dir / "leftover_stream.sup"
        active_sup.write_bytes(b"active pgs data")
        stale_sup.write_bytes(b"stale pgs data")
        register_active_scratch(active_sup)
        try:
            stats = self.config.clean_scratch_and_orphans(max_age_hours=0.0, dry_run=False)
            self.assertTrue(live_work.exists(), "Active [work-*] folder with live PID lock MUST be preserved!")
            self.assertTrue(done_work.exists(), "Completed [work-*] folder with .staged_meta.json MUST be preserved!")
            self.assertFalse(dead_work.exists(), "Orphan [work-*] folder with dead PID MUST be purged!")
            self.assertTrue(active_sup.exists(), "Registered active scratch file MUST be preserved!")
            self.assertFalse(stale_sup.exists(), "Unregistered scratch file MUST be purged!")
            self.assertEqual(stats["orphan_dirs_removed"], 1)
            self.assertEqual(stats["scratch_files_removed"], 1)
        finally:
            unregister_active_scratch(active_sup)

        # 5. safe_unlink handles PermissionError ([WinError 32]) gracefully without raising
        locked_file = self.config.scratch_dir / "winerror32.tmp"
        locked_file.write_bytes(b"locked")
        with patch.object(Path, "unlink", side_effect=PermissionError("[WinError 32] File in use")):
            ok = safe_unlink(locked_file, retries=2, delay=0.01)
            self.assertFalse(ok)

    def test_single_pass_batch_demux_and_step4_sidecar_telemetry(self):
        """Verifies extract_full_suite demuxes 2+ PGS tracks in ONE mkvextract pass with [Step 4/5 • Sidecar ...]
        telemetry.
        """
        mgr = SubtitleManager(self.config)
        fake_mkv = self.config.source_dir / "Kubo and the Two Strings (2016).mkv"
        fake_mkv.write_bytes(b"m" * 4096)

        probe = MediaProbeResult(
            path=fake_mkv,
            filename=fake_mkv.name,
            size_bytes=4096,
            duration_seconds=45.0,  # Short clip (<60s) so 3 SDH cues pass density check cleanly
            audio_tracks=[TrackInfo(id=1, type="audio", codec="dts", language="eng")],
            subtitle_tracks=[
                TrackInfo(
                    id=4,
                    type="subtitles",
                    codec="S_HDMV/PGS",
                    language="eng",
                    track_name="English SDH",
                    is_hearing_impaired=True,
                ),
                TrackInfo(
                    id=5,
                    type="subtitles",
                    codec="S_HDMV/PGS",
                    language="eng",
                    track_name="Director Commentary",
                    is_commentary=True,
                ),
            ],
        )

        mkvextract_calls = []
        progress_events = []

        def _fake_run_cmd(cmd, **kwargs):
            cmd_strs = [str(c) for c in cmd]
            if any("mkvextract" in c.lower() for c in cmd_strs):
                mkvextract_calls.append(cmd_strs)
                # Write every requested '<id>:<out_path>' output file
                if "tracks" in cmd_strs:
                    t_idx = cmd_strs.index("tracks")
                    for spec in cmd_strs[t_idx + 1 :]:
                        if ":" in spec:
                            _, out_str = spec.split(":", 1)
                            out_p = Path(out_str)
                            out_p.parent.mkdir(parents=True, exist_ok=True)
                            out_p.write_bytes(b"PGS_RAW_STREAM_BYTES")
            return SimpleNamespace(returncode=0, stdout="Progress: 100%\n", stderr="")

        def _fake_ocr_bitmap(bitmap_path: Path, output_srt: Path, progress_callback=None, current_pct=30.0):
            if progress_callback:
                progress_callback("Google Lens OCR Sheet 1/2 (25 subtitles)...", current_pct + 2.0)
            if "track_4" in bitmap_path.name:
                # Verified SDH cues spanning clip duration
                srt_body = (
                    "1\n00:00:02,000 --> 00:00:06,000\n[WIND HOWLING]\nKUBO: If you must blink, do it now.\n\n"
                    "2\n00:00:18,000 --> 00:00:24,000\n"
                    "(SHAMISEN STRUMS)\nPay careful attention to everything you see.\n\n"
                    "3\n00:00:42,000 --> 00:00:54,000\n♪ Soft flute melody plays ♪\nMonkey: Keep moving!\n"
                )
            else:
                srt_body = "1\n00:00:05,000 --> 00:00:12,000\nTravis Knight: Welcome to the audio commentary.\n"
            output_srt.write_text(srt_body, encoding="utf-8")
            return True

        dest_dir = self.root / "staged_kubo"
        with (
            patch.object(self.config, "run_cmd", side_effect=_fake_run_cmd),
            patch.object(mgr, "_ocr_bitmap", side_effect=_fake_ocr_bitmap),
        ):
            roles = mgr.extract_full_suite(
                fake_mkv,
                probe,
                dest_dir,
                progress_callback=lambda m, p: progress_events.append((m, p)),
            )

        self.assertEqual(
            len(mkvextract_calls),
            1,
            (
                f"Expected single-pass batch mkvextract call for 2 PGS tracks, got {len(mkvextract_calls)}: "
                f"{mkvextract_calls}"
            ),
        )
        self.assertIn("Master.srt", roles)
        self.assertIn("Regular.srt", roles)
        self.assertIn("Commentary.srt", roles)
        self.assertTrue((dest_dir / "Master.srt").exists())
        self.assertTrue((dest_dir / "Regular.srt").exists())
        self.assertTrue((dest_dir / "Commentary.srt").exists())

        msg_texts = [m for m, _ in progress_events]
        self.assertTrue(any("[Step 4/5 • Sidecar Batch Demux:" in m for m in msg_texts), msg_texts)
        self.assertTrue(any("[Step 4/5 • Sidecar Master.srt" in m for m in msg_texts), msg_texts)
        self.assertTrue(any("[Step 4/5 • Sidecar Commentary.srt" in m for m in msg_texts), msg_texts)

    def test_step2_id_dialogue_and_step3_match_resolved_telemetry(self):
        """Verifies Deep Scan Step 2 prefixes progress with [Step 2/5 • ID Dialogue] and Step 3 emits live Match
        resolved.
        """
        rip_path = self.config.source_dir / "Coraline (2009).mkv"
        rip_path.write_bytes(b"coraline mkv")

        probe = MediaProbeResult(
            path=rip_path,
            filename=rip_path.name,
            size_bytes=10_000_000,
            duration_seconds=100.0 * 60.0,
            video_tracks=[TrackInfo(id=0, type="video", codec="h264", width=1920, height=1080)],
            audio_tracks=[TrackInfo(id=1, type="audio", codec="dts", language="eng")],
            subtitle_tracks=[TrackInfo(id=4, type="subtitles", codec="S_HDMV/PGS", language="eng")],
        )

        self.config.deep_scan = True
        self.config.subtitle_mode = "off"
        pipeline = MediaPipeline(config=self.config)
        collected = []

        def _fake_extract(mkv_p, trk, out_srt, progress_callback=None, current_pct=25.0):
            if progress_callback:
                progress_callback(
                    "Demuxing PGS stream #4: 45% demuxed (4.5/10.0 GB) @ 110.0 MB/s | ETA ~50s", current_pct
                )
            out_srt.write_text(
                "1\n00:01:00,000 --> 00:01:05,000\nCoraline Jones discovers a secret door in her new home.\n\n",
                encoding="utf-8",
            )
            return True

        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(
                pipeline.tmdb,
                "search_movie",
                return_value=[
                    {
                        "id": 14836,
                        "title": "Coraline",
                        "release_date": "2009-02-05",
                        "runtime": 100,
                        "overview": "Coraline Jones discovers a secret door in her new home.",
                    }
                ],
            ),
            patch.object(pipeline.sub_mgr, "extract_track_to_srt", side_effect=_fake_extract),
        ):
            staged = pipeline.process_file(rip_path, progress_callback=lambda m, p: collected.append(m))

        self.assertIsNotNone(staged)
        self.assertTrue(any("[Step 2/5 • ID Dialogue" in m and "45% demuxed" in m for m in collected), collected)
        self.assertTrue(
            any(m.startswith("[3/5] Match resolved:") and "Coraline (2009)" in m for m in collected), collected
        )
        # Ensure .in_progress.lock was removed on completion
        self.assertFalse((staged.staged_dir / ".in_progress.lock").exists())

    def test_gui_stage_badges_and_responsive_layout_calculators(self):
        """Verifies _concise_stage_badge distinguishes Step 2 ID vs Step 4 Sidecar and columns fit 860..3840px."""
        # 1. Step 2 ID Demux vs Step 4 Sidecar Demux
        b_s2_demux = RedroomApp._concise_stage_badge(
            "[Step 2/5 • ID Dialogue (Master.srt)] Demuxing PGS stream #5: 42% demuxed (12.0/28.7 GB) @ 95.0 MB/s",
            36.0,
        )
        self.assertEqual(b_s2_demux, "🔍 [2/5] ID Demux 42% • 95.0 MB/s")

        b_s2_ocr = RedroomApp._concise_stage_badge(
            "[Step 2/5 • ID Dialogue (Master.srt)] Google Lens OCR Sheet 14/52 (350 subtitles)...",
            39.0,
        )
        self.assertEqual(b_s2_ocr, "🔍 [2/5] ID OCR 14/52")

        b_s4_demux = RedroomApp._concise_stage_badge(
            (
                "[Watcher] Kubo (2016).mkv: [Step 4/5 • Sidecar Master.srt (1/1)] Demuxing PGS stream #5: 12% "
                "demuxed @ 145.0 MB/s"
            ),
            76.0,
        )
        self.assertEqual(b_s4_demux, "💬 [4/5] Sidecar Master.srt • Demux 12% • 145.0 MB/s")

        b_s4_ocr = RedroomApp._concise_stage_badge(
            "[Step 4/5 • Sidecar Master.srt (1/2)] Google Lens OCR Sheet 18/52",
            80.0,
        )
        self.assertEqual(b_s4_ocr, "💬 [4/5] Sidecar Master.srt • OCR 18/52")

        b_s4_batch = RedroomApp._concise_stage_badge(
            (
                "[Step 4/5 • Sidecar Batch Demux: 3 tracks (Master.srt, Commentary.srt)] Demuxing streams: 35% "
                "demuxed @ 120.0 MB/s"
            ),
            76.0,
        )
        self.assertEqual(b_s4_batch, "💬 [4/5] Sidecar Batch • Demux 35% • 120.0 MB/s")

        b_s4_split = RedroomApp._concise_stage_badge(
            "[Step 4/5 • Episode Split (1/2)] Splitting segment 1/2",
            90.0,
        )
        self.assertEqual(b_s4_split, "✂️ [4/5] Episode Split 1/2")

        b_ai_t1 = RedroomApp._concise_stage_badge(
            "[Step 3/5 • AI Tier 1/3 (Micro-Brief)] Consulting Antigravity SDK...",
            61.0,
        )
        self.assertEqual(b_ai_t1, "🤖 [3/5] AI Tier 1/3 (Micro)")

        b_ai_t2 = RedroomApp._concise_stage_badge(
            "[Step 3/5 • AI Tier 2/3 (Deep Local + TMDB)] Inspecting full SRT & TMDB catalog...",
            63.0,
        )
        self.assertEqual(b_ai_t2, "🤖 [3/5] AI Tier 2/3 (Deep)")

        b_ai_t3 = RedroomApp._concise_stage_badge(
            "[Step 3/5 • AI Tier 3/3 (Full Web Research)] Searching web scripts & episode guides...",
            65.0,
        )
        self.assertEqual(b_ai_t3, "🤖 [3/5] AI Tier 3/3 (Web)")

        # 2. Options bar grid column breakpoints (8 controls: Subtitles, AI Mode, I/O Priority, + 5 switches)
        self.assertEqual(compute_options_grid_columns(830), 3)
        self.assertEqual(compute_options_grid_columns(1150), 4)
        self.assertEqual(compute_options_grid_columns(1440), 4)
        self.assertEqual(compute_options_grid_columns(1600), 8)

        # 3. Table column non-overlap & right-edge action button fit across 830px..3840px
        for hdr_w in (830, 1020, 1150, 1600, 1890, 3800):
            cols = compute_table_columns(hdr_w)
            order = ["identity", "status", "confidence", "subtitles", "actions"]
            for i in range(len(order) - 1):
                cur_x, cur_w = cols[order[i]]
                nxt_x, _ = cols[order[i + 1]]
                self.assertLess(
                    cur_x + cur_w,
                    nxt_x,
                    f"Column '{order[i]}' ({cur_x}+{cur_w}) overlapped '{order[i + 1]}' ({nxt_x}) at width {hdr_w}!",
                )
            # Both Consult AI (82px) + 6px + Promote (72px) = 160px must fit within row_width
            row_w = max(760, hdr_w - 24)
            self.assertLessEqual(cols["actions"][0] + 160, row_w)

        # 4. Text elision
        short = elide_text_to_width("Kubo (2016)", 200)
        self.assertEqual(short, "Kubo (2016)")
        long_txt = elide_text_to_width("Kubo and the Two Strings (2016) - BR (Original) {edition-BR}.mkv", 140)
        self.assertTrue(long_txt.endswith("..."))
        self.assertLess(len(long_txt), 30)

    def test_gui_multi_resolution_instantiation_and_live_preview_smoke(self):
        """Instantiates RedroomApp (withdrawn) and verifies live row preview & resize reflow at 860x620, 1180x840,
        1920x1080.
        """
        fake_src_active = self.config.source_dir / "Kubo and the Two Strings (2016).mkv"
        fake_src_staged = self.config.source_dir / "Tales_Disc1_C1.mkv"
        fake_src_queued = self.config.source_dir / "ParaNorman (2012).mkv"
        for p in (fake_src_active, fake_src_staged, fake_src_queued):
            p.write_bytes(b"mkv")

        staged_dir = self.config.staging_dir / "TV Shows" / "Tales (1989) [work-99aa11]"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_mkv = staged_dir / "Tales (1989) - S07E01 [work-99aa11].mkv"
        staged_mkv.write_bytes(b"mkv")
        bd = ConfidenceBreakdown(final_score=0.84, verdict="ESCALATE_TO_ROUNDTABLE")
        unverified_item = StagedItem(
            source_path=fake_src_staged,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            match_result=MatchResult(
                matched=True,
                confidence=0.84,
                is_verified=False,
                requires_escalation=True,
                title="Tales from the Crypt",
                year=1989,
                season_num=7,
                episode_num=1,
                is_movie=False,
                confidence_breakdown=bd,
            ),
            is_dual_staged=False,
            working_uid="99aa11",
            subtitles_generated=["Master.srt", "Regular.srt"],
        )

        with patch("redroom.ui.gui.ensure_windows_shortcuts"):
            app = RedroomApp(config=self.config)
            try:
                app.withdraw()
                app.staged_items = [unverified_item]
                app._populate_queue_from_scan([fake_src_active, fake_src_staged, fake_src_queued])

                # Simulate live Step 1.5 Fast-Match -> Step 4 Sidecar Master.srt telemetry on fake_src_active
                app._update_queue_row_in_place(
                    fake_src_active,
                    "processing",
                    "⚡ [1.5/5] Fast-Matched",
                    50.0,
                    None,
                    (
                        "[1.5/5] ⚡ Fast-Matched via Name + Runtime: Kubo and the Two Strings (2016) [99%] — "
                        "skipping pre-match demuxing"
                    ),
                )
                app._update_queue_row_in_place(
                    fake_src_active,
                    "processing",
                    "💬 [4/5] Sidecar Master.srt • Demux 12% • 145.0 MB/s",
                    76.0,
                    None,
                    "[Step 4/5 • Sidecar Master.srt (1/1)] Demuxing PGS stream #5: 12% demuxed @ 145.0 MB/s",
                )

                active_key = app._queue_key(fake_src_active)
                active_entry = app.queue_entries[active_key]
                self.assertEqual(active_entry.preview_title, "Kubo and the Two Strings (2016)")
                self.assertIn("99% (Verified)", active_entry.preview_conf_text)
                self.assertEqual(active_entry.live_sub_status, "Sidecar: Master.srt (1/1)")

                # Exercise multi-resolution resize & reflow (compact 860x620 -> standard 1180x840 -> 1080p 1920x1080)
                for geom, expected_opt_cols in (("860x620", 3), ("1180x840", 4), ("1920x1080", 8)):
                    w_px, _h_px = (int(x) for x in geom.split("x"))
                    app.geometry(geom)
                    app.update_idletasks()
                    app._reflow_options_grid(w_px - 30)
                    app._current_table_cols = compute_table_columns(w_px - 30)
                    for w_map in list(app._row_widgets.values()):
                        app._position_row_widgets(w_map, app._current_table_cols)
                    app.update_idletasks()
                    self.assertEqual(app._current_option_cols, expected_opt_cols)
            finally:
                app._on_close()

    def test_mid_pipeline_abort_prevents_asr_cascade_and_cleans_uncommitted_staging(self):
        """Verifies cancelling mid-Step-2 or mid-Step-4 prevents fallback spawns/ASR cascade and purges uncommitted
        [work-*] dirs.
        """
        rip_path = self.config.source_dir / "ParaNorman (2012).mkv"
        rip_path.write_bytes(b"paranorman mkv")

        probe = MediaProbeResult(
            path=rip_path,
            filename=rip_path.name,
            size_bytes=12_000_000,
            duration_seconds=92.0 * 60.0,
            video_tracks=[TrackInfo(id=0, type="video", codec="h264", width=1920, height=1080)],
            audio_tracks=[TrackInfo(id=1, type="audio", codec="dts", language="eng")],
            subtitle_tracks=[TrackInfo(id=4, type="subtitles", codec="S_HDMV/PGS", language="eng")],
        )

        # Case A: Abort mid-Step-2 Deep Scan -> must NOT invoke ASR fallback and run_cmd must short-circuit with -2
        self.config.deep_scan = True
        self.config.enable_asr_fallback = True
        pipeline = MediaPipeline(config=self.config)
        asr_called = {"count": 0}

        def _abort_in_step2(*_args, **_kwargs):
            self.config.terminate_active_subprocesses()
            return False

        def _track_asr(*_args, **_kwargs):
            asr_called["count"] += 1
            return False

        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(pipeline.tmdb, "search_tv", return_value=[]),
            patch.object(
                pipeline.tmdb,
                "search_movie",
                return_value=[{"id": 77174, "title": "ParaNorman", "release_date": "2012-08-17", "runtime": 92}],
            ),
            patch.object(pipeline.sub_mgr, "extract_track_to_srt", side_effect=_abort_in_step2),
            patch.object(pipeline.asr, "transcribe_rip_to_srt", side_effect=_track_asr),
        ):
            res_step2 = pipeline.process_file(rip_path)

        self.assertIsNone(res_step2)
        self.assertEqual(asr_called["count"], 0, "ASR fallback must never trigger after user abort!")
        # While abort_subprocesses is True, run_cmd short-circuits without spawning
        aborted_cmd = self.config.run_cmd([sys.executable, "-c", "print('should not run')"], text=True)
        self.assertEqual(aborted_cmd.returncode, -2)

        # Case B: Re-arm and abort mid-Step-4 Fast-Match sidecar extraction -> uncommitted [work-*] dir must be purged
        self.config.reset_abort_flag()
        self.config.deep_scan = False
        self.config.subtitle_mode = "full"
        pipeline2 = MediaPipeline(config=self.config)

        def _abort_in_step4(*_args, **_kwargs):
            self.config.terminate_active_subprocesses()
            return []

        with (
            patch.object(pipeline2.prober, "is_file_locked", return_value=False),
            patch.object(pipeline2.prober, "probe", return_value=probe),
            patch.object(pipeline2.tmdb, "search_tv", return_value=[]),
            patch.object(
                pipeline2.tmdb,
                "search_movie",
                return_value=[{"id": 77174, "title": "ParaNorman", "release_date": "2012-08-17", "runtime": 92}],
            ),
            patch.object(pipeline2.sub_mgr, "extract_full_suite", side_effect=_abort_in_step4),
        ):
            res_step4 = pipeline2.process_file(rip_path)

        self.assertIsNone(res_step4)
        leftover_work_dirs = [d for d in self.config.staging_dir.rglob("*") if "[work-" in d.name]
        self.assertEqual(
            leftover_work_dirs, [], f"Uncommitted [work-*] staging dir was not purged on abort: {leftover_work_dirs}"
        )

    def test_folder_typo_and_filename_stem_recovery_with_season_aware_tmdb(self):
        """Verifies plural folder typos ('Tales From The Crypts') recover the multi-season show."""
        from redroom.core.tmdb import TMDBClient, generate_query_variants

        pipeline = MediaPipeline(config=self.config)
        show_dir = self.config.source_dir / "TV Shows" / "Tales From The Crypts" / "Season 07"
        show_dir.mkdir(parents=True, exist_ok=True)
        ep_path = show_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv"
        ep_path.write_bytes(b"crypt c3")

        cands, yr = pipeline.extract_title_candidates_from_path(ep_path)
        self.assertIn("Tales From The Crypts", cands)
        self.assertIn("TALES FROM THE CRYPT", cands)
        self.assertIsNone(yr)

        # Top-level category folder ('Movies') must never override movie filename
        movies_dir = self.config.source_dir / "Movies"
        movies_dir.mkdir(parents=True, exist_ok=True)
        movie_path = movies_dir / "Coraline (2009) - BR (Original).mkv"
        m_cands, m_yr = pipeline.extract_title_candidates_from_path(movie_path)
        self.assertEqual(m_cands[0], "Coraline")
        self.assertNotIn("Movies", m_cands)
        self.assertEqual(m_yr, 2009)

        # Singularization variant generation
        variants = generate_query_variants("Tales From The Crypts")
        self.assertIn("Tales From The Crypt", variants)

        # Resilient season-aware TMDB search ranks 7-season Tales from the Crypt (2391) ahead of 1-season Mummies
        # (117254)
        tmdb = TMDBClient(config=self.config)

        def _fake_search_tv(q, first_air_date_year=None):
            if q.strip().lower().endswith("crypts"):
                return [
                    {"id": 117254, "name": "Mummies: Tales from the Egyptian Crypts", "first_air_date": "1996-06-23"}
                ]
            return [
                {"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"},
                {"id": 117254, "name": "Mummies: Tales from the Egyptian Crypts", "first_air_date": "1996-06-23"},
            ]

        def _fake_get_season(show_id, s_num):
            if show_id == 2391 and s_num == 7:
                return {
                    "season_number": 7,
                    "episodes": [{"id": 179294, "episode_number": 3, "name": "A Slight Case of Murder"}],
                }
            return {"season_number": s_num, "episodes": []}

        with (
            patch.object(tmdb, "search_tv", side_effect=_fake_search_tv),
            patch.object(tmdb, "get_tv_season", side_effect=_fake_get_season),
        ):
            ranked = tmdb.search_tv_resilient(cands, required_season=7)
            self.assertGreaterEqual(len(ranked), 1)
            self.assertEqual(ranked[0]["id"], 2391)

    def test_multi_disc_episode_offset_playall_exclusion_and_verbatim_title_card(self):
        """Verifies DISC 2+ episode offsets, B1/D2 exclusion, and 98%+ verbatim episode title-card matching."""
        self.config.confidence_threshold = 0.98
        pipeline = MediaPipeline(config=self.config)
        s07_dir = self.config.source_dir / "TV Shows" / "Tales From The Crypts" / "Season 07"
        s07_dir.mkdir(parents=True, exist_ok=True)

        names = [
            "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv",
            *[f"TALES FROM THE CRYPT SEASON 7 DISC 1-C{i}.mkv" for i in range(1, 6)],
            "TALES FROM THE CRYPT SEASON 7 DISC 2-B1.mkv",
            *[f"TALES FROM THE CRYPT SEASON 7 DISC 2-C{i}.mkv" for i in range(1, 6)],
            "TALES FROM THE CRYPT SEASON 7 DISC 3-B1.mkv",
            *[f"TALES FROM THE CRYPT SEASON 7 DISC 3-C{i}.mkv" for i in range(1, 4)],
            "TALES FROM THE CRYPT SEASON 7 DISC 3-D2.mkv",
        ]
        for nm in names:
            (s07_dir / nm).write_bytes(b"mkv")

        self.assertEqual(pipeline.infer_disc_episode_index(s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv"), -1)
        self.assertEqual(pipeline.infer_disc_episode_index(s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv"), 3)
        self.assertEqual(pipeline.infer_disc_episode_index(s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 2-C1.mkv"), 6)
        self.assertEqual(pipeline.infer_disc_episode_index(s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 3-C3.mkv"), 13)
        self.assertEqual(pipeline.infer_disc_episode_index(s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 3-D2.mkv"), -1)

        candidates = [
            {
                "id": 179292,
                "season_number": 7,
                "episode_number": 1,
                "name": "Fatal Caper",
                "runtime": 26,
                "overview": "An elderly lord stages a fake murder inheritance scheme in London.",
            },
            {
                "id": 179294,
                "season_number": 7,
                "episode_number": 3,
                "name": "A Slight Case of Murder",
                "runtime": 26,
                "overview": "A mystery novelist suspects her jealous husband and neighbor's son.",
            },
            {
                "id": 179297,
                "season_number": 7,
                "episode_number": 6,
                "name": "Cold War",
                "runtime": 26,
                "overview": "Two squabbling vampire lovers rob blood banks in London.",
            },
        ]

        # DISC 1-C3 with verbatim title card in opening -> >= 98% verified
        c3_probe = MediaProbeResult(
            path=s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv",
            filename="TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv",
            size_bytes=1_000_000,
            duration_seconds=26.2 * 60.0,
            disc_tag="C3",
        )
        c3_res = pipeline.matcher.match_episode(
            probe=c3_probe,
            dialogue_samples={"opening": 'Tonight\'s nasty nugget I call, "A Slight Case Of Murder."'},
            show_title="Tales from the Crypt",
            year=1989,
            season_num=7,
            candidates=candidates,
            file_index=3,
            inferred_ep_index=3,
        )
        self.assertEqual(c3_res.episode_num, 3)
        self.assertGreaterEqual(c3_res.confidence, 0.98)
        self.assertTrue(c3_res.is_verified)

        # DISC 2-C1 (disc_tag='C1', inferred_ep_index=6) -> matches Episode 6 ('Cold War'), NOT Episode 1!
        d2c1_probe = MediaProbeResult(
            path=s07_dir / "TALES FROM THE CRYPT SEASON 7 DISC 2-C1.mkv",
            filename="TALES FROM THE CRYPT SEASON 7 DISC 2-C1.mkv",
            size_bytes=1_000_000,
            duration_seconds=26.1 * 60.0,
            disc_tag="C1",
        )
        d2c1_res = pipeline.matcher.match_episode(
            probe=d2c1_probe,
            dialogue_samples={"opening": 'A bloody romance I call "Cold War" with vampire blood banks.'},
            show_title="Tales from the Crypt",
            year=1989,
            season_num=7,
            candidates=candidates,
            file_index=6,
            inferred_ep_index=6,
        )
        self.assertEqual(d2c1_res.episode_num, 6)
        self.assertGreaterEqual(d2c1_res.confidence, 0.98)
        self.assertTrue(d2c1_res.is_verified)

    def test_poisoned_staging_downgrade_and_self_healing_consult_ai(self):
        """Verifies poisoned S07E00 items downgrade on load, Antigravity rejects Play-All/empty briefs, and Consult AI
        self-heals.
        """
        from redroom.core.antigravity_bridge import AntigravityBridge

        self.config.confidence_threshold = 0.98
        pipeline = MediaPipeline(config=self.config)
        bridge = AntigravityBridge(config=self.config)
        bridge.antigravity_bin = None

        # 1. AntigravityBridge rejects empty candidates, 132m Play-All compilations, and zero-evidence
        # multi-candidate ties
        empty_res = bridge.consult({"task": "media_disambiguation", "candidates": []})
        self.assertEqual(empty_res["matched_id"], "Unknown")
        self.assertLess(empty_res["confidence"], 0.50)

        cands_s07 = [
            {
                "id": "179292",
                "season_number": 7,
                "episode_number": 1,
                "title": "Fatal Caper",
                "expected_min": 26.0,
                "synopsis_sample": "elderly lord inheritance murder",
                "show_title": "Tales from the Crypt",
                "tmdb_id": 2391,
                "year": 1989,
            },
            {
                "id": "179294",
                "season_number": 7,
                "episode_number": 3,
                "title": "A Slight Case of Murder",
                "expected_min": 26.0,
                "synopsis_sample": "mystery novelist jealous husband",
                "show_title": "Tales from the Crypt",
                "tmdb_id": 2391,
                "year": 1989,
            },
        ]
        playall_res = bridge.consult(
            {
                "task": "media_disambiguation",
                "item": {
                    "filename": "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv",
                    "probed_runtime_min": 132.0,
                    "dialogue_fragments": ["Fatal Caper"],
                },
                "candidates": cands_s07,
            }
        )
        self.assertEqual(playall_res["matched_id"], "Unknown")
        self.assertIn("Play-All", playall_res["reasoning"])

        no_ev_res = bridge.consult(
            {
                "task": "media_disambiguation",
                "item": {"filename": "mystery.mkv", "probed_runtime_min": 26.0, "dialogue_fragments": []},
                "candidates": cands_s07,
            }
        )
        self.assertEqual(no_ev_res["matched_id"], "Unknown")

        # 2. Poisoned .staged_meta.json (S07E00 @ 50% verified=True) is downgraded to is_verified=False on load
        s07_src = self.config.source_dir / "TV Shows" / "Tales From The Crypts" / "Season 07"
        s07_src.mkdir(parents=True, exist_ok=True)
        c3_src = s07_src / "TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv"
        b1_src = s07_src / "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv"
        c3_src.write_bytes(b"c3 video")
        b1_src.write_bytes(b"b1 playall")

        poisoned_dir = (
            self.config.staging_dir
            / "TV Shows"
            / "Mummies (1996)"
            / "Season 07"
            / "Mummies (1996) - S07E00 [work-aa11bb]"
        )
        poisoned_dir.mkdir(parents=True, exist_ok=True)
        poisoned_mkv = poisoned_dir / "Mummies (1996) - S07E00 - DVD (Original) [work-aa11bb].mkv"
        poisoned_mkv.write_bytes(b"c3 staged")

        poisoned_item = StagedItem(
            source_path=c3_src,
            staged_dir=poisoned_dir,
            staged_mkv=poisoned_mkv,
            match_result=MatchResult(
                matched=True,
                is_movie=False,
                title="Mummies: Tales from the Egyptian Crypts",
                year=1996,
                season_num=7,
                episode_num=None,
                confidence=0.50,
                is_verified=True,
                method="Antigravity Manual Consultation (No candidates supplied in brief....)",
                requires_escalation=False,
            ),
            subtitles_generated=["Master.srt"],
            runtime_seconds=26.2 * 60.0,
            dialogue_samples={"opening": 'Tonight\'s nasty nugget I call, "A Slight Case Of Murder."'},
            working_uid="aa11bb",
        )
        (poisoned_dir / ".staged_meta.json").write_text(json.dumps(poisoned_item.to_dict(), indent=2), encoding="utf-8")

        loaded = pipeline.load_staged_items(self.config.staging_dir)
        self.assertEqual(len(loaded), 1)
        self.assertFalse(loaded[0].match_result.is_verified, "Poisoned S07E00 item must be unverified on load!")
        self.assertTrue(loaded[0].match_result.requires_escalation)

        # 3. refresh_candidates_for_item self-heals C3 -> S07E03 (>=98%) and flags B1 (132m) as unsplit compilation
        raw_tmdb_eps = [
            {
                "id": 179292,
                "season_number": 7,
                "episode_number": 1,
                "name": "Fatal Caper",
                "runtime": 26,
                "overview": "elderly lord inheritance murder",
            },
            {
                "id": 179293,
                "season_number": 7,
                "episode_number": 2,
                "name": "Last Respects",
                "runtime": 26,
                "overview": "monkey paw three sisters",
            },
            {
                "id": 179294,
                "season_number": 7,
                "episode_number": 3,
                "name": "A Slight Case of Murder",
                "runtime": 26,
                "overview": "mystery novelist jealous husband",
            },
        ]
        with (
            patch.object(
                pipeline.tmdb,
                "search_tv_resilient",
                return_value=[{"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}],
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
                return_value={"season_number": 7, "episodes": raw_tmdb_eps},
            ),
        ):
            healed = pipeline.refresh_candidates_for_item(loaded[0])
            self.assertFalse(healed["is_unsplit_compilation"])
            self.assertIsNotNone(healed["match_result"])
            self.assertEqual(healed["match_result"].title, "Tales from the Crypt")
            self.assertEqual(healed["match_result"].episode_num, 3)
            self.assertGreaterEqual(healed["match_result"].confidence, 0.98)
            self.assertTrue(healed["match_result"].is_verified)

            b1_item = StagedItem(
                source_path=b1_src,
                staged_dir=poisoned_dir,
                staged_mkv=poisoned_mkv,
                match_result=loaded[0].match_result,
                runtime_seconds=132.0 * 60.0,
                dialogue_samples={"opening": 'Tonight I prefer "Fatal Caper."'},
                working_uid="bb22cc",
            )
            b1_ref = pipeline.refresh_candidates_for_item(b1_item)
            self.assertTrue(b1_ref["is_unsplit_compilation"])
            self.assertEqual(b1_ref["estimated_episodes"], 5)

    def test_ai_escalation_mode_config_roundtrip_and_manual_gate(self):
        """Verifies ai_escalation_mode persistence ('tiered'|'micro'|'manual') and 'manual' auto-escalation
        suppression.
        """
        cfg_file = self.config.scratch_dir / "ai_mode_config.json"
        self.config.set_ai_escalation_mode("micro", persist=False)
        self.assertEqual(self.config.ai_escalation_mode, "micro")
        self.config.save(cfg_file)

        loaded_cfg = RedroomConfig.load(cfg_file)
        self.assertEqual(loaded_cfg.ai_escalation_mode, "micro")

        loaded_cfg.set_ai_escalation_mode("INVALID_VALUE", persist=False)
        self.assertEqual(loaded_cfg.ai_escalation_mode, "tiered")

        # Verify 'manual' mode skips automatic Antigravity consultation during process_file even when candidates exist
        self.config.set_ai_escalation_mode("manual", persist=False)
        self.config.confidence_threshold = 0.98
        self.config.subtitle_mode = "off"
        self.config.enable_asr_fallback = False
        rip = self.config.source_dir / "Tales From The Crypt_Disc1_Unknown.mkv"
        rip.write_bytes(b"ambiguous mkv")

        probe = MediaProbeResult(
            path=rip,
            filename=rip.name,
            size_bytes=5_000_000,
            duration_seconds=26.0 * 60.0,
            video_tracks=[TrackInfo(id=0, type="video", codec="h264", width=1920, height=1080)],
            audio_tracks=[TrackInfo(id=1, type="audio", codec="ac3", language="eng")],
            subtitle_tracks=[],
        )
        raw_eps = [
            {
                "id": 179292,
                "season_number": 1,
                "episode_number": 1,
                "name": "Ep One",
                "runtime": 26,
                "overview": "alpha",
            },
            {
                "id": 179293,
                "season_number": 1,
                "episode_number": 2,
                "name": "Ep Two",
                "runtime": 26,
                "overview": "beta",
            },
        ]
        pipeline = MediaPipeline(config=self.config)
        with (
            patch.object(pipeline.prober, "is_file_locked", return_value=False),
            patch.object(pipeline.prober, "probe", return_value=probe),
            patch.object(
                pipeline.tmdb,
                "search_tv_resilient",
                return_value=[{"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}],
            ),
            patch.object(pipeline.tmdb, "search_movie_resilient", return_value=[]),
            patch.object(
                pipeline.tmdb,
                "get_tv_details",
                return_value={"id": 2391, "name": "Tales from the Crypt", "number_of_seasons": 1},
            ),
            patch.object(pipeline.tmdb, "get_tv_external_ids", return_value={"tvdb_id": 70726}),
            patch.object(pipeline.tmdb, "get_tv_season", return_value={"season_number": 1, "episodes": raw_eps}),
            patch.object(
                pipeline.antigravity, "consult", return_value={"matched_id": "Unknown", "confidence": 0.25}
            ) as mock_consult,
        ):
            staged = pipeline.process_file(rip)
            self.assertIsNotNone(staged)
            self.assertFalse(staged.match_result.is_verified)
            mock_consult.assert_not_called()

            # Switching to 'tiered' invokes antigravity.consult automatically
            self.config.set_ai_escalation_mode("tiered", persist=False)
            rip2 = self.config.source_dir / "Tales From The Crypt_Disc1_Unknown2.mkv"
            rip2.write_bytes(b"ambiguous mkv 2")
            probe2 = MediaProbeResult(
                path=rip2,
                filename=rip2.name,
                size_bytes=5_000_000,
                duration_seconds=26.0 * 60.0,
                video_tracks=[TrackInfo(id=0, type="video", codec="h264", width=1920, height=1080)],
                audio_tracks=[TrackInfo(id=1, type="audio", codec="ac3", language="eng")],
                subtitle_tracks=[],
            )
            with patch.object(pipeline.prober, "probe", return_value=probe2):
                staged2 = pipeline.process_file(rip2)
                self.assertIsNotNone(staged2)
                mock_consult.assert_called_once()

    def test_tiered_ai_escalation_ladder_token_preservation_and_early_halt(self):
        """Verifies Tier 1 -> Tier 2 -> Tier 3 token-preserving escalation halts immediately upon reaching target
        certainty.
        """
        from redroom.core.antigravity_bridge import AntigravityBridge

        self.config.confidence_threshold = 0.98
        self.config.gemini_api_key = "test-sdk-key"
        self.config.set_ai_escalation_mode("tiered", persist=False)
        bridge = AntigravityBridge(config=self.config)
        bridge.antigravity_bin = None

        cands = [
            {
                "id": "179292",
                "tmdb_id": 2391,
                "season_number": 7,
                "episode_number": 1,
                "title": "Fatal Caper",
                "expected_min": 26.0,
            },
            {
                "id": "179293",
                "tmdb_id": 2391,
                "season_number": 7,
                "episode_number": 2,
                "title": "Last Respects",
                "expected_min": 26.0,
            },
        ]
        brief = {
            "task": "media_disambiguation",
            "item": {
                "filename": "TALES_DISC1_C2.mkv",
                "probed_runtime_min": 26.0,
                "dialogue_fragments": ["hello crypt"],
            },
            "candidates": cands,
        }

        # Case 1: Tier 1 reaches 0.99 (>= 0.98) -> halts immediately at Tier 1 (0 calls to Tier 2 or Tier 3)
        tier_calls: list[int] = []

        def _t1_hit(_brief, _key, tier=1, **_kw):
            tier_calls.append(tier)
            return {"matched_id": "179293", "confidence": 0.99, "reasoning": "Exact Tier 1 hit", "tokens_used": 410}

        with patch.object(bridge, "_consult_via_sdk_tier", side_effect=_t1_hit):
            res1 = bridge.consult(brief, escalation_mode="tiered", target_confidence=0.98)
        self.assertEqual(tier_calls, [1])
        self.assertEqual(res1["tier_used"], 1)
        self.assertEqual(res1["matched_id"], "179293")
        self.assertEqual(res1["tokens_used"], 410)

        # Case 2: 'micro' mode caps at Tier 1 even when confidence (0.81) < 0.98
        tier_calls.clear()

        def _t1_sub(_brief, _key, tier=1, **_kw):
            tier_calls.append(tier)
            return {"matched_id": "179293", "confidence": 0.81, "reasoning": "Partial Tier 1 clue", "tokens_used": 390}

        with patch.object(bridge, "_consult_via_sdk_tier", side_effect=_t1_sub):
            res_micro = bridge.consult(brief, escalation_mode="micro", target_confidence=0.98)
        self.assertEqual(tier_calls, [1])
        self.assertEqual(res_micro["tier_used"], 1)
        self.assertAlmostEqual(res_micro["confidence"], 0.81)
        self.assertEqual(res_micro["tokens_used"], 390)

        # Case 3: 'tiered' mode escalates Tier 1 (0.76) -> Tier 2 (0.99) and halts BEFORE Tier 3
        tier_calls.clear()

        def _t2_hit(_brief, _key, tier=1, **_kw):
            tier_calls.append(tier)
            if tier == 1:
                return {"matched_id": "179293", "confidence": 0.76, "reasoning": "Need full SRT", "tokens_used": 380}
            return {
                "matched_id": "179293",
                "confidence": 0.99,
                "reasoning": "Verified in full SRT credits",
                "tokens_used": 2400,
            }

        with patch.object(bridge, "_consult_via_sdk_tier", side_effect=_t2_hit):
            res_t2 = bridge.consult(brief, escalation_mode="tiered", target_confidence=0.98)
        self.assertEqual(tier_calls, [1, 2])
        self.assertEqual(res_t2["tier_used"], 2)
        self.assertEqual(res_t2["tokens_used"], 2780)
        self.assertGreaterEqual(res_t2["confidence"], 0.98)

        # Case 4: 'tiered' mode escalates Tier 1 (0.62) -> Tier 2 (0.83) -> Tier 3 Web Research (0.99)
        tier_calls.clear()

        def _t3_hit(_brief, _key, tier=1, **_kw):
            tier_calls.append(tier)
            if tier == 1:
                return {
                    "matched_id": "Unknown",
                    "confidence": 0.35,
                    "reasoning": "Truncated snippet",
                    "tokens_used": 400,
                }
            if tier == 2:
                return {
                    "matched_id": "179293",
                    "confidence": 0.83,
                    "reasoning": "Probable match, checking web script",
                    "tokens_used": 2600,
                }
            return {
                "matched_id": "179293",
                "confidence": 0.99,
                "reasoning": "Confirmed quote via web episode script",
                "tokens_used": 5100,
            }

        with patch.object(bridge, "_consult_via_sdk_tier", side_effect=_t3_hit):
            res_t3 = bridge.consult(brief, escalation_mode="tiered", target_confidence=0.98)
        self.assertEqual(tier_calls, [1, 2, 3])
        self.assertEqual(res_t3["tier_used"], 3)
        self.assertEqual(res_t3["tokens_used"], 8100)
        self.assertIn("Tier 3", res_t3["tier_label"])
        self.assertEqual(res_t3["matched_id"], "179293")

    def test_tier2_investigative_tools_and_offline_specials_full_srt_discovery(self):
        """Verifies Tier 2 custom investigative tools and dynamic Season 0 Specials + full-SRT candidate discovery."""
        from unittest.mock import MagicMock

        from redroom.core.antigravity_bridge import AntigravityBridge

        self.config.confidence_threshold = 0.98
        self.config.gemini_api_key = ""
        bridge = AntigravityBridge(config=self.config)
        bridge.antigravity_bin = None

        disc_folder = self.config.source_dir / "TV Shows" / "Tales From The Crypt" / "Season 07"
        disc_folder.mkdir(parents=True, exist_ok=True)
        src_mkv = disc_folder / "TALES_SEASON7_BONUS_SPECIAL.mkv"
        sib_mkv = disc_folder / "TALES_SEASON7_DISC1_C1.mkv"
        src_mkv.write_bytes(b"x" * 2048)
        sib_mkv.write_bytes(b"y" * 4096)

        staged_dir = self.config.staging_dir / "TV Shows" / "Tales [work-77cc88]"
        staged_dir.mkdir(parents=True, exist_ok=True)
        srt_path = staged_dir / "Master.srt"
        srt_blocks = []
        for idx in range(1, 21):
            line_txt = "Generic spooky laughter in the hallway."
            if idx == 19:
                line_txt = (
                    "Tonight's special bonus tale is titled \"The Cryptkeeper's Holiday Haunt\" starring Sir Arthur!"
                )
            srt_blocks.append(f"{idx}\n00:{idx:02d}:00,000 --> 00:{idx:02d}:04,000\n{line_txt}\n")
        srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")

        srt_files = bridge._discover_srt_files(staged_dir=staged_dir)
        srt_entries = bridge._load_clean_srt_entries(srt_files)
        self.assertEqual(len(srt_entries), 20)

        mock_tmdb = MagicMock()
        mock_tmdb.search_tv_resilient.return_value = [
            {"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}
        ]
        mock_tmdb.search_movie_resilient.return_value = [
            {"id": 9901, "title": "Demon Knight", "release_date": "1995-01-13", "runtime": 92}
        ]
        mock_tmdb.get_movie_details.return_value = {
            "id": 9901,
            "title": "Demon Knight",
            "release_date": "1995-01-13",
            "runtime": 92,
            "overview": "Cryptkeeper movie",
        }
        mock_tmdb.get_tv_details.return_value = {
            "id": 2391,
            "name": "Tales from the Crypt",
            "first_air_date": "1989-06-10",
        }
        mock_tmdb.get_tv_external_ids.return_value = {"tvdb_id": 70726}

        def _get_season(tid, s_num):
            if tid == 2391 and s_num == 0:
                return {
                    "season_number": 0,
                    "episodes": [
                        {
                            "id": 999001,
                            "season_number": 0,
                            "episode_number": 1,
                            "name": "The Cryptkeeper's Holiday Haunt",
                            "runtime": 26,
                            "overview": "Sir Arthur hosts a holiday haunt in the crypt.",
                        }
                    ],
                }
            return {"season_number": s_num, "episodes": []}

        mock_tmdb.get_tv_season.side_effect = _get_season

        # 1. Exercise all 4 custom tools directly
        pool: dict = {}
        tools = bridge._build_investigative_tools(
            srt_entries=srt_entries,
            source_path=src_mkv,
            tmdb_client=mock_tmdb,
            discovered_pool=pool,
        )
        t_srt, t_dir, t_search, t_fetch = tools

        credits_out = t_srt(section="credits")
        self.assertIn("Holiday Haunt", credits_out)
        grep_out = t_srt(search_query="Sir Arthur")
        self.assertIn("Sir Arthur", grep_out)

        dir_out = json.loads(t_dir())
        self.assertEqual(dir_out["source_file"], src_mkv.name)
        self.assertEqual(len(dir_out["siblings"]), 2)

        tv_search_out = json.loads(t_search("Tales from the Crypt", media_type="tv"))
        self.assertEqual(tv_search_out[0]["tmdb_id"], 2391)

        mov_search_out = json.loads(t_search("Demon Knight", media_type="movie"))
        self.assertEqual(mov_search_out[0]["id"], "9901")
        self.assertIn("9901", pool)

        s0_out = json.loads(t_fetch(2391, media_type="tv", season_number=0))
        self.assertEqual(s0_out[0]["id"], "999001")
        self.assertIn("999001", pool)
        self.assertIn("S00E01", pool)

        # 2. Verify end-to-end Tier 2 offline full-SRT + Season 0 Specials escalation when Tier 1 only had Season 7
        # candidates
        initial_s7_cands = [
            {
                "id": "179292",
                "tmdb_id": 2391,
                "tvdb_id": 70726,
                "show_title": "Tales from the Crypt",
                "year": 1989,
                "season_number": 7,
                "episode_number": 1,
                "title": "Fatal Caper",
                "expected_min": 26.0,
                "synopsis_sample": "elderly lord",
            },
            {
                "id": "179293",
                "tmdb_id": 2391,
                "tvdb_id": 70726,
                "show_title": "Tales from the Crypt",
                "year": 1989,
                "season_number": 7,
                "episode_number": 2,
                "title": "Last Respects",
                "expected_min": 26.0,
                "synopsis_sample": "monkey paw",
            },
        ]
        brief = {
            "task": "media_disambiguation",
            "item": {
                "filename": src_mkv.name,
                "probed_runtime_min": 26.0,
                "dialogue_fragments": ["Generic spooky laughter in the hallway."],
            },
            "candidates": initial_s7_cands,
        }
        res_t2_special = bridge.consult(
            brief,
            escalation_mode="tiered",
            target_confidence=0.98,
            source_path=src_mkv,
            staged_dir=staged_dir,
            tmdb_client=mock_tmdb,
        )
        self.assertEqual(res_t2_special["tier_used"], 2)
        self.assertEqual(res_t2_special["matched_id"], "999001")
        self.assertEqual(res_t2_special["season_number"], 0)
        self.assertEqual(res_t2_special["episode_number"], 1)
        self.assertGreaterEqual(res_t2_special["confidence"], 0.98)
        self.assertIsNotNone(res_t2_special.get("matched_candidate"))

    def test_gui_consult_item_button_end_to_end_all_branches(self):
        """Regression test for GUI _consult_item button across self-heal, Play-All, and live tiered AI consultation."""
        self.config.confidence_threshold = 0.98
        s07_src = self.config.source_dir / "TV Shows" / "Tales From The Crypts" / "Season 07"
        s07_src.mkdir(parents=True, exist_ok=True)
        c3_src = s07_src / "TALES FROM THE CRYPT SEASON 7 DISC 1-C3.mkv"
        b1_src = s07_src / "TALES FROM THE CRYPT SEASON 7 DISC 1-B1.mkv"
        c5_src = s07_src / "TALES FROM THE CRYPT SEASON 7 DISC 1-C5.mkv"
        for p in (c3_src, b1_src, c5_src):
            p.write_bytes(b"mkv video data")

        def _make_poisoned_staged(src_p: Path, uid: str, runtime_min: float, opening_txt: str) -> StagedItem:
            p_dir = (
                self.config.staging_dir
                / "TV Shows"
                / "Mummies Tales from the Egyptian (1996)"
                / "Season 07"
                / f"Mummies Tales from the Egyptian (1996) - S07E00 [work-{uid}]"
            )
            p_dir.mkdir(parents=True, exist_ok=True)
            p_mkv = p_dir / f"Mummies Tales from the Egyptian (1996) - S07E00 - DVD (Original) [work-{uid}].mkv"
            p_mkv.write_bytes(b"staged mkv")
            it = StagedItem(
                source_path=src_p,
                staged_dir=p_dir,
                staged_mkv=p_mkv,
                match_result=MatchResult(
                    matched=True,
                    is_movie=False,
                    title="Mummies: Tales from the Egyptian Crypts",
                    year=1996,
                    season_num=7,
                    episode_num=None,
                    confidence=0.50,
                    is_verified=False,
                    method="Antigravity Manual Consultation (No candidates supplied in brief....)",
                    requires_escalation=True,
                ),
                subtitles_generated=["Master.srt"],
                runtime_seconds=runtime_min * 60.0,
                dialogue_samples={"opening": opening_txt},
                working_uid=uid,
            )
            (p_dir / ".staged_meta.json").write_text(json.dumps(it.to_dict(), indent=2), encoding="utf-8")
            return it

        item_c3 = _make_poisoned_staged(
            c3_src, "877c56", 26.07, 'Tonight\'s nasty nugget I call, "A Slight Case Of Murder."'
        )
        item_b1 = _make_poisoned_staged(b1_src, "0dbb85", 131.95, 'Tonight I prefer, "Fatal Caper."')
        item_c5 = _make_poisoned_staged(c5_src, "ee55ff", 26.10, "Ambiguous cold open without title card.")

        raw_tmdb_eps = [
            {
                "id": 179292,
                "season_number": 7,
                "episode_number": 1,
                "name": "Fatal Caper",
                "runtime": 26,
                "overview": "elderly lord",
            },
            {
                "id": 179294,
                "season_number": 7,
                "episode_number": 3,
                "name": "A Slight Case of Murder",
                "runtime": 26,
                "overview": "mystery novelist",
            },
            {
                "id": 179296,
                "season_number": 7,
                "episode_number": 5,
                "name": "Horror in the Night",
                "runtime": 26,
                "overview": "jewel thief hotel",
            },
        ]

        with patch("redroom.ui.gui.ensure_windows_shortcuts"):
            app = RedroomApp(config=self.config)
            try:
                app.withdraw()
                self.assertEqual(len(app.staged_items), 3)
                by_src = {it.source_path.name: it for it in app.staged_items}
                item_c3 = by_src[c3_src.name]
                item_b1 = by_src[b1_src.name]
                item_c5 = by_src[c5_src.name]

                with (
                    patch.object(
                        app.pipeline.tmdb,
                        "search_tv_resilient",
                        return_value=[{"id": 2391, "name": "Tales from the Crypt", "first_air_date": "1989-06-10"}],
                    ),
                    patch.object(
                        app.pipeline.tmdb,
                        "search_movie_resilient",
                        return_value=[],
                    ),
                    patch.object(
                        app.pipeline.tmdb,
                        "get_tv_external_ids",
                        return_value={"tvdb_id": 70726},
                    ),
                    patch.object(
                        app.pipeline.tmdb,
                        "get_tv_season",
                        return_value={"season_number": 7, "episodes": raw_tmdb_eps},
                    ),
                ):
                    # Branch 1: Self-Healed Episode (C3 -> S07E03 Verified + old Mummies parent folder pruned when
                    # empty)
                    t1 = app._consult_item(item_c3)
                    t1.join(timeout=5.0)
                    app.update_idletasks()
                    c3_entry = app.queue_entries[app._queue_key(c3_src)]
                    self.assertEqual(c3_entry.stage_text, "✅ Staged (Verified)")
                    self.assertTrue(c3_entry.staged_item.match_result.is_verified)
                    self.assertEqual(c3_entry.staged_item.match_result.title, "Tales from the Crypt")
                    self.assertEqual(c3_entry.staged_item.match_result.episode_num, 3)

                    # Branch 2: Unsplit Play-All Compilation (B1 -> flagged as Play-All ~5 eps)
                    t2 = app._consult_item(item_b1)
                    t2.join(timeout=5.0)
                    app.update_idletasks()
                    b1_entry = app.queue_entries[app._queue_key(b1_src)]
                    self.assertIn("Play-All", b1_entry.stage_text)
                    self.assertFalse(b1_entry.staged_item.match_result.is_verified)

                    # Branch 3: Full Tiered Antigravity Consultation with live _consult_progress callback
                    def _fake_tiered_consult(brief, progress_callback=None, current_pct=60.0, **_kw):
                        if progress_callback:
                            progress_callback(
                                "[Step 3/5 • AI Tier 2/3 (Deep Local + TMDB)] Inspecting full SRT...", 63.0
                            )
                        return {
                            "matched_id": "179296",
                            "tmdb_id": 2391,
                            "tvdb_id": 70726,
                            "confidence": 0.99,
                            "reasoning": "Verified jewel thief dialogue in full SRT",
                            "tier_used": 2,
                            "tier_label": "Antigravity Tier 2 Deep Inspection",
                            "tokens_used": 1850,
                        }

                    with patch.object(app.antigravity, "consult", side_effect=_fake_tiered_consult):
                        t3 = app._consult_item(item_c5)
                        t3.join(timeout=5.0)
                        app.update()
                    c5_entry = app.queue_entries[app._queue_key(c5_src)]
                    self.assertEqual(c5_entry.stage_text, "✅ Staged (Verified)")
                    self.assertTrue(c5_entry.staged_item.match_result.is_verified)
                    self.assertEqual(c5_entry.staged_item.match_result.episode_num, 5)
                    self.assertIn("1850 tok", c5_entry.staged_item.match_result.method)
            finally:
                app._on_close()


if __name__ == "__main__":
    unittest.main()
