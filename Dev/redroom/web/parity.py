# @module: redroom.web.parity
# @purpose: Cross-sister parity services (notifications, snapshots, scheduler, doctor, quarantine).
# @depends-on: ctypes, datetime, json, pathlib, psutil, shutil, threading, zipfile, redroom.core.config
# @exports: ParityServiceManager
"""Cross-sister parity services for Redroom Web Dashboard."""

import ctypes
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import uuid
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import psutil

from redroom import __version__
from redroom.core.config import VALID_TASK_PRIORITIES, RedroomConfig
from redroom.web.telemetry import get_system_metrics, get_tool_health


class ParityServiceManager:
    """Manages Notifications, Config History (20 snapshots), Schedules (RunIfMissed), System Doctor, Backups, and
    Quarantine.
    """

    MAX_CONFIG_SNAPSHOTS = 20
    MAX_QUARANTINE_GENERATIONS = 5
    SCHEDULE_JOB_TEMPLATES: ClassVar[dict[str, dict[str, str]]] = {
        "nightly_scan": {
            "base_title": "Source Folder Scan & Stage",
            "action_desc": (
                "Scans raw source rip directories ({cadence_phrase}) to automatically discover, probe, and stage "
                "incoming media into the pipeline."
            ),
        },
        "weekly_scratch_clean": {
            "base_title": "Scratch & Orphan Cleanup",
            "action_desc": (
                "Safely purges temporary OCR sheets, demuxed audio buffers, and intermediate split working files "
                "({cadence_phrase})."
            ),
        },
        "daily_integrity_audit": {
            "base_title": "Library CRC32 Ledger Verification",
            "action_desc": (
                "Performs background CRC32 sample checks ({cadence_phrase}) against promoted library MKVs to "
                "verify file integrity and detect storage bit-rot."
            ),
        },
    }
    DEFAULT_SCHEDULE_JOBS: ClassVar[list[dict[str, Any]]] = [
        {
            "id": "nightly_scan",
            "name": "Daily Source Folder Scan & Stage",
            "description": (
                "Scans raw source rip directories (daily at 03:00) to automatically discover, probe, and stage "
                "incoming media into the pipeline."
            ),
            "cadence_type": "daily",
            "run_time": "03:00",
            "day_of_week": "Sun",
            "schedule": "Daily at 03:00",
            "interval_hours": 24,
            "task_priority": "below_normal",
            "enabled": False,
            "run_if_missed": True,
            "last_run_at": "",
            "next_run_at": "03:00",
        },
        {
            "id": "weekly_scratch_clean",
            "name": "Weekly Scratch & Orphan Cleanup",
            "description": (
                "Safely purges temporary OCR sheets, demuxed audio buffers, and intermediate split working files "
                "(every Sun at 04:00)."
            ),
            "cadence_type": "weekly",
            "run_time": "04:00",
            "day_of_week": "Sun",
            "schedule": "Every Sun at 04:00",
            "interval_hours": 168,
            "task_priority": "below_normal",
            "enabled": True,
            "run_if_missed": True,
            "last_run_at": "",
            "next_run_at": "Sun 04:00",
        },
        {
            "id": "daily_integrity_audit",
            "name": "Daily Library CRC32 Ledger Verification",
            "description": (
                "Performs background CRC32 sample checks (daily at 05:00) against promoted library MKVs to "
                "verify file integrity and detect storage bit-rot."
            ),
            "cadence_type": "daily",
            "run_time": "05:00",
            "day_of_week": "Sun",
            "schedule": "Daily at 05:00",
            "interval_hours": 24,
            "task_priority": "below_normal",
            "enabled": False,
            "run_if_missed": True,
            "last_run_at": "",
            "next_run_at": "05:00",
        },
    ]

    def __init__(self, config: RedroomConfig, log_fn: Callable[[str, str | None], None]) -> None:
        self.config = config
        self._log = log_fn
        self._lock = threading.RLock()
        self.subprocesses_suspended: bool = False
        self.dry_run_mode: bool = False
        self.priority_queue_ids: list[str] = []
        self._tray_notifier: Callable[[str, str, bool], None] | None = None
        self._load_cache: tuple = (0.0, (), {})
        self._ensure_default_files()

    def set_tray_notifier(self, fn: Callable[[str, str, bool], None] | None) -> None:
        self._tray_notifier = fn

    def _notifications_file(self) -> Path:
        return Path(self.config.cache_dir) / "notifications.json"

    def _snapshots_file(self) -> Path:
        return Path(self.config.cache_dir) / "config_snapshots.json"

    def _schedules_file(self) -> Path:
        return Path(self.config.cache_dir) / "schedules.json"

    def _backups_dir(self) -> Path:
        d = Path(self.config.cache_dir) / "backups"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _quarantine_dir(self) -> Path:
        d = Path(self.config.scratch_dir) / "quarantine"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _ensure_default_files(self) -> None:
        Path(self.config.cache_dir).mkdir(parents=True, exist_ok=True)
        nf, sf = self._notifications_file(), self._schedules_file()
        if not nf.exists():
            default_notif = {
                "tray_toast_enabled": True,
                "discord_webhook_url": "",
                "machine_name": socket.gethostname() or "Redroom-Host",
                "notify_on_start": False,
                "notify_on_finish": True,
                "notify_on_error": True,
            }
            nf.write_text(json.dumps(default_notif, indent=2), encoding="utf-8")
        if not sf.exists():
            default_sched = {
                "deferred_until": 0.0,
                "paused": False,
                "auto_defer_enabled": True,
                "auto_defer_cpu_threshold": 65,
                "auto_defer_fullscreen": True,
                "jobs": [dict(j) for j in self.DEFAULT_SCHEDULE_JOBS],
            }
            sf.write_text(json.dumps(default_sched, indent=2), encoding="utf-8")

    # ── Notification Engine (Tray Toast + Discord Webhook) ──

    def get_notification_settings(self) -> dict[str, Any]:
        with self._lock:
            try:
                data = json.loads(self._notifications_file().read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
            return {
                "tray_toast_enabled": True,
                "discord_webhook_url": "",
                "machine_name": socket.gethostname() or "Redroom-Host",
                "notify_on_start": False,
                "notify_on_finish": True,
                "notify_on_error": True,
            }

    def update_notification_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cur = self.get_notification_settings()
            for b_key in ("tray_toast_enabled", "notify_on_start", "notify_on_finish", "notify_on_error"):
                if b_key in patch:
                    cur[b_key] = bool(patch[b_key])
            if "discord_webhook_url" in patch and patch["discord_webhook_url"] is not None:
                cur["discord_webhook_url"] = str(patch["discord_webhook_url"]).strip()
            if "machine_name" in patch and patch["machine_name"] is not None:
                cur["machine_name"] = str(patch["machine_name"]).strip() or (socket.gethostname() or "Redroom-Host")
            self._notifications_file().write_text(json.dumps(cur, indent=2), encoding="utf-8")
            return cur

    def send_notification(
        self, event_type: str, title: str, message: str, warning: bool = False, force: bool = False
    ) -> dict[str, Any]:
        cfg = self.get_notification_settings()
        if not force:
            if (
                (event_type == "start" and not cfg.get("notify_on_start", False))
                or (event_type == "finish" and not cfg.get("notify_on_finish", True))
                or (event_type == "error" and not cfg.get("notify_on_error", True))
            ):
                return {"ok": True, "skipped": True}
        toast_sent = False
        if cfg.get("tray_toast_enabled", True) and self._tray_notifier is not None:
            try:
                self._tray_notifier(title, message, warning)
                toast_sent = True
            except Exception:
                pass
        webhook_url = str(cfg.get("discord_webhook_url") or "").strip()
        webhook_dispatched = False
        if webhook_url.startswith(("http://", "https://")):
            webhook_dispatched = True
            machine = str(cfg.get("machine_name") or "Redroom-Host")
            color = 0xEF4444 if warning else (0x10B981 if event_type == "finish" else 0x3B82F6)

            def _post_discord() -> None:
                payload = {
                    "username": f"Redroom ({machine})",
                    "embeds": [
                        {
                            "title": title,
                            "description": message,
                            "color": color,
                            "footer": {"text": f"Redroom v{__version__} • {machine}"},
                            "timestamp": datetime.utcnow().isoformat() + "Z",
                        }
                    ],
                }
                req = urllib.request.Request(
                    webhook_url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "User-Agent": f"Redroom/{__version__}"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=8.0) as _resp:
                        pass
                except Exception as exc:
                    self._log(f"[Notifications] Discord webhook delivery failed: {exc}", "WARN")

            threading.Thread(target=_post_discord, daemon=True, name="RedroomWebhook").start()
        return {"ok": True, "toast_sent": toast_sent, "webhook_dispatched": webhook_dispatched}

    # ── Process Suspend / Resume (NtSuspendProcess / NtResumeProcess) ──

    def suspend_resume_subprocesses(self, suspend: bool | None = None) -> dict[str, Any]:
        with self._lock:
            target_suspend = (not self.subprocesses_suspended) if suspend is None else bool(suspend)
            procs = list(getattr(self.config, "_active_procs", []) or [])
            affected_pids: list[int] = []
            if os.name == "nt":
                kernel32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
                for proc in procs:
                    pid = getattr(proc, "pid", None)
                    if not pid or proc.poll() is not None:
                        continue
                    h_proc = kernel32.OpenProcess(0x0800, False, int(pid))
                    if h_proc:
                        try:
                            (ntdll.NtSuspendProcess if target_suspend else ntdll.NtResumeProcess)(h_proc)
                            affected_pids.append(int(pid))
                        finally:
                            kernel32.CloseHandle(h_proc)
            self.subprocesses_suspended = target_suspend
            self._log(
                (
                    f"❄️ [Process Control] {'Suspended (Paused)' if target_suspend else 'Resumed'} "
                    f"{len(affected_pids)} active child process(es)."
                ),
                "INFO",
            )
            return {"ok": True, "suspended": self.subprocesses_suspended, "affected_pids": affected_pids}

    # ── 20-Snapshot Config History & Import/Export ──

    def record_config_snapshot(self, config_dict: dict[str, Any], reason: str = "Settings Updated") -> dict[str, Any]:
        with self._lock:
            snaps = self.list_config_snapshots()
            snap_entry = {
                "id": uuid.uuid4().hex[:10],
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason,
                "version": __version__,
                "config": {k: v for k, v in config_dict.items() if k not in ("forensic_tools", "ai_runtime")},
            }
            snaps.insert(0, snap_entry)
            snaps = snaps[: self.MAX_CONFIG_SNAPSHOTS]
            self._snapshots_file().write_text(json.dumps(snaps, indent=2), encoding="utf-8")
            return snap_entry

    def list_config_snapshots(self) -> list[dict[str, Any]]:
        with self._lock:
            sf = self._snapshots_file()
            if not sf.exists():
                return []
            try:
                data = json.loads(sf.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except Exception:
                return []

    def get_config_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        return next((s for s in self.list_config_snapshots() if s.get("id") == snapshot_id), None)

    @staticmethod
    def export_config_bundle(config_dict: dict[str, Any], fmt: str = "json") -> str:
        excluded = {
            "forensic_tools",
            "ai_runtime",
            "pin_configured",
            "has_tmdb_key",
            "has_gemini_key",
            "hasTmdbApiKey",
            "hasOpenSubtitlesApiKey",
            "hasGeminiApiKey",
            "hasAdminPin",
            "hasApiToken",
            "maskedKeyHint",
        }
        exportable = {k: v for k, v in config_dict.items() if k not in excluded}
        if fmt.strip().lower() in ("yaml", "yml"):
            return (
                "\n".join(
                    [f"# Redroom v{__version__} Configuration Export"]
                    + [f"{k}: {json.dumps(v)}" for k, v in exportable.items()]
                )
                + "\n"
            )
        return json.dumps(exportable, indent=2)

    @staticmethod
    def parse_imported_config(raw: Any) -> dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        text = str(raw or "").strip()
        if not text:
            raise ValueError("Empty configuration payload.")
        if text.startswith("{"):
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("Configuration JSON root must be an object.")
            return parsed
        out: dict[str, Any] = {}
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or ":" not in s:
                continue
            k, v_raw = s.split(":", 1)
            key, val_str = k.strip(), v_raw.strip()
            try:
                out[key] = json.loads(val_str)
            except Exception:
                out[key] = val_str.strip("\"'")
        return out

    # ── Schedules, Dynamic Cadence Titles, Smart Heavy-Load Auto-Deferral & Task Priority ──

    @classmethod
    def _sync_job_dynamic_metadata(cls, job: dict[str, Any]) -> bool:
        dirty = False
        jid = str(job.get("id") or "").strip()
        ct = str(job.get("cadence_type") or "daily").strip().lower()
        if ct not in ("daily", "weekly", "interval"):
            ct = "daily"
        rt = str(job.get("run_time") or "03:00").strip()[:5]
        if len(rt) != 5 or rt[2] != ":":
            rt = "03:00"
        dow = str(job.get("day_of_week") or "Sun").strip()[:3].capitalize() or "Sun"
        if ct == "weekly":
            prefix, hrs, sched_txt, next_txt, phrase = (
                "Weekly",
                168,
                f"Every {dow} at {rt}",
                f"{dow} {rt}",
                f"every {dow} at {rt}",
            )
        elif ct == "interval":
            hrs = max(1, min(168, int(job.get("interval_hours") or 24)))
            prefix, sched_txt, next_txt, phrase = (
                "Periodic",
                f"Every {hrs} hours",
                f"Every {hrs}h",
                f"every {hrs} hours",
            )
        else:
            prefix, hrs, sched_txt, next_txt, phrase = "Daily", 24, f"Daily at {rt}", rt, f"daily at {rt}"
        tpl = cls.SCHEDULE_JOB_TEMPLATES.get(jid)
        new_name = f"{prefix} {tpl['base_title']}" if tpl else str(job.get("name") or jid)
        new_desc = tpl["action_desc"].format(cadence_phrase=phrase) if tpl else str(job.get("description") or "")
        prio = str(job.get("task_priority") or "below_normal").strip().lower().replace(" ", "_").replace("-", "_")
        if prio == "idle":
            prio = "low"
        elif prio == "background":
            prio = "below_normal"
        elif prio not in VALID_TASK_PRIORITIES:
            prio = "below_normal"
        updates = {
            "cadence_type": ct,
            "run_time": rt,
            "day_of_week": dow,
            "interval_hours": hrs,
            "schedule": sched_txt,
            "next_run_at": next_txt,
            "name": new_name,
            "description": new_desc,
            "task_priority": prio,
        }
        for k, v in updates.items():
            if job.get(k) != v:
                job[k] = v
                dirty = True
        return dirty

    @staticmethod
    def _query_win32_fullscreen_state() -> tuple[bool, str]:
        if os.name != "nt":
            return False, "Normal"
        try:
            qstate = ctypes.c_int(0)
            if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(qstate)) == 0:
                val = int(qstate.value)
                if val == 3:
                    return True, "Fullscreen D3D Game/Application active"
                if val == 4:
                    return True, "Presentation mode active"
                if val == 2:
                    return True, "Fullscreen application busy"
        except Exception:
            pass
        return False, "Normal"

    def detect_heavy_system_load(
        self, pipeline_busy: bool = False, cpu_threshold: int = 65, check_fullscreen: bool = True
    ) -> dict[str, Any]:
        now = time.monotonic()
        cache_key = (bool(pipeline_busy), int(cpu_threshold), bool(check_fullscreen))
        cached_ts, cached_key, cached_val = self._load_cache
        if cached_val and cached_key == cache_key and (now - cached_ts) < 2.0:
            return dict(cached_val)
        reasons: list[str] = []
        active_children = sum(1 for p in getattr(self.config, "_active_procs", []) if p.poll() is None)
        if pipeline_busy or active_children > 0:
            reasons.append("Redroom media pipeline active")
        try:
            cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
        except Exception:
            cpu_pct = 0.0
        top_proc = ""
        if cpu_pct >= float(cpu_threshold):
            try:
                my_pid = os.getpid()
                procs = [
                    (float(p.info.get("cpu_percent") or 0.0), str(p.info.get("name") or ""))
                    for p in psutil.process_iter(["pid", "name", "cpu_percent"])
                    if p.info.get("pid") not in (0, 4, my_pid)
                    and str(p.info.get("name") or "").lower() not in ("system idle process", "idle", "")
                ]
                if procs:
                    procs.sort(key=lambda x: x[0], reverse=True)
                    if procs[0][1]:
                        top_proc = procs[0][1]
            except Exception:
                pass
            reasons.append(f"Host CPU {cpu_pct:.0f}% >= {cpu_threshold}%" + (f" ({top_proc})" if top_proc else ""))
        fs_busy, fs_label = self._query_win32_fullscreen_state() if check_fullscreen else (False, "Disabled")
        if fs_busy:
            reasons.append(fs_label)
        try:
            ram_pct = round(float(psutil.virtual_memory().percent), 1)
        except Exception:
            ram_pct = 0.0
        if ram_pct >= 90.0:
            reasons.append(f"System RAM pressure ({ram_pct:.0f}%)")
        res = {
            "busy": bool(reasons),
            "reason": " • ".join(reasons) if reasons else "System Idle",
            "reasons": reasons,
            "cpu_pct": cpu_pct,
            "ram_pct": ram_pct,
            "fullscreen_state": fs_label,
            "top_process": top_proc,
        }
        self._load_cache = (now, cache_key, res)
        return dict(res)

    @staticmethod
    def _persist_dict(data: dict[str, Any], jobs_list: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "deferred_until": float(data.get("deferred_until") or 0.0),
            "paused": bool(data.get("paused", False)),
            "auto_defer_enabled": bool(data.get("auto_defer_enabled", True)),
            "auto_defer_cpu_threshold": max(30, min(95, int(data.get("auto_defer_cpu_threshold") or 65))),
            "auto_defer_fullscreen": bool(data.get("auto_defer_fullscreen", True)),
            "jobs": jobs_list,
        }

    def get_scheduler_status(self, pipeline_busy: bool = False) -> dict[str, Any]:
        with self._lock:
            try:
                data = json.loads(self._schedules_file().read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
            defaults_by_id = {j["id"]: j for j in self.DEFAULT_SCHEDULE_JOBS}
            raw_jobs = data.get("jobs")
            if isinstance(raw_jobs, dict):
                jobs_list = [dict(v, id=k) for k, v in raw_jobs.items() if isinstance(v, dict)]
                dirty = True
            elif isinstance(raw_jobs, list) and raw_jobs:
                jobs_list = [dict(j) for j in raw_jobs if isinstance(j, dict)]
                dirty = False
            else:
                jobs_list = [dict(j) for j in self.DEFAULT_SCHEDULE_JOBS]
                dirty = True
            for job in jobs_list:
                d_job = defaults_by_id.get(str(job.get("id") or ""))
                if d_job:
                    for k in ("cadence_type", "run_time", "day_of_week", "interval_hours", "task_priority"):
                        if not job.get(k):
                            job[k] = d_job[k]
                            dirty = True
                if self._sync_job_dynamic_metadata(job):
                    dirty = True
            for req_k, def_v in (
                ("auto_defer_enabled", True),
                ("auto_defer_cpu_threshold", 65),
                ("auto_defer_fullscreen", True),
            ):
                if req_k not in data:
                    data[req_k] = def_v
                    dirty = True
            persist = self._persist_dict(data, jobs_list)
            if dirty:
                self._schedules_file().write_text(json.dumps(persist, indent=2), encoding="utf-8")
            deferred_until = persist["deferred_until"]
            load_guard = self.detect_heavy_system_load(
                pipeline_busy=pipeline_busy,
                cpu_threshold=persist["auto_defer_cpu_threshold"],
                check_fullscreen=persist["auto_defer_fullscreen"],
            )
            is_auto_def = bool(persist["auto_defer_enabled"] and load_guard["busy"])
            return {
                **persist,
                "ok": True,
                "is_deferred": deferred_until > time.time(),
                "deferred_remaining_sec": max(0, int(deferred_until - time.time())),
                "is_auto_deferred": is_auto_def,
                "auto_defer_reason": load_guard["reason"] if is_auto_def else "",
                "load_guard": load_guard,
                "schedules": list(jobs_list),
            }

    def update_schedule(self, patch: dict[str, Any], pipeline_busy: bool = False) -> dict[str, Any]:
        with self._lock:
            state = self.get_scheduler_status(pipeline_busy=pipeline_busy)
            for b_key in ("paused", "auto_defer_enabled", "auto_defer_fullscreen"):
                if b_key in patch:
                    state[b_key] = bool(patch[b_key])
            if "auto_defer_cpu_threshold" in patch and patch["auto_defer_cpu_threshold"] is not None:
                state["auto_defer_cpu_threshold"] = max(30, min(95, int(patch["auto_defer_cpu_threshold"])))
            self._load_cache = (0.0, (), {})
            job_id = str(patch.get("id") or patch.get("job_id") or "").strip()
            if job_id:
                for job in state.get("jobs", []):
                    if job.get("id") == job_id:
                        if "enabled" in patch:
                            job["enabled"] = bool(patch["enabled"])
                        if "run_if_missed" in patch:
                            job["run_if_missed"] = bool(patch["run_if_missed"])
                        if "cadence_type" in patch and str(patch["cadence_type"]).strip().lower() in (
                            "daily",
                            "weekly",
                            "interval",
                        ):
                            job["cadence_type"] = str(patch["cadence_type"]).strip().lower()
                        if "run_time" in patch and str(patch["run_time"]).strip():
                            rt_raw = str(patch["run_time"]).strip()[:5]
                            job["run_time"] = rt_raw if (len(rt_raw) == 5 and rt_raw[2] == ":") else "03:00"
                        if "day_of_week" in patch and str(patch["day_of_week"]).strip():
                            job["day_of_week"] = str(patch["day_of_week"]).strip()[:3].capitalize()
                        if "interval_hours" in patch and patch["interval_hours"] is not None:
                            job["interval_hours"] = max(1, min(168, int(patch["interval_hours"])))
                        if patch.get("task_priority"):
                            job["task_priority"] = str(patch["task_priority"]).strip().lower()
                        self._sync_job_dynamic_metadata(job)
                        if (
                            "schedule" in patch
                            and str(patch["schedule"]).strip()
                            and not any(
                                k in patch for k in ("cadence_type", "run_time", "day_of_week", "interval_hours")
                            )
                        ):
                            job["schedule"] = str(patch["schedule"]).strip()
                            job["next_run_at"] = job["schedule"]
                        break
            persist = self._persist_dict(state, state.get("jobs", []))
            self._schedules_file().write_text(json.dumps(persist, indent=2), encoding="utf-8")
            return self.get_scheduler_status(pipeline_busy=pipeline_busy)

    def defer_scheduler(self, minutes: int = 60, pipeline_busy: bool = False) -> dict[str, Any]:
        with self._lock:
            state = self.get_scheduler_status(pipeline_busy=pipeline_busy)
            state["deferred_until"] = 0.0 if minutes <= 0 else time.time() + (minutes * 60.0)
            self._log(
                "⏱️ [Scheduler] Cleared schedule deferral."
                if minutes <= 0
                else f"⏸️ [Scheduler] Deferred scheduled jobs for {minutes} minute(s).",
                "INFO",
            )
            persist = self._persist_dict(state, state.get("jobs", []))
            self._schedules_file().write_text(json.dumps(persist, indent=2), encoding="utf-8")
            return self.get_scheduler_status(pipeline_busy=pipeline_busy)

    def evaluate_and_pop_due_jobs(
        self, pipeline_busy: bool = False, force_job_ids: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """Evaluates due scheduled jobs, deferring when Smart Heavy-Load Auto-Deferral is active."""
        with self._lock:
            state = self.get_scheduler_status(pipeline_busy=pipeline_busy)
            if state.get("paused") or state.get("is_deferred"):
                return []
            due_out: list[dict[str, Any]] = []
            dirty = False
            now_ts = time.time()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            auto_def = bool(state.get("is_auto_deferred"))
            def_reason = str(state.get("auto_defer_reason") or "System Busy")
            forced = set(force_job_ids or [])
            for job in state.get("jobs", []):
                jid = str(job.get("id") or "")
                if not job.get("enabled") and jid not in forced:
                    continue
                is_due = bool(job.get("pending_deferred")) or (jid in forced)
                if not is_due and job.get("last_run_ts"):
                    elapsed_h = (now_ts - float(job.get("last_run_ts") or 0.0)) / 3600.0
                    is_due = elapsed_h >= float(job.get("interval_hours") or 24)
                if not is_due:
                    continue
                if auto_def:
                    if not job.get("pending_deferred") or job.get("last_defer_reason") != def_reason:
                        job["pending_deferred"] = True
                        job["last_defer_reason"] = def_reason
                        job["last_result"] = f"Auto-Deferred ({def_reason})"
                        dirty = True
                        self._log(f"🛡️ [Smart Auto-Defer] Holding '{job.get('name')}' — {def_reason}.", "INFO")
                else:
                    was_held = bool(job.get("pending_deferred"))
                    job["pending_deferred"] = False
                    job["last_defer_reason"] = ""
                    job["last_run_at"] = now_str
                    job["last_run_ts"] = now_ts
                    job["last_result"] = "Resumed after load cleared" if was_held else "Triggered on schedule"
                    dirty = True
                    due_out.append(dict(job))
            if dirty:
                persist = self._persist_dict(state, state.get("jobs", []))
                self._schedules_file().write_text(json.dumps(persist, indent=2), encoding="utf-8")
            return due_out

    # ── System Doctor, One-Click .7z Backup & Diagnostic Bundle ──

    def run_system_doctor(self) -> dict[str, Any]:
        tools, metrics = get_tool_health(self.config), get_system_metrics(self.config)
        checks: list[dict[str, Any]] = []
        tool_pairs = (
            tools.items()
            if isinstance(tools, dict)
            else [(t.get("id") or t.get("name") or "tool", t) for t in (tools or []) if isinstance(t, dict)]
        )
        for tool_id, info in tool_pairs:
            is_ok = bool(info.get("ok") if "ok" in info else info.get("available"))
            checks.append(
                {
                    "id": f"tool_{tool_id}",
                    "category": "External Pipeline Binary",
                    "name": info.get("label") or info.get("name") or str(tool_id),
                    "ok": is_ok,
                    "detail": info.get("detail") or info.get("path") or "Missing from PATH / Forensic Tool Registry",
                    "required": bool(info.get("required", False)),
                }
            )
        dir_map = [
            ("source_dir", "Source Rips Directory", self.config.source_dir),
            ("staging_dir", "Staging Directory (.staging)", self.config.staging_dir),
            ("processed_dir", "Promoted Library Directory", self.config.processed_dir),
            ("scratch_dir", "Scratch Workspace Directory", self.config.scratch_dir),
            ("cache_dir", "Cache & Ledger Directory", self.config.cache_dir),
            ("log_dir", "Logs Directory", self.config.log_dir),
        ]
        for key, label, path_obj in dir_map:
            p = Path(path_obj) if path_obj else None
            exists, writable = bool(p and p.exists()), False
            if p:
                try:
                    p.mkdir(parents=True, exist_ok=True)
                    exists = p.exists()
                    probe_f = p / f".rr_doctor_{uuid.uuid4().hex[:6]}.tmp"
                    probe_f.write_text("ok", encoding="utf-8")
                    probe_f.unlink(missing_ok=True)
                    writable = True
                except Exception:
                    writable = False
            checks.append(
                {
                    "id": f"dir_{key}",
                    "category": "Filesystem & Permissions",
                    "name": label,
                    "ok": exists and writable,
                    "detail": f"{p} ({'R/W Verified' if writable else 'Not Writable'})",
                    "required": True,
                }
            )
        try:
            from redroom.core.coexistence import get_coexistence_status

            coex = get_coexistence_status(self.config)
            conflicts = coex.get("detectedConflicts") or []
            checks.append(
                {
                    "id": "sister_coexistence",
                    "category": "Sister-App Parity",
                    "name": "Shared Media Library Coexistence",
                    "ok": len(conflicts) == 0,
                    "detail": (
                        "Edition subfolders + .mkv.hash bridge aligned (0 conflicts)"
                        if not conflicts
                        else f"{len(conflicts)} conflict(s): {conflicts[0].get('message', '')}"
                    ),
                    "required": False,
                }
            )
        except Exception as exc:
            checks.append(
                {
                    "id": "sister_coexistence",
                    "category": "Sister-App Parity",
                    "name": "Shared Media Library Coexistence",
                    "ok": True,
                    "detail": f"Coexistence check skipped ({exc})",
                    "required": False,
                }
            )
        passed = sum(1 for c in checks if c["ok"])
        req_failed = sum(1 for c in checks if c.get("required") and not c["ok"])
        return {
            "ok": True,
            "healthy": req_failed == 0,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "passed_count": passed,
            "total_count": len(checks),
            "required_failures": req_failed,
            "checks": checks,
            "telemetry": metrics,
        }

    def create_backup_archive(self) -> dict[str, Any]:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backups_dir = self._backups_dir()
        seven_zip = shutil.which("7z") or (
            r"C:\Program Files\7-Zip\7z.exe" if Path(r"C:\Program Files\7-Zip\7z.exe").exists() else None
        )
        candidates = [
            Path(self.config.config_file),
            Path(self.config.cache_dir) / "promoted_integrity.json",
            Path(self.config.cache_dir) / "integrity_ledger.json",
            Path(self.config.cache_dir) / "tmdb_cache.json",
            self._notifications_file(),
            self._snapshots_file(),
            self._schedules_file(),
        ]
        existing_files = [p for p in candidates if p.exists() and p.is_file()]
        if seven_zip:
            out_path = backups_dir / f"redroom-backup-{ts}.7z"
            res = subprocess.run(
                [seven_zip, "a", "-t7z", "-mx=5", str(out_path)] + [str(p) for p in existing_files],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if res.returncode == 0 and out_path.exists():
                self._log(f"📦 [Backup] Created .7z state archive: {out_path.name}", "OK")
                return {
                    "ok": True,
                    "archive_path": str(out_path),
                    "filename": out_path.name,
                    "size_bytes": out_path.stat().st_size,
                    "files_included": [p.name for p in existing_files],
                }

        out_zip = backups_dir / f"redroom-backup-{ts}.zip"
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in existing_files:
                zf.write(p, arcname=p.name)
        self._log(f"📦 [Backup] Created state archive: {out_zip.name}", "OK")
        return {
            "ok": True,
            "archive_path": str(out_zip),
            "filename": out_zip.name,
            "size_bytes": out_zip.stat().st_size,
            "files_included": [p.name for p in existing_files],
        }

    def export_diagnostic_bundle(self, config_serialized: dict[str, Any], recent_logs: list[dict[str, Any]]) -> Path:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_zip = Path(self.config.scratch_dir) / f"redroom-diagnostics-v{__version__}-{ts}.zip"
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        doctor = self.run_system_doctor()
        secret_keys = {"tmdb_api_key", "open_subtitles_api_key", "gemini_api_key", "api_token", "admin_pin_hash"}
        sanitized_cfg = {k: ("***REDACTED***" if k in secret_keys else v) for k, v in config_serialized.items()}
        log_lines = [f"[{e.get('ts', '')}] [{e.get('level', 'INFO')}] {e.get('text', '')}" for e in recent_logs]
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("config.sanitized.json", json.dumps(sanitized_cfg, indent=2))
            zf.writestr("system_doctor.json", json.dumps(doctor, indent=2))
            zf.writestr("recent_logs.txt", "\n".join(log_lines))
        return out_zip

    def snapshot_staging_to_quarantine(self, staging_dir: Path) -> Path | None:
        if not staging_dir.exists() or not any(staging_dir.iterdir()):
            return None
        q_root = self._quarantine_dir()
        dest = q_root / f"staging_quarantine_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        dest.mkdir(parents=True, exist_ok=True)
        copied = 0
        for sub in staging_dir.rglob("*"):
            if sub.is_file() and (sub.name == ".staged_meta.json" or sub.suffix.lower() == ".srt"):
                try:
                    target = dest / sub.relative_to(staging_dir)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(sub, target)
                    copied += 1
                except Exception:
                    pass
        if copied == 0:
            shutil.rmtree(dest, ignore_errors=True)
            return None
        generations = sorted(
            [d for d in q_root.iterdir() if d.is_dir() and d.name.startswith("staging_quarantine_")],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        for old_gen in generations[self.MAX_QUARANTINE_GENERATIONS :]:
            shutil.rmtree(old_gen, ignore_errors=True)
        return dest
