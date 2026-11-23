# @module: redroom.core.logger
# @purpose: Thread-safe rotating and daily file logger backed by Foundation SDK RollingLogSink & CrashDumper
# @depends-on: collections, json, logging, re, sys, threading, traceback, datetime, pathlib, foundation_core
# @exports: RedroomLogger, sanitize_crash_text
"""Thread-safe persistent rotating and daily file logger with Zero-PII crash bundle telemetry for Redroom."""
import json
import logging
import re
import sys
import threading
import traceback
from collections import deque
from datetime import date, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional

from foundation_core.crash_dumper import CrashDumper
from foundation_core.logging import RollingLogSink

_DAILY_LOG_PATTERN = re.compile(r"^redroom_(\d{4}-\d{2}-\d{2})\.log$")
_USER_PATH_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\"'\s]+)", re.IGNORECASE)
_SECRET_KV_RE = re.compile(r"((?:api[_-]?key|token|secret|authorization)\s*[:=]\s*)([^\s\"',;]+)", re.IGNORECASE)


def sanitize_crash_text(text: str) -> str:
    """Redacts user profile directories and credential tokens from stack traces and log lines (Zero-PII)."""
    if not text:
        return ""
    cleaned = _USER_PATH_RE.sub(r"\1<redacted-user>", str(text))
    cleaned = _SECRET_KV_RE.sub(r"\1<redacted>", cleaned)
    return cleaned


class _MillisecondFormatter(logging.Formatter):
    """Formats log records with YYYY-MM-DD HH:MM:SS.mmm [LEVEL] message."""

    def formatTime(self, record: logging.LogRecord, datefmt: Optional[str] = None) -> str:
        dt = datetime.fromtimestamp(record.created)
        return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{int(record.msecs):03d}"


