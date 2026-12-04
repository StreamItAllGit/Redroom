# @module: redroom.core.terminal
# @purpose: Thread-safe terminal status tracker for in-place progress updates.
# @depends-on: sys, threading
# @exports: TerminalStatus
"""Thread-safe terminal status tracker for in-place carriage-return updates."""

import sys
import threading


class TerminalStatus:
    """Manages single-line in-place progress updates on interactive terminals (TTY).

    Provides thread-safe carriage-return updates, safe clearing before permanent log emissions,
    and clean finish newline transitions.
    """

    _lock = threading.Lock()
    _active = False
    _last_len = 0

    @classmethod
    def is_tty(cls) -> bool:
        """Returns True if stdout is an interactive terminal attached to a console/TTY."""
        try:
            return bool(sys.stdout and hasattr(sys.stdout, "isatty") and sys.stdout.isatty())
        except Exception:
            return False

    @classmethod
    def update(cls, text: str):
        """Writes an in-place updating line with \\r on interactive terminals."""
        if not cls.is_tty():
            return
        with cls._lock:
            # Normalize whitespace and limit length to avoid terminal wrapping glitches
            line = text.replace("\r", " ").replace("\n", " ").strip()
            if len(line) > 120:
                line = line[:117] + "..."
            pad = max(0, cls._last_len - len(line))
            try:
                sys.stdout.write(f"\r{line}{' ' * pad}")
                sys.stdout.flush()
                cls._last_len = len(line)
                cls._active = True
            except (OSError, UnicodeEncodeError):
                pass

    @classmethod
    def clear(cls):
        """Clears the in-place updating line so a permanent log message can be printed cleanly at column 0."""
        if not cls.is_tty():
            return
        with cls._lock:
            if cls._active:
                try:
                    sys.stdout.write(f"\r{' ' * max(cls._last_len, 80)}\r")
                    sys.stdout.flush()
                except OSError:
                    pass
                cls._active = False
                cls._last_len = 0

    @classmethod
    def finish(cls):
        """Closes the active in-place line by writing a newline."""
        if not cls.is_tty():
            return
        with cls._lock:
            if cls._active:
                try:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                except OSError:
                    pass
                cls._active = False
                cls._last_len = 0
