# @module: redroom.core.prober
# @purpose: Media container inspection and stream/chapter probing via mkvmerge and ffprobe.
# @depends-on: ctypes, dataclasses, json, pathlib, re, subprocess, time, redroom.core.config
# @exports: TrackInfo, ChapterInfo, MediaProbeResult, Prober
"""Media inspection and container probing via mkvmerge and ffprobe."""

import contextlib
import ctypes
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config import CONFIG, RedroomConfig

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


@dataclass
class TrackInfo:
    id: int
    type: str  # 'video', 'audio', 'subtitles'
    codec: str
    language: str = "und"
    track_name: str = ""
    is_default: bool = False
    is_forced: bool = False
    is_hearing_impaired: bool = False
    is_commentary: bool = False
    channels: int = 0
    width: int = 0
    height: int = 0


@dataclass
class ChapterInfo:
    id: int
    start_time_ms: int
    start_time_str: str
    title: str = ""


@dataclass
class MediaProbeResult:
    path: Path
    filename: str
    size_bytes: int
    duration_seconds: float
    video_tracks: list[TrackInfo] = field(default_factory=list)
    audio_tracks: list[TrackInfo] = field(default_factory=list)
    subtitle_tracks: list[TrackInfo] = field(default_factory=list)
    chapters: list[ChapterInfo] = field(default_factory=list)
    edition_tag: str | None = None
    disc_tag: str | None = None
    source_hint: str = "DVD"  # DVD, BR, UHD

    @property
    def has_embedded_subtitles(self) -> bool:
        return len(self.subtitle_tracks) > 0

    @property
    def primary_video(self) -> TrackInfo | None:
        return self.video_tracks[0] if self.video_tracks else None


