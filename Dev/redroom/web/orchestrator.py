# @module: redroom.web.orchestrator
# @purpose: Thread-safe pipeline orchestrator, queue manager, and real-time SSE event hub.
# @depends-on: asyncio, collections, concurrent.futures, dataclasses, pathlib, threading, redroom.core.pipeline
# @exports: format_subtitle_suite_badge, concise_stage_badge, QueueEntry, ProgressTrack, SSEHub, RedroomWebOrchestrator
"""Thread-safe pipeline orchestrator and real-time SSE event hub."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from redroom import __version__
from redroom.core.antigravity_bridge import AntigravityBridge, clean_ai_episode_title
from redroom.core.config import RedroomConfig, safe_unlink, sanitize_filename
from redroom.core.integrity import IntegrityLedger, verify_mkv_ebml_header
from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.watcher import MediaWatcher
from redroom.web.parity import ParityServiceManager

_ROLE_DISPLAY_ORDER = (
    "Master.srt",
    "Regular.srt",
    "Auto.srt",
    "Translation.srt",
    "Forced.srt",
    "Commentary.srt",
    "JPN.srt",
    "Extra.srt",
)


def format_subtitle_suite_badge(subtitles_generated: list[str] | None) -> str:
    """Formats generated subtitle suite role names concisely for Staging Queue displays."""
    if not subtitles_generated:
        return "None"
    present = list(dict.fromkeys(r for r in subtitles_generated if r))
    if not present:
        return "None"
    ordered: list[str] = [r for r in _ROLE_DISPLAY_ORDER if r in present]
    for r in present:
        if r not in ordered:
            ordered.append(r)
    labels = [r[:-4] if r.lower().endswith(".srt") else r for r in ordered]
    if len(labels) <= 2:
        return ", ".join(labels)
    return f"{labels[0]}, {labels[1]} +{len(labels) - 2}"


def concise_stage_badge(raw_msg: str, pct: float) -> str:
    """Formats an explicit step-and-purpose stage badge from a pipeline telemetry message.

    Clearly distinguishes Step 2/5 Pre-Match Dialogue Identification (`🔍 [2/5] ID Demux...`)
    from Step 4/5 Sidecar Subtitle Suite Generation (`💬 [4/5] Sidecar Master.srt • Demux...`).
    """
    full = str(raw_msg or "").strip()
    full = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", full)
    full = re.sub(r"^\[Watcher\]\s*[^:]+:\s*", "", full, flags=re.IGNORECASE)
    low_full = full.lower()

    # 1. Explicit Step 4/5 Sidecar Subtitle Suite context
    m_sidecar = re.search(r"\[Step\s*4/5\s*•\s*Sidecar\s+([^\]]+)\]", full, re.IGNORECASE)
    if m_sidecar:
        tag_raw = m_sidecar.group(1).strip()
        tag_low = tag_raw.lower()
        if "batch demux" in tag_low:
            role_short = "Batch"
        elif "subtitles" in tag_low:
            role_short = "Subtitles"
        else:
            role_short = tag_raw.split("(")[0].strip() or "Subtitles"

        if "skipping" in low_full or "skipped" in low_full:
            return "💬 [4/5] Subtitles Off"
        if "reusing" in low_full:
            return f"💬 [4/5] Sidecar {role_short} (Cached)"
        if "demux" in low_full:
            m_demux = re.search(r"(\d{1,3})%\s*demuxed", full, re.IGNORECASE)
            m_spd = re.search(r"@\s*([\d\.]+\s*MB/s)", full, re.IGNORECASE)
            if m_demux:
                d_pct = m_demux.group(1)
                spd = f" • {m_spd.group(1)}" if m_spd else ""
                return f"💬 [4/5] Sidecar {role_short} • Demux {d_pct}%{spd}"
            return f"💬 [4/5] Sidecar {role_short} • Demux"
        if any(k in low_full for k in ("google lens", "tesseract", "unpacking", "ocr")):
            m_sh = re.search(r"Sheet\s*(\d+/\d+)", full, re.IGNORECASE)
            if m_sh:
                return f"💬 [4/5] Sidecar {role_short} • OCR {m_sh.group(1)}"
            return f"💬 [4/5] Sidecar {role_short} • OCR"
        return f"💬 [4/5] Sidecar {role_short}"

    # 2. Explicit Step 4/5 Episode Split context
    m_split = re.search(r"\[Step\s*4/5\s*•\s*Episode Split(?:\s*\((\d+/\d+)\))?\]", full, re.IGNORECASE)
    if m_split:
        seg = f" {m_split.group(1)}" if m_split.group(1) else ""
        return f"✂️ [4/5] Episode Split{seg}"

    # 3. Explicit Step 4/5 Container Staging context
    if "[step 4/5 • staging container]" in low_full or "hardlinking mkv" in low_full:
        return "📦 [4/5] Staging MKV"

    # 4. Explicit Step 2/5 Pre-Match Dialogue Identification context
    if "[step 2/5" in low_full or "id dialogue" in low_full:
        if "demux" in low_full:
            m_demux = re.search(r"(\d{1,3})%\s*demuxed", full, re.IGNORECASE)
            m_spd = re.search(r"@\s*([\d\.]+\s*MB/s)", full, re.IGNORECASE)
            if m_demux:
                d_pct = m_demux.group(1)
                spd = f" • {m_spd.group(1)}" if m_spd else ""
                return f"🔍 [2/5] ID Demux {d_pct}%{spd}"
            return f"🔍 [2/5] ID Demux ({int(pct)}%)"
        if any(k in low_full for k in ("google lens", "tesseract", "unpacking", "ocr")):
            m_sh = re.search(r"Sheet\s*(\d+/\d+)", full, re.IGNORECASE)
            if m_sh:
                return f"🔍 [2/5] ID OCR {m_sh.group(1)}"
            return f"🔍 [2/5] ID OCR ({int(pct)}%)"
        return f"🔍 [2/5] ID Dialogue ({int(pct)}%)"

    # 4.5 Explicit Step 3/5 Tiered AI Escalation context
    m_ai_tier = re.search(r"AI\s+Tier\s+(\d)/([34])", full, re.IGNORECASE)
    if m_ai_tier:
        t_no = m_ai_tier.group(1)
        t_den = m_ai_tier.group(2)
        t_tag = {"1": "Micro", "2": "Deep", "3": "Web", "4": "Forensic"}.get(t_no, "AI")
        t_icon = "🔬" if t_no == "4" else "🤖"
        return f"{t_icon} [3/5] AI Tier {t_no}/{t_den} ({t_tag})"

    # 5. Standard pipeline steps
    msg = re.sub(r"^\[[\d\./]+\]\s*", "", full)
    low = msg.lower()
    if "redundant play-all" in low:
        return "⏭️ [1.5/5] Play-All Held"
    if "fast-matched" in low:
        return "⚡ [1.5/5] Fast-Matched"
    if "probing" in low or "container analysis" in low or "tmdb" in low:
        return f"🔍 [1/5] Probing ({int(pct)}%)"
    if "whisper" in low or "asr" in low or "transcribing" in low:
        return f"🎙️ [2/5] Whisper ASR ({int(pct)}%)"
    if "escalating" in low:
        return "🤖 [3/5] AI Disambiguation"
    if "match resolved" in low:
        return "🎯 [3/5] Match Locked"
    if "matching" in low:
        return f"🎯 [3/5] Matching ({int(pct)}%)"
    if "demuxing" in low or "extracting" in low:
        m_demux = re.search(r"(\d{1,3})%\s*demuxed", msg, re.IGNORECASE)
        m_spd = re.search(r"@\s*([\d\.]+\s*MB/s)", msg, re.IGNORECASE)
        if m_demux:
            d_pct = m_demux.group(1)
            spd = f" • {m_spd.group(1)}" if m_spd else ""
            return f"📀 Demux {d_pct}%{spd}"
        return f"📀 Demuxing ({int(pct)}%)"
    if any(k in low for k in ("google lens", "tesseract", "unpacking", "ocr")):
        m_sh = re.search(r"Sheet\s*(\d+/\d+)", msg, re.IGNORECASE)
        if m_sh:
            return f"🔤 OCR Sheet {m_sh.group(1)}"
        return f"🔤 OCR'ing ({int(pct)}%)"
    if "splitting" in low:
        return f"✂️ [4/5] Splitting ({int(pct)}%)"
    if "staging mkv" in low or "subtitle suite" in low:
        return f"📦 [4/5] Staging ({int(pct)}%)"
    if "finalizing" in low or "[5/5]" in low_full:
        return "✅ [5/5] Finalizing"
    if len(msg) > 28:
        return f"⚙️ {msg[:25]}..."
    return f"⚙️ {msg or 'Working'}"


@dataclass
class QueueEntry:
    """Represents a live item in the Redroom Processing Queue & Staging Table."""

    source_path: Path
    size_gb: float = 0.0
    state: str = "queued"  # queued | processing | staged | promoted | skipped | failed
    stage_text: str = "⏳ Queued"
    pct: float = 0.0
    staged_item: StagedItem | None = None
    error_reason: str = ""
    preview_title: str = ""
    preview_conf_text: str = ""
    preview_verified: bool | None = None
    preview_evidence: str = ""
    live_sub_status: str = ""
    consulting: bool = False
    promoting: bool = False


@dataclass
class ProgressTrack:
    """Isolated execution progress track preventing cross-subsystem race conditions."""

    channel: str  # "pipeline" | "promotion" | "solver"
    active: bool = False
    text: str = "Ready."
    pct: float = 0.0
    batch_label: str = ""
    speed_str: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "active": self.active,
            "text": self.text,
            "pct": self.pct,
            "batch_label": self.batch_label,
            "speed_str": self.speed_str,
            "updated_at": self.updated_at,
        }


class SSEHub:
    """Thread-safe Server-Sent Events pub/sub broker bridging worker threads to asyncio clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        sub = (loop, q)
        with self._lock:
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {"event": event_type, "data": json.dumps(data)}
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            if loop.is_closed():
                self.unsubscribe((loop, q))
                continue

            def _put_safe(target_q: asyncio.Queue = q, item: dict[str, str] = payload) -> None:
                if target_q.full():
                    try:
                        target_q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    target_q.put_nowait(item)
                except asyncio.QueueFull:
                    pass

            try:
                loop.call_soon_threadsafe(_put_safe)
            except RuntimeError:
                self.unsubscribe((loop, q))