class RedroomLogger:
    """Manages rotating master log (logs/redroom.log), daily log (logs/redroom_YYYY-MM-DD.log),
    50-line in-memory ring buffer, and Zero-PII crash bundle dumps (`logs/crashes/`)."""

    def __init__(self, log_dir: Path, retention_days: int = 30, fallback_dir: Optional[Path] = None):
        self._lock = threading.Lock()
        self.log_dir = Path(log_dir)
        self.retention_days = max(1, int(retention_days))
        self.fallback_dir = Path(fallback_dir) if fallback_dir else None
        self._logger = logging.getLogger(f"redroom.instance.{id(self)}")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False
        self._current_date_str: str = ""
        self._initialized = False
        self._ring_buffer: deque[str] = deque(maxlen=50)
        self._hooks_installed = False
        self._foundation_sink: Optional[RollingLogSink] = None
        self._foundation_crash_dumper: Optional[CrashDumper] = None
        self._setup_handlers()

    def _setup_handlers(self):
        with self._lock:
            self._close_handlers_unlocked()
            target_dir = self.log_dir
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                if self.fallback_dir:
                    target_dir = self.fallback_dir
                    try:
                        target_dir.mkdir(parents=True, exist_ok=True)
                        self.log_dir = target_dir
                    except OSError:
                        return
                else:
                    return

            formatter = _MillisecondFormatter("%(asctime)s [%(levelname)s] %(message)s")
            today_str = date.today().isoformat()
            self._current_date_str = today_str

            try:
                master_path = target_dir / "redroom.log"
                rot_handler = RotatingFileHandler(
                    master_path,
                    maxBytes=10 * 1024 * 1024,
                    backupCount=5,
                    encoding="utf-8",
                    delay=False,
                )
                rot_handler.setFormatter(formatter)
                self._logger.addHandler(rot_handler)

                daily_path = target_dir / f"redroom_{today_str}.log"
                daily_handler = logging.FileHandler(daily_path, encoding="utf-8", delay=False)
                daily_handler.setFormatter(formatter)
                self._logger.addHandler(daily_handler)

                try:
                    from redroom import __version__ as app_ver
                except Exception:
                    app_ver = "0.2.0"
                try:
                    self._foundation_sink = RollingLogSink(
                        target_dir,
                        base_name="redroom.log",
                        app_version=app_ver,
                        retention_days=float(self.retention_days),
                    )
                    self._foundation_crash_dumper = CrashDumper(
                        target_dir,
                        app_name="Redroom",
                        app_version=app_ver,
                        recent_logs_provider=self.get_recent_lines,
                    )
                except Exception as sdk_exc:
                    self._ring_buffer.append(f"[Logger Init Notice] SDK sink/dumper unavailable: {sdk_exc}")

                self._initialized = True
            except OSError:
                self._initialized = False
                return

            self._prune_old_daily_logs_unlocked(target_dir)

    def _prune_old_daily_logs_unlocked(self, target_dir: Path):
        if not target_dir.exists():
            return
        cutoff_date = date.today() - timedelta(days=self.retention_days)
        try:
            for f in target_dir.iterdir():
                if not f.is_file():
                    continue
                m = _DAILY_LOG_PATTERN.match(f.name)
                if m:
                    try:
                        file_date = date.fromisoformat(m.group(1))
                        if file_date < cutoff_date:
                            f.unlink(missing_ok=True)
                    except (ValueError, OSError):
                        pass
        except OSError:
            pass

    def _close_handlers_unlocked(self):
        for h in list(self._logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            self._logger.removeHandler(h)
        self._initialized = False

    def reconfigure(self, new_log_dir: Path, retention_days: Optional[int] = None):
        """Switches the active log directory and re-opens file handlers cleanly."""
        self.log_dir = Path(new_log_dir)
        if retention_days is not None:
            self.retention_days = max(1, int(retention_days))
        self._setup_handlers()

    def prune_old_daily_logs(self):
        """Public helper to trigger retention pruning on the current log_dir."""
        with self._lock:
            self._prune_old_daily_logs_unlocked(self.log_dir)

    def get_recent_lines(self) -> List[str]:
        """Returns a copy of the 50-line in-memory ring buffer."""
        with self._lock:
            return list(self._ring_buffer)

    def write(self, msg: str, level: str = "INFO"):
        """Writes a message (splitting multi-line messages) to redroom.log, today's daily log, and the 50-line ring buffer."""
        if not msg:
            return
        today_str = date.today().isoformat()
        if not self._initialized or today_str != self._current_date_str:
            self._setup_handlers()
        if not self._initialized:
            return

        lvl_upper = level.upper()
        log_level = getattr(logging, lvl_upper, logging.INFO)
        lvl_name = logging.getLevelName(log_level)
        now_dt = datetime.now()
        ts_str = now_dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{int(now_dt.microsecond / 1000):03d}"
        with self._lock:
            for line in str(msg).splitlines():
                clean_line = line.strip("\r\n")
                if clean_line:
                    self._ring_buffer.append(f"{ts_str} [{lvl_name}] {clean_line}")
                    try:
                        self._logger.log(log_level, clean_line)
                    except Exception:
                        pass

    def dump_crash_bundle(
        self,
        exc_type: Any,
        exc_val: Any,
        exc_tb: Any,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Path]:
        """Writes a sanitized Zero-PII JSON crash bundle (`logs/crashes/crash_YYYYMMDD_HHMMSS_v<Version>.json`)."""
        try:
            from redroom import __version__ as app_version
        except Exception:
            app_version = "unknown"

        crashes_dir = self.log_dir / "crashes"
        try:
            crashes_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None

        now_utc = datetime.now()
        stamp = now_utc.strftime("%Y%m%d_%H%M%S_%f")
        crash_file = crashes_dir / f"crash_{stamp}_v{app_version}.json"

        tb_lines = traceback.format_exception(exc_type, exc_val, exc_tb) if exc_type is not None else []
        sanitized_tb = [sanitize_crash_text(line.rstrip("\r\n")) for line in tb_lines]
        recent_lines = [sanitize_crash_text(line) for line in self.get_recent_lines()]

        payload: Dict[str, Any] = {
            "application": "Redroom",
            "version": app_version,
            "timestamp": now_utc.isoformat(),
            "thread": threading.current_thread().name,
            "exception_type": getattr(exc_type, "__name__", str(exc_type)),
            "exception_message": sanitize_crash_text(str(exc_val or "")),
            "traceback": sanitized_tb,
            "recent_logs": recent_lines,
            "context": {
                str(k): sanitize_crash_text(str(v))
                for k, v in (extra_context or {}).items()
            },
        }
        try:
            crash_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            existing = sorted(crashes_dir.glob("crash_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for stale in existing[20:]:
                stale.unlink(missing_ok=True)
            return crash_file
        except OSError:
            return None

    def install_crash_hooks(self) -> None:
        """Installs `sys.excepthook` and `threading.excepthook` to capture unhandled exceptions into `logs/crashes/`."""
        if self._hooks_installed:
            return
        self._hooks_installed = True
        orig_sys_hook = sys.excepthook
        orig_thread_hook = getattr(threading, "excepthook", None)

        def _sys_hook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
            if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
                self.write(f"[CRASH] Unhandled exception: {exc_type.__name__}: {exc_val}", level="ERROR")
                self.dump_crash_bundle(exc_type, exc_val, exc_tb, extra_context={"source": "sys.excepthook"})
            orig_sys_hook(exc_type, exc_val, exc_tb)

        def _thread_hook(args: Any) -> None:
            exc_type = getattr(args, "exc_type", None)
            exc_val = getattr(args, "exc_value", None)
            exc_tb = getattr(args, "exc_traceback", None)
            th_name = getattr(getattr(args, "thread", None), "name", "unknown")
            if exc_type is not None and not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
                self.write(
                    f"[CRASH] Unhandled thread exception ({th_name}): {exc_type.__name__}: {exc_val}",
                    level="ERROR",
                )
                self.dump_crash_bundle(
                    exc_type,
                    exc_val,
                    exc_tb,
                    extra_context={"source": "threading.excepthook", "thread": th_name},
                )
            if callable(orig_thread_hook):
                orig_thread_hook(args)

        sys.excepthook = _sys_hook
        if hasattr(threading, "excepthook"):
            threading.excepthook = _thread_hook

    def close(self):
        """Flushes and closes all file handlers and detaches instance logger from global registry."""
        with self._lock:
            self._close_handlers_unlocked()
            logging.Logger.manager.loggerDict.pop(self._logger.name, None)
