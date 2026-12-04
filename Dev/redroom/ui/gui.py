# @module: redroom.ui.gui
# @purpose: Redroom Web Dashboard launcher and headless compatibility shim.
# @depends-on: pathlib, threading, redroom.core.config, redroom.core.pipeline, daemon, orchestrator
# @exports: elide_text_to_width, compute_options_grid_columns, compute_table_columns, RedroomApp, launch_gui
"""Redroom Web Dashboard launcher and headless compatibility shim."""

import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.pipeline import StagedItem
from redroom.core.shortcuts import ensure_windows_shortcuts
from redroom.web.daemon import open_desktop_window
from redroom.web.orchestrator import (
    QueueEntry as QueueEntry,
    RedroomWebOrchestrator as RedroomWebOrchestrator,
    concise_stage_badge as concise_stage_badge,
    format_subtitle_suite_badge as format_subtitle_suite_badge,
)


def elide_text_to_width(
    text: str,
    pixel_width: int,
    avg_char_px: float = 6.9,
    min_chars: int = 10,
) -> str:
    """Elides a string with '...' so it fits cleanly within a target pixel column width."""
    s = str(text or "")
    if not s:
        return ""
    max_chars = max(min_chars, int(max(0.0, float(pixel_width) - 10.0) / max(1.0, avg_char_px)))
    if len(s) <= max_chars:
        return s
    return s[: max(1, max_chars - 3)].rstrip() + "..."


def compute_options_grid_columns(avail_width: int) -> int:
    """Computes responsive grid column count across compact, standard, and widescreen breakpoints."""
    w = int(avail_width or 0)
    if w >= 1520:
        return 8
    if w >= 920:
        return 4
    return 3


def compute_table_columns(header_width: int) -> dict[str, tuple[int, int]]:
    """Computes responsive `(x_offset, col_width)` coordinates for 5-column queue layouts."""
    row_width = max(760, int(header_width or 1150) - 24)
    actions_span = 172
    actions_x = max(570, row_width - actions_span)
    usable = max(560, actions_x - 10)

    id_x = 10
    st_x = 10 + int(usable * 0.37)
    cf_x = 10 + int(usable * 0.63)
    sb_x = 10 + int(usable * 0.83)

    return {
        "identity": (id_x, max(140, st_x - id_x - 10)),
        "status": (st_x, max(120, cf_x - st_x - 10)),
        "confidence": (cf_x, max(100, sb_x - cf_x - 10)),
        "subtitles": (sb_x, max(82, actions_x - sb_x - 10)),
        "actions": (actions_x, actions_span - 8),
    }


class _UiControlStub:
    """Lightweight state holder preserving telemetry decoupling assertions without Tkinter."""

    def __init__(self, text: str = "") -> None:
        self._props: dict[str, Any] = {"text": text}

    def configure(self, **kwargs: Any) -> None:
        self._props.update(kwargs)

    def cget(self, key: str) -> Any:
        return self._props.get(key, "")


class RedroomApp:
    """Background orchestrator adapter preserving legacy `RedroomApp` symbols while CustomTkinter is retired."""

    _concise_stage_badge = staticmethod(concise_stage_badge)

    def __init__(self, config: RedroomConfig | None = None) -> None:
        self.orchestrator = RedroomWebOrchestrator(config=config)
        self.config = self.orchestrator.config
        self.pipeline = self.orchestrator.pipeline
        self.antigravity = self.orchestrator.antigravity
        self.scan_btn = _UiControlStub(text="Scan & Stage Rips")
        self.progress_label = _UiControlStub(text="Ready.")
        self._current_option_cols = 4
        self._current_table_cols = compute_table_columns(1150)
        self._row_widgets: dict[str, dict[str, Any]] = {}

    @property
    def staged_items(self) -> list[StagedItem]:
        return self.orchestrator.staged_items

    @staged_items.setter
    def staged_items(self, items: list[StagedItem]) -> None:
        self.orchestrator.staged_items = list(items)

    @property
    def queue_entries(self) -> dict[str, QueueEntry]:
        return self.orchestrator.queue_entries

    @staticmethod
    def _queue_key(path: Path) -> str:
        return RedroomWebOrchestrator._queue_key(path)

    def _populate_queue_from_scan(self, files: Iterable[Path]) -> None:
        staged_by_key = {self._queue_key(it.source_path): it for it in self.staged_items}
        for fp in files:
            key = self._queue_key(fp)
            if key in staged_by_key:
                it = staged_by_key[key]
                self.orchestrator._update_entry_status(
                    fp,
                    "staged",
                    self.orchestrator._staged_status_badge(it),
                    100.0,
                    staged_item=it,
                )
            else:
                self.orchestrator._update_entry_status(fp, "queued", "⏳ Queued", 0.0)

    def _update_queue_row_in_place(
        self,
        source_path: Path,
        state: str,
        stage_text: str,
        pct: float = 0.0,
        staged_item: StagedItem | None = None,
        raw_msg: str = "",
    ) -> None:
        self.orchestrator._update_entry_status(
            source_path=source_path,
            state=state,
            stage_text=stage_text,
            pct=pct,
            staged_item=staged_item,
            raw_msg=raw_msg,
        )

    def _update_progress(self, msg: str, pct: float) -> None:
        self.orchestrator._set_progress(msg, pct)
        self.progress_label.configure(text=self.orchestrator.progress_text)

    def _consult_item(self, item: StagedItem) -> threading.Thread:
        t = threading.Thread(
            target=self.orchestrator._run_consult_worker,
            args=(item,),
            daemon=True,
            name="rr-consult-shim",
        )
        t.start()
        return t

    def _reflow_options_grid(self, avail_width: int) -> None:
        self._current_option_cols = compute_options_grid_columns(avail_width)

    def _position_row_widgets(self, _w_map: dict[str, Any], _cols: dict[str, tuple[int, int]]) -> None:
        return None

    def withdraw(self) -> None:
        return None

    def geometry(self, _spec: str) -> None:
        return None

    def update(self) -> None:
        return None

    def update_idletasks(self) -> None:
        return None

    def _on_close(self) -> None:
        self.orchestrator.shutdown_engine()

    def destroy(self) -> None:
        self._on_close()

    def mainloop(self) -> None:
        launch_gui()


def launch_gui(app_mode: bool = True, with_tray: bool = True) -> dict[str, Any]:
    """Starts the Redroom background web daemon (:5180) + system tray and opens the chromeless app window."""
    cfg = RedroomConfig.load()
    if cfg.tray_only:
        from redroom.web.daemon import start_daemon

        return start_daemon(config=cfg, with_tray=with_tray, wait_ready=True)
    ensure_windows_shortcuts()
    return open_desktop_window(config=cfg, app_mode=app_mode, with_tray=with_tray)


if __name__ == "__main__":
    launch_gui()