class RedroomWebOrchestrator:
    """Central thread-safe state & job coordinator for the Redroom Web Dashboard."""

    def __init__(
        self,
        config: RedroomConfig | None = None,
        defer_initial_scan: bool = False,
    ) -> None:
        self.config: RedroomConfig = config or RedroomConfig.load()
        self._lock = threading.RLock()
        self._promotion_lock = threading.Lock()
        self._promotion_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="RedroomPromo")
        self._promoting_keys: set[str] = set()
        self._promotion_futures: list[Future[Any]] = []
        self.sse = SSEHub()
        self._log_seq = 0
        self._logs: deque[dict[str, Any]] = deque(maxlen=1500)
        self.started_at = time.time()

        # STRICT RULE: Auto Watcher MUST ALWAYS start OFF on every daemon/app launch!
        self._watcher_lock = threading.Lock()
        self.watcher: MediaWatcher | None = None
        self.watcher_active: bool = False
        self.auto_promote: bool = bool(getattr(self.config, "auto_promote_default", False))

        self.scan_running: bool = False
        self.folder_solver_running: bool = False
        self.progress_text: str = "Ready."
        self.progress_pct: float = 0.0
        self.batch_label: str = "Queue: Idle"
        self._progress_tracks: dict[str, ProgressTrack] = {
            "pipeline": ProgressTrack(channel="pipeline", text="Ready.", batch_label="Queue: Idle"),
            "promotion": ProgressTrack(channel="promotion", text="Idle.", batch_label="Transfers: Idle"),
            "solver": ProgressTrack(channel="solver", text="Idle.", batch_label="AI Solver: Idle"),
        }

        self.session_promoted_count: int = 0
        self.session_promoted_bytes: int = 0
        self.session_staged_count: int = 0

        self.pipeline = MediaPipeline(config=self.config, log_callback=self._on_pipeline_log)
        self.integrity_ledger = IntegrityLedger(self.config)
        self.antigravity = AntigravityBridge(self.config, log_callback=self.log)
        self.pipeline.antigravity.log_callback = self.log

        self.staged_items: list[StagedItem] = []
        self.queue_entries: dict[str, QueueEntry] = {}
        self._id_to_key: dict[str, str] = {}
        self._dismissed_session_sources: list[Path] = []
        self._history_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self._unified_library_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self._last_queue_broadcast: float = 0.0
        self._shutdown_callbacks: list[Callable[[], None]] = []
        self._is_shutting_down = threading.Event()
        self._hydration_done_event = threading.Event()
        self._hydration_thread: threading.Thread | None = None
        self.parity = ParityServiceManager(self.config, self.log)

        self.log(f"Redroom Engine v{__version__} initialized (Port :{self.config.web_port} • Auto Watcher: OFF).")
        if defer_initial_scan:
            self.start_async_hydration(include_fast_local_scan=True)
        else:
            # Fast Phase A only (reads local .staged_meta.json without blocking on library_index.refresh)
            self.reload_staged_from_disk(broadcast=False, check_library_index=False)
            self.start_async_hydration(include_fast_local_scan=False)
            self.wait_for_hydration(timeout=0.25)

        self._sweeper_thread = threading.Thread(
            target=self._auto_promote_sweeper_loop,
            name="RedroomAutoPromoteSweeper",
            daemon=True,
        )
        self._sweeper_thread.start()

    def _is_pipeline_busy_for_scheduler(self) -> bool:
        with self._lock:
            active_entries = any(
                e.state == "processing" or e.consulting or e.promoting for e in self.queue_entries.values()
            )
            return bool(self.scan_running or self.folder_solver_running or active_entries)

    def _execute_scheduled_job(self, job: dict[str, Any]) -> None:
        jid = str(job.get("id") or "").strip()
        jname = str(job.get("name") or jid)
        jprio = str(job.get("task_priority") or "below_normal").strip().lower()
        self.log(f"⏱️ [Scheduler] Starting '{jname}' (Task Priority: {jprio})...")
        prev_prio = self.config.set_scoped_priority_override(jprio)
        try:
            if jid == "nightly_scan":
                self.start_scan()
            elif jid == "weekly_scratch_clean":
                self.clean_scratch()
            elif jid == "daily_integrity_audit":
                self.audit_library_integrity()
        except Exception as exc:
            self.log(f"⚠️ [Scheduler] '{jname}' encountered an error: {exc}", level="WARN")
        finally:
            self.config.set_scoped_priority_override(prev_prio)

    def _auto_promote_sweeper_loop(self) -> None:
        """Periodic background sweeper that checks every 30s for verified staged items and due scheduled jobs."""
        while not self._is_shutting_down.wait(timeout=30.0):
            try:
                if (
                    self.auto_promote
                    and not self.scan_running
                    and not self.folder_solver_running
                    and any(self._is_eligible_for_auto_promote(it) for it in list(self.staged_items))
                ):
                    self._promote_verified_if_auto_enabled("Periodic Sweeper")
            except Exception:
                pass
            try:
                due_jobs = self.parity.evaluate_and_pop_due_jobs(pipeline_busy=self._is_pipeline_busy_for_scheduler())
                for job in due_jobs:
                    self._execute_scheduled_job(job)
            except Exception:
                pass

    def start_async_hydration(self, include_fast_local_scan: bool = True) -> None:
        """Spawns background daemon hydration so Uvicorn binds port :5180 immediately without blocking on disk/NAS
        scans.
        """
        if self._hydration_thread is not None and self._hydration_thread.is_alive():
            return
        self._hydration_done_event.clear()
        t = threading.Thread(
            target=self._async_initial_hydration,
            args=(include_fast_local_scan,),
            name="RedroomInitialHydration",
            daemon=True,
        )
        self._hydration_thread = t
        t.start()

    def _async_initial_hydration(self, include_fast_local_scan: bool = True) -> None:
        try:
            if include_fast_local_scan:
                time.sleep(0.05)
                self.reload_staged_from_disk(broadcast=True, check_library_index=False)
            try:
                if (
                    getattr(self.pipeline.library_index, "_loaded", False)
                    or self.pipeline.library_index.cache_path.exists()
                ):
                    self.pipeline.library_index.load_from_cache_or_refresh(root_timeout_seconds=3.0)
                else:
                    self.pipeline.library_index.refresh(root_timeout_seconds=3.0)
                with self._lock:
                    self._unified_library_cache = (0.0, [])
            except Exception:
                pass
            with self._lock:
                snapshot_items = list(self.staged_items)
            if snapshot_items:
                try:
                    self.pipeline.library_index.refresh()
                except Exception:
                    pass
                changed = False
                for it in snapshot_items:
                    try:
                        self.pipeline.library_index.check_staged_item(it)
                    except Exception:
                        continue
                    with self._lock:
                        key = self._entry_key(it.source_path, it.working_uid)
                        ent = self.queue_entries.get(key)
                        if ent is not None and ent.state == "staged":
                            new_badge = self._staged_status_badge(it)
                            if ent.stage_text != new_badge:
                                ent.stage_text = new_badge
                                changed = True
                if changed:
                    self.broadcast_queue(force=True)
            if self.auto_promote:
                self._promote_verified_if_auto_enabled("Initial Hydration")
        except Exception as exc:
            self.log(f"[Warning] Background hydration notice: {exc}")
        finally:
            self._hydration_done_event.set()

    def wait_for_hydration(self, timeout: float = 10.0) -> bool:
        """Blocks until background initial hydration completes (used by tests and diagnostics)."""
        return self._hydration_done_event.wait(timeout=max(0.05, float(timeout)))

    def register_shutdown_callback(self, cb: Callable[[], None]) -> None:
        self._shutdown_callbacks.append(cb)

    def set_tray_notifier(self, fn: Callable[[str, str, bool], None] | None) -> None:
        self.parity.set_tray_notifier(fn)

    def get_tray_status(self) -> dict[str, Any]:
        with self._lock:
            has_failed = any(e.state == "failed" for e in self.queue_entries.values())
            active_n = sum(
                1 for e in self.queue_entries.values() if e.state == "processing" or e.consulting or e.promoting
            )
            busy = bool(self.scan_running or self.folder_solver_running or active_n > 0)
            mode = "error" if (has_failed and not busy) else ("busy" if busy else "idle")
            detail = self.progress_text if busy else ("Attention Needed" if mode == "error" else "Idle")
            return {"busy": busy, "mode": mode, "detail": detail}

    _SPLIT_SEG_UID_RE = re.compile(r"_s([2-9]|\d{2,})$", re.IGNORECASE)

    @staticmethod
    def _queue_key(path: Path) -> str:
        s = str(path)
        return os.path.normcase(os.path.normpath(s))

    @classmethod
    def _entry_key(cls, path: Path, working_uid: str = "") -> str:
        base = cls._queue_key(path)
        uid_clean = str(working_uid or "").strip().lower()
        if uid_clean and cls._SPLIT_SEG_UID_RE.search(uid_clean):
            return f"{base}#{uid_clean}"
        return base

    @classmethod
    def compute_item_id(cls, path: Path) -> str:
        norm = cls._queue_key(path)
        return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]

    @classmethod
    def compute_entry_id(cls, path: Path, working_uid: str = "") -> str:
        norm = cls._entry_key(path, working_uid)
        return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]

    def _classify_log_level(self, text: str) -> str:
        low = text.lower()
        if "❌" in text or "[error]" in low or "error:" in low or "failed" in low:
            return "ERROR"
        if "⚠️" in text or "[warning]" in low or "warning" in low or "review needed" in low:
            return "WARN"
        if "✅" in text or "⚡" in text or "promoted" in low or "verified" in low or "resolved:" in low:
            return "OK"
        return "INFO"

    def log(self, msg: str, level: str | None = None, write_file: bool = True) -> None:
        raw = str(msg or "").rstrip()
        if not raw:
            return
        clean = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*(?:\[[A-Z]+\]\s*)?", "", raw)
        lvl = (level or self._classify_log_level(clean)).upper()
        ts = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._log_seq += 1
            entry = {
                "id": self._log_seq,
                "ts": ts,
                "level": lvl,
                "text": clean,
            }
            self._logs.append(entry)
        if write_file:
            self.config.log_to_file(clean, level="WARNING" if lvl == "WARN" else ("INFO" if lvl == "OK" else lvl))
        self.sse.publish("log", entry)

    def _on_pipeline_log(self, msg: str) -> None:
        # MediaPipeline.log() already wrote `msg` to disk; avoid duplicate log file lines.
        self.log(msg, write_file=False)

    def _build_active_activity_locked(self) -> dict[str, Any]:
        subprocs = self.config.get_active_subprocesses()
        consulting_files = [e.source_path.name for e in self.queue_entries.values() if e.consulting]
        promoting_files = [e.source_path.name for e in self.queue_entries.values() if e.promoting]
        processing_files = [e.source_path.name for e in self.queue_entries.values() if e.state == "processing"]
        busy = bool(
            self.scan_running
            or self.folder_solver_running
            or consulting_files
            or promoting_files
            or processing_files
            or subprocs
        )
        if consulting_files:
            headline = f"AI Consulting ({len(consulting_files)}): {', '.join(consulting_files[:2])}"
        elif self.folder_solver_running:
            headline = self.progress_text or "Holistic Folder AI Solver running..."
        elif promoting_files:
            headline = f"Promoting ({len(promoting_files)}): {', '.join(promoting_files[:2])}"
        elif self.scan_running or processing_files:
            headline = self.progress_text or f"Processing ({len(processing_files)} active)..."
        elif subprocs:
            headline = f"Running {subprocs[0]['exe']} ({subprocs[0]['elapsed_sec']}s)..."
        elif self.watcher_active:
            headline = f"Idle • Auto Watcher Active ({self.config.source_dir})"
        else:
            headline = "Idle • Watcher OFF"
        return {
            "busy": busy,
            "headline": headline,
            "watcher_active": bool(self.watcher_active),
            "subprocesses": subprocs[:4],
            "consulting_files": consulting_files[:4],
            "processing_files": processing_files[:4],
        }

    def _set_track_progress(
        self,
        channel: str,
        text: str,
        pct: float,
        batch_label: str | None = None,
        speed_str: str = "",
        active: bool | None = None,
    ) -> None:
        """Sets progress for an isolated execution track and broadcasts partitioned SSE telemetry."""
        now = time.monotonic()
        with self._lock:
            track = self._progress_tracks.get(channel)
            if track is None:
                track = ProgressTrack(channel=channel)
                self._progress_tracks[channel] = track

            track.text = str(text or "Working...")
            new_pct = max(0.0, min(100.0, round(float(pct or 0.0), 1)))
            # Enforce monotonic non-decreasing progress when processing the same batch / file
            if batch_label is not None and track.batch_label == batch_label:
                track.pct = max(track.pct, new_pct)
            else:
                track.pct = new_pct
            if batch_label is not None:
                track.batch_label = batch_label
            if speed_str:
                track.speed_str = speed_str
            is_pipeline_active = self.scan_running or any(
                ent.state == "processing" for ent in self.queue_entries.values()
            )
            if active is not None:
                track.active = active
            else:
                track.active = bool(track.pct > 0.0 and track.pct < 100.0) or (
                    channel == "pipeline" and (is_pipeline_active or self.folder_solver_running)
                )
            track.updated_at = now

            # Sync primary legacy properties from pipeline track (or solver if active, never clobbered by promotion)
            pipe_track = self._progress_tracks.get("pipeline")
            solver_track = self._progress_tracks.get("solver")
            if pipe_track and (self.scan_running or pipe_track.active):
                self.progress_text = pipe_track.text
                self.progress_pct = pipe_track.pct
                if pipe_track.batch_label:
                    self.batch_label = pipe_track.batch_label
            elif solver_track and solver_track.active:
                self.progress_text = solver_track.text
                self.progress_pct = solver_track.pct
                if solver_track.batch_label:
                    self.batch_label = solver_track.batch_label
            elif channel == "pipeline":
                self.progress_text = track.text
                self.progress_pct = track.pct
                if track.batch_label:
                    self.batch_label = track.batch_label

            payload = {
                "channel": channel,
                "tracks": {k: v.to_dict() for k, v in self._progress_tracks.items()},
                "text": self.progress_text,
                "pct": self.progress_pct,
                "batch_label": self.batch_label,
                "scan_running": self.scan_running,
                "folder_solver_running": self.folder_solver_running,
                "watcher_active": self.watcher_active,
                "active_activity": self._build_active_activity_locked(),
            }
        self.sse.publish("progress", payload)

    def _set_progress(self, text: str, pct: float, batch_label: str | None = None) -> None:
        """Sets progress on the primary pipeline track."""
        self._set_track_progress("pipeline", text, pct, batch_label=batch_label)

    def _ingest_live_telemetry(self, entry: QueueEntry, raw_msg: str) -> None:
        text = str(raw_msg or "").strip()
        if not text:
            return

        m_fast = re.search(r"Fast-Matched[^:]*:\s*(.+?)\s*\[(\d{1,3})%\]", text, re.IGNORECASE)
        if m_fast:
            entry.preview_title = m_fast.group(1).strip()
            pct_val = int(m_fast.group(2))
            is_ver = (pct_val / 100.0) >= self.config.confidence_threshold
            entry.preview_verified = is_ver
            entry.preview_conf_text = f"⚡ {pct_val}% ({'Verified' if is_ver else 'Review'})"
            entry.preview_evidence = "Fast-Path (Name + Runtime)"
            return

        m_res = re.search(
            r"\[3/5\]\s*Match resolved:\s*(.+?)\s*\[(\d{1,3})%\s*(Verified|Review)(?:\s*•\s*([^\]]+))?\]",
            text,
            re.IGNORECASE,
        )
        if m_res:
            entry.preview_title = m_res.group(1).strip()
            pct_val = int(m_res.group(2))
            is_ver = m_res.group(3).strip().lower() == "verified"
            method_note = (m_res.group(4) or "").strip()
            icon = "⚡ " if "fast-path" in method_note.lower() else ""
            entry.preview_verified = is_ver
            entry.preview_conf_text = f"{icon}{pct_val}% ({'Verified' if is_ver else 'Review'})"
            if method_note:
                entry.preview_evidence = method_note
            return

        m_sidecar = re.search(r"\[Step\s*4/5\s*•\s*Sidecar\s+([^\]]+)\]", text, re.IGNORECASE)
        if m_sidecar:
            tag = m_sidecar.group(1).strip()
            tag_low = tag.lower()
            if "batch demux" in tag_low:
                m_cnt = re.search(r"(\d+\s*tracks)", tag, re.IGNORECASE)
                entry.live_sub_status = f"Batch Demux ({m_cnt.group(1)})" if m_cnt else "Batch Demuxing..."
            elif "subtitles" in tag_low:
                if "skipping" in text.lower() or "off" in text.lower():
                    entry.live_sub_status = "Skipped (Off)"
                else:
                    entry.live_sub_status = "Preparing Suite..."
            else:
                entry.live_sub_status = f"Sidecar: {tag}"
            return

        if text.startswith("❌ Failed:"):
            entry.error_reason = text.split(":", 1)[1].strip()

    def reload_staged_from_disk(self, broadcast: bool = True, check_library_index: bool = True) -> int:
        """Restores staged items from `.staged_meta.json` manifests inside `config.staging_dir`."""
        loaded = self.pipeline.load_staged_items(
            self.config.staging_dir,
            check_library_index=check_library_index,
        )
        with self._lock:
            self.staged_items = [it for it in loaded if it.staged_dir.exists()]
            active_keys = set()
            for it in self.staged_items:
                key = self._entry_key(it.source_path, it.working_uid)
                active_keys.add(key)
                item_id = self.compute_entry_id(it.source_path, it.working_uid)
                self._id_to_key[item_id] = key
                sz = 0.0
                if it.staged_mkv.exists() and (it.is_split_child or it.additional_source_paths):
                    try:
                        sz = round(it.staged_mkv.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0
                elif it.source_path.exists():
                    try:
                        sz = round(it.source_path.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0
                elif it.staged_mkv.exists():
                    try:
                        sz = round(it.staged_mkv.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0

                stage_lbl = self._staged_status_badge(it)
                existing = self.queue_entries.get(key)
                if existing is None or existing.state != "processing":
                    self.queue_entries[key] = QueueEntry(
                        source_path=it.source_path,
                        size_gb=sz,
                        state="staged",
                        stage_text=stage_lbl,
                        pct=100.0,
                        staged_item=it,
                    )

            for key in list(self.queue_entries.keys()):
                ent = self.queue_entries[key]
                if ent.state == "staged" and key not in active_keys:
                    del self.queue_entries[key]

            self._refresh_batch_summary_locked()

        if broadcast:
            self.broadcast_queue(force=True)
        return len(self.staged_items)

    @staticmethod
    def _staged_status_badge(item: StagedItem) -> str:
        col_type = str(getattr(item, "collision_type", "none") or "none").strip().lower()
        resolution = str(getattr(item, "conflict_resolution", "") or "").strip().lower()
        if col_type == "same_edition" and resolution not in ("replace", "keep_both"):
            return "⏸️ Same-Edition Master Exists"
        if col_type == "cross_edition" and resolution not in ("replace", "keep_both"):
            eds = ", ".join(getattr(item, "existing_editions", None) or ["Existing"])
            return f"⏸️ Cross-Edition Master Exists ({eds})"

        res = item.match_result
        method_low = (res.method or "").lower()
        if res.is_verified:
            if resolution == "replace":
                return "✅ Staged (Ready to Replace)"
            if resolution == "keep_both":
                return "✅ Staged (Keep Both)"
            if "fast-path" in method_low:
                return "⚡ Fast-Staged"
            if "manual override" in method_low:
                return "🎯 Manual Match"
            return "✅ Staged (Verified)"
        if "play-all" in method_low:
            return "⏭️ Play-All Held"
        return "⚠️ Review Needed"

    @staticmethod
    def _is_eligible_for_auto_promote(item: StagedItem) -> bool:
        if not item.match_result.is_verified:
            return False
        col_type = str(getattr(item, "collision_type", "none") or "none").strip().lower()
        if col_type in ("same_edition", "cross_edition"):
            resolution = str(getattr(item, "conflict_resolution", "") or "").strip().lower()
            return resolution in ("replace", "keep_both")
        return True

    def _refresh_batch_summary_locked(self) -> None:
        queued_n = sum(1 for e in self.queue_entries.values() if e.state == "queued")
        active_n = sum(1 for e in self.queue_entries.values() if e.state == "processing")
        staged_n = sum(1 for e in self.queue_entries.values() if e.state == "staged")
        skip_n = sum(1 for e in self.queue_entries.values() if e.state in ("skipped", "failed"))
        parts = []
        if active_n:
            parts.append(f"Active: {active_n}")
        if queued_n:
            parts.append(f"Queued: {queued_n}")
        parts.append(f"Staged: {staged_n}")
        if skip_n:
            parts.append(f"Alerts: {skip_n}")
        self.batch_label = " • ".join(parts) if parts else "Queue: Idle"

    @staticmethod
    def _compact_candidate(cand: Any) -> dict[str, Any]:
        """Strips bulky TMDB crew/guest_stars arrays from serialized queue candidates."""
        if not isinstance(cand, dict):
            return {}
        keep_keys = (
            "id",
            "tmdb_id",
            "tvdb_id",
            "title",
            "name",
            "episode_title",
            "show_title",
            "year",
            "show_year",
            "release_date",
            "first_air_date",
            "season_number",
            "episode_number",
            "runtime",
            "expected_min",
            "is_movie",
            "media_type",
            "score",
            "composite",
            "ai_recommended",
            "reasoning",
        )
        out: dict[str, Any] = {k: cand[k] for k in keep_keys if k in cand}
        overview = str(cand.get("overview") or cand.get("synopsis_sample") or "").strip()
        if overview:
            out["overview"] = overview[:360]
        return out

    def _serialize_entry(self, entry: QueueEntry) -> dict[str, Any]:
        it = entry.staged_item
        w_uid = (it.working_uid if it is not None else "") or ""
        item_id = self.compute_entry_id(entry.source_path, w_uid)
        self._id_to_key[item_id] = self._entry_key(entry.source_path, w_uid)
        sub_mode_raw = str(getattr(self.config, "subtitle_mode", "full") or "full").strip().lower()
        default_sub_txt = "Skipped (Off)" if sub_mode_raw == "off" else f"Pending ({sub_mode_raw.capitalize()})"

        if it is not None and entry.state == "staged":
            res = it.match_result
            bd = res.confidence_breakdown
            subs_badge = format_subtitle_suite_badge(it.subtitles_generated)
            if subs_badge == "None" and sub_mode_raw == "off":
                subs_badge = "Skipped (Off)"
            is_playall = "play-all" in (res.method or "").lower()
            is_redundant_playall = bool(
                is_playall and self.pipeline.has_individual_disc_episode_siblings(entry.source_path)
            )
            return {
                "id": item_id,
                "state": entry.state,
                "source_name": entry.source_path.name,
                "source_path": str(entry.source_path),
                "source_exists": entry.source_path.exists(),
                "additional_sources": [p.name for p in (it.additional_source_paths or [])],
                "is_split_child": bool(it.is_split_child),
                "display_title": it.staged_mkv.name,
                "canonical_stem": it.canonical_stem,
                "target_filename": f"{it.canonical_stem}.mkv" if it.canonical_stem else "",
                "canonical_folder_path": it.canonical_folder_path,
                "staged_dir": str(it.staged_dir),
                "staged_mkv": str(it.staged_mkv),
                "working_uid": it.working_uid,
                "size_gb": entry.size_gb,
                "runtime_seconds": round(float(it.runtime_seconds or 0.0), 1),
                "runtime_min": round(float(it.runtime_seconds or 0.0) / 60.0, 1),
                "stage_text": self._staged_status_badge(it),
                "pct": 100.0,
                "consulting": entry.consulting,
                "promoting": entry.promoting,
                "is_verified": bool(res.is_verified),
                "is_movie": bool(res.is_movie),
                "is_dual_staged": bool(it.is_dual_staged),
                "is_playall": is_playall,
                "is_redundant_playall": is_redundant_playall,
                "secondary_count": len(it.secondary_staged_dirs or []),
                "confidence": round(float(res.confidence or 0.0), 4),
                "confidence_pct": round(float(res.confidence or 0.0) * 100),
                "title": res.title,
                "year": res.year,
                "season_num": res.season_num,
                "episode_num": res.episode_num,
                "episode_end_num": res.episode_end_num,
                "part_num": res.part_num,
                "extra_category": res.extra_category,
                "episode_title": res.episode_title,
                "tmdb_id": res.tmdb_id,
                "tvdb_id": res.tvdb_id,
                "edition_tag": res.edition_tag,
                "source_type": res.source_type,
                "method": res.method,
                "collision_type": getattr(it, "collision_type", "none") or "none",
                "existing_masters": list(getattr(it, "existing_masters", []) or []),
                "existing_editions": list(getattr(it, "existing_editions", []) or []),
                "conflict_resolution": getattr(it, "conflict_resolution", "") or "",
                "evidence_summary": bd.summary_str() if bd else "",
                "confidence_breakdown": bd.to_dict() if bd else None,
                "subtitles_badge": subs_badge,
                "subtitles_generated": list(it.subtitles_generated or []),
                "subtitles_failed": list(it.subtitles_failed or []),
                "asr_fallback_used": bool(it.asr_fallback_used),
                "dialogue_samples": dict(it.dialogue_samples or {}),
                "candidates_ranked": [self._compact_candidate(c) for c in (res.candidates_ranked or [])[:12]],
                "error_reason": entry.error_reason,
            }

        disp_title = (
            entry.preview_title if (entry.state == "processing" and entry.preview_title) else entry.source_path.name
        )
        sub_txt = entry.live_sub_status if (entry.state == "processing" and entry.live_sub_status) else default_sub_txt
        return {
            "id": item_id,
            "state": entry.state,
            "source_name": entry.source_path.name,
            "source_path": str(entry.source_path),
            "source_exists": entry.source_path.exists(),
            "additional_sources": [],
            "is_split_child": False,
            "display_title": disp_title,
            "canonical_stem": "",
            "target_filename": "",
            "canonical_folder_path": "",
            "staged_dir": "",
            "staged_mkv": "",
            "working_uid": "",
            "size_gb": entry.size_gb,
            "runtime_seconds": 0.0,
            "runtime_min": 0.0,
            "stage_text": entry.stage_text,
            "pct": round(float(entry.pct or 0.0), 1),
            "consulting": entry.consulting,
            "promoting": entry.promoting,
            "is_verified": bool(entry.preview_verified),
            "is_movie": False,
            "is_dual_staged": False,
            "is_playall": False,
            "is_redundant_playall": False,
            "episode_end_num": None,
            "part_num": None,
            "extra_category": None,
            "secondary_count": 0,
            "confidence": 0.0,
            "confidence_pct": 0,
            "confidence_preview": entry.preview_conf_text,
            "collision_type": "none",
            "existing_masters": [],
            "existing_editions": [],
            "conflict_resolution": "",
            "evidence_summary": entry.preview_evidence,
            "confidence_breakdown": None,
            "subtitles_badge": sub_txt,
            "subtitles_generated": [],
            "subtitles_failed": [],
            "asr_fallback_used": False,
            "dialogue_samples": {},
            "candidates_ranked": [],
            "error_reason": entry.error_reason,
        }

    def serialize_queue(self) -> dict[str, Any]:
        with self._lock:
            self.staged_items = [it for it in self.staged_items if it.staged_dir.exists()]
            for key in list(self.queue_entries.keys()):
                ent = self.queue_entries[key]
                if ent.state == "staged" and (ent.staged_item is None or not ent.staged_item.staged_dir.exists()):
                    del self.queue_entries[key]

            state_order = {"processing": 0, "staged": 1, "queued": 2, "failed": 3, "skipped": 4}
            prio_set = set(self.parity.priority_queue_ids)
            ordered = sorted(
                self.queue_entries.values(),
                key=lambda e: (
                    state_order.get(e.state, 9),
                    0
                    if self.compute_entry_id(e.source_path, e.staged_item.working_uid if e.staged_item else "")
                    in prio_set
                    else 1,
                    0 if (e.staged_item and not e.staged_item.match_result.is_verified) else 1,
                    e.source_path.name.lower(),
                    (e.staged_item.working_uid.lower() if e.staged_item and e.staged_item.working_uid else ""),
                ),
            )
            rows = [self._serialize_entry(e) for e in ordered]
            verified_n = sum(1 for it in self.staged_items if it.match_result.is_verified)
            review_n = sum(1 for it in self.staged_items if not it.match_result.is_verified)
            collisions_n = sum(
                1
                for it in self.staged_items
                if getattr(it, "collision_type", "none") in ("same_edition", "cross_edition")
                and getattr(it, "conflict_resolution", "") not in ("replace", "keep_both")
            )
            active_n = sum(1 for e in self.queue_entries.values() if e.state == "processing")
            queued_n = sum(1 for e in self.queue_entries.values() if e.state == "queued")
            self._refresh_batch_summary_locked()

            return {
                "items": rows,
                "counts": {
                    "total": len(rows),
                    "staged": len(self.staged_items),
                    "verified": verified_n,
                    "review_needed": review_n,
                    "collisions": collisions_n,
                    "active": active_n,
                    "queued": queued_n,
                    "session_promoted": self.session_promoted_count,
                    "session_promoted_gb": round(self.session_promoted_bytes / (1024**3), 2),
                },
                "batch_label": self.batch_label,
                "scan_running": self.scan_running,
                "folder_solver_running": self.folder_solver_running,
                "watcher_active": self.watcher_active,
                "auto_promote": self.auto_promote,
                "subprocesses_suspended": self.parity.subprocesses_suspended,
                "dry_run_mode": self.parity.dry_run_mode,
                "progress_text": self.progress_text,
                "progress_pct": self.progress_pct,
                "active_activity": self._build_active_activity_locked(),
                "tracks": {k: v.to_dict() for k, v in self._progress_tracks.items()},
            }

    def broadcast_queue(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_queue_broadcast) < 0.18:
            return
        self._last_queue_broadcast = now
        self.sse.publish("queue_update", self.serialize_queue())

    def serialize_config(self) -> dict[str, Any]:
        from redroom.core.settings_v2 import serialize_v030_config_fields
        from redroom.web.auth import build_secret_status_payload

        c = self.config
        ai_rt = self.antigravity.get_runtime_status()
        secret_meta = build_secret_status_payload(c, ai_rt)
        return {
            "source_dir": str(c.source_dir),
            "processed_dir": str(c.processed_dir),
            "media_libraries": [str(p) for p in c.get_effective_media_libraries()],
            "configured_media_libraries": [str(p) for p in (c.media_libraries or [])],
            "staging_dir": str(c.staging_dir),
            "scratch_dir": str(c.scratch_dir),
            "cache_dir": str(c.cache_dir),
            "log_dir": str(c.log_dir),
            "confidence_threshold": round(float(c.confidence_threshold), 4),
            "confidence_threshold_pct": round(float(c.confidence_threshold) * 100),
            "subtitle_mode": c.subtitle_mode,
            "process_priority_name": c.process_priority_name,
            "ai_escalation_mode": c.ai_escalation_mode,
            "enable_tier4_auto": bool(getattr(c, "enable_tier4_auto", False)),
            "deep_scan": bool(c.deep_scan),
            "enable_asr_fallback": bool(c.enable_asr_fallback),
            "enable_auto_split": bool(c.enable_auto_split),
            "multipart_handling_mode": str(getattr(c, "multipart_handling_mode", "merge") or "merge"),
            "multipartHandlingMode": str(getattr(c, "multipart_handling_mode", "merge") or "merge"),
            "auto_stitch_parts": bool(getattr(c, "auto_stitch_parts", True)),
            "autoStitchParts": bool(getattr(c, "auto_stitch_parts", True)),
            "subtitle_delivery_mode": str(getattr(c, "subtitle_delivery_mode", "both") or "both"),
            "subtitleDeliveryMode": str(getattr(c, "subtitle_delivery_mode", "both") or "both"),
            "inject_srt_into_mkv": bool(getattr(c, "inject_srt_into_mkv", True)),
            "injectSrtIntoMkv": bool(getattr(c, "inject_srt_into_mkv", True)),
            "tv_episode_ordering_source": str(getattr(c, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
            "tvEpisodeOrderingSource": str(getattr(c, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired"),
            **serialize_v030_config_fields(c),
            "keep_source_on_promote": bool(c.keep_source_on_promote),
            "verify_promotions": bool(getattr(c, "verify_promotions", True)),
            "write_hash_sidecars_on_promote": bool(getattr(c, "write_hash_sidecars_on_promote", True)),
            "auto_align_with_sister_apps": bool(getattr(c, "auto_align_with_sister_apps", False)),
            "auto_promote_default": bool(self.auto_promote),
            "stall_timeout_seconds": float(c.stall_timeout_seconds),
            "file_stability_seconds": int(c.file_stability_seconds),
            "movie_runtime_tolerance_pct": round(float(c.movie_runtime_tolerance_pct), 3),
            "tv_runtime_tolerance_pct": round(float(c.tv_runtime_tolerance_pct), 3),
            "ui_density": getattr(c, "ui_density", "compact") or "compact",
            "web_port": int(getattr(c, "web_port", 5180) or 5180),
            "trust_localhost": bool(getattr(c, "trust_localhost", True)),
            "trust_tailscale_headers": bool(getattr(c, "trust_tailscale_headers", True)),
            **secret_meta,
            "antigravity_cli_path": str(getattr(c, "antigravity_cli_path", "") or ""),
            "ai_local_openai_url": str(getattr(c, "ai_local_openai_url", "") or ""),
            "ai_local_model_name": str(getattr(c, "ai_local_model_name", "gemma3") or "gemma3"),
            "ai_litert_model_path": str(getattr(c, "ai_litert_model_path", "") or ""),
            "forensic_tool_paths": dict(getattr(c, "forensic_tool_paths", {}) or {}),
            "forensic_tools": c.get_forensic_tool_registry(),
            "ai_runtime": ai_rt,
            "notifications": self.parity.get_notification_settings(),
            "scheduler": self.parity.get_scheduler_status(),
            "dry_run_mode": self.parity.dry_run_mode,
        }

    def get_snapshot(self, include_logs: bool = True, max_logs: int | None = None) -> dict[str, Any]:
        q_data = self.serialize_queue()
        with self._lock:
            if include_logs:
                logs_list = list(self._logs)
                if max_logs is not None and max_logs > 0 and len(logs_list) > max_logs:
                    logs_list = logs_list[-max_logs:]
            else:
                logs_list = []
        return {
            "version": __version__,
            "uptime_seconds": int(time.time() - self.started_at),
            "config": self.serialize_config(),
            "queue": q_data,
            "logs": logs_list,
        }

    def update_config(self, patch_data: dict[str, Any]) -> dict[str, Any]:
        source_changed = False
        libraries_changed = False
        prev_auto_promote = bool(self.auto_promote)
        with self._lock:
            if "source_dir" in patch_data and str(patch_data["source_dir"]).strip():
                new_src = Path(str(patch_data["source_dir"]).strip())
                try:
                    changed_src = self._queue_key(new_src.resolve()) != self._queue_key(
                        self.config.source_dir.resolve()
                    )
                except OSError:
                    changed_src = self._queue_key(new_src) != self._queue_key(self.config.source_dir)
                if changed_src:
                    self.config.source_dir = new_src
                    self.config.staging_dir = new_src / ".staging"
                    source_changed = True
            if "processed_dir" in patch_data and str(patch_data["processed_dir"]).strip():
                self.config.processed_dir = Path(str(patch_data["processed_dir"]).strip())
                self._history_cache = (0.0, [])
                libraries_changed = True
            if "media_libraries" in patch_data and patch_data["media_libraries"] is not None:
                raw_libs = patch_data["media_libraries"]
                if isinstance(raw_libs, str):
                    lib_list = [p.strip() for p in re.split(r"[\r\n;]+", raw_libs) if p.strip()]
                elif isinstance(raw_libs, (list, tuple)):
                    lib_list = [str(p).strip() for p in raw_libs if str(p).strip()]
                else:
                    lib_list = []
                self.config.set_media_libraries(lib_list, persist=False)
                self._history_cache = (0.0, [])
                libraries_changed = True
            if "scratch_dir" in patch_data and str(patch_data["scratch_dir"]).strip():
                self.config.set_scratch_dir(Path(str(patch_data["scratch_dir"]).strip()), persist=False)
            if "confidence_threshold" in patch_data and patch_data["confidence_threshold"] is not None:
                self.config.set_confidence_threshold(float(patch_data["confidence_threshold"]), persist=False)
            if patch_data.get("subtitle_mode"):
                self.config.set_subtitle_mode(str(patch_data["subtitle_mode"]), persist=False)
            if patch_data.get("process_priority_name"):
                self.config.set_process_priority(str(patch_data["process_priority_name"]), persist=False)
            if patch_data.get("ai_escalation_mode"):
                self.config.set_ai_escalation_mode(str(patch_data["ai_escalation_mode"]), persist=False)
            if "auto_stitch_parts" in patch_data and patch_data["auto_stitch_parts"] is not None:
                self.config.auto_stitch_parts = bool(patch_data["auto_stitch_parts"])
            elif "autoStitchParts" in patch_data and patch_data["autoStitchParts"] is not None:
                self.config.auto_stitch_parts = bool(patch_data["autoStitchParts"])
            if patch_data.get("multipart_handling_mode"):
                self.config.set_multipart_handling_mode(str(patch_data["multipart_handling_mode"]), persist=False)
            elif patch_data.get("multipartHandlingMode"):
                self.config.set_multipart_handling_mode(str(patch_data["multipartHandlingMode"]), persist=False)
            if "inject_srt_into_mkv" in patch_data and patch_data["inject_srt_into_mkv"] is not None:
                self.config.inject_srt_into_mkv = bool(patch_data["inject_srt_into_mkv"])
            elif "injectSrtIntoMkv" in patch_data and patch_data["injectSrtIntoMkv"] is not None:
                self.config.inject_srt_into_mkv = bool(patch_data["injectSrtIntoMkv"])
            if patch_data.get("subtitle_delivery_mode"):
                self.config.set_subtitle_delivery_mode(str(patch_data["subtitle_delivery_mode"]), persist=False)
            elif patch_data.get("subtitleDeliveryMode"):
                self.config.set_subtitle_delivery_mode(str(patch_data["subtitleDeliveryMode"]), persist=False)
            if patch_data.get("tv_episode_ordering_source"):
                self.config.set_tv_episode_ordering_source(str(patch_data["tv_episode_ordering_source"]), persist=False)
            elif patch_data.get("tvEpisodeOrderingSource"):
                self.config.set_tv_episode_ordering_source(str(patch_data["tvEpisodeOrderingSource"]), persist=False)
            from redroom.core.settings_v2 import apply_v030_config_patch

            apply_v030_config_patch(self.config, patch_data)
            for bool_field in (
                "enable_tier4_auto",
                "deep_scan",
                "enable_asr_fallback",
                "enable_auto_split",
                "keep_source_on_promote",
                "verify_promotions",
                "write_hash_sidecars_on_promote",
                "auto_align_with_sister_apps",
                "trust_localhost",
                "trust_tailscale_headers",
            ):
                if bool_field in patch_data:
                    setattr(self.config, bool_field, bool(patch_data[bool_field]))
            if "auto_promote" in patch_data:
                self.auto_promote = bool(patch_data["auto_promote"])
                self.config.auto_promote_default = self.auto_promote
                if self.watcher is not None:
                    self.watcher.handler.auto_promote = self.auto_promote
            if "auto_promote_default" in patch_data:
                self.auto_promote = bool(patch_data["auto_promote_default"])
                self.config.auto_promote_default = self.auto_promote
                if self.watcher is not None:
                    self.watcher.handler.auto_promote = self.auto_promote
            if "stall_timeout_seconds" in patch_data and patch_data["stall_timeout_seconds"] is not None:
                self.config.stall_timeout_seconds = max(10.0, float(patch_data["stall_timeout_seconds"]))
            if "file_stability_seconds" in patch_data and patch_data["file_stability_seconds"] is not None:
                self.config.file_stability_seconds = max(5, int(patch_data["file_stability_seconds"]))
            if "movie_runtime_tolerance_pct" in patch_data and patch_data["movie_runtime_tolerance_pct"] is not None:
                val = float(patch_data["movie_runtime_tolerance_pct"])
                if val > 1.0:
                    val /= 100.0
                self.config.movie_runtime_tolerance_pct = max(0.02, min(0.50, val))
            if "tv_runtime_tolerance_pct" in patch_data and patch_data["tv_runtime_tolerance_pct"] is not None:
                val = float(patch_data["tv_runtime_tolerance_pct"])
                if val > 1.0:
                    val /= 100.0
                self.config.tv_runtime_tolerance_pct = max(0.02, min(0.50, val))
            if patch_data.get("ui_density"):
                d_val = str(patch_data["ui_density"]).strip().lower()
                if d_val in ("compact", "comfortable", "touch"):
                    self.config.ui_density = d_val
            tmdb_in = patch_data.get("tmdb_api_key") or patch_data.get("tmdbApiKey")
            if tmdb_in and str(tmdb_in).strip():
                self.config.tmdb_api_key = str(tmdb_in).strip()
                self.pipeline.tmdb.api_key = self.config.tmdb_api_key
            osub_in = (
                patch_data.get("open_subtitles_api_key")
                if "open_subtitles_api_key" in patch_data
                else patch_data.get("openSubtitlesApiKey")
            )
            if osub_in is not None and str(osub_in).strip():
                self.config.open_subtitles_api_key = str(osub_in).strip()
            if patch_data.get("clear_gemini_api_key") or patch_data.get("clearGeminiApiKey"):
                self.config.clear_gemini_api_key(persist=False)
            elif "gemini_api_key" in patch_data or "geminiApiKey" in patch_data:
                gem_in = (
                    patch_data.get("gemini_api_key")
                    if "gemini_api_key" in patch_data
                    else patch_data.get("geminiApiKey")
                )
                if gem_in is not None and str(gem_in).strip():
                    self.config.gemini_api_key = str(gem_in).strip()
            if "antigravity_cli_path" in patch_data and patch_data["antigravity_cli_path"] is not None:
                self.config.antigravity_cli_path = str(patch_data["antigravity_cli_path"]).strip()
            if "ai_local_openai_url" in patch_data and patch_data["ai_local_openai_url"] is not None:
                self.config.ai_local_openai_url = str(patch_data["ai_local_openai_url"]).strip()
            if "ai_local_model_name" in patch_data and patch_data["ai_local_model_name"] is not None:
                self.config.ai_local_model_name = str(patch_data["ai_local_model_name"]).strip() or "gemma3"
            if "ai_litert_model_path" in patch_data and patch_data["ai_litert_model_path"] is not None:
                self.config.ai_litert_model_path = str(patch_data["ai_litert_model_path"]).strip()
            if "forensic_tool_paths" in patch_data or "remove_forensic_tools" in patch_data:
                raw_updates = patch_data.get("forensic_tool_paths")
                updates_dict = dict(raw_updates) if isinstance(raw_updates, dict) else None
                raw_removes = patch_data.get("remove_forensic_tools")
                removes_list = [str(x) for x in raw_removes] if isinstance(raw_removes, (list, tuple)) else None
                self.config.set_forensic_tool_paths(
                    updates=updates_dict,
                    remove_ids=removes_list,
                    persist=False,
                )

            self.config.save()
            try:
                from redroom.core.coexistence import sync_coexistence_manifest

                sync_coexistence_manifest(self.config)
            except Exception:
                pass
            self.antigravity.antigravity_bin = self.antigravity.discover_agy_cli_binary(self.config)
            self.pipeline.antigravity.antigravity_bin = self.antigravity.antigravity_bin

        if libraries_changed:
            try:
                self.pipeline.library_index.refresh(force=True)
                with self._lock:
                    self._unified_library_cache = (0.0, [])
                for it in list(self.staged_items):
                    self.pipeline.library_index.check_staged_item(it)
                    key = self._entry_key(it.source_path, it.working_uid)
                    ent = self.queue_entries.get(key)
                    if ent is not None and ent.state == "staged":
                        ent.stage_text = self._staged_status_badge(it)
            except Exception:
                pass

        if source_changed:
            self.reload_staged_from_disk(broadcast=True)
            if self.watcher_active:
                self.set_watcher(False)
                self.set_watcher(True)

        if "notifications" in patch_data and isinstance(patch_data["notifications"], dict):
            self.parity.update_notification_settings(patch_data["notifications"])

        if self.auto_promote:
            reason_lbl = "Auto-Promote Toggled ON" if not prev_auto_promote else "Config Active"
            self._promote_verified_if_auto_enabled(reason_lbl)

        cfg_out = self.serialize_config()
        try:
            self.parity.record_config_snapshot(
                cfg_out, reason=str(patch_data.get("_snapshot_reason") or "Settings Updated")
            )
        except Exception:
            pass
        self.sse.publish("config_updated", cfg_out)
        self.broadcast_queue(force=True)
        return cfg_out

    def _update_entry_status(
        self,
        source_path: Path,
        state: str,
        stage_text: str,
        pct: float = 0.0,
        staged_item: StagedItem | None = None,
        raw_msg: str = "",
        force_broadcast: bool = False,
        working_uid: str = "",
    ) -> None:
        eff_uid = str(working_uid or (staged_item.working_uid if staged_item is not None else "") or "").strip()
        key = self._entry_key(source_path, eff_uid)
        with self._lock:
            entry = self.queue_entries.get(key)
            if entry is None:
                sz = 0.0
                if (
                    staged_item is not None
                    and staged_item.staged_mkv.exists()
                    and (staged_item.is_split_child or staged_item.additional_source_paths)
                ):
                    try:
                        sz = round(staged_item.staged_mkv.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0
                elif source_path.exists():
                    try:
                        sz = round(source_path.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0
                elif staged_item is not None and staged_item.staged_mkv.exists():
                    try:
                        sz = round(staged_item.staged_mkv.stat().st_size / (1024**3), 2)
                    except OSError:
                        sz = 0.0
                entry = QueueEntry(source_path=source_path, size_gb=sz)
                self.queue_entries[key] = entry
                self._id_to_key[self.compute_entry_id(source_path, eff_uid)] = key

            has_existing_staged = entry.staged_item is not None and entry.staged_item.staged_dir.exists()
            if state == "queued" and entry.state == "staged" and has_existing_staged:
                # Never overwrite or hide an already-finished staged item when Auto Watcher scans the directory!
                return

            if state == "cancelled":
                if has_existing_staged:
                    state = "staged"
                    stage_text = self._staged_status_badge(entry.staged_item)
                    pct = 100.0
                    entry.live_sub_status = ""
                else:
                    state = "queued"
                    stage_text = "⏹ Stopped"
                    pct = 0.0
                    entry.live_sub_status = ""

            if raw_msg:
                self._ingest_live_telemetry(entry, raw_msg)
            elif stage_text.startswith("❌ Failed:"):
                self._ingest_live_telemetry(entry, stage_text)
                stage_text = "❌ Failed"

            prev_state = entry.state
            entry.state = state
            entry.stage_text = stage_text
            entry.pct = pct
            if staged_item is not None:
                entry.staged_item = staged_item
                if staged_item.staged_mkv.exists() and (
                    staged_item.is_split_child or staged_item.additional_source_paths
                ):
                    try:
                        entry.size_gb = round(staged_item.staged_mkv.stat().st_size / (1024**3), 2)
                    except OSError:
                        pass
                elif entry.size_gb <= 0:
                    for cand_p in (staged_item.staged_mkv, source_path):
                        if cand_p and cand_p.exists():
                            try:
                                st_sz = cand_p.stat().st_size
                                if st_sz > 0:
                                    entry.size_gb = round(st_sz / (1024**3), 2)
                                    break
                            except OSError:
                                pass
                self._id_to_key[self.compute_entry_id(source_path, eff_uid)] = key
                if not any(self._entry_key(it.source_path, it.working_uid) == key for it in self.staged_items):
                    self.staged_items.append(staged_item)
                else:
                    self.staged_items = [
                        staged_item if self._entry_key(it.source_path, it.working_uid) == key else it
                        for it in self.staged_items
                    ]
            elif entry.size_gb <= 0 and source_path.exists():
                try:
                    entry.size_gb = round(source_path.stat().st_size / (1024**3), 2)
                except OSError:
                    pass

        self.broadcast_queue(force=force_broadcast or (state != prev_state) or state in ("staged", "failed", "skipped"))

    def start_scan(self) -> dict[str, Any]:
        """Launches a full Scan & Stage batch run in a background worker thread."""
        with self._lock:
            if self.scan_running:
                return {"ok": False, "error": "A scan is already running."}
            self.scan_running = True
            self.config.reset_abort_flag()
            self.pipeline.cancel_requested = False

        def _scan_worker() -> None:
            try:
                src_path = self.config.source_dir
                dst_root = self.config.processed_dir
                self.log(f"[Scan & Stage] Scanning {src_path} (Scratch: {self.config.scratch_dir})...")
                self._set_progress("Sweeping stale scratch files...", 2.0, "Initializing Scan")
                try:
                    self.config.clean_scratch_and_orphans(max_age_hours=12.0)
                except Exception:
                    pass

                files = self.pipeline.scan_source(src_path)
                if not files:
                    self.log("[Scan & Stage] No raw MKV rips found to process.")
                    self._set_progress("No unparsed MKV files found.", 0.0)
                    return

                with self._lock:
                    self._dismissed_session_sources.clear()
                    active_staged_items = [it for it in self.staged_items if it.staged_dir.exists()]
                    covered_source_keys: set[str] = set()
                    for it_act in active_staged_items:
                        covered_source_keys.add(self._queue_key(it_act.source_path))
                        for add_p in it_act.additional_source_paths or []:
                            covered_source_keys.add(self._queue_key(add_p))
                        e_key = self._entry_key(it_act.source_path, it_act.working_uid)
                        self._id_to_key[self.compute_entry_id(it_act.source_path, it_act.working_uid)] = e_key
                        if e_key not in self.queue_entries:
                            sz_st = (
                                round(it_act.staged_mkv.stat().st_size / (1024**3), 2)
                                if it_act.staged_mkv.exists()
                                else 0.0
                            )
                            self.queue_entries[e_key] = QueueEntry(
                                source_path=it_act.source_path,
                                size_gb=sz_st,
                                state="staged",
                                stage_text=self._staged_status_badge(it_act),
                                pct=100.0,
                                staged_item=it_act,
                            )

                    files_to_process: list[Path] = []
                    for f in files:
                        base_key = self._queue_key(f)
                        if base_key in covered_source_keys:
                            continue
                        self._id_to_key[self.compute_item_id(f)] = base_key
                        sz = round(f.stat().st_size / (1024**3), 2) if f.exists() else 0.0
                        files_to_process.append(f)
                        self.queue_entries[base_key] = QueueEntry(
                            source_path=f,
                            size_gb=sz,
                            state="queued",
                            stage_text="⏳ Queued",
                            pct=0.0,
                        )
                self.broadcast_queue(force=True)

                if not files_to_process:
                    self.log(
                        f"[Scan & Stage] All {len(covered_source_keys)} source MKV rip(s) are already staged in "
                        "queue (0 new rips to process)."
                    )
                    self._set_progress("All source rips are already staged.", 100.0)
                    return

                from redroom.core.pipeline import _is_probable_compilation_file

                total = len(files_to_process)
                staged_batch: list[StagedItem] = []

                standalone_pass: list[Path] = []
                compilation_pass: list[Path] = []
                if total > 1:
                    for f in files_to_process:
                        if _is_probable_compilation_file(f, sibling_paths=files_to_process):
                            compilation_pass.append(f)
                        else:
                            standalone_pass.append(f)
                if not standalone_pass or not compilation_pass:
                    passes: list[list[Path]] = [files_to_process]
                else:
                    passes = [standalone_pass, compilation_pass]
                    with self._lock:
                        for cf in compilation_pass:
                            c_ent = self.queue_entries.get(self._queue_key(cf))
                            if c_ent is not None:
                                c_ent.stage_text = "⏳ Held (Standalone First)"
                    self.broadcast_queue(force=True)

                global_idx = 0
                cfg_ai_mode = str(getattr(self.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()

                for _pass_idx, pass_files in enumerate(passes, start=1):
                    pass_staged: list[StagedItem] = []
                    for f in pass_files:
                        if self.pipeline.cancel_requested:
                            self.log("[Scan & Stage] Cancelled by user.")
                            break
                        global_idx += 1
                        idx = global_idx

                        self._set_progress(
                            f"Processing [{idx}/{total}] {f.name}",
                            ((idx - 1) / total) * 100.0,
                            f"File {idx} of {total}",
                        )
                        self._update_entry_status(f, "processing", "🔍 [1/5] Probing...", 5.0, force_broadcast=True)

                        def _file_progress(msg: str, pct: float, cur_idx: int = idx, cur_file: Path = f) -> None:
                            overall = ((cur_idx - 1) + (pct / 100.0)) / total * 100.0
                            clean_msg = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", str(msg or "")).strip()
                            badge = concise_stage_badge(clean_msg, pct)
                            self._set_progress(f"[{cur_idx}/{total}] {cur_file.name} — {clean_msg}", overall)
                            self._update_entry_status(cur_file, "processing", badge, pct, raw_msg=clean_msg)

                        try:
                            item = self.pipeline.process_file(
                                f,
                                file_index=idx,
                                auto_escalate=False,
                                progress_callback=_file_progress,
                            )
                        except Exception as exc:
                            self.log(f"[Error] Failed processing {f.name}: {exc}", level="ERROR")
                            self._update_entry_status(f, "failed", f"❌ Failed: {exc}", 0.0, force_broadcast=True)
                            continue

                        if item is not None:
                            staged_batch.append(item)
                            pass_staged.append(item)
                            with self._lock:
                                self.session_staged_count += 1
                            self._update_entry_status(
                                f,
                                "staged",
                                self._staged_status_badge(item),
                                100.0,
                                staged_item=item,
                                force_broadcast=True,
                            )
                        elif self.pipeline.cancel_requested:
                            self._update_entry_status(f, "cancelled", "⏹ Stopped", 0.0, force_broadcast=True)
                            break
                        else:
                            self._update_entry_status(f, "skipped", "🔒 Skipped (Locked)", 0.0, force_broadcast=True)

                    # Batch AI Escalation for eligible unverified items in this pass (so standalone tracks verify
                    # before compilation pass)
                    unverified = [
                        it
                        for it in pass_staged
                        if (not it.match_result.is_verified or it.match_result.requires_escalation)
                        and "play-all" not in (it.match_result.method or "").lower()
                    ]
                    if (
                        unverified
                        and not self.pipeline.cancel_requested
                        and cfg_ai_mode not in ("manual", "off", "none", "disabled")
                    ):
                        self.log(
                            f"[Batch Escalation] Escalating {len(unverified)} unverified item(s) to Antigravity..."
                        )
                        self._set_progress(f"Escalating {len(unverified)} item(s) via Batch Micro-Brief...", 92.0)
                        items_payload = []
                        for it in unverified:
                            clean_t, _ = self.pipeline.clean_title_from_path(it.source_path)
                            b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
                            items_payload.append(
                                {
                                    "key": b_key,
                                    "hint": clean_t,
                                    "filename": it.source_path.name,
                                    "runtime_seconds": it.runtime_seconds,
                                    "dialogue_samples": it.dialogue_samples,
                                    "candidates": it.match_result.candidates_ranked,
                                }
                            )
                        batch_brief = self.pipeline.antigravity.build_batch_micro_prompt(items_payload)
                        try:
                            batch_responses = self.pipeline.antigravity.consult_batch(batch_brief)
                        except Exception as exc:
                            self.log(f"[Warning] Batch micro-brief failed: {exc}", level="WARN")
                            batch_responses = {}

                        for it in unverified:
                            b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
                            resp = batch_responses.get(b_key) or batch_responses.get(it.source_path.name)
                            if resp and float(resp.get("confidence", 0) or 0) >= self.config.confidence_threshold:
                                self._apply_ai_resolution_to_item(
                                    it, resp, default_label="Antigravity Batch Micro-Brief"
                                )

                        # Tier 2 -> Tier 3 deep escalation for remaining items when ai_escalation_mode in ('tiered',
                        # 'tier4')
                        still_unverified = [it for it in unverified if not it.match_result.is_verified]
                        if (
                            still_unverified
                            and cfg_ai_mode in ("tiered", "tier4")
                            and not self.pipeline.cancel_requested
                        ):
                            for it in still_unverified:
                                if self.pipeline.cancel_requested:
                                    break
                                self._run_consult_worker(it, max_tier_cap=3)

                # Optional Auto Tier 4 Uncapped Deep Forensics Pass (`enable_tier4_auto` or `ai_escalation_mode ==
                # 'tier4'`)
                tier4_holdouts = [
                    it
                    for it in staged_batch
                    if not it.match_result.is_verified and "play-all" not in (it.match_result.method or "").lower()
                ]
                auto_t4_enabled = cfg_ai_mode == "tier4" or (
                    cfg_ai_mode == "tiered" and bool(getattr(self.config, "enable_tier4_auto", False))
                )
                if tier4_holdouts and auto_t4_enabled and not self.pipeline.cancel_requested:
                    self.log(
                        f"🔬 [Auto Tier 4 Uncapped] {len(tier4_holdouts)} holdout item(s) still < "
                        f"{int(self.config.confidence_threshold * 100)}% "
                        f"after Tiers 1-3 — launching uncapped non-destructive deep forensics..."
                    )
                    self.solve_folder_with_ai(wait=True, tier4_unleashed=True)

                if self.auto_promote and not self.pipeline.cancel_requested:
                    for item in list(self.staged_items):
                        if self._is_eligible_for_auto_promote(item) and any(
                            self._queue_key(item.source_path) == self._queue_key(sb.source_path) for sb in staged_batch
                        ):
                            self._promote_staged_item_internal(item, dst_root)

                if self.pipeline.cancel_requested:
                    self._set_progress("Scan cancelled.", 0.0)
                else:
                    self._set_progress("Batch scan & staging complete.", 100.0)
                    self.log("[Scan & Stage] Batch complete.")
            except Exception as exc:
                self.log(f"[Error] Unexpected scan worker failure: {exc}", level="ERROR")
                self._set_progress(f"Scan error: {exc}", 0.0)
            finally:
                with self._lock:
                    self.scan_running = False
                self.broadcast_queue(force=True)
                self._set_progress(self.progress_text, self.progress_pct)

        threading.Thread(target=_scan_worker, daemon=True, name="rr-scan-worker").start()
        return {"ok": True, "scan_running": True}

    def cancel_scan(self) -> dict[str, Any]:
        """Cancels any running batch scan, folder solver, or item consultation and terminates active child media
        subprocesses immediately.
        """
        self.pipeline.cancel_requested = True
        killed = self.config.terminate_active_subprocesses()
        with self._lock:
            self.folder_solver_running = False
            for entry in self.queue_entries.values():
                entry.consulting = False
                entry.promoting = False
                if entry.state == "processing":
                    if entry.staged_item is not None and entry.staged_item.staged_dir.exists():
                        entry.state = "staged"
                        entry.stage_text = self._staged_status_badge(entry.staged_item)
                        entry.pct = 100.0
                    else:
                        entry.state = "queued"
                        entry.stage_text = "⏹ Stopped"
                        entry.pct = 0.0
        self.log(f"[Cancel] Stop requested — terminated {killed} active subprocess(es).", level="WARN")
        self._set_progress("Cancelled.", 0.0)
        self.broadcast_queue(force=True)
        return {"ok": True, "subprocesses_terminated": killed}

    def stop_all_activity(self) -> dict[str, Any]:
        """Universal emergency kill-switch: stops Auto Watcher, cancels all active scans/AI consultations,
        and terminates all active child subprocesses (`ffmpeg`, `mkvmerge`, `mkvextract`, `whisper`, `agy`)."""
        self.pipeline.cancel_requested = True
        if self.watcher_active or self.watcher is not None:
            self.set_watcher(False)
        killed = self.config.terminate_active_subprocesses()
        with self._lock:
            self.scan_running = False
            self.folder_solver_running = False
            for entry in self.queue_entries.values():
                entry.consulting = False
                entry.promoting = False
                if entry.state == "processing":
                    if entry.staged_item is not None and entry.staged_item.staged_dir.exists():
                        entry.state = "staged"
                        entry.stage_text = self._staged_status_badge(entry.staged_item)
                        entry.pct = 100.0
                    else:
                        entry.state = "queued"
                        entry.stage_text = "🛑 Stopped"
                        entry.pct = 0.0
        self.log(
            f"🛑 [Emergency Stop] Terminated all active scans, AI consultations, and {killed} child subprocess(es).",
            level="WARN",
        )
        self._set_progress("🛑 Stopped all activity.", 0.0)
        self.broadcast_queue(force=True)
        return {
            "ok": True,
            "stopped": True,
            "subprocesses_terminated": killed,
            "killed_subprocesses": killed,
            "watcher_active": self.watcher_active,
            "scan_running": self.scan_running,
            "folder_solver_running": self.folder_solver_running,
        }

    def force_clear_staging(self, soft_delete: bool = True) -> dict[str, Any]:
        """Atomically stops active work, validates fail-closed `.staging` boundaries, snapshots `.staged_meta.json`
        and sidecar `.srt` files into rotatable Quarantine (`scratch/quarantine`), purges `.staging`
        subdirectories/files while leaving raw source `.mkv` rips 100% untouched, and resets the queue."""
        if (
            self.scan_running
            or self.folder_solver_running
            or self.watcher_active
            or any(e.state == "processing" or e.consulting or e.promoting for e in self.queue_entries.values())
        ):
            self.stop_all_activity()

        staging_dir = self.config.staging_dir
        if staging_dir is None:
            raise ValueError("Fail-closed staging purge blocked: staging_dir is not configured.")

        resolved_staging = staging_dir.resolve()
        resolved_source = self.config.source_dir.resolve() if self.config.source_dir else None
        resolved_processed = self.config.processed_dir.resolve() if self.config.processed_dir else None

        if resolved_source is not None and (
            resolved_staging == resolved_source or resolved_staging in resolved_source.parents
        ):
            raise ValueError(
                f"Fail-closed staging purge blocked: staging_dir '{resolved_staging}' overlaps or contains "
                f"source_dir '{resolved_source}'."
            )
        if resolved_processed is not None and (
            resolved_staging == resolved_processed or resolved_staging in resolved_processed.parents
        ):
            raise ValueError(
                f"Fail-closed staging purge blocked: staging_dir '{resolved_staging}' overlaps or contains "
                f"processed_dir '{resolved_processed}'."
            )
        if resolved_staging.name.lower() != ".staging" and "staging" not in resolved_staging.name.lower():
            raise ValueError(
                f"Fail-closed staging purge blocked: directory name '{resolved_staging.name}' is not a dedicated "
                "'.staging' directory."
            )

        quarantine_path: Path | None = None
        if soft_delete and resolved_staging.exists():
            try:
                quarantine_path = self.parity.snapshot_staging_to_quarantine(resolved_staging)
            except Exception:
                quarantine_path = None

        removed_dirs = 0
        removed_files = 0
        if resolved_staging.exists():
            for child in list(resolved_staging.iterdir()):
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=False)
                        removed_dirs += 1
                    else:
                        child.unlink(missing_ok=True)
                        removed_files += 1
                except OSError:
                    shutil.rmtree(child, ignore_errors=True)

        resolved_staging.mkdir(parents=True, exist_ok=True)
        try:
            self.config.clean_scratch_and_orphans(max_age_hours=0.0, dry_run=False)
        except Exception:
            pass

        with self._lock:
            self.staged_items.clear()
            self.queue_entries.clear()
            self._id_to_key.clear()
            self._dismissed_session_sources.clear()
            self._refresh_batch_summary_locked()

        reloaded_n = self.reload_staged_from_disk(broadcast=True)
        self.log(
            f"🧹 [Clear & Reload Staging] Purged {removed_dirs} staged folder(s) and {removed_files} file(s) from "
            f"'{resolved_staging}'. "
            f"Raw source rips in '{self.config.source_dir}' are 100% untouched."
        )
        self._set_progress("🧹 Staging cleared & reloaded (raw source rips untouched).", 0.0)
        self.broadcast_queue(force=True)
        return {
            "ok": True,
            "cleared_dirs": removed_dirs,
            "cleared_files": removed_files,
            "purged_entries": removed_dirs + removed_files,
            "staging_dir": str(resolved_staging),
            "staged_count": reloaded_n,
            "quarantine_path": str(quarantine_path) if quarantine_path else "",
        }

    def set_watcher(self, enabled: bool) -> dict[str, Any]:
        """Toggles the background folder watcher ON or OFF (always starts OFF on daemon launch)."""
        with self._watcher_lock:
            if enabled:
                with self._lock:
                    if self.watcher is not None and self.watcher_active:
                        return {"ok": True, "watcher_active": True}
                    old_watcher = self.watcher
                    self.watcher = None
                    self.watcher_active = False
                if old_watcher is not None:
                    try:
                        old_watcher.stop()
                    except Exception:
                        pass

                with self._lock:
                    self.config.reset_abort_flag()
                    self.pipeline.cancel_requested = False
                    watch_path = self.config.source_dir
                    already_handled_paths: list[Path] = list(self._dismissed_session_sources)
                    for it in self.staged_items:
                        if it.staged_dir.exists():
                            already_handled_paths.append(it.source_path)
                            already_handled_paths.extend(it.additional_source_paths or [])

                    def _on_watcher_staged(it: StagedItem) -> None:
                        with self._lock:
                            self.session_staged_count += 1
                        self._update_entry_status(
                            it.source_path,
                            "staged",
                            self._staged_status_badge(it),
                            100.0,
                            staged_item=it,
                            force_broadcast=True,
                            working_uid=it.working_uid,
                        )
                        has_processing = any(ent.state == "processing" for ent in self.queue_entries.values())
                        if not has_processing and not self.scan_running:
                            self._set_track_progress(
                                "pipeline",
                                f"Staged {it.staged_mkv.name}",
                                100.0,
                                batch_label="Auto Watcher: Idle",
                                active=False,
                            )

                    def _on_watcher_progress(msg: str, pct: float) -> None:
                        if self.scan_running:
                            return
                        raw = str(msg or "").strip()
                        clean_msg = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", raw).strip()
                        m = re.match(r"^\[Watcher\]\s*([^:]+):\s*(.*)$", clean_msg)
                        if m:
                            file_name = m.group(1).strip()
                            detail = m.group(2).strip()
                            self._set_track_progress(
                                "pipeline",
                                detail or clean_msg,
                                pct,
                                batch_label=f"Auto Watcher: {file_name}",
                                active=True,
                            )
                        else:
                            self._set_track_progress(
                                "pipeline",
                                clean_msg,
                                pct,
                                batch_label="Auto Watcher",
                                active=True,
                            )

                    def _on_watcher_status(
                        src_p: Path,
                        st: str,
                        stage_txt: str,
                        pct: float = 0.0,
                        staged_it: StagedItem | None = None,
                    ) -> None:
                        if st == "promoted":
                            w_uid = staged_it.working_uid if staged_it is not None else ""
                            key = self._entry_key(src_p, w_uid)
                            with self._lock:
                                was_present = (staged_it in self.staged_items) or (key in self.queue_entries)
                                if staged_it in self.staged_items:
                                    self.staged_items.remove(staged_it)
                                self.queue_entries.pop(key, None)
                                if was_present:
                                    self.session_promoted_count += 1
                                self._history_cache = (0.0, [])
                            self.broadcast_queue(force=True)
                            return
                        raw_msg = str(stage_txt or "").strip()
                        badge = concise_stage_badge(raw_msg, pct) if st == "processing" else raw_msg
                        self._update_entry_status(src_p, st, badge, pct, staged_item=staged_it, raw_msg=raw_msg)

                    def _on_watcher_promote(st_item: StagedItem) -> bool | str:
                        if not self._is_eligible_for_auto_promote(st_item):
                            self.log(
                                f"⏸️ [Watcher Auto-Promote] Deferred '{st_item.source_path.name}' due to "
                                f"existing library master collision ({st_item.collision_type})."
                            )
                            return False
                        key = self._entry_key(st_item.source_path, st_item.working_uid)
                        with self._lock:
                            if key in self._promoting_keys:
                                return "queued"
                            self._promoting_keys.add(key)
                            ent = self.queue_entries.get(key)
                            if ent is not None:
                                ent.promoting = True
                                ent.stage_text = "⏳ Queued for Promotion..."
                        self.broadcast_queue(force=True)

                        def _bg_promote(target_item: StagedItem = st_item) -> None:
                            try:
                                self._promote_staged_item_internal(
                                    target_item,
                                    self.config.processed_dir,
                                    preclaimed=True,
                                )
                            except Exception as exc:
                                self.log(
                                    f"[Watcher Auto-Promote] Failed promoting '{target_item.canonical_stem}': {exc}",
                                    level="ERROR",
                                )

                        try:
                            fut = self._promotion_executor.submit(_bg_promote)
                            with self._lock:
                                self._promotion_futures = [f for f in self._promotion_futures if not f.done()]
                                self._promotion_futures.append(fut)
                            return "queued"
                        except RuntimeError:
                            # Fallback if executor was shut down
                            try:
                                self._promote_staged_item_internal(st_item, self.config.processed_dir, preclaimed=True)
                                return True
                            except Exception:
                                return False

                    self.watcher = MediaWatcher(
                        config=self.config,
                        on_staged_callback=_on_watcher_staged,
                        auto_promote=self.auto_promote,
                        log_callback=self._on_pipeline_log,
                        progress_callback=_on_watcher_progress,
                        status_callback=_on_watcher_status,
                        pipeline=self.pipeline,
                        promote_callback=_on_watcher_promote,
                    )
                    self.watcher.start(watch_path, extra_completed=already_handled_paths)
                    self.watcher_active = True

                self.log(
                    f"👁️ [Auto Watcher] Enabled on '{self.config.source_dir}' "
                    f"({len(already_handled_paths)} existing staged/handled rip(s) indexed)."
                )
                self._set_progress(f"Watcher active on {self.config.source_dir}", 0.0)
                self.broadcast_queue(force=True)
                return {"ok": True, "watcher_active": True}

            with self._lock:
                w = self.watcher
                self.watcher = None
                self.watcher_active = False
            if w is not None:
                try:
                    w.stop()
                except Exception as exc:
                    self.log(f"[Warning] Watcher stop error: {exc}", level="WARN")
            with self._lock:
                any_consulting = any(ent.consulting for ent in self.queue_entries.values())
                if not self.scan_running and not self.folder_solver_running and not any_consulting:
                    self.config.reset_abort_flag()
                    self.pipeline.cancel_requested = False
                for key in list(self.queue_entries.keys()):
                    ent = self.queue_entries[key]
                    if ent.staged_item is not None and ent.staged_item.staged_dir.exists():
                        ent.state = "staged"
                        ent.stage_text = self._staged_status_badge(ent.staged_item)
                        ent.pct = 100.0
                        ent.live_sub_status = ""
                    elif ent.state in ("processing", "queued"):
                        if not self.scan_running:
                            del self.queue_entries[key]
                        else:
                            ent.state = "queued"
                            ent.stage_text = "⏹ Watcher Off"
                            ent.pct = 0.0
            self.log("⏹️ [Auto Watcher] Disabled.")
            self._set_progress("Auto Watcher stopped.", 0.0)
            self.broadcast_queue(force=True)
            return {"ok": True, "watcher_active": False}

    def _find_entry_by_id(self, item_id: str) -> QueueEntry | None:
        with self._lock:
            key = self._id_to_key.get(item_id)
            if key and key in self.queue_entries:
                return self.queue_entries[key]
            for k, ent in self.queue_entries.items():
                w_uid = ent.staged_item.working_uid if ent.staged_item is not None else ""
                if self.compute_entry_id(ent.source_path, w_uid) == item_id:
                    self._id_to_key[item_id] = k
                    return ent
        return None

    @staticmethod
    def _any_ts_to_ms(ts_val: Any) -> int:
        """Parses seconds, MM:SS, HH:MM:SS, or HH:MM:SS.mmm/,mmm timestamps into milliseconds."""
        if ts_val is None:
            return 0
        if isinstance(ts_val, (int, float)):
            return max(0, round(float(ts_val) * 1000.0))
        s = str(ts_val).strip().replace(",", ".")
        if not s:
            return 0
        if ":" not in s:
            try:
                return max(0, round(float(s) * 1000.0))
            except ValueError:
                return 0
        parts = s.split(":")
        try:
            if len(parts) == 3:
                sec_total = int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
            elif len(parts) == 2:
                sec_total = int(parts[0]) * 60.0 + float(parts[1])
            else:
                sec_total = float(parts[0])
            return max(0, round(sec_total * 1000.0))
        except ValueError:
            return 0

    def _prune_empty_staging_parents(self, start_dir: Path) -> None:
        try:
            staging_res = self.config.staging_dir.resolve()
        except OSError:
            staging_res = self.config.staging_dir
        cur = start_dir
        for _ in range(4):
            try:
                if not cur.exists() or cur.resolve() == staging_res or cur.parent == cur:
                    break
                if any(cur.iterdir()):
                    break
                cur.rmdir()
                cur = cur.parent
            except OSError:
                break

    @staticmethod
    def _normalize_show_key(title: str) -> str:
        cleaned = re.sub(r"\(\s*\d{4}\s*\)", " ", str(title or ""))
        return re.sub(r"[^a-z0-9]+", "", cleaned.lower())

    def _collect_verified_or_promoted_episodes(
        self,
        show_title: str,
        tmdb_id: int | None = None,
        exclude_key: str | None = None,
    ) -> dict[tuple[int, int], dict[str, Any]]:
        """Returns `{(season_num, episode_num): info}` across verified staged items AND promoted files in
        `processed_dir`.
        """
        norm_target = self._normalize_show_key(show_title)
        target_tid = int(tmdb_id) if (tmdb_id is not None and str(tmdb_id).isdigit() and int(tmdb_id) > 0) else None
        found: dict[tuple[int, int], dict[str, Any]] = {}

        with self._lock:
            staged_snapshot = list(self.staged_items)

        for it in staged_snapshot:
            if not it.staged_dir.exists():
                continue
            it_key = self._entry_key(it.source_path, it.working_uid)
            if exclude_key and it_key == exclude_key:
                continue
            mr = it.match_result
            if (
                not mr.is_verified
                or mr.is_movie
                or mr.extra_category
                or mr.part_num is not None
                or mr.season_num is None
                or mr.episode_num is None
            ):
                continue
            it_tid = int(mr.tmdb_id) if (mr.tmdb_id is not None and int(mr.tmdb_id) > 0) else None
            norm_it = self._normalize_show_key(mr.title)
            same_show = False
            if target_tid and it_tid and target_tid == it_tid:
                same_show = True
            elif norm_target and norm_target != "unknown" and norm_it:
                same_show = (norm_it == norm_target) or (
                    len(norm_target) >= 6 and len(norm_it) >= 6 and (norm_target in norm_it or norm_it in norm_target)
                )
            if not same_show:
                continue
            s_no = int(mr.season_num)
            e_start = int(mr.episode_num)
            e_end = int(mr.episode_end_num) if mr.episode_end_num is not None else e_start
            for ep_no in range(e_start, max(e_start, e_end) + 1):
                if ep_no > 0:
                    found[(s_no, ep_no)] = {
                        "source": "staged",
                        "stem": it.canonical_stem,
                        "show_title": mr.title,
                        "year": mr.year,
                    }

        tv_root = Path(self.config.processed_dir) / "TV Shows"
        if norm_target and norm_target != "unknown" and tv_root.exists():
            extra_folder_names = {
                "featurettes",
                "behind the scenes",
                "interviews",
                "trailers",
                "deleted scenes",
                "extras",
                "other",
                "shorts",
            }
            try:
                for show_dir in tv_root.iterdir():
                    if not show_dir.is_dir():
                        continue
                    norm_dir = self._normalize_show_key(show_dir.name)
                    if not norm_dir:
                        continue
                    if norm_dir != norm_target and not (
                        len(norm_target) >= 6
                        and len(norm_dir) >= 6
                        and (norm_target in norm_dir or norm_dir in norm_target)
                    ):
                        continue
                    m_yr = re.search(r"\((\d{4})\)", show_dir.name)
                    dir_yr = int(m_yr.group(1)) if m_yr else None
                    dir_show_clean = re.sub(r"\s*\(\d{4}\)\s*$", "", show_dir.name).strip() or show_title
                    candidate_mkvs: list[Path] = []
                    for child in show_dir.iterdir():
                        if child.is_file() and child.suffix.lower() == ".mkv":
                            candidate_mkvs.append(child)
                        elif child.is_dir() and child.name.strip().lower() not in extra_folder_names:
                            for p in child.rglob("*.mkv"):
                                if p.is_file():
                                    try:
                                        rel_parts = p.relative_to(child).parts[:-1]
                                    except ValueError:
                                        rel_parts = ()
                                    if not any(rp.strip().lower() in extra_folder_names for rp in rel_parts):
                                        candidate_mkvs.append(p)
                    for mkv_f in candidate_mkvs:
                        stem_f = mkv_f.stem
                        if re.search(r"-\s*pt\d+\b", stem_f, re.IGNORECASE):
                            continue
                        m_se = re.search(r"\bS(\d{1,2})E(\d{1,3})(?:\s*-\s*E?(\d{1,3}))?\b", stem_f, re.IGNORECASE)
                        if not m_se:
                            continue
                        s_no = int(m_se.group(1))
                        e_start = int(m_se.group(2))
                        e_end = int(m_se.group(3)) if m_se.group(3) else e_start
                        for ep_no in range(e_start, max(e_start, e_end) + 1):
                            if ep_no > 0 and (s_no, ep_no) not in found:
                                found[(s_no, ep_no)] = {
                                    "source": "promoted",
                                    "stem": stem_f,
                                    "path": str(mkv_f),
                                    "show_title": dir_show_clean,
                                    "year": dir_yr,
                                }
            except OSError:
                pass

        return found

    def _build_folder_context_payload(self, target_source_path: Path) -> list[dict[str, Any]]:
        """Builds a complete holistic folder dossier across staged siblings AND already-promoted season episodes."""
        parent_key = self._queue_key(target_source_path.parent)
        with self._lock:
            siblings = [
                it
                for it in self.staged_items
                if it.staged_dir.exists() and self._queue_key(it.source_path.parent) == parent_key
            ]
        siblings.sort(key=lambda it: (it.source_path.name.lower(), (it.working_uid or "").lower()))
        payload: list[dict[str, Any]] = []
        hint_show = ""
        hint_tmdb: int | None = None
        hint_season: int | None = None
        hint_year: int | None = None
        staged_verified_se: set[tuple[int, int]] = set()

        for it in siblings:
            mr = it.match_result
            if mr.title and mr.title != "Unknown" and (not hint_show or mr.is_verified):
                hint_show = mr.title
            if mr.tmdb_id and (hint_tmdb is None or mr.is_verified):
                hint_tmdb = mr.tmdb_id
            if mr.season_num is not None and (hint_season is None or mr.is_verified):
                hint_season = int(mr.season_num)
            if mr.year and (hint_year is None or mr.is_verified):
                hint_year = int(mr.year)
            if mr.is_verified and mr.season_num is not None and mr.episode_num is not None:
                e_lo = int(mr.episode_num)
                e_hi = int(mr.episode_end_num) if mr.episode_end_num is not None else e_lo
                for ep_i in range(e_lo, max(e_lo, e_hi) + 1):
                    staged_verified_se.add((int(mr.season_num), ep_i))

            diag = it.dialogue_samples or {}
            b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
            payload.append(
                {
                    "key": b_key,
                    "filename": it.source_path.name,
                    "source_path": str(it.source_path),
                    "staged_dir": str(it.staged_dir),
                    "staged_mkv": str(it.staged_mkv),
                    "working_uid": it.working_uid,
                    "runtime_seconds": float(it.runtime_seconds or 0.0),
                    "probed_runtime_min": round(float(it.runtime_seconds or 0.0) / 60.0, 2),
                    "is_verified": bool(it.match_result.is_verified),
                    "claimed_match": it.canonical_stem if it.match_result.is_verified else "",
                    "confidence": round(float(it.match_result.confidence or 0.0), 3),
                    "show_title": it.match_result.title,
                    "year": it.match_result.year,
                    "season_number": it.match_result.season_num,
                    "episode_number": it.match_result.episode_num,
                    "opening_line": str(diag.get("opening") or ""),
                    "middle_line": str(diag.get("middle") or ""),
                    "closing_line": str(diag.get("climax") or ""),
                    "dialogue_fragments": [str(diag[k]) for k in ("opening", "middle", "climax") if diag.get(k)],
                }
            )

        if not hint_show or hint_show == "Unknown":
            t_cands, inf_yr = self.pipeline.extract_title_candidates_from_path(target_source_path)
            if t_cands:
                hint_show = t_cands[0]
            if inf_yr and hint_year is None:
                hint_year = inf_yr
        if hint_season is None:
            m_s = re.search(r"\bS(\d{1,2})(?:E\d+\b|\b)", target_source_path.name, re.IGNORECASE) or re.search(
                r"\bSeason\s*(\d{1,2})\b", str(target_source_path), re.IGNORECASE
            )
            if m_s:
                hint_season = int(m_s.group(1))

        if hint_show and hint_show != "Unknown":
            known_eps = self._collect_verified_or_promoted_episodes(hint_show, tmdb_id=hint_tmdb)
            for (s_no, ep_no), info in sorted(known_eps.items()):
                if info.get("source") != "promoted":
                    continue
                if hint_season is not None and s_no != hint_season:
                    continue
                if (s_no, ep_no) in staged_verified_se:
                    continue
                payload.append(
                    {
                        "key": f"PROMOTED::S{s_no:02d}E{ep_no:02d}",
                        "filename": f"{info['stem']}.mkv",
                        "source_path": "",
                        "staged_dir": "",
                        "staged_mkv": "",
                        "working_uid": "",
                        "runtime_seconds": 0.0,
                        "probed_runtime_min": 0.0,
                        "is_verified": True,
                        "is_promoted_anchor": True,
                        "claimed_match": info["stem"],
                        "confidence": 1.0,
                        "show_title": info.get("show_title") or hint_show,
                        "year": info.get("year") or hint_year,
                        "season_number": s_no,
                        "episode_number": ep_no,
                        "opening_line": "",
                        "middle_line": "",
                        "closing_line": "",
                        "dialogue_fragments": [],
                    }
                )
        return payload

    def _disambiguate_colliding_verified_parts(self) -> int:
        """Detects multiple verified staged items targeting the exact same movie or TV episode with `part_num is None`
        and assigns sequential `part_num = 1, 2, ...` in filename order without collision."""
        with self._lock:
            active_items = [it for it in list(self.staged_items) if it.staged_dir.exists() and it.staged_mkv.exists()]

        collision_groups: dict[tuple[Any, ...], list[StagedItem]] = {}
        for it in active_items:
            mr = it.match_result
            if not mr.is_verified or mr.extra_category:
                continue
            title_token = mr.tmdb_id or sanitize_filename(mr.title).lower()
            if mr.is_movie:
                g_key = ("movie", title_token, int(mr.year or 0), 0)
            else:
                if mr.episode_num is None or int(mr.episode_num) <= 0:
                    continue
                g_key = ("tv", title_token, int(mr.season_num or 0), int(mr.episode_num))
            collision_groups.setdefault(g_key, []).append(it)

        disambiguated = 0
        for _g_key, grp in collision_groups.items():
            if len(grp) < 2:
                continue
            if any(it.match_result.part_num is None for it in grp):
                ordered = sorted(
                    grp,
                    key=lambda x: (
                        int(x.match_result.part_num or 999),
                        x.source_path.name.lower(),
                        x.working_uid or "",
                    ),
                )
                for idx, it in enumerate(ordered, start=1):
                    if it.match_result.part_num != idx:
                        it.match_result.part_num = idx
                        restaged = self.pipeline.restage_item(it, it.match_result)
                        self._update_entry_status(
                            restaged.source_path,
                            "staged",
                            self._staged_status_badge(restaged),
                            100.0,
                            staged_item=restaged,
                            force_broadcast=False,
                            working_uid=restaged.working_uid,
                        )
                        disambiguated += 1
                self.log(
                    f"🔗 [Part Disambiguation] Assigned sequential part numbers (pt1..pt{len(ordered)}) to "
                    f"{len(ordered)} sibling tracks matching {ordered[0].canonical_stem.rsplit(' pt', 1)[0]}."
                )
        if disambiguated > 0:
            self.broadcast_queue(force=True)
        return disambiguated

    def stitch_split_episode_parts(self, force: bool = False) -> int:
        """Finds complementary staged episode/movie parts (`pt1`, `pt2`, ...) and losslessly stitches them
        via `mkvmerge` `+` append mode + timestamp-shifted SRT concatenation into single complete items."""
        self._disambiguate_colliding_verified_parts()
        if not force and getattr(self.config, "multipart_handling_mode", "merge") != "merge":
            return 0
        with self._lock:
            active_items = [it for it in list(self.staged_items) if it.staged_dir.exists() and it.staged_mkv.exists()]

        part_groups: dict[tuple[Any, ...], list[StagedItem]] = {}
        for it in active_items:
            mr = it.match_result
            if not mr.is_verified or mr.extra_category or mr.part_num is None or int(mr.part_num) < 1:
                continue
            title_token = mr.tmdb_id or sanitize_filename(mr.title).lower()
            if mr.is_movie:
                g_key = ("movie", title_token, int(mr.year or 0), 0)
            else:
                if mr.episode_num is None or int(mr.episode_num) <= 0:
                    continue
                g_key = ("tv", title_token, int(mr.season_num or 0), int(mr.episode_num))
            part_groups.setdefault(g_key, []).append(it)

        stitched_count = 0
        for _g_key, grp in part_groups.items():
            if len(grp) < 2:
                continue
            by_part: dict[int, StagedItem] = {}
            for p_it in sorted(grp, key=lambda x: (int(x.match_result.part_num or 99), x.source_path.name.lower())):
                p_no = int(p_it.match_result.part_num or 0)
                if p_no >= 1 and p_no not in by_part:
                    by_part[p_no] = p_it
            ordered_nums = sorted(by_part.keys())
            if len(ordered_nums) < 2 or ordered_nums != list(range(1, len(ordered_nums) + 1)):
                continue

            ordered_parts = [by_part[n] for n in ordered_nums]
            primary = ordered_parts[0]
            old_part_locations = [(p.staged_dir, p.staged_mkv) for p in ordered_parts]
            part_mkvs = [p.staged_mkv for p in ordered_parts]
            part_subs = [p.staged_dir for p in ordered_parts]

            merged_bd = ConfidenceBreakdown(
                base_score=primary.match_result.confidence,
                final_score=primary.match_result.confidence,
                verdict="AUTO_MATCH",
                escalation_reasoning=(
                    f"Losslessly stitched {len(ordered_parts)} cross-file parts ("
                    + " + ".join(p.source_path.name for p in ordered_parts)
                    + ")."
                ),
            )
            merged_mr = MatchResult(
                matched=True,
                confidence=primary.match_result.confidence,
                is_verified=True,
                requires_escalation=False,
                is_movie=primary.match_result.is_movie,
                title=primary.match_result.title,
                year=primary.match_result.year,
                season_num=primary.match_result.season_num,
                episode_num=primary.match_result.episode_num,
                episode_end_num=primary.match_result.episode_end_num,
                part_num=None,
                extra_category=None,
                episode_title=primary.match_result.episode_title,
                tmdb_id=primary.match_result.tmdb_id,
                tvdb_id=primary.match_result.tvdb_id,
                source_type=primary.match_result.source_type,
                edition_tag=primary.match_result.edition_tag,
                method=f"Antigravity Cross-File Stitched ({len(ordered_parts)} parts merged losslessly)",
                candidates_ranked=list(primary.match_result.candidates_ranked or []),
                confidence_breakdown=merged_bd,
            )
            uid_suffix = f" [work-{primary.working_uid}]" if primary.working_uid else ""
            can_rel, can_stem, stitched_dir, stitched_mkv = self.pipeline._resolve_staging_paths(
                merged_mr, self.config.staging_dir, uid_suffix
            )

            try:
                self.pipeline.splitter.merge_mkv_parts(
                    part_mkvs=part_mkvs,
                    output_mkv=stitched_mkv,
                    part_subs_dirs=part_subs,
                    progress_callback=lambda msg, pct: self._set_progress(msg, pct),
                )
            except Exception as exc:
                self.log(f"[Error] Failed stitching split parts for {can_stem}: {exc}", level="ERROR")
                continue

            # Collect all unique raw source paths referenced by any merged part
            primary_src = primary.source_path
            extra_srcs: list[Path] = []
            for p_it in ordered_parts:
                for sp in [p_it.source_path, *(p_it.additional_source_paths or [])]:
                    if self._queue_key(sp) != self._queue_key(primary_src) and not any(
                        self._queue_key(sp) == self._queue_key(x) for x in extra_srcs
                    ):
                        extra_srcs.append(sp)

            # Clean up superseded part MKVs and secondary part staging dirs
            for old_dir, old_mkv in old_part_locations:
                if old_dir != stitched_dir:
                    parent_d = old_dir.parent
                    shutil.rmtree(old_dir, ignore_errors=True)
                    self._prune_empty_staging_parents(parent_d)
                elif old_mkv != stitched_mkv and old_mkv.exists():
                    safe_unlink(old_mkv)

            merged_dur = sum(float(p.runtime_seconds or 0.0) for p in ordered_parts)
            try:
                pr_merged = self.pipeline.prober.probe(stitched_mkv)
                if pr_merged.duration_seconds > 0:
                    merged_dur = pr_merged.duration_seconds
            except Exception:
                pass

            merged_subs = [
                r
                for r in self.config.suite_roles
                if (stitched_dir / r).exists() and (stitched_dir / r).stat().st_size > 0
            ]
            merged_diag = primary.dialogue_samples
            if (stitched_dir / "Master.srt").exists():
                try:
                    merged_diag = self.pipeline.sub_mgr.extract_dialogue_samples(stitched_dir / "Master.srt")
                except Exception:
                    pass

            primary.staged_dir = stitched_dir
            primary.staged_mkv = stitched_mkv
            primary.match_result = merged_mr
            primary.canonical_folder_path = can_rel
            primary.canonical_stem = can_stem
            primary.runtime_seconds = merged_dur
            primary.subtitles_generated = merged_subs
            primary.dialogue_samples = merged_diag
            primary.additional_source_paths = extra_srcs
            primary.is_split_child = True

            (stitched_dir / ".staged_meta.json").write_text(json.dumps(primary.to_dict(), indent=2), encoding="utf-8")

            with self._lock:
                for sec_part in ordered_parts[1:]:
                    sec_key = self._entry_key(sec_part.source_path, sec_part.working_uid)
                    self.queue_entries.pop(sec_key, None)
                    self.staged_items = [
                        it for it in self.staged_items if self._entry_key(it.source_path, it.working_uid) != sec_key
                    ]

            self._update_entry_status(
                primary.source_path,
                "staged",
                self._staged_status_badge(primary),
                100.0,
                staged_item=primary,
                force_broadcast=True,
                working_uid=primary.working_uid,
            )
            stitched_count += 1
            self.log(
                f"🔗 [Cross-File Stitch] Losslessly merged {len(ordered_parts)} split parts "
                f"({', '.join(p.source_path.name for p in ordered_parts)}) -> {can_stem}.mkv ({merged_dur / 60.0:.1f}m)"
            )

        return stitched_count

    def stitch_staged_group(self, item_ids: list[str] | None = None) -> dict[str, Any]:
        """On-demand stitches staged multi-part items (either all staged part groups or a filtered set of item_ids)."""
        self._disambiguate_colliding_verified_parts()
        if not item_ids:
            cnt = self.stitch_split_episode_parts(force=True)
            return {"ok": True, "stitched_count": cnt, "stitchedCount": cnt}

        target_set = {str(x).strip() for x in item_ids if str(x).strip()}
        with self._lock:
            matched_entries = [self._find_entry_by_id(iid) for iid in target_set]
            matched_items = [e.staged_item for e in matched_entries if e is not None and e.staged_item is not None]
        if not matched_items:
            cnt = self.stitch_split_episode_parts(force=True)
            return {"ok": True, "stitched_count": cnt, "stitchedCount": cnt}

        prev_mode = self.config.multipart_handling_mode
        try:
            self.config.multipart_handling_mode = "merge"
            cnt = self.stitch_split_episode_parts(force=True)
        finally:
            self.config.multipart_handling_mode = prev_mode
        return {"ok": True, "stitched_count": cnt, "stitchedCount": cnt}

    def set_staging_multipart_mode(self, mode: str, stitch_now: bool = False) -> dict[str, Any]:
        """Updates `multipart_handling_mode` ('merge' | 'keep_ptx') and optionally stitches existing staged parts."""
        eff_mode = self.config.set_multipart_handling_mode(mode, persist=True)
        stitched_n = 0
        if eff_mode == "merge" and stitch_now:
            stitched_n = self.stitch_split_episode_parts(force=True)
        cfg_out = self.serialize_config()
        self.sse.publish("config_updated", cfg_out)
        self.broadcast_queue(force=True)
        return {
            "ok": True,
            "multipart_handling_mode": eff_mode,
            "multipartHandlingMode": eff_mode,
            "auto_stitch_parts": bool(self.config.auto_stitch_parts),
            "autoStitchParts": bool(self.config.auto_stitch_parts),
            "stitched_count": stitched_n,
            "stitchedCount": stitched_n,
        }

    def _execute_ai_split_segments(
        self,
        cur_item: StagedItem,
        res: dict[str, Any],
        tier_lbl: str,
        tok_str: str,
        auto_stitch: bool | None = None,
        force_split: bool = False,
    ) -> list[StagedItem]:
        """Executes lossless MKV + multi-role SRT splitting for an AI `split_segments` topology resolution."""
        if auto_stitch is None:
            auto_stitch = getattr(self.config, "multipart_handling_mode", "merge") == "merge"
        raw_segments = [s for s in (res.get("segments") or []) if isinstance(s, dict)]
        if len(raw_segments) < 1:
            return []

        input_mkv = cur_item.source_path if cur_item.source_path.exists() else cur_item.staged_mkv
        if not input_mkv or not input_mkv.exists():
            return []

        old_staged_dir = cur_item.staged_dir
        old_staged_mkv = cur_item.staged_mkv
        old_entry_key = self._entry_key(cur_item.source_path, cur_item.working_uid)
        probe = self.pipeline.prober.probe(input_mkv)
        total_dur_ms = max(
            1000,
            round((probe.duration_seconds or cur_item.runtime_seconds or 0.0) * 1000.0),
        )

        base_uid = re.sub(r"_s\d+$", "", str(cur_item.working_uid or "")).strip() or self.pipeline.compute_working_uid(
            cur_item.source_path
        )
        base_show = (
            sanitize_filename(
                str(res.get("show_title") or cur_item.match_result.title or res.get("title") or "Unknown")
            )
            or "Unknown"
        )
        if (
            "/" in str(res.get("title") or "")
            and not res.get("show_title")
            and cur_item.match_result.title
            and cur_item.match_result.title != "Unknown"
        ):
            base_show = sanitize_filename(str(cur_item.match_result.title)) or base_show
        base_year = int(res.get("year") or cur_item.match_result.year or 2000)
        base_tmdb = res.get("tmdb_id") if res.get("tmdb_id") is not None else cur_item.match_result.tmdb_id
        base_tvdb = res.get("tvdb_id") if res.get("tvdb_id") is not None else cur_item.match_result.tvdb_id
        base_season = int(
            res.get("season_number")
            if res.get("season_number") is not None
            else (cur_item.match_result.season_num or 1)
        )
        res_conf = float(res.get("confidence", 0.95) or 0.95)
        reasoning = str(res.get("reasoning", "") or "Split multi-segment track via Antigravity")

        raw_bounds_sec = [self.antigravity._extract_segment_bounds_sec(seg) for seg in raw_segments]
        resolved_raw_ms: list[tuple[int, int]] = []
        for idx, (s_opt, e_opt) in enumerate(raw_bounds_sec):
            if s_opt is not None:
                s_ms = max(0, round(s_opt * 1000.0))
            elif idx == 0 and (
                e_opt is not None
                or (len(raw_bounds_sec) > 1 and raw_bounds_sec[1][0] is not None and raw_bounds_sec[1][0] > 0.0)
            ):
                s_ms = 0
            else:
                self.log(
                    f"⚠️ [AI Split] Segment #{idx + 1}/{len(raw_segments)} for '{cur_item.source_path.name}' "
                    "is missing a valid start timestamp; rejecting malformed split.",
                    level="WARN",
                )
                return []

            if e_opt is not None:
                e_ms = max(0, round(e_opt * 1000.0))
            elif (idx + 1) < len(raw_bounds_sec) and raw_bounds_sec[idx + 1][0] is not None:
                e_ms = max(0, round(float(raw_bounds_sec[idx + 1][0]) * 1000.0))
            elif idx == len(raw_bounds_sec) - 1 and len(raw_segments) >= 2:
                e_ms = total_dur_ms
            else:
                self.log(
                    f"⚠️ [AI Split] Segment #{idx + 1}/{len(raw_segments)} for '{cur_item.source_path.name}' "
                    "is missing a valid end timestamp; rejecting malformed split.",
                    level="WARN",
                )
                return []

            if e_ms <= s_ms:
                self.log(
                    f"⚠️ [AI Split] Invalid segment #{idx + 1}/{len(raw_segments)} boundaries ({s_ms}ms..{e_ms}ms) "
                    f"for '{cur_item.source_path.name}'; rejecting malformed split.",
                    level="WARN",
                )
                return []
            resolved_raw_ms.append((s_ms, e_ms))

        if len(resolved_raw_ms) >= 2 and len(set(resolved_raw_ms)) < len(resolved_raw_ms):
            self.log(
                (
                    f"⚠️ [AI Split] Rejecting degenerate duplicate segment ranges {resolved_raw_ms} for "
                    f"'{cur_item.source_path.name}'."
                ),
                level="WARN",
            )
            return []

        existing_eps: dict[tuple[int, int], dict[str, Any]] = {}
        if not force_split:
            existing_eps = self._collect_verified_or_promoted_episodes(
                base_show,
                tmdb_id=int(base_tmdb) if base_tmdb else None,
                exclude_key=old_entry_key,
            )

        segment_targets: list[dict[str, Any]] = []
        segment_specs_built: list[tuple[str, str, str, Path, Path, MatchResult, int, int]] = []
        time_ranges_ms: list[tuple[int, int]] = []
        skipped_existing: list[str] = []

        for idx, seg in enumerate(raw_segments):
            s_ms, e_ms = resolved_raw_ms[idx]
            extra_cat = str(seg.get("extra_category") or "").strip() or None
            if extra_cat:
                s_num, e_num, e_end, p_num = None, None, None, None
                ep_title = (
                    sanitize_filename(str(seg.get("title") or f"Bonus Segment {idx + 1}")) or f"Bonus Segment {idx + 1}"
                )
            else:
                s_num = int(seg.get("season_number") if seg.get("season_number") is not None else base_season)
                e_num = int(seg.get("episode_number") if seg.get("episode_number") is not None else (idx + 1))
                e_end = int(seg["episode_end_number"]) if seg.get("episode_end_number") is not None else None
                p_num = int(seg["part_number"]) if seg.get("part_number") is not None else None
                ep_title = (
                    self._resolve_clean_episode_title(
                        raw_title=str(seg.get("title") or ""),
                        show_title=base_show,
                        season_num=s_num,
                        episode_num=e_num,
                        candidates=cur_item.match_result.candidates_ranked,
                        tmdb_id=int(base_tmdb) if base_tmdb else None,
                    )
                    or f"Episode {e_num}"
                )

            if not force_split and not extra_cat and p_num is None and s_num is not None and e_num is not None:
                ep_span = list(range(int(e_num), max(int(e_num), int(e_end or e_num)) + 1))
                if ep_span and all((int(s_num), ep_i) in existing_eps for ep_i in ep_span):
                    hit_info = existing_eps[(int(s_num), ep_span[0])]
                    ep_lbl = (
                        f"S{int(s_num):02d}E{int(e_num):02d}-E{int(e_end):02d}"
                        if e_end and int(e_end) > int(e_num)
                        else f"S{int(s_num):02d}E{int(e_num):02d}"
                    )
                    skipped_existing.append(ep_lbl)
                    self.log(
                        f"  ⏭️ [Split Dedupe] Skipping {ep_lbl} ('{ep_title}') from '{cur_item.source_path.name}' — "
                        f"already {hit_info.get('source', 'verified')} as '{hit_info.get('stem', ep_lbl)}'."
                    )
                    continue

            kept_ord = len(segment_specs_built)
            seg_uid = base_uid if kept_ord == 0 else f"{base_uid}_s{kept_ord + 1}"
            uid_suffix = f" [work-{seg_uid}]"

            seg_bd = ConfidenceBreakdown(
                base_score=res_conf,
                final_score=res_conf,
                verdict="AUTO_MATCH",
                escalation_reasoning=reasoning,
            )
            seg_mr = MatchResult(
                matched=True,
                confidence=res_conf,
                is_verified=True,
                requires_escalation=False,
                is_movie=False,
                title=base_show,
                year=base_year,
                season_num=s_num,
                episode_num=e_num,
                episode_end_num=e_end,
                part_num=p_num,
                extra_category=extra_cat,
                episode_title=ep_title,
                tmdb_id=int(base_tmdb) if base_tmdb else None,
                tvdb_id=int(base_tvdb) if base_tvdb else None,
                source_type=cur_item.match_result.source_type,
                edition_tag=cur_item.match_result.edition_tag,
                method=f"{tier_lbl} Split [{idx + 1}/{len(raw_segments)}]{tok_str} ({reasoning[:50]})",
                candidates_ranked=list(cur_item.match_result.candidates_ranked or []),
                confidence_breakdown=seg_bd,
            )
            can_rel, can_stem, target_dir, target_mkv = self.pipeline._resolve_staging_paths(
                seg_mr, self.config.staging_dir, uid_suffix
            )
            rel_dir_str = str(target_dir.relative_to(self.config.staging_dir))
            segment_targets.append(
                {
                    "rel_dir": rel_dir_str,
                    "stem": target_mkv.stem,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                }
            )
            time_ranges_ms.append((s_ms, e_ms))
            segment_specs_built.append((seg_uid, can_rel, can_stem, target_dir, target_mkv, seg_mr, s_ms, e_ms))

        if not segment_specs_built and skipped_existing:
            res["_deduped_all_redundant"] = True
            cur_item.match_result.title = base_show
            cur_item.match_result.year = base_year
            cur_item.match_result.season_num = base_season
            cur_item.match_result.episode_num = 0
            cur_item.match_result.episode_title = "Play-All Compilation"
            cur_item.match_result.is_verified = False
            cur_item.match_result.requires_escalation = True
            cur_item.match_result.confidence = 0.35
            cur_item.match_result.method = (
                f"Redundant Play-All Compilation (all {len(skipped_existing)} episodes [{', '.join(skipped_existing)}] "
                "already verified/promoted — safe to Remove)"
            )
            if cur_item.staged_dir.exists():
                (cur_item.staged_dir / ".staged_meta.json").write_text(
                    json.dumps(cur_item.to_dict(), indent=2), encoding="utf-8"
                )
            self._update_entry_status(
                cur_item.source_path,
                "staged",
                self._staged_status_badge(cur_item),
                100.0,
                staged_item=cur_item,
                force_broadcast=True,
                working_uid=cur_item.working_uid,
            )
            self.log(
                f"\u2139\ufe0f [Split Dedupe] All {len(skipped_existing)} episode(s) "
                f"({', '.join(skipped_existing)}) inside "
                f"'{cur_item.source_path.name}' are already verified or promoted; holding Play-All without "
                "duplicate extraction."
            )
            return []

        if not segment_specs_built:
            return []

        # If input_mkv is inside old_staged_dir and matches one of the new target_mkvs, stage via scratch copy first
        temp_split_src: Path | None = None
        if input_mkv == old_staged_mkv and any(t[4] == old_staged_mkv for t in segment_specs_built):
            self.config.scratch_dir.mkdir(parents=True, exist_ok=True)
            temp_split_src = self.config.scratch_dir / f"split_input_{base_uid}_{os.getpid()}.mkv"
            shutil.copy2(str(old_staged_mkv), str(temp_split_src))
            input_mkv = temp_split_src

        try:
            produced_files = self.pipeline.splitter.split_compilation(
                mkv_path=input_mkv,
                probe=probe,
                segment_targets=segment_targets,
                staging_root=self.config.staging_dir,
                source_subs_dir=old_staged_dir if old_staged_dir.exists() else None,
                segment_time_ranges=time_ranges_ms,
                progress_callback=lambda msg, pct: self._set_progress(msg, pct),
            )
        finally:
            if temp_split_src and temp_split_src.exists():
                safe_unlink(temp_split_src)

        if len(produced_files) < 1:
            return []

        new_target_dirs = {spec[3] for spec in segment_specs_built[: len(produced_files)]}
        new_target_mkvs = {spec[4] for spec in segment_specs_built[: len(produced_files)]}
        if old_staged_dir.exists() and old_staged_dir not in new_target_dirs:
            old_parent = old_staged_dir.parent
            shutil.rmtree(old_staged_dir, ignore_errors=True)
            self._prune_empty_staging_parents(old_parent)
        elif old_staged_mkv.exists() and old_staged_mkv not in new_target_mkvs:
            safe_unlink(old_staged_mkv)

        with self._lock:
            self.queue_entries.pop(old_entry_key, None)
            self.staged_items = [
                it for it in self.staged_items if self._entry_key(it.source_path, it.working_uid) != old_entry_key
            ]

        spawned_items: list[StagedItem] = []
        for _idx, (seg_uid, can_rel, can_stem, target_dir, target_mkv, seg_mr, s_ms, e_ms) in enumerate(
            segment_specs_built[: len(produced_files)]
        ):
            seg_dur = max(1.0, (e_ms - s_ms) / 1000.0)
            if target_mkv.exists():
                try:
                    pr_seg = self.pipeline.prober.probe(target_mkv)
                    if pr_seg.duration_seconds > 0:
                        seg_dur = pr_seg.duration_seconds
                except Exception:
                    pass

            subs_gen = [
                r for r in self.config.suite_roles if (target_dir / r).exists() and (target_dir / r).stat().st_size > 0
            ]
            seg_diag: dict[str, str] = {}
            srt_for_diag = (
                (target_dir / "Master.srt")
                if (target_dir / "Master.srt").exists()
                else ((target_dir / subs_gen[0]) if subs_gen else None)
            )
            if srt_for_diag and srt_for_diag.exists():
                try:
                    seg_diag = self.pipeline.sub_mgr.extract_dialogue_samples(srt_for_diag)
                except Exception:
                    seg_diag = {}

            new_st = StagedItem(
                source_path=cur_item.source_path,
                staged_dir=target_dir,
                staged_mkv=target_mkv,
                match_result=seg_mr,
                subtitles_generated=subs_gen,
                runtime_seconds=seg_dur,
                dialogue_samples=seg_diag,
                working_uid=seg_uid,
                canonical_stem=can_stem,
                canonical_folder_path=can_rel,
                additional_source_paths=list(cur_item.additional_source_paths or []),
                is_split_child=True,
            )
            (target_dir / ".staged_meta.json").write_text(json.dumps(new_st.to_dict(), indent=2), encoding="utf-8")
            self._update_entry_status(
                new_st.source_path,
                "staged",
                self._staged_status_badge(new_st),
                100.0,
                staged_item=new_st,
                force_broadcast=True,
                working_uid=new_st.working_uid,
            )
            spawned_items.append(new_st)

        self.log(
            f"✂️ {tier_lbl}{tok_str} Split '{cur_item.source_path.name}' into {len(spawned_items)} verified segments: "
            + ", ".join(s.canonical_stem for s in spawned_items)
        )
        if auto_stitch and any(s.match_result.part_num is not None for s in spawned_items):
            self.stitch_split_episode_parts()
        return spawned_items

    def _resolve_clean_episode_title(
        self,
        raw_title: str,
        show_title: str,
        season_num: int | None,
        episode_num: int | None,
        candidates: Sequence[dict[str, Any]],
        tmdb_id: int | None = None,
    ) -> str | None:

        cleaned = clean_ai_episode_title(str(raw_title or ""), str(show_title or ""))
        if not cleaned and season_num is not None and episode_num is not None:
            for c in candidates or []:
                if (
                    c.get("season_number") is not None
                    and c.get("episode_number") is not None
                    and int(c["season_number"]) == int(season_num)
                    and int(c["episode_number"]) == int(episode_num)
                ):
                    cleaned = clean_ai_episode_title(
                        str(c.get("title") or c.get("name") or ""),
                        str(show_title or ""),
                    )
                    if cleaned:
                        break
        if not cleaned and tmdb_id and season_num is not None and episode_num is not None:
            try:
                s_data = self.pipeline.tmdb.get_tv_season(int(tmdb_id), int(season_num)) or {}
                raw_eps = s_data.get("episodes") or []
                exp_eps = (
                    self.pipeline._expand_multi_story_episodes(raw_eps)
                    if hasattr(self.pipeline, "_expand_multi_story_episodes")
                    else raw_eps
                )
                for ep in exp_eps:
                    if ep.get("episode_number") is not None and int(ep["episode_number"]) == int(episode_num):
                        cleaned = clean_ai_episode_title(str(ep.get("name") or ""), str(show_title or ""))
                        if cleaned:
                            break
            except Exception:
                pass
        return sanitize_filename(cleaned) if cleaned else None

    def _apply_ai_resolution_to_item(
        self,
        cur_item: StagedItem,
        res: dict[str, Any],
        default_label: str,
        auto_stitch: bool | None = None,
        force_split: bool = False,
    ) -> bool:
        if auto_stitch is None:
            auto_stitch = getattr(self.config, "multipart_handling_mode", "merge") == "merge"
        matched_id = str(res.get("matched_id", "") or "").strip()
        rtype = self.antigravity._normalize_resolution_type(res.get("resolution_type"))
        res_conf = float(res.get("confidence", 0.0) or 0.0)
        reasoning = str(res.get("reasoning", "") or "")
        tier_lbl = str(res.get("tier_label") or default_label)
        tok_cnt = int(res.get("tokens_used", 0) or 0)
        tok_str = f" [{tok_cnt} tok]" if tok_cnt > 0 else ""

        self.pipeline._pin_ai_candidate_suggestion(
            cur_item.match_result,
            res,
            cur_item.match_result.candidates_ranked,
        )

        if res_conf < self.config.confidence_threshold:
            return False

        # Topology 1: Lossless Multi-Segment Split (`split_segments`)
        if rtype == "split_segments":
            spawned = self._execute_ai_split_segments(
                cur_item,
                res,
                tier_lbl,
                tok_str,
                auto_stitch=auto_stitch,
                force_split=force_split,
            )
            if res.get("_deduped_all_redundant"):
                return True
            return len(spawned) >= 1

        # Topology 2: Bonus Featurette / Extra (`extra_featurette`)
        if rtype == "extra_featurette":
            extra_cat = str(res.get("extra_category") or "Featurettes").strip()
            raw_extra_title = str(res.get("title") or cur_item.source_path.stem or "Featurette").strip()
            parent_title = (
                sanitize_filename(str(res.get("show_title") or cur_item.match_result.title or raw_extra_title))
                or "Unknown"
            )
            if res.get("is_movie") is not None:
                cur_item.match_result.is_movie = bool(res["is_movie"])
            cur_item.match_result.title = parent_title
            if res.get("year"):
                cur_item.match_result.year = int(res["year"])
            cur_item.match_result.extra_category = extra_cat
            cur_item.match_result.episode_title = sanitize_filename(raw_extra_title) or "Featurette"
            cur_item.match_result.season_num = None
            cur_item.match_result.episode_num = None
            cur_item.match_result.episode_end_num = None
            cur_item.match_result.part_num = None
            if res.get("tmdb_id") is not None:
                cur_item.match_result.tmdb_id = int(res["tmdb_id"])
            if res.get("tvdb_id") is not None:
                cur_item.match_result.tvdb_id = int(res["tvdb_id"])
            cur_item.match_result.confidence = res_conf
            cur_item.match_result.is_verified = True
            cur_item.match_result.requires_escalation = False
            cur_item.match_result.method = f"{tier_lbl} [{extra_cat}]{tok_str} ({reasoning[:55]})"
            if cur_item.match_result.confidence_breakdown:
                cur_item.match_result.confidence_breakdown.final_score = res_conf
                cur_item.match_result.confidence_breakdown.verdict = "AUTO_MATCH"
                cur_item.match_result.confidence_breakdown.escalation_reasoning = reasoning
            restaged_ex = self.pipeline.restage_item(cur_item, cur_item.match_result)
            self._update_entry_status(
                restaged_ex.source_path,
                "staged",
                self._staged_status_badge(restaged_ex),
                100.0,
                staged_item=restaged_ex,
                force_broadcast=True,
                working_uid=restaged_ex.working_uid,
            )
            self.log(
                f"✅ {tier_lbl}{tok_str} Classified Extra [{extra_cat}]: {restaged_ex.canonical_stem} "
                f"({int(res_conf * 100)}%) — {reasoning}"
            )
            return True

        # Topologies 3-5: `single`, `multi_episode`, `part_continuation`
        selected_cand = None
        matched_by_title = False
        if res.get("title"):
            from redroom.core.antigravity_bridge import clean_ai_episode_title

            norm_t = (
                clean_ai_episode_title(
                    str(res.get("title") or ""),
                    str(res.get("show_title") or cur_item.match_result.title or ""),
                )
                .strip()
                .lower()
            )
            if norm_t:
                for c in cur_item.match_result.candidates_ranked:
                    if c.get("ai_recommended"):
                        continue
                    ct_raw = str(c.get("title") or c.get("name") or "").strip()
                    ct_norm = clean_ai_episode_title(ct_raw, str(c.get("show_title") or "")).strip().lower()
                    if ct_norm == norm_t:
                        selected_cand = c
                        matched_by_title = True
                        break
                    if "/" in ct_raw or ";" in ct_raw:
                        parts = [
                            clean_ai_episode_title(p, str(c.get("show_title") or "")).strip().lower()
                            for p in re.split(r"[/;]", ct_raw)
                        ]
                        if norm_t in parts:
                            selected_cand = c
                            matched_by_title = True
                            break

        if selected_cand is None and isinstance(res.get("matched_candidate"), dict):
            selected_cand = res.get("matched_candidate")

        if selected_cand is None and matched_id and matched_id not in ("Unknown", "NONE", "null", "None"):
            for c in cur_item.match_result.candidates_ranked:
                c_id = str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
                if c_id == matched_id or str(c.get("episode_number")) == matched_id:
                    selected_cand = c
                    break

        if selected_cand is None:
            has_explicit_tv = res.get("episode_number") is not None and bool(
                res.get("show_title") or cur_item.match_result.title
            )
            has_explicit_movie = bool(res.get("is_movie")) and bool(res.get("title"))
            if has_explicit_tv or has_explicit_movie:
                synth_id = (
                    matched_id
                    if matched_id not in ("", "Unknown", "NONE", "null", "None")
                    else (
                        f"S{int(res.get('season_number') or cur_item.match_result.season_num or 1):02d}"
                        f"E{int(res['episode_number']):02d}"
                        if has_explicit_tv
                        else "AI_MOVIE"
                    )
                )
                selected_cand = {
                    "id": synth_id,
                    "is_movie": False if has_explicit_tv else bool(res.get("is_movie", False)),
                    "show_title": res.get("show_title") or cur_item.match_result.title,
                    "title": res.get("title") or "",
                    "year": res.get("year") or cur_item.match_result.year,
                    "season_number": res.get("season_number") or cur_item.match_result.season_num or 1,
                    "episode_number": res.get("episode_number"),
                    "tmdb_id": res.get("tmdb_id"),
                    "tvdb_id": res.get("tvdb_id"),
                }

        if selected_cand is None:
            return False

        if res.get("episode_number") is not None and not bool(res.get("is_movie", False)):
            cur_item.match_result.is_movie = False
        elif "is_movie" in selected_cand and selected_cand["is_movie"] is not None:
            cur_item.match_result.is_movie = bool(selected_cand["is_movie"])
        elif res.get("is_movie") is not None:
            cur_item.match_result.is_movie = bool(res["is_movie"])

        cur_item.match_result.extra_category = None
        if not cur_item.match_result.is_movie:
            if res.get("show_title"):
                cur_item.match_result.title = str(res["show_title"])
            elif selected_cand.get("show_title"):
                cur_item.match_result.title = str(selected_cand["show_title"])
            if selected_cand.get("year"):
                cur_item.match_result.year = int(selected_cand["year"])
            elif res.get("year"):
                cur_item.match_result.year = int(res["year"])
            if matched_by_title and selected_cand.get("season_number") is not None:
                cur_item.match_result.season_num = int(selected_cand["season_number"])
            elif res.get("season_number") is not None:
                cur_item.match_result.season_num = int(res["season_number"])
            elif selected_cand.get("season_number") is not None:
                cur_item.match_result.season_num = int(selected_cand["season_number"])
            if matched_by_title and selected_cand.get("episode_number") is not None:
                cur_item.match_result.episode_num = int(selected_cand["episode_number"])
            elif res.get("episode_number") is not None:
                cur_item.match_result.episode_num = int(res["episode_number"])
            elif selected_cand.get("episode_number") is not None:
                cur_item.match_result.episode_num = int(selected_cand["episode_number"])

            resolved_ep_title = self._resolve_clean_episode_title(
                raw_title=str(res.get("title") or selected_cand.get("title") or selected_cand.get("name") or ""),
                show_title=str(cur_item.match_result.title or ""),
                season_num=cur_item.match_result.season_num,
                episode_num=cur_item.match_result.episode_num,
                candidates=cur_item.match_result.candidates_ranked,
                tmdb_id=res.get("tmdb_id") or selected_cand.get("tmdb_id") or cur_item.match_result.tmdb_id,
            )
            if resolved_ep_title:
                cur_item.match_result.episode_title = resolved_ep_title

            cur_item.match_result.episode_end_num = (
                int(res["episode_end_number"])
                if (rtype == "multi_episode" and res.get("episode_end_number") is not None)
                else None
            )
            cur_item.match_result.part_num = (
                int(res["part_number"])
                if (res.get("part_number") is not None and int(res["part_number"]) >= 1)
                else None
            )
        else:
            if selected_cand.get("title") or res.get("title"):
                cur_item.match_result.title = selected_cand.get("title") or res.get("title")
            if selected_cand.get("year") or res.get("year"):
                cur_item.match_result.year = int(selected_cand.get("year") or res.get("year"))
            cur_item.match_result.season_num = None
            cur_item.match_result.episode_num = None
            cur_item.match_result.episode_end_num = None
            cur_item.match_result.episode_title = None
            cur_item.match_result.part_num = (
                int(res["part_number"])
                if (res.get("part_number") is not None and int(res["part_number"]) >= 1)
                else None
            )

        cur_item.match_result.tmdb_id = (
            res.get("tmdb_id") or selected_cand.get("tmdb_id") or cur_item.match_result.tmdb_id
        )
        cur_item.match_result.tvdb_id = (
            res.get("tvdb_id") or selected_cand.get("tvdb_id") or cur_item.match_result.tvdb_id
        )
        cur_item.match_result.confidence = res_conf
        cur_item.match_result.is_verified = True
        cur_item.match_result.requires_escalation = False
        cur_item.match_result.method = f"{tier_lbl}{tok_str} ({reasoning[:60]}...)"
        if cur_item.match_result.confidence_breakdown:
            cur_item.match_result.confidence_breakdown.final_score = res_conf
            cur_item.match_result.confidence_breakdown.verdict = "AUTO_MATCH"
            cur_item.match_result.confidence_breakdown.escalation_reasoning = reasoning

        restaged = self.pipeline.restage_item(cur_item, cur_item.match_result)
        self._update_entry_status(
            restaged.source_path,
            "staged",
            self._staged_status_badge(restaged),
            100.0,
            staged_item=restaged,
            force_broadcast=True,
            working_uid=restaged.working_uid,
        )
        self.log(f"✅ {tier_lbl}{tok_str} Resolved: {restaged.canonical_stem} ({int(res_conf * 100)}%) — {reasoning}")
        if auto_stitch and restaged.match_result.part_num is not None:
            self.stitch_split_episode_parts()
        return True

    def _run_consult_worker(
        self,
        cur_item: StagedItem,
        force_split: bool = False,
        tier4_unleashed: bool = False,
        max_tier_cap: int | None = None,
        force_recheck: bool = False,
    ) -> dict[str, Any]:
        key = self._entry_key(cur_item.source_path, cur_item.working_uid)
        was_already_verified = bool(cur_item.match_result.is_verified)
        prev_conf = float(cur_item.match_result.confidence or 0.0)
        with self._lock:
            ent = self.queue_entries.get(key)
            if ent:
                ent.consulting = True
        self.broadcast_queue(force=True)

        try:
            consult_banner = "🔬 [Tier 4 Uncapped]" if tier4_unleashed else "[Consult AI]"
            subs_n = len(cur_item.subtitles_generated or [])
            self.log(
                f"{consult_banner} Starting evaluation on '{cur_item.source_path.name}' "
                f"({cur_item.runtime_seconds / 60.0:.1f}m | Current={round(prev_conf * 100)}% "
                f"{'Verified' if was_already_verified else 'Unverified'} | Subs={subs_n} | "
                f"SplitOverride={bool(force_split or tier4_unleashed)} | ForceRecheck={force_recheck})..."
            )
            self._set_track_progress(
                "solver",
                f"{consult_banner} Evaluating {cur_item.source_path.name}...",
                15.0,
                batch_label=f"{consult_banner}: {cur_item.source_path.name}",
                active=True,
            )
            refreshed: dict[str, Any] = {}
            try:
                refreshed = self.pipeline.refresh_candidates_for_item(cur_item) or {}
            except Exception as ref_err:
                self.log(
                    f"[Warning] Candidate refresh skipped for {cur_item.source_path.name}: {ref_err}", level="WARN"
                )

            est_eps_check = int(
                refreshed.get("estimated_episodes") or max(2, round(float(cur_item.runtime_seconds or 0.0) / 1500.0))
            )
            has_redundant_c_siblings = self.pipeline.has_individual_disc_episode_siblings(
                cur_item.source_path,
                expected_episode_count=est_eps_check,
            )
            cand_count = len(refreshed.get("candidates") or cur_item.match_result.candidates_ranked or [])
            diag_windows = [k for k, v in (cur_item.dialogue_samples or {}).items() if str(v or "").strip()]
            self.log(
                f"  {consult_banner} Evidence context: {cand_count} TMDB candidate(s), "
                f"dialogue={diag_windows or ['none']}, "
                f"unsplit_compilation={bool(refreshed.get('is_unsplit_compilation'))}, "
                f"c_siblings={has_redundant_c_siblings}."
            )
            if (
                refreshed.get("is_unsplit_compilation")
                and has_redundant_c_siblings
                and not force_split
                and not tier4_unleashed
            ):
                est_eps = int(refreshed.get("estimated_episodes") or 2)
                if refreshed.get("clean_title"):
                    cur_item.match_result.title = refreshed["clean_title"]
                cur_item.match_result.is_verified = False
                cur_item.match_result.requires_escalation = True
                cur_item.match_result.confidence = min(float(cur_item.match_result.confidence or 0.0), 0.35)
                cur_item.match_result.method = (
                    f"Redundant Play-All Compilation (~{est_eps} eps — C1..Cn tracks already present on disc)"
                )
                if cur_item.staged_dir.exists():
                    (cur_item.staged_dir / ".staged_meta.json").write_text(
                        json.dumps(cur_item.to_dict(), indent=2), encoding="utf-8"
                    )
                self._update_entry_status(
                    cur_item.source_path,
                    "staged",
                    self._staged_status_badge(cur_item),
                    100.0,
                    staged_item=cur_item,
                    force_broadcast=True,
                    working_uid=cur_item.working_uid,
                )
                self.log(
                    f"⚠️ {consult_banner} '{cur_item.source_path.name}' ({cur_item.runtime_seconds / 60.0:.1f}m) "
                    "is a redundant "
                    f"Play-All compilation (~{est_eps} eps) with C1..Cn siblings already present on disc.",
                    level="WARN",
                )
                return {"ok": True, "verified": False, "reason": "playall_compilation"}

            refreshed_match = refreshed.get("match_result")
            if (
                not force_recheck
                and not tier4_unleashed
                and refreshed_match is not None
                and refreshed_match.is_verified
                and float(refreshed_match.confidence or 0.0) >= self.config.confidence_threshold
            ):
                restaged = self.pipeline.restage_item(cur_item, refreshed_match)
                self._update_entry_status(
                    restaged.source_path,
                    "staged",
                    self._staged_status_badge(restaged),
                    100.0,
                    staged_item=restaged,
                    force_broadcast=True,
                    working_uid=restaged.working_uid,
                )
                self.log(
                    f"✅ {consult_banner} Self-Healed & Verified (0 tokens): {restaged.canonical_stem} "
                    f"({int(restaged.match_result.confidence * 100)}%)"
                )
                if not self.folder_solver_running:
                    self._promote_verified_if_auto_enabled(f"Consult Self-Healed: {restaged.canonical_stem}")
                return {"ok": True, "verified": True, "method": "self_healed"}
            if force_recheck or tier4_unleashed:
                self.log(
                    f"  {consult_banner} Running live AI consultation pass on '{cur_item.source_path.name}' "
                    f"(bypassing 0-token cache per manual request)..."
                )

            fresh_candidates = refreshed.get("candidates") or []
            if fresh_candidates:
                if refreshed_match is not None and not (was_already_verified and force_recheck):
                    cur_item.match_result = refreshed_match
                cur_item.match_result.candidates_ranked = fresh_candidates
                cur_item.consultation_brief = None

            brief = cur_item.consultation_brief
            if force_recheck or not (brief and brief.get("candidates")):
                _, disc_tag, _ = self.pipeline.prober.extract_tags_from_name(cur_item.source_path.name)
                brief = self.antigravity.build_micro_prompt(
                    show_or_movie_hint=refreshed.get("clean_title") or cur_item.match_result.title,
                    filename=cur_item.source_path.name,
                    runtime_seconds=cur_item.runtime_seconds,
                    dialogue_samples=cur_item.dialogue_samples,
                    candidates=cur_item.match_result.candidates_ranked,
                    disc_tag=disc_tag,
                )
                cur_item.consultation_brief = brief

            def _consult_progress(msg: str, pct: float) -> None:
                clean_msg = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", str(msg or "")).strip()
                self._set_track_progress(
                    "solver",
                    clean_msg,
                    pct,
                    batch_label=f"{consult_banner}: {cur_item.source_path.name}",
                    active=True,
                )

            cfg_ai_mode = str(getattr(self.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
            if tier4_unleashed:
                manual_mode = "tier4"
                eff_max_override: int | None = 4
                eff_min_tier = 4
            else:
                manual_mode = "micro" if cfg_ai_mode == "micro" else ("tier4" if cfg_ai_mode == "tier4" else "tiered")
                eff_max_override = max_tier_cap
                eff_min_tier = 1

            folder_ctx = self._build_folder_context_payload(cur_item.source_path)
            res = self.antigravity.consult(
                brief,
                progress_callback=_consult_progress,
                current_pct=60.0,
                escalation_mode=manual_mode,
                target_confidence=self.config.confidence_threshold,
                source_path=cur_item.source_path,
                staged_dir=cur_item.staged_dir,
                staged_mkv=cur_item.staged_mkv,
                tmdb_client=self.pipeline.tmdb,
                folder_items=folder_ctx,
                allow_compilation_split=True,
                warn_if_unauthenticated=True,
                max_tier_override=eff_max_override,
                min_tier=eff_min_tier,
            )

            self.pipeline._pin_ai_candidate_suggestion(
                cur_item.match_result,
                res,
                refreshed.get("candidates") or cur_item.match_result.candidates_ranked,
            )
            default_lbl = (
                "Antigravity Tier 4 Uncapped Forensics" if tier4_unleashed else "Antigravity Manual Consultation"
            )
            if self._apply_ai_resolution_to_item(cur_item, res, default_label=default_lbl, force_split=force_split):
                is_ver = not bool(res.get("_deduped_all_redundant"))
                if is_ver and not self.folder_solver_running:
                    self._promote_verified_if_auto_enabled(f"Consult AI: {cur_item.source_path.name}")
                return {
                    "ok": True,
                    "verified": is_ver,
                    "deduped_redundant": bool(res.get("_deduped_all_redundant")),
                    "result": res,
                }

            reasoning = str(res.get("reasoning", "") or "Insufficient evidence")
            res_conf = float(res.get("confidence", 0.0) or 0.0)
            tier_tag = str(res.get("tier_label") or ("Tier 4 Uncapped" if tier4_unleashed else "Antigravity"))
            if (
                was_already_verified
                and force_recheck
                and str(res.get("matched_id") or "") in ("", "Unknown", "NONE", "null", "None")
            ):
                self.log(
                    f"\u2139\ufe0f {consult_banner} Re-check returned no overriding match ({reasoning}); "
                    f"preserving verified identity '{cur_item.canonical_stem}' ({round(prev_conf * 100)}%)."
                )
                return {"ok": True, "verified": True, "preserved_verified": True, "result": res}
            cur_item.match_result.confidence = min(float(cur_item.match_result.confidence or 0.0), max(0.25, res_conf))
            cur_item.match_result.is_verified = False
            cur_item.match_result.requires_escalation = True
            if refreshed.get("is_unsplit_compilation") or "play-all" in str(cur_item.match_result.method or "").lower():
                est_eps_hold = int(refreshed.get("estimated_episodes") or 2)
                if refreshed.get("clean_title"):
                    cur_item.match_result.title = refreshed["clean_title"]
                cur_item.match_result.method = (
                    f"Unsplit Play-All Compilation (~{est_eps_hold} eps) — {tier_tag} Review Needed ({reasoning[:48]})"
                )
            else:
                cur_item.match_result.method = f"{tier_tag} Review Needed ({reasoning[:60]})"
            if cur_item.staged_dir.exists():
                (cur_item.staged_dir / ".staged_meta.json").write_text(
                    json.dumps(cur_item.to_dict(), indent=2), encoding="utf-8"
                )
            self._update_entry_status(
                cur_item.source_path,
                "staged",
                self._staged_status_badge(cur_item),
                100.0,
                staged_item=cur_item,
                force_broadcast=True,
                working_uid=cur_item.working_uid,
            )
            self.log(
                f"⚠️ {consult_banner} Held '{cur_item.source_path.name}' below "
                f"{int(self.config.confidence_threshold * 100)}% "
                f"threshold ({int(res_conf * 100)}%): {reasoning}",
                level="WARN",
            )
            return {"ok": True, "verified": False, "result": res}
        except Exception as exc:
            self.log(f"[Error] Consult AI failed for {cur_item.source_path.name}: {exc}", level="ERROR")
            return {"ok": False, "error": str(exc)}
        finally:
            with self._lock:
                ent = self.queue_entries.get(key)
                if ent:
                    ent.consulting = False
            self._set_track_progress(
                "solver",
                f"{consult_banner} Complete",
                100.0,
                batch_label=f"{consult_banner}: Complete",
                active=False,
            )
            self.broadcast_queue(force=True)

    def consult_item(
        self,
        item_id: str,
        wait: bool = False,
        force_split: bool = False,
        tier4_unleashed: bool = False,
        force_recheck: bool = False,
    ) -> dict[str, Any]:
        entry = self._find_entry_by_id(item_id)
        if entry is None or entry.staged_item is None:
            return {"ok": False, "error": f"Staged item '{item_id}' not found."}
        if entry.consulting:
            return {"ok": True, "started": False, "message": "Consultation already in progress."}
        if not self.scan_running:
            self.config.reset_abort_flag()
            self.pipeline.cancel_requested = False
        item = entry.staged_item
        if wait:
            return self._run_consult_worker(
                item,
                force_split=force_split,
                tier4_unleashed=tier4_unleashed,
                force_recheck=force_recheck,
            )
        threading.Thread(
            target=self._run_consult_worker,
            args=(item, force_split, tier4_unleashed, None, force_recheck),
            daemon=True,
            name="rr-consult-t4" if tier4_unleashed else "rr-consult",
        ).start()
        return {
            "ok": True,
            "started": True,
            "item_id": item_id,
            "tier4_unleashed": tier4_unleashed,
            "force_recheck": force_recheck,
        }

    def test_ai_connection(self) -> dict[str, Any]:
        """Executes a live Antigravity runtime & credential health check (`POST /api/v1/ai/test`)."""
        with self._lock:
            any_consulting = any(ent.consulting for ent in self.queue_entries.values())
            if not self.scan_running and not self.folder_solver_running and not any_consulting:
                self.config.reset_abort_flag()
        res = self.antigravity.test_connection()
        lbl = (
            res.get("backend_label")
            or (res.get("runtime") or {}).get("status_label")
            or res.get("backend")
            or "AI Backend"
        )
        if res.get("ok"):
            self.log(f"✅ [AI Connection Test] {lbl} verified in {res.get('latency_ms', 0)}ms — {res.get('message')}")
        else:
            self.log(f"⚠️ [AI Connection Test] {lbl}: {res.get('message')}", level="WARN")
        return res

    def solve_folder_with_ai(self, wait: bool = False, tier4_unleashed: bool = False) -> dict[str, Any]:
        """Launches the holistic Antigravity Folder Topology Solver (Tier 3 or Uncapped Tier 4) across staged
        folders with unverified items.

        Already-verified items (`is_verified == True`, i.e. >= threshold) are NEVER re-solved — zero tokens wasted
        on solved items;
        they are passed only as read-only fixed anchors to deduce ordering and missing episode gaps.
        """
        with self._lock:
            if self.folder_solver_running:
                return {"ok": False, "error": "Holistic Folder Solver is already running."}
            if not self.scan_running:
                self.config.reset_abort_flag()
                self.pipeline.cancel_requested = False

            folders_map: dict[str, list[StagedItem]] = {}
            for it in self.staged_items:
                if it.staged_dir.exists():
                    try:
                        resolved_parent = it.source_path.resolve().parent
                    except OSError:
                        resolved_parent = it.source_path.parent
                    f_key = self._queue_key(resolved_parent)
                    folders_map.setdefault(f_key, []).append(it)

            target_folders: list[tuple[str, list[StagedItem], list[StagedItem]]] = []
            for f_key, f_items in folders_map.items():
                unresolved = [
                    it
                    for it in f_items
                    if (not it.match_result.is_verified)
                    and "already verified/promoted" not in (it.match_result.method or "").lower()
                    and not (
                        "play-all" in (it.match_result.method or "").lower()
                        and self.pipeline.has_individual_disc_episode_siblings(
                            it.source_path,
                            expected_episode_count=max(2, round(float(it.runtime_seconds or 0.0) / 1500.0)),
                        )
                    )
                ]
                if unresolved:
                    target_folders.append((f_key, f_items, unresolved))

            if not target_folders:
                return {
                    "ok": True,
                    "started": False,
                    "resolved_count": 0,
                    "stitched_count": 0,
                    "tier4_unleashed": tier4_unleashed,
                    "message": "All non-redundant staged items are already verified.",
                }

            self.folder_solver_running = True
            for _, _, unres_list in target_folders:
                for u_it in unres_list:
                    ent = self.queue_entries.get(self._entry_key(u_it.source_path, u_it.working_uid))
                    if ent:
                        ent.consulting = True

        self.broadcast_queue(force=True)
        solver_badge = "Tier 4 Deep Scan" if tier4_unleashed else "Folder AI Solver"
        solver_icon = "🔬" if tier4_unleashed else "🧠"

        def _folder_worker() -> dict[str, Any]:
            resolved_count = 0
            total_stitched = 0
            total_tokens = 0
            folders_processed = 0
            try:
                for idx_f, (_, f_items, unres_list) in enumerate(target_folders, start=1):
                    if self.pipeline.cancel_requested or getattr(self.config, "abort_subprocesses", False):
                        break
                    folders_processed += 1
                    try:
                        folder_name = f_items[0].source_path.resolve().parent.name
                    except OSError:
                        folder_name = f_items[0].source_path.parent.name
                    if not folder_name or folder_name in (".", "Unknown"):
                        folder_name = f_items[0].staged_dir.parent.name or "Staged Folder"
                    self.log(
                        f"{solver_icon} [{solver_badge}] Analyzing folder [{idx_f}/{len(target_folders)}] "
                        f"'{folder_name}' "
                        f"({len(unres_list)} unresolved / {len(f_items)} total tracks — skipping "
                        f"{len(f_items) - len(unres_list)} already-verified anchor(s))..."
                    )
                    self._set_track_progress(
                        "solver",
                        f"{solver_icon} {solver_badge}: {folder_name} ({len(unres_list)} unresolved)...",
                        min(90.0, 10.0 + ((idx_f - 1) / max(1, len(target_folders))) * 75.0),
                        batch_label=solver_badge,
                        active=True,
                    )

                    shared_cands: list[dict[str, Any]] = []
                    seen_c_ids: set[str] = set()
                    for it_c in f_items:
                        for c in it_c.match_result.candidates_ranked or []:
                            cid = str(
                                c.get("id")
                                or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}"
                            )
                            if cid not in seen_c_ids:
                                seen_c_ids.add(cid)
                                shared_cands.append(c)

                    if not shared_cands:
                        try:
                            ref_data = self.pipeline.refresh_candidates_for_item(unres_list[0]) or {}
                            shared_cands = list(ref_data.get("candidates") or [])
                        except Exception:
                            shared_cands = []

                    if shared_cands:
                        for u_it in unres_list:
                            if not u_it.match_result.candidates_ranked:
                                u_it.match_result.candidates_ranked = list(shared_cands)

                    folder_payload = self._build_folder_context_payload(f_items[0].source_path)
                    solve_out = self.antigravity.solve_folder(
                        folder_items_payload=folder_payload,
                        shared_candidates=shared_cands,
                        tmdb_client=self.pipeline.tmdb,
                        progress_callback=lambda msg, pct: self._set_track_progress(
                            "solver", msg, pct, batch_label=solver_badge, active=True
                        ),
                        target_confidence=self.config.confidence_threshold,
                        unleashed_tier4=tier4_unleashed,
                    )
                    res_map = solve_out.get("resolutions") or {}
                    tok = int(solve_out.get("tokens_used", 0) or 0)
                    total_tokens += tok
                    if solve_out.get("backend") == "offline_folder_solver":
                        lbl = "Antigravity Folder Topology Solver"
                    elif tier4_unleashed:
                        lbl = "Antigravity Tier 4 Uncapped Folder Forensics"
                    else:
                        lbl = "Antigravity Tier 3 Folder Solver"

                    # Sort unresolved tracks so standalone items are applied BEFORE split_segments Play-All
                    # compilations,
                    # ensuring newly-verified standalone episodes are recognized and deduped during Play-All splitting.
                    def _resolution_order_key(item_obj: StagedItem, rmap: dict[str, Any] = res_map) -> tuple[int, str]:
                        bk = (
                            f"{item_obj.source_path.name}#{item_obj.working_uid}"
                            if item_obj.working_uid
                            else item_obj.source_path.name
                        )
                        ro = rmap.get(bk) or rmap.get(item_obj.source_path.name) or {}
                        rt = (
                            str(ro.get("resolution_type") or "single").strip().lower()
                            if isinstance(ro, dict)
                            else "single"
                        )
                        return (1 if rt == "split_segments" else 0, item_obj.source_path.name.lower())

                    ordered_unres = sorted(unres_list, key=_resolution_order_key)
                    tok_attached = False
                    for u_it in ordered_unres:
                        b_key = (
                            f"{u_it.source_path.name}#{u_it.working_uid}" if u_it.working_uid else u_it.source_path.name
                        )
                        r_obj = res_map.get(b_key) or res_map.get(u_it.source_path.name)
                        if not isinstance(r_obj, dict):
                            continue
                        r_copy = dict(r_obj)
                        if tok > 0 and not tok_attached:
                            r_copy["tokens_used"] = tok
                            tok_attached = True
                        if self._apply_ai_resolution_to_item(u_it, r_copy, default_label=lbl, auto_stitch=False):
                            resolved_count += 1

                    # In Uncapped Tier 4 mode, run dedicated per-item Tier 4 forensic loop on any holdouts still <
                    # threshold
                    if (
                        tier4_unleashed
                        and not self.pipeline.cancel_requested
                        and not getattr(self.config, "abort_subprocesses", False)
                    ):
                        remaining_holdouts = [
                            u_it
                            for u_it in unres_list
                            if u_it.staged_dir.exists()
                            and not u_it.match_result.is_verified
                            and "already verified/promoted" not in (u_it.match_result.method or "").lower()
                        ]
                        for h_it in remaining_holdouts:
                            if self.pipeline.cancel_requested or getattr(self.config, "abort_subprocesses", False):
                                break
                            sub_res = self._run_consult_worker(h_it, tier4_unleashed=True)
                            sub_tok = int(((sub_res.get("result") or {}).get("tokens_used", 0)) or 0)
                            total_tokens += sub_tok
                            if sub_res.get("verified"):
                                resolved_count += 1

                    if getattr(self.config, "multipart_handling_mode", "merge") == "merge":
                        total_stitched += self.stitch_split_episode_parts()

                self._set_track_progress(
                    "solver",
                    f"{solver_badge} complete — resolved {resolved_count} track(s)"
                    + (f", stitched {total_stitched} cross-file episode(s)." if total_stitched else "."),
                    100.0,
                    batch_label=f"{solver_badge}: Complete",
                    active=False,
                )
                self.log(
                    f"✅ [{solver_badge}] Complete — resolved {resolved_count} item(s), "
                    f"stitched {total_stitched} cross-file episode(s) ({total_tokens} tokens)."
                )
                self._promote_verified_if_auto_enabled(f"{solver_badge} Complete")
                return {
                    "ok": True,
                    "started": True,
                    "tier4_unleashed": tier4_unleashed,
                    "folders_processed": folders_processed,
                    "resolved_count": resolved_count,
                    "stitched_count": total_stitched,
                    "tokens_used": total_tokens,
                }
            except Exception as exc:
                self.log(f"[Error] {solver_badge} failed: {exc}", level="ERROR")
                self._set_track_progress(
                    "solver",
                    f"{solver_badge} error: {exc}",
                    0.0,
                    batch_label=solver_badge,
                    active=False,
                )
                return {"ok": False, "error": str(exc)}
            finally:
                with self._lock:
                    self.folder_solver_running = False
                    for ent in self.queue_entries.values():
                        ent.consulting = False
                self._set_track_progress("solver", "", 0.0, active=False)
                self.broadcast_queue(force=True)
                self._set_progress(self.progress_text, self.progress_pct)

        if wait:
            return _folder_worker()
        threading.Thread(
            target=_folder_worker,
            daemon=True,
            name="rr-tier4-folder" if tier4_unleashed else "rr-folder-solver",
        ).start()
        return {
            "ok": True,
            "started": True,
            "tier4_unleashed": tier4_unleashed,
            "folders_queued": len(target_folders),
        }

    def manual_override_item(self, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Re-stages an item to an explicit user-confirmed TMDB Movie, TV Episode / Special, or Featurette at 100%
        confidence.
        """
        entry = self._find_entry_by_id(item_id)
        if entry is None or entry.staged_item is None:
            return {"ok": False, "error": f"Staged item '{item_id}' not found."}

        item = entry.staged_item
        is_movie = bool(payload.get("is_movie", False))
        title = sanitize_filename(str(payload.get("title") or item.match_result.title or "Unknown")) or "Unknown"
        year = int(payload.get("year") or item.match_result.year or 2000)
        tmdb_id = payload.get("tmdb_id") if payload.get("tmdb_id") is not None else item.match_result.tmdb_id
        tvdb_id = payload.get("tvdb_id") if payload.get("tvdb_id") is not None else item.match_result.tvdb_id
        edition_tag = (
            str(
                payload.get("edition_tag")
                if payload.get("edition_tag") is not None
                else (item.match_result.edition_tag or "")
            ).strip()
            or None
        )
        source_type = str(payload.get("source_type") or item.match_result.source_type or "BR").strip()
        extra_category = str(payload.get("extra_category") or "").strip() or None
        episode_end_num = int(payload["episode_end_num"]) if payload.get("episode_end_num") is not None else None
        part_num = int(payload["part_num"]) if payload.get("part_num") is not None else None

        season_num: int | None = None
        episode_num: int | None = None
        episode_title: str | None = None
        if extra_category:
            raw_ep_title = str(
                payload.get("episode_title") or item.match_result.episode_title or item.source_path.stem
            ).strip()
            episode_title = sanitize_filename(raw_ep_title) or "Featurette"
        elif not is_movie:
            season_num = int(
                payload.get("season_num")
                if payload.get("season_num") is not None
                else (item.match_result.season_num or 1)
            )
            episode_num = int(
                payload.get("episode_num")
                if payload.get("episode_num") is not None
                else (item.match_result.episode_num or 1)
            )
            raw_ep_title = str(payload.get("episode_title") or item.match_result.episode_title or "").strip()
            episode_title = (
                self._resolve_clean_episode_title(
                    raw_title=raw_ep_title,
                    show_title=title,
                    season_num=season_num,
                    episode_num=episode_num,
                    candidates=item.match_result.candidates_ranked,
                    tmdb_id=int(tmdb_id) if tmdb_id else None,
                )
                or sanitize_filename(raw_ep_title)
                or f"Episode {episode_num}"
            )

        new_bd = ConfidenceBreakdown(
            base_score=1.0,
            final_score=1.0,
            runtime_score=1.0,
            name_score=1.0,
            dialogue_score=1.0,
            sequence_score=1.0,
            verdict="MANUAL_OVERRIDE",
            escalation_reasoning="Manually matched & confirmed by user in Redroom Match Inspector.",
        )
        new_match = MatchResult(
            matched=True,
            confidence=1.0,
            is_verified=True,
            requires_escalation=False,
            is_movie=is_movie,
            title=title,
            year=year,
            season_num=season_num,
            episode_num=episode_num,
            episode_end_num=episode_end_num,
            part_num=part_num,
            extra_category=extra_category,
            episode_title=episode_title,
            tmdb_id=int(tmdb_id) if tmdb_id else None,
            tvdb_id=int(tvdb_id) if tvdb_id else None,
            source_type=source_type,
            edition_tag=edition_tag,
            method="Manual Match Override (User Confirmed • 100%)",
            candidates_ranked=list(item.match_result.candidates_ranked or []),
            confidence_breakdown=new_bd,
        )
        restaged = self.pipeline.restage_item(item, new_match)
        self._update_entry_status(
            restaged.source_path,
            "staged",
            self._staged_status_badge(restaged),
            100.0,
            staged_item=restaged,
            force_broadcast=True,
            working_uid=restaged.working_uid,
        )
        self.log(
            f"🎯 [Manual Override] Matched '{restaged.source_path.name}' -> {restaged.canonical_stem} (100% Verified)"
        )
        e_key = self._entry_key(restaged.source_path, restaged.working_uid)
        serialized_item = self._serialize_entry(self.queue_entries[e_key])
        self._promote_verified_if_auto_enabled(f"Manual Override: {restaged.canonical_stem}")
        return {"ok": True, "item": serialized_item}

    def search_tmdb_candidates(
        self,
        query: str,
        media_type: str = "tv",
        season_num: int = 1,
        year: int | None = None,
    ) -> dict[str, Any]:
        """Interactive TMDB search for the Match Inspector & Manual Override tab."""
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "Search query is required.", "results": []}

        m_type = (media_type or "tv").strip().lower()
        if m_type == "movie":
            movies = self.pipeline.tmdb.search_movie_resilient([q], primary_release_year=year)[:10]
            out_movies = []
            for m in movies:
                m_id = m.get("id")
                details = self.pipeline.tmdb.get_movie_details(m_id) if m_id else {}
                rel = str(m.get("release_date") or details.get("release_date") or "")
                yr = int(rel.split("-")[0]) if rel and rel.split("-")[0].isdigit() else (year or 2000)
                out_movies.append(
                    {
                        "is_movie": True,
                        "tmdb_id": m_id,
                        "title": m.get("title") or m.get("original_title") or q,
                        "year": yr,
                        "runtime_min": details.get("runtime") or m.get("runtime") or 0,
                        "overview": m.get("overview") or details.get("overview") or "",
                    }
                )
            return {"ok": True, "media_type": "movie", "results": out_movies}

        shows = self.pipeline.tmdb.search_tv_resilient([q], first_air_date_year=year, required_season=season_num)[:5]
        out_shows = []
        for sh in shows:
            sh_id = sh.get("id")
            if not sh_id:
                continue
            fad = str(sh.get("first_air_date") or "")
            yr = int(fad.split("-")[0]) if fad and fad.split("-")[0].isdigit() else (year or 2000)
            ext = self.pipeline.tmdb.get_tv_external_ids(sh_id) or {}
            s_data = self.pipeline.tmdb.get_tv_season(sh_id, int(season_num)) or {}
            raw_eps = s_data.get("episodes") or []
            exp_eps = (
                self.pipeline._expand_multi_story_episodes(raw_eps)
                if hasattr(self.pipeline, "_expand_multi_story_episodes")
                else raw_eps
            )
            eps = []
            for ep in exp_eps:
                eps.append(
                    {
                        "id": ep.get("id"),
                        "season_num": int(
                            ep.get("season_number") if ep.get("season_number") is not None else season_num
                        ),
                        "episode_num": int(ep.get("episode_number") or 0),
                        "episode_title": ep.get("name") or f"Episode {ep.get('episode_number')}",
                        "runtime_min": ep.get("runtime") or 0,
                        "overview": ep.get("overview") or "",
                    }
                )
            out_shows.append(
                {
                    "is_movie": False,
                    "tmdb_id": sh_id,
                    "tvdb_id": ext.get("tvdb_id"),
                    "title": sh.get("name") or q,
                    "year": yr,
                    "season_num": int(season_num),
                    "overview": sh.get("overview") or "",
                    "episodes": eps,
                }
            )
        return {"ok": True, "media_type": "tv", "season_num": int(season_num), "results": out_shows}

    def _promote_staged_item_internal(
        self,
        item: StagedItem,
        dest_root: Path,
        conflict_resolution: str | None = None,
        enforce_collision_gate: bool = False,
        preclaimed: bool = False,
        refresh_index: bool = True,
    ) -> dict[str, Any]:
        key = self._entry_key(item.source_path, item.working_uid)
        with self._lock:
            entry = self.queue_entries.get(key)
            if not preclaimed:
                if key in self._promoting_keys or (entry is not None and entry.promoting):
                    return {
                        "crc32": "",
                        "repaired_files": 0,
                        "attempts": 0,
                        "conflict_resolution": conflict_resolution or "",
                        "purged_replaced_files": [],
                        "skipped_concurrent": True,
                    }
                self._promoting_keys.add(key)
            if entry is not None:
                entry.promoting = True
                entry.error_reason = ""
                entry.stage_text = "⏳ Waiting for Promotion Slot..."
        self.broadcast_queue(force=True)

        try:
            with self._promotion_lock:
                with self._lock:
                    # Verify item wasn't already promoted or removed while waiting for _promotion_lock
                    if not item.staged_dir.exists() and not any(
                        self._entry_key(it.source_path, it.working_uid) == key for it in self.staged_items
                    ):
                        return {
                            "crc32": "",
                            "repaired_files": 0,
                            "attempts": 0,
                            "conflict_resolution": conflict_resolution or "",
                            "purged_replaced_files": [],
                            "already_promoted": True,
                        }
                    entry = self.queue_entries.get(key)
                    if entry is not None:
                        entry.promoting = True
                        entry.error_reason = ""
                        entry.stage_text = "🛡️ Promoting & Verifying CRC32..."
                self.broadcast_queue(force=True)

                sz_bytes = 0
                if item.staged_mkv.exists():
                    try:
                        sz_bytes = item.staged_mkv.stat().st_size
                    except OSError:
                        sz_bytes = 0

                def _on_promote_prog(msg: str, pct: float) -> None:
                    with self._lock:
                        ent = self.queue_entries.get(key)
                        if ent is not None:
                            ent.stage_text = msg[:68]
                            ent.pct = max(0.0, min(100.0, float(pct)))
                    self._set_track_progress(
                        "promotion", msg, pct, batch_label=f"Promoting {item.staged_mkv.name}", active=True
                    )
                    self.broadcast_queue(force=False)

                self.log(f"[Promote] Promoting {item.staged_mkv.name} -> {dest_root}...")
                try:
                    self.pipeline.promote_staged_item(
                        item,
                        dest_processed_root=dest_root,
                        progress_callback=_on_promote_prog,
                        conflict_resolution=conflict_resolution,
                        enforce_collision_gate=enforce_collision_gate,
                        refresh_index=refresh_index,
                    )
                except Exception as exc:
                    with self._lock:
                        ent = self.queue_entries.get(key)
                        if ent is not None:
                            ent.promoting = False
                            ent.state = "staged"
                            ent.stage_text = "⚠️ Promote Retry Failed (Staged Safe)"
                            ent.error_reason = str(exc)
                    self.log(
                        f"❌ [Promote Rollback] {exc} (Staged files & source rip preserved safely.)", level="ERROR"
                    )
                    self.broadcast_queue(force=True)
                    raise

                rep = getattr(self.pipeline, "last_promotion_report", None)
                crc_badge = f" [CRC32: {rep.primary_mkv_crc32}]" if (rep and rep.primary_mkv_crc32) else ""
                healed_badge = (
                    f" (auto-healed {rep.repaired_files} file(s))" if (rep and rep.repaired_files > 0) else ""
                )
                purged_badge = (
                    f" (purged {len(rep.purged_replaced_files)} superseded master/MP4/SRT file(s))"
                    if (rep and rep.purged_replaced_files)
                    else ""
                )

                with self._lock:
                    self.staged_items = [
                        it for it in self.staged_items if self._entry_key(it.source_path, it.working_uid) != key
                    ]
                    self.queue_entries.pop(key, None)
                    still_referenced = any(
                        self._queue_key(item.source_path)
                        in {
                            self._queue_key(other.source_path),
                            *(self._queue_key(ap) for ap in (other.additional_source_paths or [])),
                        }
                        for other in self.staged_items
                    )
                    if self.config.keep_source_on_promote and not still_referenced:
                        for sp in [item.source_path, *(item.additional_source_paths or [])]:
                            if sp.exists():
                                self._dismissed_session_sources.append(sp)
                                if self.watcher is not None:
                                    self.watcher.handler.mark_completed(sp)
                    self.session_promoted_count += 1
                    self.session_promoted_bytes += sz_bytes
                    self._history_cache = (0.0, [])
                    self._unified_library_cache = (0.0, [])
                if self.config.keep_source_on_promote:
                    self.log(
                        f"✅ Promoted {item.canonical_stem}.mkv{crc_badge}{healed_badge}{purged_badge} (raw "
                        "source preserved)."
                    )
                else:
                    self.log(
                        f"✅ Promoted {item.canonical_stem}.mkv{crc_badge}{healed_badge}{purged_badge} & cleaned "
                        "unreferenced raw source rip(s)."
                    )
                self.broadcast_queue(force=True)
                return {
                    "crc32": rep.primary_mkv_crc32 if rep else "",
                    "repaired_files": rep.repaired_files if rep else 0,
                    "attempts": rep.total_attempts if rep else 1,
                    "conflict_resolution": rep.conflict_resolution if rep else "",
                    "purged_replaced_files": list(rep.purged_replaced_files) if rep else [],
                }
        finally:
            with self._lock:
                self._promoting_keys.discard(key)
                still_promoting = bool(self._promoting_keys)
            if not still_promoting:
                self._set_track_progress(
                    "promotion", "Promotion complete.", 100.0, batch_label="Transfers: Idle", active=False
                )

    def wait_for_promotions(self, timeout: float = 30.0) -> bool:
        """Waits for all background Watcher auto-promotions queued on `_promotion_executor` to finish."""
        deadline = time.monotonic() + max(0.5, float(timeout))
        while time.monotonic() < deadline:
            with self._lock:
                pending = [f for f in self._promotion_futures if not f.done()]
                active_keys = bool(self._promoting_keys)
            if not pending and not active_keys:
                return True
            time.sleep(0.05)
        return False

    def promote_item(
        self,
        item_id: str,
        force: bool = True,
        conflict_resolution: str | None = None,
    ) -> dict[str, Any]:
        entry = self._find_entry_by_id(item_id)
        if entry is None or entry.staged_item is None:
            return {"ok": False, "error": f"Staged item '{item_id}' not found."}
        item = entry.staged_item
        if not force and not item.match_result.is_verified:
            return {"ok": False, "error": "Item is not verified; pass force=true to promote anyway."}

        res_clean = (conflict_resolution or "").strip().lower()
        if res_clean == "skip":
            rm = self.remove_item(item_id, delete_source=False)
            return {
                "ok": bool(rm.get("ok")),
                "skipped": True,
                "conflict_resolution": "skip",
                "removed": rm.get("removed"),
            }
        if res_clean in ("keep_both", "replace"):
            item.conflict_resolution = res_clean

        effective_res = (item.conflict_resolution or "").strip().lower()
        if (item.collision_type or "none") in ("same_edition", "cross_edition") and effective_res not in (
            "keep_both",
            "replace",
        ):
            return {
                "ok": False,
                "collision_type": item.collision_type,
                "existing_masters": list(item.existing_masters or []),
                "existing_editions": list(item.existing_editions or []),
                "error": (
                    f"Existing library master collision ({item.collision_type}) requires explicit resolution "
                    "('keep_both', 'replace', or 'skip') before promotion."
                ),
            }

        try:
            meta = self._promote_staged_item_internal(
                item,
                self.config.processed_dir,
                conflict_resolution=effective_res or None,
                enforce_collision_gate=True,
            )
            return {"ok": True, "promoted": item.canonical_stem, **meta}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def resolve_item_conflict(
        self,
        item_id: str,
        resolution: str,
        promote_now: bool = False,
    ) -> dict[str, Any]:
        """Records or executes a master collision resolution ('keep_both', 'replace', or 'skip')."""
        res_clean = (resolution or "").strip().lower()
        if res_clean not in ("keep_both", "replace", "skip"):
            return {"ok": False, "error": "resolution must be one of: 'keep_both', 'replace', 'skip'."}

        if res_clean == "skip":
            rm = self.remove_item(item_id, delete_source=False)
            return {
                "ok": bool(rm.get("ok")),
                "skipped": True,
                "conflict_resolution": "skip",
                "removed": rm.get("removed"),
            }

        entry = self._find_entry_by_id(item_id)
        if entry is None or entry.staged_item is None:
            return {"ok": False, "error": f"Staged item '{item_id}' not found."}
        item = entry.staged_item
        item.conflict_resolution = res_clean
        self.pipeline._save_staged_meta(item.staged_dir, item)
        with self._lock:
            entry.stage_text = self._staged_status_badge(item)
        self.broadcast_queue(force=True)
        self.log(f"🛡️ [Conflict Resolution] Set '{item.canonical_stem}' collision policy -> {res_clean}.")

        if promote_now:
            return self.promote_item(item_id, force=True, conflict_resolution=res_clean)

        return {
            "ok": True,
            "item_id": item_id,
            "conflict_resolution": res_clean,
            "item": self._serialize_entry(entry),
        }

    def _promote_verified_if_auto_enabled(self, context_msg: str = "") -> dict[str, Any]:
        """When `auto_promote` is enabled, stitches any multi-part episodes (when in 'merge' mode) and promotes all
        verified staged items.
        """
        if not self.auto_promote or self.pipeline.cancel_requested or getattr(self.config, "abort_subprocesses", False):
            return {"ok": True, "promoted_count": 0, "stitched_count": 0}
        stitched_n = (
            self.stitch_split_episode_parts()
            if getattr(self.config, "multipart_handling_mode", "merge") == "merge"
            else 0
        )
        res = self.promote_all_verified()
        res["stitched_count"] = stitched_n
        if res.get("promoted_count", 0) > 0 and context_msg:
            self.log(
                f"🚀 [Auto-Promote] ({context_msg}) Promoted {res['promoted_count']} verified item(s) to Processed."
            )
        return res

    def promote_all_verified(self) -> dict[str, Any]:
        self._disambiguate_colliding_verified_parts()
        with self._lock:
            to_promote: list[StagedItem] = []
            for it in list(self.staged_items):
                if not self._is_eligible_for_auto_promote(it):
                    continue
                key = self._entry_key(it.source_path, it.working_uid)
                ent = self.queue_entries.get(key)
                if key in self._promoting_keys or (ent is not None and ent.promoting):
                    continue
                self._promoting_keys.add(key)
                if ent is not None:
                    ent.promoting = True
                    ent.stage_text = "⏳ Queued for Promotion..."
                to_promote.append(it)
            deferred_collisions = sum(
                1
                for it in self.staged_items
                if it.match_result.is_verified and not self._is_eligible_for_auto_promote(it)
            )
        if not to_promote:
            if deferred_collisions > 0:
                self.log(
                    (
                        f"⚠️ [Promote All] Deferred {deferred_collisions} verified item(s) with unresolved "
                        "library master collisions."
                    ),
                    level="WARN",
                )
            return {
                "ok": True,
                "promoted_count": 0,
                "failed_count": 0,
                "deferred_collisions": deferred_collisions,
            }
        self.broadcast_queue(force=True)
        total = len(to_promote)
        promoted_count = 0
        failures: list[str] = []
        self.log(f"[Promote All] Promoting {total} verified item(s) to {self.config.processed_dir}...")
        for idx, it in enumerate(to_promote, start=1):
            self._set_track_progress(
                "promotion",
                f"Promoting [{idx}/{total}] {it.canonical_stem}",
                (idx / total) * 100.0,
                batch_label=f"Promote {idx}/{total}",
                active=True,
            )
            try:
                res_meta = self._promote_staged_item_internal(
                    it,
                    self.config.processed_dir,
                    conflict_resolution=(it.conflict_resolution or None),
                    enforce_collision_gate=True,
                    preclaimed=True,
                    refresh_index=False,
                )
                if not res_meta.get("already_promoted") and not res_meta.get("skipped_concurrent"):
                    promoted_count += 1
            except Exception as exc:
                failures.append(f"{it.canonical_stem}: {exc}")
        if promoted_count > 0:
            try:
                self.pipeline.library_index.refresh(force=True)
            except Exception:
                pass
        self._set_track_progress(
            "promotion",
            f"Promoted {promoted_count}/{total} verified item(s)."
            + (f" ({deferred_collisions} collision(s) awaiting resolution)" if deferred_collisions else "")
            + (f" ({len(failures)} rolled back safely)" if failures else ""),
            100.0,
            batch_label="Promote: Done",
            active=False,
        )
        return {
            "ok": len(failures) == 0,
            "promoted_count": promoted_count,
            "failed_count": len(failures),
            "deferred_collisions": deferred_collisions,
            "errors": failures,
        }

    def remove_item(self, item_id: str, delete_source: bool = False) -> dict[str, Any]:
        """Removes a queued or staged item from `.staging` (preserving raw source rip unless `delete_source=True`)."""
        entry = self._find_entry_by_id(item_id)
        if entry is None:
            return {"ok": False, "error": f"Queue item '{item_id}' not found."}

        st_item = entry.staged_item
        w_uid = st_item.working_uid if st_item is not None else ""
        key = self._entry_key(entry.source_path, w_uid)
        src_path = entry.source_path

        if st_item is not None:
            dirs_to_remove = [st_item.staged_dir, *(st_item.secondary_staged_dirs or [])]
            for d in dirs_to_remove:
                if d and d.exists():
                    parent_d = d.parent
                    shutil.rmtree(d, ignore_errors=True)
                    self._prune_empty_staging_parents(parent_d)

        with self._lock:
            self.queue_entries.pop(key, None)
            self.staged_items = [
                it for it in self.staged_items if self._entry_key(it.source_path, it.working_uid) != key
            ]
            other_refs = any(
                self._queue_key(src_path)
                in {
                    self._queue_key(other.source_path),
                    *(self._queue_key(ap) for ap in (other.additional_source_paths or [])),
                }
                for other in self.staged_items
            )

        source_deleted = False
        if delete_source and src_path.exists() and not other_refs:
            source_deleted = safe_unlink(src_path)

        with self._lock:
            if not source_deleted and src_path.exists() and not other_refs:
                self._dismissed_session_sources.append(src_path)
                if self.watcher is not None:
                    self.watcher.handler.mark_completed(src_path)
        if source_deleted:
            self.log(f"🗑️ Removed '{src_path.name}' from staging AND deleted raw source rip.", level="WARN")
        else:
            self.log(f"🧹 Removed '{src_path.name}' from staging queue (raw source rip preserved).")
        self.broadcast_queue(force=True)
        return {"ok": True, "removed": src_path.name, "source_deleted": source_deleted}

    def clean_temp_files(self, dry_run: bool = False, max_age_hours: float = 0.0) -> dict[str, Any]:
        stats = self.config.clean_scratch_and_orphans(max_age_hours=max_age_hours, dry_run=dry_run)
        mb = round(float(stats.get("bytes_freed", 0) or 0) / (1024**2), 2)
        prefix = "[Dry-Run] " if dry_run else ""
        self.log(
            f"{prefix}[Clean Temp] Reclaimed {mb} MB ({stats.get('scratch_files_removed', 0)} scratch files, "
            f"{stats.get('orphan_dirs_removed', 0)} orphan staging dirs)."
        )
        return {"ok": True, "dry_run": dry_run, "mb_freed": mb, **stats}

    def clean_scratch(self, max_age_hours: float = 12.0) -> dict[str, Any]:
        """Scheduled cleanup (`weekly_scratch_clean`) purging aged scratch and orphan staging dirs."""
        return self.clean_temp_files(dry_run=False, max_age_hours=max_age_hours)

    def audit_library_integrity(self) -> dict[str, Any]:
        """Read-only scheduled audit (`daily_integrity_audit`) verifying promoted `.mkv` existence and EBML headers."""
        records = self.integrity_ledger.load_all()
        total_item_count = 0
        verified_count = 0
        missing_count = 0
        corrupt_count = 0
        missing_paths: list[str] = []
        corrupt_paths: list[str] = []

        for key, rec in records.items():
            raw_p = str((rec or {}).get("path") or key).strip()
            if not raw_p:
                continue
            total_item_count += 1
            mkv_path = Path(raw_p)
            if not mkv_path.exists():
                missing_count += 1
                if len(missing_paths) < 25:
                    missing_paths.append(str(mkv_path))
                continue
            if mkv_path.suffix.lower() == ".mkv":
                hdr_ok, _reason = verify_mkv_ebml_header(mkv_path)
                if not hdr_ok:
                    corrupt_count += 1
                    if len(corrupt_paths) < 25:
                        corrupt_paths.append(str(mkv_path))
                    continue
            verified_count += 1

        now_utc = datetime.now(UTC)
        verified_at_utc = f"{now_utc.strftime('%Y-%m-%dT%H:%M:%S')}.{now_utc.microsecond // 1000:03d}Z"
        level = "WARN" if (missing_count > 0 or corrupt_count > 0) else "INFO"
        self.log(
            f"🛡️ [Integrity Audit] Checked {total_item_count} promoted item(s): "
            f"{verified_count} healthy, {missing_count} missing, {corrupt_count} corrupt.",
            level=level,
        )
        return {
            "ok": corrupt_count == 0,
            "total_item_count": total_item_count,
            "totalItemCount": total_item_count,
            "verified_count": verified_count,
            "verifiedCount": verified_count,
            "missing_count": missing_count,
            "missingCount": missing_count,
            "corrupt_count": corrupt_count,
            "corruptCount": corrupt_count,
            "missing_paths": missing_paths,
            "missingPaths": missing_paths,
            "corrupt_paths": corrupt_paths,
            "corruptPaths": corrupt_paths,
            "verified_at_utc": verified_at_utc,
            "verifiedAtUtc": verified_at_utc,
        }

    def list_promoted_history(self, limit: int = 120) -> list[dict[str, Any]]:
        """Scans `config.processed_dir` for promoted MKVs with sidecar SRT badges using parallel zero-roundtrip
        `os.scandir`.
        """
        now = time.monotonic()
        with self._lock:
            ts, cached = self._history_cache
            if cached and (now - ts) < 120.0:
                return cached[:limit]

        from concurrent.futures import ThreadPoolExecutor

        from redroom.core.integrity import IntegrityLedger

        skip_dirs = {
            "_trash",
            "temp",
            "photos",
            "music",
            "audiobooks",
            "podcasts",
            "books",
            "comics",
            "manga",
            "games",
            "roms",
            "software",
            "backups",
            "duplicates",
            "#recycle",
            "$recycle.bin",
            "@eadir",
        }
        ledger = IntegrityLedger(self.config)
        ledger_map = ledger.load_all()
        proc_root = self.config.processed_dir
        items: list[dict[str, Any]] = []
        if proc_root and proc_root.exists():
            found_mkvs: list[tuple[float, int, Path, list[str]]] = []

            def _scan_one(dir_path: str) -> tuple[str, list[os.DirEntry]]:
                try:
                    with os.scandir(dir_path) as it:
                        return dir_path, list(it)
                except OSError:
                    return dir_path, []

            from redroom.core.library_scanner import _MKV_TRANSCODE_RUNG_RE

            frontier: list[str] = [str(proc_root)]
            with ThreadPoolExecutor(max_workers=16) as pool:
                for depth in range(6):
                    if not frontier:
                        break
                    dir_candidates: list[tuple[float, str]] = []
                    for _d, entries in pool.map(_scan_one, frontier):
                        srts = sorted(
                            e.name
                            for e in entries
                            if e.is_file(follow_symlinks=False) and e.name.lower().endswith(".srt")
                        )
                        rungs = sorted(
                            e.name
                            for e in entries
                            if e.is_file(follow_symlinks=False)
                            and e.name.lower().endswith(".mkv")
                            and bool(_MKV_TRANSCODE_RUNG_RE.search(e.name))
                        )
                        for e in entries:
                            name_l = e.name.lower()
                            if e.name.startswith(".") or name_l in skip_dirs:
                                continue
                            if e.is_dir(follow_symlinks=False):
                                if depth < 5:
                                    try:
                                        mt = e.stat(follow_symlinks=False).st_mtime
                                    except OSError:
                                        mt = 0.0
                                    dir_candidates.append((mt, e.path))
                            elif (
                                e.is_file(follow_symlinks=False)
                                and name_l.endswith(".mkv")
                                and not name_l.endswith(".partial.mkv")
                                and not bool(_MKV_TRANSCODE_RUNG_RE.search(e.name))
                            ):
                                try:
                                    st = e.stat(follow_symlinks=False)
                                    found_mkvs.append((st.st_mtime, st.st_size, Path(e.path), srts, rungs))
                                except OSError:
                                    continue
                    dir_candidates.sort(key=lambda t: t[0], reverse=True)
                    cap = max(500, limit * 4) if depth <= 1 else max(180, limit * 2)
                    frontier = [p for _mt, p in dir_candidates[:cap]]

            found_mkvs.sort(key=lambda t: t[0], reverse=True)
            for mtime, sz_b, mkv_p, sidecars, rungs in found_mkvs[:limit]:
                try:
                    rel_p = str(mkv_p.relative_to(proc_root))
                except ValueError:
                    rel_p = mkv_p.name
                rel_low = rel_p.lower()
                category = (
                    "Movies"
                    if "movies" in rel_low.split(os.sep)[0]
                    else ("TV Shows" if "tv" in rel_low.split(os.sep)[0] else "Library")
                )
                rec = ledger_map.get(ledger._norm_key(mkv_p)) or {}
                items.append(
                    {
                        "name": mkv_p.name,
                        "stem": mkv_p.stem,
                        "relative_path": rel_p,
                        "folder": str(mkv_p.parent),
                        "category": category,
                        "size_gb": round(sz_b / (1024**3), 2),
                        "promoted_at": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                        "mtime": mtime,
                        "subtitles": sidecars,
                        "subtitles_badge": format_subtitle_suite_badge(sidecars),
                        "companion_transcodes": rungs,
                        "rungs_count": len(rungs),
                        "crc32": str(rec.get("crc32") or ""),
                        "crc_verified": bool(rec.get("verified")),
                        "crc_verified_at": str(rec.get("verified_at") or ""),
                        "crc_repaired": bool(rec.get("repaired")),
                    }
                )

        with self._lock:
            self._history_cache = (time.monotonic(), items)
        return items[:limit]

    @property
    def library_index(self) -> Any:
        return self.pipeline.library_index

    def list_unified_library(
        self,
        page: int = 1,
        limit: int = 100,
        category: str = "all",
        source_filter: str = "all",
        query: str = "",
        sort_by: str = "date",
        sort_dir: str = "desc",
        refresh: bool = False,
        library_root_filter: str = "all",
    ) -> dict[str, Any]:
        """Returns a paginated view of indexed media across libraries and Redroom promotions."""
        from redroom.web.library_catalog import build_unified_library_response

        return build_unified_library_response(
            self,
            format_subtitle_suite_badge,
            page=page,
            limit=limit,
            category=category,
            source_filter=source_filter,
            query=query,
            sort_by=sort_by,
            sort_dir=sort_dir,
            refresh=refresh,
            library_root_filter=library_root_filter,
        )

    def verify_promoted_history_item(self, relative_path: str) -> dict[str, Any]:
        """Runs on-demand CRC32 + Matroska EBML integrity verification on a library MKV."""
        from redroom.core.integrity import IntegrityLedger
        from redroom.web.media import is_path_within_allowed_roots

        rel_clean = (relative_path or "").strip()
        if not rel_clean or not self.config.processed_dir:
            return {"ok": False, "error": "Promoted library path is required."}
        raw_p = Path(rel_clean)
        if raw_p.is_absolute():
            target = raw_p.resolve()
            if not is_path_within_allowed_roots(target, self.config):
                return {"ok": False, "error": "Path resides outside configured media directories."}
        else:
            proc_root = Path(self.config.processed_dir).resolve()
            target = (proc_root / rel_clean).resolve()
            try:
                target.relative_to(proc_root)
            except ValueError:
                return {"ok": False, "error": "Path resides outside Processed directory."}
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"Library MKV not found: {rel_clean}"}

        res = IntegrityLedger(self.config).verify_promoted_mkv_on_demand(
            target,
            progress_callback=lambda msg, pct: self._set_progress(msg, pct),
        )
        with self._lock:
            self._history_cache = (0.0, [])
            self._unified_library_cache = (0.0, [])
        if res.get("ok"):
            self.log(f"🛡️ [Library Integrity] Verified '{target.name}' (CRC32: {res.get('crc32')}).")
            self._set_progress(f"Verified {target.name} [CRC32: {res.get('crc32')}]", 100.0)
        else:
            self.log(f"❌ [Library Integrity] '{target.name}' FAILED check: {res.get('error')}", level="ERROR")
            self._set_progress(f"Integrity failure on {target.name}", 0.0)
        return res

    def shutdown_engine(self) -> None:
        """Stops watcher, terminates active child subprocesses, signals SSE streams, flushes logs, and triggers
        server/tray exit.
        """
        self.log("⏻ Shutting down Redroom Engine...", level="WARN")
        self._is_shutting_down.set()
        try:
            self.sse.publish("shutdown", {"shutting_down": True})
        except Exception:
            pass
        if self.watcher_active or self.watcher is not None:
            self.set_watcher(False)
        self.pipeline.cancel_requested = True
        self.config.terminate_active_subprocesses()
        try:
            self._promotion_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        for cb in list(self._shutdown_callbacks):
            try:
                cb()
            except Exception:
                pass
        self.config.close_logger()

    # ── Phase 4 Cross-Sister Parity Methods ──

    def suspend_resume_subprocesses(self, suspend: bool | None = None) -> dict[str, Any]:
        res = self.parity.suspend_resume_subprocesses(suspend=suspend)
        self.broadcast_queue(force=True)
        return res

    def set_dry_run_mode(self, enabled: bool) -> dict[str, Any]:
        self.parity.dry_run_mode = bool(enabled)
        state_lbl = "ENABLED (Preview Only)" if self.parity.dry_run_mode else "DISABLED (Live Mode)"
        self.log(f"🧪 [Dry Run Mode] {state_lbl}.")
        self.sse.publish("config_updated", self.serialize_config())
        self.broadcast_queue(force=True)
        with self._lock:
            staged_cnt = len(self.queue_entries)
        return {"ok": True, "dry_run_mode": self.parity.dry_run_mode, "count": staged_cnt}

    def promote_queue_next(self, item_id: str) -> dict[str, Any]:
        entry = self._find_entry_by_id(item_id)
        if entry is None:
            return {"ok": False, "error": f"Queue item '{item_id}' not found."}
        with self._lock:
            if item_id in self.parity.priority_queue_ids:
                self.parity.priority_queue_ids.remove(item_id)
            self.parity.priority_queue_ids.insert(0, item_id)
            if self.watcher is not None:
                try:
                    rq = self.watcher.handler._ready_queue
                    with self.watcher.handler._lock:
                        if entry.source_path in rq:
                            rq.remove(entry.source_path)
                            rq.insert(0, entry.source_path)
                except Exception:
                    pass
        self.log(f"⏫ [Queue Priority] Promoted '{entry.source_path.name}' to front of execution queue.")
        self.broadcast_queue(force=True)
        return {"ok": True, "item_id": item_id, "filename": entry.source_path.name}

    def get_notifications(self) -> dict[str, Any]:
        return {"ok": True, "notifications": self.parity.get_notification_settings()}

    def update_notifications(self, patch: dict[str, Any]) -> dict[str, Any]:
        updated = self.parity.update_notification_settings(patch)
        self.sse.publish("config_updated", self.serialize_config())
        return {"ok": True, "notifications": updated}

    def test_notification(self) -> dict[str, Any]:
        res = self.parity.send_notification(
            event_type="finish",
            title=f"Redroom v{__version__} Test Notification",
            message="Notifications (Tray Toast + Discord Webhook) are active and connected.",
            warning=False,
            force=True,
        )
        self.log("🔔 [Notifications] Dispatched test notification.")
        return res

    def list_config_snapshots(self) -> list[dict[str, Any]]:
        return self.parity.list_config_snapshots()

    def create_config_snapshot(self, reason: str = "Manual Snapshot") -> dict[str, Any]:
        snap = self.parity.record_config_snapshot(self.serialize_config(), reason=reason)
        return {"ok": True, "snapshot": snap}

    def restore_config_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        snap = self.parity.get_config_snapshot(snapshot_id)
        if not snap or not isinstance(snap.get("config"), dict):
            return {"ok": False, "error": f"Snapshot '{snapshot_id}' not found."}
        patch = dict(snap["config"])
        patch["_snapshot_reason"] = f"Restored Snapshot {snapshot_id}"
        updated = self.update_config(patch)
        self.log(f"⏪ [Config History] Restored configuration snapshot '{snapshot_id}' ({snap.get('created_at')}).")
        return {"ok": True, "restored_id": snapshot_id, "config": updated}

    def export_config_bundle(self, fmt: str = "json") -> str:
        return self.parity.export_config_bundle(self.serialize_config(), fmt=fmt)

    def import_config_bundle(self, payload: Any) -> dict[str, Any]:
        parsed = self.parity.parse_imported_config(payload)
        parsed["_snapshot_reason"] = "Imported Config Bundle"
        updated = self.update_config(parsed)
        self.log("📥 [Config Import] Imported configuration bundle.")
        return {"ok": True, "config": updated}

    def get_scheduler_status(self) -> dict[str, Any]:
        sched = self.parity.get_scheduler_status(pipeline_busy=self._is_pipeline_busy_for_scheduler())
        jobs = list(sched.get("jobs", []))
        return {"ok": True, "scheduler": sched, "schedules": jobs, "jobs": jobs}

    def update_schedule(self, patch: dict[str, Any]) -> dict[str, Any]:
        updated = self.parity.update_schedule(patch, pipeline_busy=self._is_pipeline_busy_for_scheduler())
        self.sse.publish("schedule_updated", updated)
        self.sse.publish("config_updated", self.serialize_config())
        jobs = list(updated.get("jobs", []))
        return {"ok": True, "scheduler": updated, "schedules": jobs, "jobs": jobs}

    def defer_scheduler(self, minutes: int = 60) -> dict[str, Any]:
        updated = self.parity.defer_scheduler(minutes=minutes, pipeline_busy=self._is_pipeline_busy_for_scheduler())
        self.sse.publish("schedule_updated", updated)
        self.sse.publish("config_updated", self.serialize_config())
        jobs = list(updated.get("jobs", []))
        return {"ok": True, "scheduler": updated, "schedules": jobs, "jobs": jobs}

    def run_system_doctor(self) -> dict[str, Any]:
        return self.parity.run_system_doctor()

    def get_coexistence_status(self) -> dict[str, Any]:
        from redroom.core.coexistence import get_coexistence_status, sync_coexistence_manifest

        try:
            sync_coexistence_manifest(self.config)
        except Exception:
            pass
        return get_coexistence_status(self.config)

    def apply_coexistence_recommendations(self, preset: str = "align_housekeeping_media_parity") -> dict[str, Any]:
        from redroom.core.coexistence import get_coexistence_status, sync_coexistence_manifest

        try:
            self.create_config_snapshot(reason=f"Pre-Coexistence Alignment ({preset})")
        except Exception:
            pass
        self.update_config(
            {
                "write_hash_sidecars_on_promote": True,
                "auto_align_with_sister_apps": True,
                "_snapshot_reason": f"Applied Coexistence Preset: {preset}",
            }
        )
        try:
            sync_coexistence_manifest(self.config)
        except Exception:
            pass
        status = get_coexistence_status(self.config)
        return {"ok": True, "preset": preset, "coexistence": status, **status}

    def create_backup_archive(self) -> dict[str, Any]:
        return self.parity.create_backup_archive()

    def export_diagnostic_bundle(self) -> Path:
        with self._lock:
            logs_list = list(self._logs)[-500:]
        return self.parity.export_diagnostic_bundle(self.serialize_config(), logs_list)
