# @module: redroom.core.subtitles
# @purpose: Backward-compatible facade for 8-role subtitle suite extraction, OCR demuxing, and retiming.
# @depends-on: subprocess, collections.abc, pathlib, typing, config, prober, redroom.features.subtitles
# @exports: ms_to_timestamp, timestamp_to_ms, SubtitleManager
"""Full subtitle suite extraction, OCR demuxing, retiming, and projection facade."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import CONFIG, RedroomConfig, format_console_log
from redroom.core.prober import MediaProbeResult, TrackInfo
from redroom.features.subtitles import bitmap_ocr, demuxer, sdh_roles, srt_utils, suite_extractor, track_extractor
from redroom.features.subtitles.srt_utils import ms_to_timestamp, timestamp_to_ms


class SubtitleManager:
    """Facade orchestrating Redroom's 8-role subtitle extraction, OCR, SDH verification, and retiming."""

    _MKVEXTRACT_PROGRESS_RE = demuxer.MKVEXTRACT_PROGRESS_RE
    _SRT_TIMECODE_LINE_RE = sdh_roles.SRT_TIMECODE_LINE_RE
    _SDH_PAREN_KEYWORDS_RE = sdh_roles.SDH_PAREN_KEYWORDS_RE
    _SDH_ALLCAPS_PAREN_RE = sdh_roles.SDH_ALLCAPS_PAREN_RE
    _SPEAKER_PREFIX_LINE_RE = sdh_roles.SPEAKER_PREFIX_LINE_RE
    _ORPHAN_SPEAKER_ONLY_RE = sdh_roles.ORPHAN_SPEAKER_ONLY_RE
    _ORPHAN_DASH_ONLY_RE = sdh_roles.ORPHAN_DASH_ONLY_RE
    _LENS_MANIFEST_WRITE_STMT = (
        "[System.IO.File]::WriteAllText((Join-Path $outDir 'manifest.json'), $manifestJson, $utf8NoBom)"
    )

    def __init__(self, config: RedroomConfig | None = None, log_callback: Callable[[str], None] | None = None) -> None:
        self.config = config or CONFIG
        self.log_callback = log_callback
        self.last_failed_roles: list[str] = []
        self.last_failed_track_ids: set[int] = set()
        self._pre_demuxed_raw: dict[tuple[str, int], Path] = {}

    def log(self, msg: str) -> None:
        """Emit a formatted log message via the configured callback or console."""
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
            return

        import sys

        from redroom.core.terminal import TerminalStatus

        TerminalStatus.clear()
        level = "WARNING" if ("⚠️" in msg or "[Warning]" in msg or "[Subtitle Warning]" in msg) else "INFO"
        line = format_console_log(msg, level=level)
        try:
            print(line)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(line.encode(enc, errors="replace").decode(enc, errors="replace"))

    @classmethod
    def parse_mkvextract_progress(cls, line: str) -> int | None:
        """Parse ``Progress: XX%`` lines emitted by mkvextract and return percentage ``0..100``."""
        return demuxer.parse_mkvextract_progress(line)

    @staticmethod
    def is_on_disc_subtitle(track: TrackInfo) -> bool:
        """Return True if a subtitle track is an optical bitmap format (Blu-ray/UHD PGS or DVD VobSub)."""
        return sdh_roles.is_on_disc_subtitle(track)

    def classify_subtitle_tracks(
        self, tracks: list[TrackInfo], primary_audio_lang: str | None = None
    ) -> dict[str, TrackInfo]:
        """Map detected subtitle tracks to target roles per Redroom v1.7.0 Subtitle Suite specs."""
        return sdh_roles.classify_subtitle_tracks(
            tracks, primary_audio_lang=primary_audio_lang, is_on_disc_fn=self.is_on_disc_subtitle
        )

    @classmethod
    def verify_sdh_compliance(cls, srt_path: Path, duration_seconds: float = 0.0) -> bool:
        """Verify whether an SRT file contains valid, complete SDH-compliant subtitles matching runtime."""
        return sdh_roles.verify_sdh_compliance(srt_path, duration_seconds=duration_seconds)

    @classmethod
    def generate_regular_from_sdh(cls, master_srt: Path, regular_srt: Path) -> bool:
        """Generate ``Regular.srt`` from ``Master.srt`` by stripping sound effect and music cues."""
        return sdh_roles.generate_regular_from_sdh(master_srt, regular_srt)

    @staticmethod
    def _ass_time_to_ms(ts: str) -> int:
        """Convert ASS/SSA timestamp ``H:MM:SS.cc`` to milliseconds."""
        return srt_utils.ass_time_to_ms(ts)

    def _convert_styled_text_to_srt(self, raw_path: Path, output_srt: Path) -> bool:
        """Convert ASS/SSA or WebVTT subtitle file to SRT via ffmpeg or pure-Python parser fallback."""
        return srt_utils.convert_styled_text_to_srt(self.config, raw_path, output_srt, log_fn=self.log)

    def _run_mkvextract_with_telemetry(
        self,
        cmd: list[str],
        mkv_path: Path,
        track: TrackInfo,
        watched_paths: list[Path],
        label_prefix: str,
        progress_callback: Callable[[str, float], None] | None,
        current_pct: float,
        progress_span: float = 8.0,
    ) -> subprocess.CompletedProcess[Any]:
        """Run mkvextract with Liveness Watchdog, stdout Progress parsing, and EMA-smoothed I/O ETA."""
        return demuxer.run_mkvextract_with_telemetry(
            config=self.config,
            cmd=cmd,
            mkv_path=mkv_path,
            watched_paths=watched_paths,
            label_prefix=label_prefix,
            progress_callback=progress_callback,
            current_pct=current_pct,
            progress_span=progress_span,
            parse_progress_fn=self.parse_mkvextract_progress,
        )

    def _raw_scratch_path_for_track(self, mkv_path: Path, track: TrackInfo) -> Path | None:
        """Build a PID/thread-isolated scratch output path for a subtitle track based on codec."""
        return demuxer.raw_scratch_path_for_track(self.config, mkv_path, track)

    def batch_demux_tracks(
        self,
        mkv_path: Path,
        tracks: list[TrackInfo],
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 75.0,
        progress_span: float = 5.0,
        role_summary: str = "",
    ) -> dict[int, Path]:
        """Demux 2+ subtitle tracks from an MKV container in a single sequential ``mkvextract`` pass."""
        return demuxer.batch_demux_tracks(
            config=self.config,
            mkv_path=mkv_path,
            tracks=tracks,
            raw_scratch_fn=self._raw_scratch_path_for_track,
            run_mkvextract_fn=self._run_mkvextract_with_telemetry,
            log_fn=self.log,
            progress_callback=progress_callback,
            current_pct=current_pct,
            progress_span=progress_span,
            role_summary=role_summary,
        )

    def extract_track_to_srt(
        self,
        mkv_path: Path,
        track: TrackInfo,
        output_srt: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 30.0,
    ) -> bool:
        """Extract a single subtitle track and convert to SRT via Google Lens / Tesseract or ASS/VTT parser."""
        return track_extractor.extract_track_to_srt(
            config=self.config,
            mkv_path=mkv_path,
            track=track,
            output_srt=output_srt,
            pre_demuxed_raw=self._pre_demuxed_raw,
            run_mkvextract_fn=self._run_mkvextract_with_telemetry,
            convert_styled_fn=self._convert_styled_text_to_srt,
            ocr_bitmap_fn=self._ocr_bitmap,
            log_fn=self.log,
            progress_callback=progress_callback,
            current_pct=current_pct,
        )

    @staticmethod
    def _clean_ocr_punctuation(text: str) -> str:
        """Normalize token spacing produced by word-level coordinate joining."""
        return bitmap_ocr.clean_ocr_punctuation(text)

    @classmethod
    def _map_lens_coords_to_bands(
        cls, words: list[dict[str, Any]], bands: list[dict[str, Any]]
    ) -> list[tuple[int, int, str]]:
        """Map Google Lens ``--get-coords`` word bounding boxes into vertical subtitle Y-bands."""
        return bitmap_ocr.map_lens_coords_to_bands(words, bands)

    def _ocr_with_google_lens(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 30.0,
    ) -> bool:
        """Unpack ``.sup`` or ``.sub/.idx`` into composite PNG sheets and OCR via Google Lens CLI."""
        return bitmap_ocr.ocr_with_google_lens(
            config=self.config,
            bitmap_path=bitmap_path,
            output_srt=output_srt,
            map_coords_fn=self._map_lens_coords_to_bands,
            log_fn=self.log,
            progress_callback=progress_callback,
            current_pct=current_pct,
            manifest_write_stmt=self._LENS_MANIFEST_WRITE_STMT,
        )

    def _ocr_with_tesseract(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 30.0,
    ) -> bool:
        """Execute local Tesseract OCR on bitmap subtitle via SubtitleEdit CLI."""
        return bitmap_ocr.ocr_with_tesseract(
            config=self.config,
            bitmap_path=bitmap_path,
            output_srt=output_srt,
            log_fn=self.log,
            progress_callback=progress_callback,
            current_pct=current_pct,
        )

    def _ocr_bitmap(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 30.0,
    ) -> bool:
        """Run OCR on bitmap subtitle using Google Lens first, falling back to SubtitleEdit Tesseract."""
        if self._ocr_with_google_lens(
            bitmap_path, output_srt, progress_callback=progress_callback, current_pct=current_pct
        ):
            return True
        return self._ocr_with_tesseract(
            bitmap_path, output_srt, progress_callback=progress_callback, current_pct=current_pct
        )

    def extract_full_suite(
        self,
        mkv_path: Path,
        probe: MediaProbeResult,
        dest_folder: Path,
        progress_callback: Callable[[str, float], None] | None = None,
        base_pct: float = 75.0,
        max_pct: float = 88.0,
        skip_track_ids: set[int] | None = None,
        preextracted_tracks: dict[int, Path] | None = None,
    ) -> list[str]:
        """Extract and write all classified subtitle roles directly into ``dest_folder``."""
        return suite_extractor.extract_full_suite(
            mgr=self,
            mkv_path=mkv_path,
            probe=probe,
            dest_folder=dest_folder,
            progress_callback=progress_callback,
            base_pct=base_pct,
            max_pct=max_pct,
            skip_track_ids=skip_track_ids,
            preextracted_tracks=preextracted_tracks,
        )

    def project_sidecars_for_mkv(self, mkv_file: Path, target_folder: Path | None = None) -> list[Path]:
        """Deprecated v1.1.0 compatibility stub; Redroom standardizes on root role SRT filenames."""
        return []

    def slice_srt(self, srt_path: Path, start_ms: int, end_ms: int, output_srt: Path) -> bool:
        """Slice an SRT file between ``start_ms`` and ``end_ms``, resetting timestamps to ``00:00:00,000``."""
        return srt_utils.slice_srt(srt_path, start_ms, end_ms, output_srt)

    def extract_dialogue_samples(self, srt_path: Path) -> dict[str, str]:
        """Extract cleaned dialogue samples partitioned across opening, middle, climax, and all segments."""
        return srt_utils.extract_dialogue_samples(srt_path)

    def inject_role_srts_into_mkv(
        self,
        mkv_path: Path,
        subs_dir: Path,
        roles: list[str] | None = None,
    ) -> dict[str, Any]:
        """Mux generated UTF-8 role ``.srt`` files into an MKV container via ``subtitle_injector``."""
        from redroom.core.subtitle_injector import inject_role_srts_into_mkv as _inject_srts

        return _inject_srts(
            mkv_path=mkv_path,
            subs_dir=subs_dir,
            config=self.config,
            roles=roles,
        )


__all__ = [
    "SubtitleManager",
    "ms_to_timestamp",
    "timestamp_to_ms",
]