class Prober:
    def __init__(self, config: RedroomConfig | None = None):
        self.config = config or CONFIG

    def is_file_locked(self, path: Path, retries: int = 3, retry_delay: float = 0.25) -> bool:
        """Verifies whether another process (MakeMKV, HandBrake, copy) has an open WRITE lock.

        Uses Win32 CreateFileW with GENERIC_READ and dwShareMode=FILE_SHARE_READ|FILE_SHARE_DELETE
        (omitting FILE_SHARE_WRITE). This allows concurrent read-only scanners (Backblaze, DriveFS,
        Explorer) without false-positive skips, while immediately detecting any active writer handle!
        """
        if not path.exists():
            return True

        if os.name == "nt":
            with contextlib.suppress(Exception):
                kernel32 = ctypes.windll.kernel32
                kernel32.CreateFileW.argtypes = [
                    ctypes.c_wchar_p,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                ]
                kernel32.CreateFileW.restype = ctypes.c_void_p
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle.restype = ctypes.c_int

                attempts = max(1, int(retries))
                for attempt in range(attempts):
                    handle = kernel32.CreateFileW(
                        str(path),
                        GENERIC_READ,
                        FILE_SHARE_READ | FILE_SHARE_DELETE,
                        None,
                        OPEN_EXISTING,
                        FILE_ATTRIBUTE_NORMAL,
                        None,
                    )
                    if handle is not None and handle != INVALID_HANDLE_VALUE and handle != 0:
                        kernel32.CloseHandle(handle)
                        return False
                    if attempt < attempts - 1 and retry_delay > 0:
                        time.sleep(retry_delay)
                return True

        try:
            if not os.access(str(path), os.W_OK):
                handle = os.open(str(path), os.O_RDONLY)
            else:
                handle = os.open(str(path), os.O_RDWR)
            os.close(handle)
            return False
        except (PermissionError, OSError):
            return True

    def extract_tags_from_name(self, filename: str) -> tuple[str | None, str | None, str]:
        """Extracts edition tags, disc track identifiers, and source hints from filename."""
        edition_match = re.search(r"\{edition-([^}]+)\}", filename, re.IGNORECASE)
        edition_tag = edition_match.group(1) if edition_match else None

        # Check for disc track pattern (e.g., DVD-B1, B1, C2, c9, t01)
        disc_match = re.search(r"(\b(?:DVD-|BR-|UHD-)?[BCbc]\d+\b|\bt\d+\b)", filename)
        disc_tag = disc_match.group(1).upper() if disc_match else None

        # Source hint
        source_hint = "DVD"
        if "UHD" in filename.upper() or "4K" in filename.upper() or "2160" in filename:
            source_hint = "UHD"
        elif (
            "BR" in filename.upper()
            or "BLURAY" in filename.upper()
            or "BLU-RAY" in filename.upper()
            or "1080" in filename
        ):
            source_hint = "BR"

        return edition_tag, disc_tag, source_hint

    def _parse_probe_tracks(
        self, data: dict[str, Any], source_hint: str
    ) -> tuple[list[TrackInfo], list[TrackInfo], list[TrackInfo], str]:
        video_tracks: list[TrackInfo] = []
        audio_tracks: list[TrackInfo] = []
        subtitle_tracks: list[TrackInfo] = []
        for t in data.get("tracks", []):
            track_type = t.get("type")
            props = t.get("properties", {})
            t_id, codec = t.get("id", 0), t.get("codec", "")
            lang, track_name = props.get("language", "und"), props.get("track_name", "")
            is_default, is_forced = props.get("default_track", False), props.get("forced_track", False)
            is_hi = props.get("hearing_impaired_track", False) or "SDH" in track_name.upper()
            is_comm = (
                props.get("commentary_track", False)
                or "COMMENTARY" in track_name.upper()
                or "DIRECTOR" in track_name.upper()
            )
            if track_type == "video":
                dims = props.get("pixel_dimensions", "0x0").split("x")
                w, h = dims[0], dims[-1]
                v_track = TrackInfo(
                    id=t_id,
                    type="video",
                    codec=codec,
                    language=lang,
                    track_name=track_name,
                    is_default=is_default,
                    width=int(w) if w.isdigit() else 0,
                    height=int(h) if h.isdigit() else 0,
                )
                video_tracks.append(v_track)
                if v_track.height >= 2100:
                    source_hint = "UHD"
                elif v_track.height >= 1000 and source_hint != "UHD":
                    source_hint = "BR"
            elif track_type == "audio":
                audio_tracks.append(
                    TrackInfo(
                        id=t_id,
                        type="audio",
                        codec=codec,
                        language=lang,
                        track_name=track_name,
                        is_default=is_default,
                        is_commentary=is_comm,
                        channels=props.get("audio_channels", 2),
                    )
                )
            elif track_type == "subtitles":
                subtitle_tracks.append(
                    TrackInfo(
                        id=t_id,
                        type="subtitles",
                        codec=codec,
                        language=lang,
                        track_name=track_name,
                        is_default=is_default,
                        is_forced=is_forced,
                        is_hearing_impaired=is_hi,
                        is_commentary=is_comm,
                    )
                )
        return video_tracks, audio_tracks, subtitle_tracks, source_hint

    def _parse_probe_chapters(self, path: Path, data: dict[str, Any]) -> list[ChapterInfo]:
        chapters: list[ChapterInfo] = []
        total_chapter_entries = 0
        for ch in data.get("chapters", []):
            if not isinstance(ch, dict):
                continue
            total_chapter_entries += int(ch.get("num_entries", 0) or 0)
            entries = ch.get("entries")
            if isinstance(entries, list):
                for entry in entries:
                    start_ms = entry.get("starts", 0) // 1_000_000
                    seconds = (start_ms / 1000.0) % 60
                    minutes = (start_ms // (1000 * 60)) % 60
                    hours = start_ms // (1000 * 60 * 60)
                    time_str = f"{hours:02d}:{minutes:02d}:{seconds:06.3f}"
                    title = entry.get("title", f"Chapter {entry.get('id', len(chapters) + 1)}")
                    chapters.append(
                        ChapterInfo(
                            id=entry.get("id", len(chapters) + 1),
                            start_time_ms=start_ms,
                            start_time_str=time_str,
                            title=title,
                        )
                    )
        if total_chapter_entries > 0 and not chapters:
            chapters = self._probe_chapters_ffprobe(path)
        return chapters

    def probe(self, path: Path) -> MediaProbeResult:
        """Inspects container structure and streams using mkvmerge -J."""
        if not path.exists():
            raise FileNotFoundError(f"File does not exist: {path}")

        edition_tag, disc_tag, source_hint = self.extract_tags_from_name(path.name)
        size_bytes = path.stat().st_size

        cmd = [self.config.mkvmerge_path, "-J", str(path)]
        res = self.config.run_cmd(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", timeout=30
        )
        if res.returncode not in (0, 1) or not (res.stdout and res.stdout.strip()):
            raise RuntimeError(f"mkvmerge probe failed on {path.name} (code {res.returncode}): {res.stderr}")

        data = json.loads(res.stdout)
        duration_ns = data.get("container", {}).get("properties", {}).get("duration", 0)
        duration_seconds = duration_ns / 1_000_000_000.0 if duration_ns else 0.0
        if duration_seconds <= 0:
            duration_seconds = self._probe_duration_ffprobe(path)

        video_tracks, audio_tracks, subtitle_tracks, source_hint = self._parse_probe_tracks(data, source_hint)
        chapters = self._parse_probe_chapters(path, data)
        return MediaProbeResult(
            path=path,
            filename=path.name,
            size_bytes=size_bytes,
            duration_seconds=duration_seconds,
            video_tracks=video_tracks,
            audio_tracks=audio_tracks,
            subtitle_tracks=subtitle_tracks,
            chapters=chapters,
            edition_tag=edition_tag,
            disc_tag=disc_tag,
            source_hint=source_hint,
        )

    def _probe_chapters_ffprobe(self, path: Path) -> list[ChapterInfo]:
        """Extracts individual chapter start timestamps via ffprobe when mkvmerge -J reports num_entries > 0."""
        chapters: list[ChapterInfo] = []
        with contextlib.suppress(subprocess.SubprocessError, ValueError, OSError, json.JSONDecodeError):
            cmd = [self.config.ffprobe_path, "-v", "error", "-print_format", "json", "-show_chapters", str(path)]
            res = self.config.run_cmd(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", timeout=30
            )
            if res.returncode == 0 and res.stdout and res.stdout.strip():
                ch_data = json.loads(res.stdout)
                for idx, entry in enumerate(ch_data.get("chapters", []), start=1):
                    start_ms = round(float(entry.get("start_time", 0.0) or 0.0) * 1000.0)
                    seconds = (start_ms / 1000.0) % 60
                    minutes = (start_ms // (1000 * 60)) % 60
                    hours = start_ms // (1000 * 60 * 60)
                    time_str = f"{hours:02d}:{minutes:02d}:{seconds:06.3f}"
                    tags = entry.get("tags") or {}
                    chapters.append(
                        ChapterInfo(
                            id=idx,
                            start_time_ms=start_ms,
                            start_time_str=time_str,
                            title=tags.get("title") or f"Chapter {idx}",
                        )
                    )
        return chapters

    def _probe_duration_ffprobe(self, path: Path) -> float:
        """Fallback to ffprobe if duration is missing from mkv container headers."""
        with contextlib.suppress(subprocess.SubprocessError, ValueError, OSError):
            cmd = [
                self.config.ffprobe_path,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ]
            res = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
            if res.returncode == 0 and res.stdout.strip():
                return float(res.stdout.strip())
        return 0.0
