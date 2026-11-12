"""Full Subtitle Suite Extraction, OCR Demuxing, Retiming, and Projection."""
import os
import re
import json
import shutil
import threading
import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Tuple, Callable, Any, Set

from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    sanitize_filename,
    format_console_log,
    safe_unlink,
    register_active_scratch,
    unregister_active_scratch,
)
from redroom.core.prober import TrackInfo, MediaProbeResult


def ms_to_timestamp(ms: int) -> str:
    """Converts milliseconds to SRT timestamp HH:MM:SS,mmm."""
    if ms < 0:
        ms = 0
    total_seconds = ms // 1000
    millis = ms % 1000
    seconds = total_seconds % 60
    minutes = (total_seconds // 60) % 60
    hours = total_seconds // 3600
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def timestamp_to_ms(ts: str) -> int:
    """Converts SRT timestamp HH:MM:SS,mmm or HH:MM:SS.mmm to milliseconds."""
    ts = ts.replace(".", ",").strip()
    match = re.match(r"(\d+):(\d+):(\d+),(\d+)", ts)
    if not match:
        return 0
    h, m, s, ms = map(int, match.groups())
    # Pad ms if needed
    if len(match.group(4)) == 1:
        ms *= 100
    elif len(match.group(4)) == 2:
        ms *= 10
    return (h * 3600 + m * 60 + s) * 1000 + ms


class SubtitleManager:
    _MKVEXTRACT_PROGRESS_RE = re.compile(r"Progress:\s*(\d+)%", re.IGNORECASE)
    _SRT_TIMECODE_LINE_RE = re.compile(
        r"(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})"
    )
    _SDH_PAREN_KEYWORDS_RE = re.compile(
        r"\([^\)\r\n]{0,30}\b(?:"
        r"sighs?|gasps?|groans?|laughs?|laughter|chuckles?|chuckling|crying|cries|"
        r"screams?|screaming|applause|whispers?|whispering|music|snorts?|clears\s+throat|"
        r"coughs?|coughing|whimpers?|whimpering|sobs?|sobbing|cheers?|cheering|gunfire|gunshots?|"
        r"grunts?|exclaims?|snickers?|giggles?|giggling|panting|pants|shouts?|shouting|"
        r"yells?|yelling|humming|hums|rings?|ringing|slams?|slamming|knocks?|knocking|"
        r"barks?|barking|roars?|roaring|thunder|footsteps?|sirens?|horns?|bells?|beeps?|beeping|"
        r"buzzing|buzzes|crash(?:es|ing)?|explosions?|static|indistinct|inaudible|"
        r"mutters?|muttering|murmurs?|murmuring|breathing|breathes|inhales?|exhales?|"
        r"creaks?|creaking|clicks?|clicking|rattles?|rattling|rustling|"
        r"speaking\s+[a-z]+|in\s+(?:english|spanish|french|german|japanese|italian|russian|mandarin|korean|latin)|"
        r"on\s+(?:tv|radio|phone|speaker|intercom)|over\s+(?:speaker|intercom|radio|pa)|voiceover"
        r")\b[^\)\r\n]*\)",
        re.IGNORECASE,
    )
    _SDH_ALLCAPS_PAREN_RE = re.compile(r"\([A-Z][A-Z0-9\s\,\.\-\!\'\:\#]{2,55}\)")
    _SPEAKER_PREFIX_LINE_RE = re.compile(r"^(?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}:[ \t]+\S", re.MULTILINE)
    _ORPHAN_SPEAKER_ONLY_RE = re.compile(r"^(?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}:\s*$")
    _ORPHAN_DASH_ONLY_RE = re.compile(r"^[-–—]+\s*$")

    def __init__(self, config: Optional[RedroomConfig] = None, log_callback: Optional[Callable[[str], None]] = None):
        self.config = config or CONFIG
        self.log_callback = log_callback
        self.last_failed_roles: List[str] = []
        self.last_failed_track_ids: Set[int] = set()
        self._pre_demuxed_raw: Dict[Tuple[str, int], Path] = {}

    def log(self, msg: str):
        if self.log_callback and callable(self.log_callback):
            self.log_callback(msg)
        else:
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
    def parse_mkvextract_progress(cls, line: str) -> Optional[int]:
        """Parses 'Progress: XX%' lines emitted by mkvextract and returns percentage 0..100."""
        if not line:
            return None
        m = cls._MKVEXTRACT_PROGRESS_RE.search(line)
        if not m:
            return None
        return max(0, min(100, int(m.group(1))))

    @staticmethod
    def is_on_disc_subtitle(track: TrackInfo) -> bool:
        """Determines if a subtitle track is an on-disc optical bitmap format (Blu-ray/UHD PGS or DVD VobSub)."""
        codec = (track.codec or "").lower()
        return any(c in codec for c in ("pgs", "hdmv", "vobsub", "dvd"))

    def classify_subtitle_tracks(
        self,
        tracks: List[TrackInfo],
        primary_audio_lang: Optional[str] = None
    ) -> Dict[str, TrackInfo]:
        """Maps detected subtitle tracks to target roles per Redroom v1.7.0 Subtitle Suite specifications:
        
        Roles:
        - Master.srt: Verified good SDH-compliant on-disc bitmap track (.pgs / .sub).
        - Regular.srt: Standard non-SDH dialogue-only on-disc subtitles (or stripped from Master.srt).
        - Auto.srt: Any non-disc subtitle format (e.g. text .srt / .ass embedded in container, or ASR).
        - Translation.srt: Translated English from original foreign pre-dubbed dialogue.
        - Forced.srt: Foreign/alien dialogue segments or on-screen signs.
        - Commentary.srt: Audio commentary subtitles.
        - JPN.srt: Native Japanese text subtitles.
        - Extra.srt: Overflow unmapped tracks.
        """
        role_map: Dict[str, TrackInfo] = {}
        if not tracks:
            return role_map

        is_foreign_media = bool(
            primary_audio_lang and primary_audio_lang.lower() not in ("en", "eng", "english", "und")
        )

        # Pass 1: Tagged and specialized roles
        for t in tracks:
            lang = (t.language or "und").lower()
            name = (t.track_name or "").lower()

            # Japanese native
            if lang in ("ja", "jpn", "japanese") or "japan" in name:
                if "JPN.srt" not in role_map:
                    role_map["JPN.srt"] = t
                continue

            # Commentary
            if t.is_commentary or "commentary" in name or "director" in name:
                if "Commentary.srt" not in role_map:
                    role_map["Commentary.srt"] = t
                continue

            # Forced (alien dialogue, selective signs, or forced flag)
            if t.is_forced or "forced" in name or "alien" in name:
                if "Forced.srt" not in role_map:
                    role_map["Forced.srt"] = t
                continue

            # Explicit Translation (pre-dubbed foreign dialogue translation or signs)
            if (
                "translation" in name
                or "literal" in name
                or "signs" in name
                or (is_foreign_media and ("dialogue" in name or "sub" in name))
            ):
                if "Translation.srt" not in role_map:
                    role_map["Translation.srt"] = t
                continue

        # Pass 2: English tracks (en, eng, english, und) strictly partitioned by on-disc vs non-disc provenance
        claimed_ids = {t.id for t in role_map.values()}
        unclaimed_eng = [
            t for t in tracks
            if t.id not in claimed_ids
            and (t.language or "und").lower() in ("en", "eng", "english", "und")
            and not t.is_commentary and "commentary" not in (t.track_name or "").lower()
        ]

        on_disc_eng = [t for t in unclaimed_eng if self.is_on_disc_subtitle(t)]
        non_disc_eng = [t for t in unclaimed_eng if not self.is_on_disc_subtitle(t)]

        # On-disc tracks: look for SDH vs non-SDH
        sdh_candidates = [
            t for t in on_disc_eng
            if t.is_hearing_impaired or bool(re.search(r"\b(?:sdh|cc|dubtitle)\b", (t.track_name or "").lower()))
        ]
        non_sdh_candidates = [t for t in on_disc_eng if t not in sdh_candidates]

        # On foreign-primary-audio discs (e.g. anime/foreign films), plain non-SDH English disc subtitles
        # translate the original pre-dubbed foreign audio unless an explicit Translation track was already claimed.
        if is_foreign_media and "Translation.srt" not in role_map and non_sdh_candidates:
            role_map["Translation.srt"] = non_sdh_candidates.pop(0)

        remaining_on_disc = [
            t for t in on_disc_eng
            if t.id not in {trk.id for trk in role_map.values()}
        ]
        sdh_candidates = [t for t in sdh_candidates if t in remaining_on_disc]
        non_sdh_candidates = [t for t in non_sdh_candidates if t in remaining_on_disc]

        if sdh_candidates:
            # Sourced from on-disc SDH track
            role_map["Master.srt"] = sdh_candidates.pop(0)
            # If an explicit non-SDH on-disc track also exists, map it to Regular.srt
            if non_sdh_candidates:
                role_map["Regular.srt"] = non_sdh_candidates.pop(0)
            elif sdh_candidates:
                role_map["Regular.srt"] = sdh_candidates.pop(0)
        elif remaining_on_disc:
            # First on-disc candidate assigned to Master.srt for OCR & empirical SDH verification
            role_map["Master.srt"] = remaining_on_disc.pop(0)
            if remaining_on_disc:
                role_map["Regular.srt"] = remaining_on_disc.pop(0)

        # Non-disc tracks (e.g. text .srt / .ass embedded in container) -> strictly Auto.srt
        if non_disc_eng and "Auto.srt" not in role_map:
            role_map["Auto.srt"] = non_disc_eng.pop(0)

        # Pass 3: Overflow / Extra.srt
        final_claimed_ids = {t.id for t in role_map.values()}
        remaining_tracks = [t for t in tracks if t.id not in final_claimed_ids]
        if remaining_tracks and "Extra.srt" not in role_map:
            role_map["Extra.srt"] = remaining_tracks[0]

        return role_map

    @classmethod
    def verify_sdh_compliance(cls, srt_path: Path, duration_seconds: float = 0.0) -> bool:
        """Verifies whether an SRT file contains valid, complete SDH-compliant subtitles matching the video.
        
        Criteria:
        - Valid SRT structure with sane event count (>=100 events for full-length media >=20 min, scaled for shorter clips).
        - Valid timecodes aligned with video duration_seconds (non-inverted, within container runtime bounds, non-truncated).
        - Empirical presence of SDH indicators: bracketed cues [sound], SDH parenthetical cues (sighs)/(DOOR SLAMS),
          music notes ♪/♫, or uppercase speaker attribution prefixes (SARAH: Hello).
        """
        if not srt_path.exists() or srt_path.stat().st_size < 10:
            return False
        try:
            with open(srt_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()

            blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
            valid_events: List[Tuple[int, int]] = []
            for b in blocks:
                lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
                if len(lines) < 2:
                    continue
                tc_line_idx = 1 if (len(lines) >= 2 and "-->" in lines[1]) else (0 if "-->" in lines[0] else -1)
                if tc_line_idx < 0 or len(lines) <= tc_line_idx + 1:
                    continue
                m = cls._SRT_TIMECODE_LINE_RE.search(lines[tc_line_idx])
                if not m:
                    continue
                start_ms = timestamp_to_ms(m.group(1))
                end_ms = timestamp_to_ms(m.group(2))
                if end_ms < start_ms:
                    continue
                valid_events.append((start_ms, end_ms))

            num_events = len(valid_events)
            if duration_seconds >= 1200.0:
                min_events = 100
            elif duration_seconds >= 60.0:
                min_events = max(10, int(duration_seconds / 15.0))
            else:
                min_events = 1

            if num_events < min_events:
                return False

            if duration_seconds >= 60.0:
                dur_ms = duration_seconds * 1000.0
                min_start_ms = min(s for s, _ in valid_events)
                max_end_ms = max(e for _, e in valid_events)
                upper_bound_ms = dur_ms * 1.10 + 60_000.0
                in_bounds_count = sum(1 for s, _ in valid_events if s <= upper_bound_ms)

                if min_start_ms >= dur_ms:
                    return False
                if (in_bounds_count / num_events) < 0.90:
                    return False
                if duration_seconds >= 1200.0 and max_end_ms < (dur_ms * 0.20):
                    return False

            has_brackets = bool(re.search(r"\[[A-Za-z♪♫][^\[\]\r\n]{1,70}\]", text))
            has_music = bool(re.search(r"[♪♫]", text))
            has_parentheticals = bool(
                cls._SDH_PAREN_KEYWORDS_RE.search(text) or cls._SDH_ALLCAPS_PAREN_RE.search(text)
            )
            has_speakers = bool(cls._SPEAKER_PREFIX_LINE_RE.search(text))

            return has_brackets or has_music or has_parentheticals or has_speakers
        except Exception:
            return False

    @classmethod
    def generate_regular_from_sdh(cls, master_srt: Path, regular_srt: Path) -> bool:
        """Generates Regular.srt from Master.srt by stripping sound effect and music cues
        ([music playing], (sighs), (DOOR SLAMS), ♪ ... ♪) while preserving spoken parentheticals
        and speaker attribution (e.g. 'JOHN: Hello'). Drops orphaned speaker-only lines.
        """
        if not master_srt.exists() or master_srt.stat().st_size == 0:
            return False
        try:
            with open(master_srt, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            # Split into discrete SRT blocks FIRST so stripping a top-line SDH cue never
            # injects a blank line between the timecode and spoken dialogue on line 2.
            blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
            cleaned_blocks = []
            block_idx = 1
            for b in blocks:
                lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
                if len(lines) >= 3 and "-->" in lines[1]:
                    text_lines = []
                    for raw_line in lines[2:]:
                        # 1. Strip bracketed cues: [door slams!], [instrumental music], [in Na'vi]
                        stripped = re.sub(r"\[[^\]\r\n]*\]", "", raw_line)
                        # 2. Strip ALL-CAPS SDH parentheticals and sound/tone/action keyword parentheticals
                        #    while preserving normal lowercase spoken parentheticals like "(and his brother)".
                        stripped = cls._SDH_ALLCAPS_PAREN_RE.sub("", stripped)
                        stripped = cls._SDH_PAREN_KEYWORDS_RE.sub("", stripped)
                        # 3. Strip music notes and lyrics between music notes
                        stripped = re.sub(r"[♪♫][^♪♫\r\n]*[♪♫]?", "", stripped)
                        stripped = re.sub(r"[♪♫]", "", stripped)

                        cleaned_line = re.sub(r"[ \t]+", " ", stripped).strip()
                        cleaned_line = re.sub(
                            r"^((?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}):\s*",
                            r"\1: ",
                            cleaned_line,
                        ).strip()
                        if not cleaned_line:
                            continue
                        if cls._ORPHAN_SPEAKER_ONLY_RE.match(cleaned_line):
                            continue
                        if cls._ORPHAN_DASH_ONLY_RE.match(cleaned_line):
                            continue
                        text_lines.append(cleaned_line)
                    if text_lines:
                        cleaned_blocks.append(f"{block_idx}\n{lines[1]}\n" + "\n".join(text_lines))
                        block_idx += 1

            if not cleaned_blocks:
                return False

            regular_srt.parent.mkdir(parents=True, exist_ok=True)
            with open(regular_srt, "w", encoding="utf-8") as f:
                f.write("\n\n".join(cleaned_blocks) + "\n")
            return True
        except Exception:
            return False

    @staticmethod
    def _ass_time_to_ms(ts: str) -> int:
        """Converts ASS/SSA timestamp H:MM:SS.cc to milliseconds."""
        m = re.match(r"(\d+):(\d+):(\d+)[\.,](\d+)", ts.strip())
        if not m:
            return 0
        h, mins, secs, frac = m.groups()
        if len(frac) == 1:
            ms = int(frac) * 100
        elif len(frac) == 2:
            ms = int(frac) * 10
        else:
            ms = int(frac[:3])
        return (int(h) * 3600 + int(mins) * 60 + int(secs)) * 1000 + ms

    def _convert_styled_text_to_srt(self, raw_path: Path, output_srt: Path) -> bool:
        """Converts ASS/SSA or WebVTT subtitle file to SRT via ffmpeg or pure-Python parser fallback."""
        output_srt.parent.mkdir(parents=True, exist_ok=True)
        # 1. Attempt ffmpeg conversion if available
        try:
            cmd = [
                self.config.ffmpeg_path,
                "-y",
                "-i", str(raw_path),
                str(output_srt)
            ]
            res = self.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            if res.returncode == 0 and output_srt.exists() and output_srt.stat().st_size > 10:
                return True
        except Exception:
            pass

        # 2. Pure-Python ASS/SSA and WebVTT parser fallback
        if not raw_path.exists():
            return False
        try:
            content = raw_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return False

        srt_blocks: List[str] = []
        if "Dialogue:" in content:
            idx = 1
            for line in content.splitlines():
                if not line.startswith("Dialogue:"):
                    continue
                parts = line[len("Dialogue:"):].split(",", 9)
                if len(parts) < 10:
                    continue
                start_ms = self._ass_time_to_ms(parts[1])
                end_ms = self._ass_time_to_ms(parts[2])
                text = parts[9]
                text = re.sub(r"\{[^}]*\}", "", text)
                text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ").strip()
                if text:
                    srt_blocks.append(f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n{text}")
                    idx += 1
        elif "-->" in content:
            idx = 1
            for block in re.split(r"\r?\n\s*\r?\n", content.strip()):
                lines = [l.strip() for l in block.splitlines() if l.strip()]
                if not lines or lines[0].upper().startswith("WEBVTT"):
                    continue
                t_idx = next((i for i, l in enumerate(lines) if "-->" in l), -1)
                if t_idx == -1:
                    continue
                tm = re.search(r"(?:(\d+):)?(\d+:\d+[\.,]\d+)\s*-->\s*(?:(\d+):)?(\d+:\d+[\.,]\d+)", lines[t_idx])
                if not tm:
                    continue
                s_str = f"{tm.group(1) or '00'}:{tm.group(2)}"
                e_str = f"{tm.group(3) or '00'}:{tm.group(4)}"
                start_ms = timestamp_to_ms(s_str)
                end_ms = timestamp_to_ms(e_str)
                text_lines = lines[t_idx + 1:]
                if text_lines:
                    srt_blocks.append(
                        f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n" + "\n".join(text_lines)
                    )
                    idx += 1

        if not srt_blocks:
            return False

        output_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
        return True

    def _run_mkvextract_with_telemetry(
        self,
        cmd: List[str],
        mkv_path: Path,
        track: TrackInfo,
        watched_paths: List[Path],
        label_prefix: str,
        progress_callback: Optional[Callable[[str, float], None]],
        current_pct: float,
        progress_span: float = 8.0
    ) -> subprocess.CompletedProcess:
        """Runs mkvextract with Liveness Watchdog, stdout Progress: X% parsing, and EMA-smoothed I/O ETA."""
        try:
            mkv_size_bytes = mkv_path.stat().st_size if mkv_path.exists() else 0
        except OSError:
            mkv_size_bytes = 0

        state: Dict[str, Any] = {
            "stdout_pct": 0.0,
            "ema_mbps": 0.0,
            "low_io_ticks": 0,
        }

        def _format_eta(rem_seconds: float) -> str:
            rem_i = max(0, int(round(rem_seconds)))
            if rem_i <= 0:
                return ""
            if rem_i >= 3600:
                h = rem_i // 3600
                m = (rem_i % 3600) // 60
                return f" | ETA ~{h}h {m:02d}m"
            if rem_i >= 60:
                m = rem_i // 60
                s = rem_i % 60
                return f" | ETA ~{m}m {s:02d}s"
            return f" | ETA ~{rem_i}s"

        def _on_line(line: str):
            parsed = self.parse_mkvextract_progress(line)
            if parsed is not None:
                state["stdout_pct"] = max(float(state["stdout_pct"]), float(parsed))
                if progress_callback and callable(progress_callback):
                    mapped = current_pct + (state["stdout_pct"] / 100.0) * progress_span
                    progress_callback(f"{label_prefix}: {int(state['stdout_pct'])}% demuxed", mapped)

        def _on_telemetry(telem: Dict[str, Any]):
            if not (progress_callback and callable(progress_callback)):
                return
            elapsed = float(telem.get("elapsed", 0.0) or 0.0)
            read_bytes = int(telem.get("read_bytes", 0) or 0)
            read_mbps = float(telem.get("read_mbps", 0.0) or 0.0)

            if read_mbps > 0.01:
                if state["ema_mbps"] <= 0.01:
                    state["ema_mbps"] = read_mbps
                else:
                    state["ema_mbps"] = (0.30 * read_mbps) + (0.70 * state["ema_mbps"])

            if read_mbps < 0.35:
                state["low_io_ticks"] = int(state["low_io_ticks"]) + 1
            else:
                state["low_io_ticks"] = 0

            io_pct_exact = 0.0
            if mkv_size_bytes > 0 and read_bytes > 0:
                io_pct_exact = min(99.5, (read_bytes / mkv_size_bytes) * 100.0)

            effective_pct_exact = max(float(state["stdout_pct"]), io_pct_exact)
            effective_pct_int = min(99, int(effective_pct_exact))

            bytes_part = ""
            if mkv_size_bytes >= 100 * 1024 * 1024 and read_bytes > 0:
                read_gb = read_bytes / (1024 ** 3)
                tot_gb = mkv_size_bytes / (1024 ** 3)
                bytes_part = f" ({read_gb:.1f}/{tot_gb:.1f} GB)"

            speed_part = f" @ {read_mbps:.1f} MB/s" if read_mbps >= 0.05 else ""
            eta_part = ""

            if int(state["low_io_ticks"]) >= 5 and effective_pct_int < 99:
                eta_part = " | waiting on disk I/O..."
            elif mkv_size_bytes > 0 and state["ema_mbps"] >= 0.25 and read_bytes < mkv_size_bytes:
                rem_mb = max(0.0, (mkv_size_bytes - read_bytes) / (1024 * 1024))
                rem_sec = rem_mb / max(0.25, float(state["ema_mbps"]))
                eta_part = _format_eta(rem_sec)
            elif effective_pct_exact >= 1.0 and elapsed >= 2.0 and int(state["low_io_ticks"]) < 3:
                rem_sec = max(0.0, (elapsed / effective_pct_exact) * (100.0 - effective_pct_exact))
                eta_part = _format_eta(rem_sec)

            mapped = current_pct + (effective_pct_exact / 100.0) * progress_span
            progress_callback(
                f"{label_prefix}: {effective_pct_int}% demuxed{bytes_part}{speed_part}{eta_part} [{int(elapsed)}s]",
                mapped
            )

        def _demux_hb(elapsed: float):
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"{label_prefix}: working [{int(elapsed)}s]...",
                    min(current_pct + progress_span, current_pct + elapsed * 0.05)
                )

        try:
            return self.config.run_cmd(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stall_timeout=self.config.stall_timeout_seconds,
                watched_paths=watched_paths,
                line_callback=_on_line,
                telemetry_callback=_on_telemetry,
                heartbeat_callback=_demux_hb
            )
        except TypeError:
            try:
                return self.config.run_cmd(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=300,
                    heartbeat_callback=_demux_hb
                )
            except TypeError:
                return self.config.run_cmd(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def _raw_scratch_path_for_track(self, mkv_path: Path, track: TrackInfo) -> Optional[Path]:
        """Builds a PID/thread-isolated scratch output path for a subtitle track based on codec."""
        codec = (track.codec or "").lower()
        scratch_dir = self.config.scratch_dir
        scratch_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"

        if "subrip" in codec or "text" in codec or "utf8" in codec:
            ext = ".srt"
        elif any(k in codec for k in ("ssa", "ass", "substation", "vtt", "webvtt")):
            ext = ".vtt" if "vtt" in codec else ".ass"
        elif "vobsub" in codec:
            ext = ".sub"
        elif "pgs" in codec or "hdmv" in codec:
            ext = ".sup"
        else:
            return None
        return scratch_dir / f"{safe_stem}_{scope}_track_{track.id}{ext}"

    def batch_demux_tracks(
        self,
        mkv_path: Path,
        tracks: List[TrackInfo],
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 75.0,
        progress_span: float = 5.0,
        role_summary: str = ""
    ) -> Dict[int, Path]:
        """Demuxes 2+ subtitle tracks from an MKV container in a SINGLE sequential `mkvextract` pass.

        Eliminates redundant multi-pass reads over 15–50 GB Blu-ray/UHD MKV files when extracting
        multiple sidecar subtitle tracks (e.g., Master.srt + Forced.srt + Commentary.srt).
        """
        demux_plan: List[Tuple[TrackInfo, Path]] = []
        seen_ids: Set[int] = set()
        for trk in tracks:
            if trk.id in seen_ids:
                continue
            raw_out = self._raw_scratch_path_for_track(mkv_path, trk)
            if raw_out is not None:
                seen_ids.add(trk.id)
                demux_plan.append((trk, raw_out))

        if not demux_plan:
            return {}

        cmd = [self.config.mkvextract_path, str(mkv_path), "tracks"]
        watched: List[Path] = []
        active_to_register: List[Path] = []
        for trk, raw_out in demux_plan:
            cmd.append(f"{trk.id}:{raw_out}")
            watched.append(raw_out)
            active_to_register.append(raw_out)
            if raw_out.suffix.lower() == ".sub":
                idx_p = raw_out.with_suffix(".idx")
                watched.append(idx_p)
                active_to_register.append(idx_p)

        register_active_scratch(*active_to_register)
        roles_note = f" ({role_summary})" if role_summary else ""
        label_prefix = f"[Step 4/5 • Sidecar Batch Demux: {len(demux_plan)} tracks{roles_note}] Demuxing streams"
        self.log(
            f"  [Subtitles] Single-pass batch demuxing {len(demux_plan)} subtitle tracks "
            f"({', '.join('#' + str(t.id) for t, _ in demux_plan)}){roles_note}..."
        )
        if progress_callback and callable(progress_callback):
            progress_callback(f"{label_prefix}...", current_pct)

        results: Dict[int, Path] = {}
        try:
            res = self._run_mkvextract_with_telemetry(
                cmd=cmd,
                mkv_path=mkv_path,
                track=demux_plan[0][0],
                watched_paths=watched,
                label_prefix=label_prefix,
                progress_callback=progress_callback,
                current_pct=current_pct,
                progress_span=progress_span
            )
            if res.returncode in (0, 1):
                for trk, raw_out in demux_plan:
                    if raw_out.exists() and raw_out.stat().st_size > 0:
                        if raw_out.suffix.lower() == ".sub" and not raw_out.with_suffix(".idx").exists():
                            continue
                        results[trk.id] = raw_out
        except subprocess.TimeoutExpired:
            self.log(f"  [Warning] Batch mkvextract stalled for {self.config.stall_timeout_seconds}s on {mkv_path.name}")

        # Clean up any planned raw files that did not succeed
        for trk, raw_out in demux_plan:
            if trk.id not in results:
                idx_p = raw_out.with_suffix(".idx") if raw_out.suffix.lower() == ".sub" else None
                unregister_active_scratch(raw_out, idx_p)
                safe_unlink(raw_out)
                safe_unlink(idx_p)

        return results

    def extract_track_to_srt(
        self,
        mkv_path: Path,
        track: TrackInfo,
        output_srt: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 30.0
    ) -> bool:
        """Extracts a single subtitle track and converts to SRT via Google Lens / Tesseract or ASS/VTT parser."""
        codec = track.codec.lower()
        scratch_dir = self.config.scratch_dir
        scratch_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        pre_demuxed = self._pre_demuxed_raw.pop((str(mkv_path), track.id), None)

        if "subrip" in codec or "text" in codec or "utf8" in codec:
            if pre_demuxed is not None and pre_demuxed.exists() and pre_demuxed.stat().st_size > 0:
                try:
                    output_srt.parent.mkdir(parents=True, exist_ok=True)
                    if output_srt.exists():
                        safe_unlink(output_srt)
                    shutil.move(str(pre_demuxed), str(output_srt))
                    return output_srt.exists() and output_srt.stat().st_size > 0
                finally:
                    unregister_active_scratch(pre_demuxed)
                    safe_unlink(pre_demuxed)

            # Direct text extraction
            self.log(f"  [Subtitles] Extracting text subtitle track #{track.id} ({track.codec}, {track.language})...")
            if progress_callback and callable(progress_callback):
                progress_callback(f"Extracting text subtitle track #{track.id} ({track.codec})", current_pct)
            cmd = [
                self.config.mkvextract_path,
                str(mkv_path),
                "tracks",
                f"{track.id}:{output_srt}"
            ]
            try:
                res = self._run_mkvextract_with_telemetry(
                    cmd=cmd,
                    mkv_path=mkv_path,
                    track=track,
                    watched_paths=[output_srt],
                    label_prefix=f"Demuxing text track #{track.id} ({track.codec})",
                    progress_callback=progress_callback,
                    current_pct=current_pct,
                    progress_span=8.0
                )
                return res.returncode in (0, 1) and output_srt.exists() and output_srt.stat().st_size > 0
            except subprocess.TimeoutExpired:
                self.log(f"  [Warning] mkvextract stalled for {self.config.stall_timeout_seconds}s on track #{track.id}")
                return False

        elif any(k in codec for k in ("ssa", "ass", "substation", "vtt", "webvtt")):
            # Styled ASS/SSA or WebVTT text subtitle
            ext = ".vtt" if "vtt" in codec else ".ass"
            raw_styled = pre_demuxed if (pre_demuxed is not None and pre_demuxed.exists()) else (scratch_dir / f"{safe_stem}_{scope}_track_{track.id}{ext}")
            register_active_scratch(raw_styled)
            try:
                if pre_demuxed is None or not raw_styled.exists() or raw_styled.stat().st_size == 0:
                    self.log(f"  [Subtitles] Extracting styled subtitle track #{track.id} ({track.codec}, {track.language})...")
                    if progress_callback and callable(progress_callback):
                        progress_callback(f"Extracting styled subtitle track #{track.id} ({track.codec})", current_pct)
                    cmd = [
                        self.config.mkvextract_path,
                        str(mkv_path),
                        "tracks",
                        f"{track.id}:{raw_styled}"
                    ]
                    res = self._run_mkvextract_with_telemetry(
                        cmd=cmd,
                        mkv_path=mkv_path,
                        track=track,
                        watched_paths=[raw_styled],
                        label_prefix=f"Demuxing styled track #{track.id} ({track.codec})",
                        progress_callback=progress_callback,
                        current_pct=current_pct,
                        progress_span=6.0
                    )
                    if res.returncode not in (0, 1) or not raw_styled.exists() or raw_styled.stat().st_size == 0:
                        return False
                return self._convert_styled_text_to_srt(raw_styled, output_srt)
            except subprocess.TimeoutExpired:
                self.log(f"  [Warning] mkvextract stalled for {self.config.stall_timeout_seconds}s on track #{track.id}")
                return False
            finally:
                unregister_active_scratch(raw_styled)
                safe_unlink(raw_styled)

        elif "vobsub" in codec:
            # Bitmap VobSub (.sub/.idx)
            raw_sub = pre_demuxed if (pre_demuxed is not None and pre_demuxed.exists()) else (scratch_dir / f"{safe_stem}_{scope}_track_{track.id}.sub")
            raw_idx = raw_sub.with_suffix(".idx")
            register_active_scratch(raw_sub, raw_idx)
            try:
                if pre_demuxed is None or not raw_sub.exists() or raw_sub.stat().st_size == 0:
                    self.log(f"  [Subtitles] Demuxing VobSub bitmap stream #{track.id} ({track.codec}, {track.language})...")
                    if progress_callback and callable(progress_callback):
                        progress_callback(f"Demuxing VobSub stream #{track.id}", current_pct)
                    cmd = [
                        self.config.mkvextract_path,
                        str(mkv_path),
                        "tracks",
                        f"{track.id}:{raw_sub}"
                    ]
                    try:
                        res = self._run_mkvextract_with_telemetry(
                            cmd=cmd,
                            mkv_path=mkv_path,
                            track=track,
                            watched_paths=[raw_sub, raw_idx],
                            label_prefix=f"Demuxing VobSub stream #{track.id}",
                            progress_callback=progress_callback,
                            current_pct=current_pct,
                            progress_span=4.0
                        )
                        if res.returncode not in (0, 1) or not raw_sub.exists() or raw_sub.stat().st_size == 0:
                            return False
                    except subprocess.TimeoutExpired:
                        self.log(f"  [Warning] mkvextract stalled for {self.config.stall_timeout_seconds}s on track #{track.id}")
                        return False

                return self._ocr_bitmap(raw_sub, output_srt, progress_callback=progress_callback, current_pct=current_pct + 4.0)
            finally:
                unregister_active_scratch(raw_sub, raw_idx)
                safe_unlink(raw_sub)
                safe_unlink(raw_idx)

        elif "pgs" in codec or "hdmv" in codec:
            # PGS Bitmap (.sup)
            raw_sup = pre_demuxed if (pre_demuxed is not None and pre_demuxed.exists()) else (scratch_dir / f"{safe_stem}_{scope}_track_{track.id}.sup")
            register_active_scratch(raw_sup)
            try:
                if pre_demuxed is None or not raw_sup.exists() or raw_sup.stat().st_size == 0:
                    self.log(f"  [Subtitles] Demuxing PGS bitmap stream #{track.id} ({track.codec}, {track.language})...")
                    if progress_callback and callable(progress_callback):
                        progress_callback(f"Demuxing PGS stream #{track.id}", current_pct)
                    cmd = [
                        self.config.mkvextract_path,
                        str(mkv_path),
                        "tracks",
                        f"{track.id}:{raw_sup}"
                    ]
                    try:
                        res = self._run_mkvextract_with_telemetry(
                            cmd=cmd,
                            mkv_path=mkv_path,
                            track=track,
                            watched_paths=[raw_sup],
                            label_prefix=f"Demuxing PGS stream #{track.id}",
                            progress_callback=progress_callback,
                            current_pct=current_pct,
                            progress_span=4.0
                        )
                        if res.returncode not in (0, 1) or not raw_sup.exists() or raw_sup.stat().st_size == 0:
                            return False
                    except subprocess.TimeoutExpired:
                        self.log(f"  [Warning] mkvextract stalled for {self.config.stall_timeout_seconds}s on track #{track.id}")
                        return False

                return self._ocr_bitmap(raw_sup, output_srt, progress_callback=progress_callback, current_pct=current_pct + 4.0)
            finally:
                unregister_active_scratch(raw_sup)
                safe_unlink(raw_sup)

        return False

    @staticmethod
    def _clean_ocr_punctuation(text: str) -> str:
        """Normalizes token spacing produced by word-level coordinate joining."""
        if not text:
            return ""
        cleaned = re.sub(r"\s+([,.;:?!])", r"\1", text)
        cleaned = re.sub(r"\s+'(m|re|ve|ll|d|s|t)\b", r"'\1", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b([a-zA-Z]+)'\s+(m|re|ve|ll|d|s|t)\b", r"\1'\2", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"([(\[])\s+", r"\1", cleaned)
        cleaned = re.sub(r"\s+([)\]])", r"\1", cleaned)
        cleaned = re.sub(r"\s+-\s+", "-", cleaned)
        cleaned = re.sub(r'"\s+([^"]*?)\s+"', r'"\1"', cleaned)
        return cleaned.strip()

    @classmethod
    def _map_lens_coords_to_bands(
        cls,
        words: List[Dict[str, Any]],
        bands: List[Dict[str, Any]]
    ) -> List[Tuple[int, int, str]]:
        """Maps Google Lens --get-coords word bounding boxes into vertical subtitle Y-bands."""
        entries: List[Tuple[int, int, str]] = []
        if not isinstance(words, list) or not isinstance(bands, list):
            return entries

        for band in bands:
            y_min = float(band.get("y_min", 0.0))
            y_max = float(band.get("y_max", 1.0))
            start_ms = int(band.get("start_ms", 0))
            end_ms = int(band.get("end_ms", start_ms + 2000))
            b_words: List[Tuple[float, float, float, str]] = []

            for w_obj in words:
                if not isinstance(w_obj, dict):
                    continue
                for w_text, geom in w_obj.items():
                    if not isinstance(geom, dict):
                        continue
                    cy = float(geom.get("center_y", -1.0))
                    if y_min <= cy <= y_max:
                        cx = float(geom.get("center_x", 0.0))
                        ch = float(geom.get("height", 0.04))
                        b_words.append((cy, cx, ch, str(w_text)))

            if not b_words:
                continue

            b_words.sort(key=lambda x: x[0])
            lines: List[str] = []
            cur_line = [b_words[0]]
            for w in b_words[1:]:
                if abs(w[0] - cur_line[-1][0]) <= max(w[2], cur_line[-1][2], 0.015) * 0.65:
                    cur_line.append(w)
                else:
                    cur_line.sort(key=lambda x: x[1])
                    lines.append(cls._clean_ocr_punctuation(" ".join(x[3] for x in cur_line)))
                    cur_line = [w]
            cur_line.sort(key=lambda x: x[1])
            lines.append(cls._clean_ocr_punctuation(" ".join(x[3] for x in cur_line)))

            full_text = "\n".join(ln for ln in lines if ln)
            if full_text:
                entries.append((start_ms, end_ms, full_text))

        return entries

    def _ocr_with_google_lens(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 30.0
    ) -> bool:
        """Unpacks .sup (PGS) or .sub/.idx (VobSub) into composite PNG sheets via libse.dll
        and OCRs them in batches using Google Lens CLI (--get-coords)."""
        lens_bin = Path(self.config.google_lens_path)
        se_bin = Path(self.config.subtitle_edit_path)
        libse_dll = se_bin.parent / "libse.dll"
        if not lens_bin.exists() or not libse_dll.exists():
            return False

        from redroom.core.subtitle_ocr import is_lens_circuit_open, process_google_lens_sheet_batch

        if is_lens_circuit_open():
            self.log(f"  [OCR] Google Lens circuit breaker open — bypassing sheet unpacking for {bitmap_path.name}.")
            return False

        ext = bitmap_path.suffix.lower()
        if ext not in (".sup", ".sub"):
            return False

        idx_path = bitmap_path.with_suffix(".idx")
        if ext == ".sub" and not idx_path.exists():
            return False

        sheets_dir = self.config.scratch_dir / f"lens_sheets_{sanitize_filename(bitmap_path.stem)}_p{os.getpid()}_s"
        register_active_scratch(sheets_dir)
        try:
            sheets_dir.mkdir(parents=True, exist_ok=True)
            ps_dll = str(libse_dll).replace("'", "''")
            ps_bmp = str(bitmap_path).replace("'", "''")
            ps_idx = str(idx_path).replace("'", "''")
            ps_out = str(sheets_dir).replace("'", "''")

            if ext == ".sup":
                loader_block = f"""
$log = New-Object System.Text.StringBuilder
$items = [Nikse.SubtitleEdit.Core.BluRaySup.BluRaySupParser]::ParseBluRaySup('{ps_bmp}', $log)
"""
                item_extract_block = """
$bmp = $p.GetBitmap()
$sMs = [int]$p.StartTimeCode.TotalMilliseconds
$eMs = [int]$p.EndTimeCode.TotalMilliseconds
"""
            else:
                loader_block = f"""
$parser = New-Object Nikse.SubtitleEdit.Core.VobSub.VobSubParser($false)
$parser.OpenSubIdx('{ps_bmp}', '{ps_idx}')
$items = $parser.MergeVobSubPacks()
"""
                item_extract_block = """
$bmp = $p.SubPicture.GetBitmap($parser.IdxPalette, [System.Drawing.Color]::Black, [System.Drawing.Color]::White, [System.Drawing.Color]::Black, [System.Drawing.Color]::Black, $false)
$sMs = [int]$p.StartTime.TotalMilliseconds
$eMs = [int]$p.EndTime.TotalMilliseconds
"""

            ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -Path '{ps_dll}'
Add-Type -AssemblyName System.Drawing
{loader_block}
$batchSize = 25
$outDir = '{ps_out}'
$manifest = @()
for ($b = 0; $b -lt $items.Count; $b += $batchSize) {{
    $endIdx = [Math]::Min($b + $batchSize, $items.Count)
    $padY = 40
    $maxWidth = 1000
    $totalHeight = $padY
    $bmps = @()
    $times = @()
    for ($i = $b; $i -lt $endIdx; $i++) {{
        $p = $items[$i]
        {item_extract_block}
        $bmps += $bmp
        $times += @{{ idx = $i; s = $sMs; e = $eMs }}
        if ($bmp.Width + 40 -gt $maxWidth) {{ $maxWidth = $bmp.Width + 40 }}
        $totalHeight += $bmp.Height + $padY
    }}
    $canvas = New-Object System.Drawing.Bitmap($maxWidth, $totalHeight)
    $g = [System.Drawing.Graphics]::FromImage($canvas)
    $g.Clear([System.Drawing.Color]::Black)
    $curY = $padY
    $bands = @()
    for ($j = 0; $j -lt $bmps.Count; $j++) {{
        $bmp = $bmps[$j]
        $t = $times[$j]
        $yEnd = $curY + $bmp.Height
        $g.DrawImage($bmp, 20, $curY, $bmp.Width, $bmp.Height)
        $bands += @{{
            index = $t.idx
            start_ms = $t.s
            end_ms = $t.e
            y_min = [double]($curY - 12) / $totalHeight
            y_max = [double]($yEnd + 12) / $totalHeight
        }}
        $curY = $yEnd + $padY
        $bmp.Dispose()
    }}
    $g.Dispose()
    $sheetPath = Join-Path $outDir ('sheet_{{0:D4}}.png' -f ([int]($b / $batchSize)))
    $canvas.Save($sheetPath, [System.Drawing.Imaging.ImageFormat]::Png)
    $canvas.Dispose()
    $manifest += @{{
        sheet = $sheetPath
        bands = $bands
    }}
}}
[System.IO.File]::WriteAllText((Join-Path $outDir 'manifest.json'), ($manifest | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
"""
            self.log(f"  [OCR] Unpacking {bitmap_path.name} into composite sheets for Google Lens...")
            if progress_callback and callable(progress_callback):
                progress_callback(f"Unpacking {bitmap_path.name} into composite sheets for Google Lens...", current_pct + 1.0)

            res_ps = self.config.run_cmd(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=180,
                heartbeat_callback=lambda el: (
                    progress_callback(f"Unpacking {bitmap_path.name} bitmaps ({int(el)}s elapsed)...", current_pct + 1.5)
                    if (progress_callback and callable(progress_callback)) else None
                )
            )
            manifest_file = sheets_dir / "manifest.json"
            if res_ps.returncode != 0 or not manifest_file.exists():
                return False

            raw_manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
            manifest_list = [raw_manifest] if isinstance(raw_manifest, dict) else (raw_manifest or [])
            total_sheets = len(manifest_list)
            total_subs = sum(len(s.get("bands", [])) for s in manifest_list)
            if total_sheets == 0 or total_subs == 0:
                return False

            all_entries, ok_sheets, failed_sheets = process_google_lens_sheet_batch(
                config=self.config,
                lens_bin=lens_bin,
                manifest_list=manifest_list,
                sheets_dir=sheets_dir,
                bitmap_name=bitmap_path.name,
                map_coords_fn=self._map_lens_coords_to_bands,
                progress_callback=progress_callback,
                log_callback=self.log,
                current_pct=current_pct,
                max_retries=2,
            )

            if not all_entries:
                return False

            srt_blocks = []
            for idx, (s_ms, e_ms, text) in enumerate(all_entries, start=1):
                srt_blocks.append(f"{idx}\n{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}\n{text}")

            output_srt.parent.mkdir(parents=True, exist_ok=True)
            output_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
            if output_srt.exists() and output_srt.stat().st_size > 20:
                fallback_note = f" ({failed_sheets} isolated sheet fallback)" if failed_sheets > 0 else ""
                self.log(
                    f"  [OCR] Google Lens OCR completed ({len(all_entries)} subtitles across {total_sheets} sheet(s){fallback_note}) -> {output_srt.name}"
                )
                return True
        except subprocess.TimeoutExpired:
            self.log(f"  [Warning] Google Lens composite OCR timed out for {bitmap_path.name}")
        except Exception as e:
            self.log(f"  [Warning] Google Lens composite OCR failed: {e}")
        finally:
            unregister_active_scratch(sheets_dir)
            shutil.rmtree(sheets_dir, ignore_errors=True)

        return False

    def _ocr_with_tesseract(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 30.0
    ) -> bool:
        """Executes local Tesseract 5.5.0 OCR on bitmap subtitle via SubtitleEdit CLI."""
        if not Path(self.config.subtitle_edit_path).exists():
            return False

        try:
            self.log(f"  [OCR] Running SubtitleEdit Tesseract OCR on {bitmap_path.name}...")
            if progress_callback and callable(progress_callback):
                progress_callback(f"Running SubtitleEdit Tesseract OCR ({bitmap_path.name})", current_pct + 4.0)

            cmd = [
                self.config.subtitle_edit_path,
                "/convert",
                str(bitmap_path),
                "srt",
                f"/outputfolder:{output_srt.parent}",
                "/ocrengine:tesseract",
                "/overwrite"
            ]

            def _tess_hb(elapsed: float):
                if progress_callback and callable(progress_callback):
                    progress_callback(
                        f"Running Tesseract OCR on {bitmap_path.name} ({int(elapsed)}s elapsed)...",
                        min(current_pct + 8.0, current_pct + 4.0 + elapsed * 0.05)
                    )

            expected_out = output_srt.parent / f"{bitmap_path.stem}.srt"
            tess_env = os.environ.copy()
            tess_tmp = Path(self.config.scratch_dir)
            tess_tmp.mkdir(parents=True, exist_ok=True)
            tess_env["TMP"] = str(tess_tmp)
            tess_env["TEMP"] = str(tess_tmp)
            tess_env["TMPDIR"] = str(tess_tmp)
            try:
                res = self.config.run_cmd(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    stall_timeout=self.config.stall_timeout_seconds,
                    watched_paths=[expected_out, output_srt],
                    heartbeat_callback=_tess_hb,
                    env=tess_env,
                )
            except TypeError:
                res = self.config.run_cmd(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=300,
                    heartbeat_callback=_tess_hb
                )
            if expected_out.exists() and expected_out.stat().st_size > 20:
                if expected_out != output_srt:
                    shutil.move(str(expected_out), str(output_srt))
                self.log(f"  [OCR] SubtitleEdit Tesseract OCR completed successfully -> {output_srt.name}")
                return True
            if res.returncode == 0 and output_srt.exists() and output_srt.stat().st_size > 20:
                self.log(f"  [OCR] SubtitleEdit Tesseract OCR completed successfully -> {output_srt.name}")
                return True
        except subprocess.TimeoutExpired:
            self.log(f"  [Warning] SubtitleEdit Tesseract OCR stalled for {self.config.stall_timeout_seconds}s on {bitmap_path.name}")
        except Exception as e:
            self.log(f"  [Warning] SubtitleEdit Tesseract OCR failed: {e}")

        return False

    def _ocr_bitmap(
        self,
        bitmap_path: Path,
        output_srt: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        current_pct: float = 30.0
    ) -> bool:
        """Executes OCR on bitmap subtitle (.sup/.sub) using Google Lens composite sheets first,
        falling back to local SubtitleEdit Tesseract OCR."""
        if self._ocr_with_google_lens(
            bitmap_path,
            output_srt,
            progress_callback=progress_callback,
            current_pct=current_pct
        ):
            return True

        return self._ocr_with_tesseract(
            bitmap_path,
            output_srt,
            progress_callback=progress_callback,
            current_pct=current_pct
        )

    def extract_full_suite(
        self,
        mkv_path: Path,
        probe: MediaProbeResult,
        dest_folder: Path,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        base_pct: float = 75.0,
        max_pct: float = 88.0,
        skip_track_ids: Optional[Set[int]] = None,
        preextracted_tracks: Optional[Dict[int, Path]] = None
    ) -> List[str]:
        """Extracts and writes all classified roles directly into the destination folder per v1.7.0 specs.
        
        Outputs: Master.srt (verified SDH on-disc only), Regular.srt (dialogue-only),
                 Auto.srt (non-disc formats), Translation.srt, Forced.srt, Commentary.srt, JPN.srt, Extra.srt.
        Reuses preextracted_tracks (track_id -> srt_path) from Step 2 dialogue extraction to prevent double OCR.
        Populates self.last_failed_roles and self.last_failed_track_ids.
        """
        dest_folder.mkdir(parents=True, exist_ok=True)
        self.last_failed_roles = []
        self.last_failed_track_ids = set(skip_track_ids or set())
        pre_map = preextracted_tracks or {}
        sub_mode = str(getattr(self.config, "subtitle_mode", "full") or "full").strip().lower()
        if sub_mode == "off":
            self.log("  [Subtitles] Subtitle Mode is set to 'Off' — skipping subtitle suite generation.")
            if progress_callback and callable(progress_callback):
                progress_callback("Subtitles skipped (Mode: Off)", max_pct)
            return []

        primary_audio_lang = probe.audio_tracks[0].language if probe.audio_tracks else None
        role_map = self.classify_subtitle_tracks(probe.subtitle_tracks, primary_audio_lang=primary_audio_lang)
        if sub_mode == "primary" and role_map:
            primary_role = None
            for cand_primary in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt", "Forced.srt"):
                if cand_primary in role_map:
                    primary_role = cand_primary
                    break
            if primary_role:
                role_map = {primary_role: role_map[primary_role]}
                self.log(f"  [Subtitles] Subtitle Mode is 'Primary Only' — extracting only '{primary_role}'.")
        written_roles: List[str] = []
        master_reclassified_to_regular = False

        # Single-pass multi-track batch demux optimization when 2+ unique unextracted tracks are needed
        unextracted_tracks: List[TrackInfo] = []
        unextracted_role_names: List[str] = []
        seen_batch_ids: Set[int] = set()
        if "extract_track_to_srt" not in self.__dict__:
            for r_name, trk in role_map.items():
                t_path = dest_folder / r_name
                if t_path.exists() and t_path.stat().st_size > 0:
                    continue
                if trk.id in self.last_failed_track_ids or trk.id in seen_batch_ids:
                    continue
                cached_p = pre_map.get(trk.id)
                if cached_p is not None and cached_p.exists() and cached_p.stat().st_size > 0:
                    continue
                seen_batch_ids.add(trk.id)
                unextracted_tracks.append(trk)
                unextracted_role_names.append(r_name)

        try:
            if len(unextracted_tracks) >= 2:
                demuxed_batch = self.batch_demux_tracks(
                    mkv_path=mkv_path,
                    tracks=unextracted_tracks,
                    progress_callback=progress_callback,
                    current_pct=base_pct,
                    progress_span=min(5.0, (max_pct - base_pct) * 0.4),
                    role_summary=", ".join(unextracted_role_names[:3])
                )
                for tid, raw_p in demuxed_batch.items():
                    self._pre_demuxed_raw[(str(mkv_path), tid)] = raw_p

            def _obtain_track_srt(trk: TrackInfo, out_path: Path, label: str, idx_num: int, tot_num: int, pct_val: float) -> bool:
                step_prefix = f"[Step 4/5 • Sidecar {label} ({idx_num}/{tot_num})]"
                cached_srt = pre_map.get(trk.id)
                if cached_srt is not None and cached_srt.exists() and cached_srt.stat().st_size > 0:
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(cached_srt), str(out_path))
                    self.log(f"  [Subtitles] Reusing pre-extracted track #{trk.id} ({trk.codec}) for role '{label}'.")
                    if progress_callback and callable(progress_callback):
                        progress_callback(f"{step_prefix} Reusing pre-extracted {label}", pct_val)
                    return True
                self.log(
                    f"  [Subtitles] Extracting sidecar role '{label}' from track #{trk.id} "
                    f"({trk.codec}, {trk.language}) [{idx_num}/{tot_num}]"
                )
                if progress_callback and callable(progress_callback):
                    progress_callback(f"{step_prefix} Extracting & OCR'ing {label}", pct_val)

                def _role_progress_cb(sub_msg: str, sub_pct: float):
                    if progress_callback and callable(progress_callback):
                        if sub_msg.startswith("[Step "):
                            progress_callback(sub_msg, sub_pct)
                        else:
                            progress_callback(f"{step_prefix} {sub_msg}", sub_pct)

                return self.extract_track_to_srt(
                    mkv_path, trk, out_path, progress_callback=_role_progress_cb, current_pct=pct_val
                )

            total_tracks = max(1, len(role_map))
            for idx, (role_name, track) in enumerate(role_map.items(), start=1):
                sub_pct = base_pct + ((idx - 1) / total_tracks) * (max_pct - base_pct)
                target_path = dest_folder / role_name

                # Special case: two untitled English disc tracks where Track 1 was non-SDH (moved to Regular.srt)
                # and Track 2 (mapped to Regular.srt) may actually be the disc's SDH Master.srt!
                if role_name == "Regular.srt" and master_reclassified_to_regular and not (dest_folder / "Master.srt").exists():
                    if track.id in self.last_failed_track_ids:
                        fail_desc = f"{role_name} (track #{track.id}, {track.codec})"
                        if fail_desc not in self.last_failed_roles:
                            self.last_failed_roles.append(fail_desc)
                        continue
                    cand_master = dest_folder / "_candidate_master.srt"
                    try:
                        if _obtain_track_srt(track, cand_master, "Master.srt (candidate)", idx, total_tracks, sub_pct):
                            if self.verify_sdh_compliance(cand_master, probe.duration_seconds):
                                shutil.move(str(cand_master), str(dest_folder / "Master.srt"))
                                if "Master.srt" not in written_roles:
                                    written_roles.insert(0, "Master.srt")
                                self.log(
                                    f"  [Subtitles] Track #{track.id} verified as SDH-compliant; "
                                    f"promoted to Master.srt alongside Regular.srt."
                                )
                        else:
                            self.last_failed_track_ids.add(track.id)
                            fail_desc = f"{role_name} (track #{track.id}, {track.codec})"
                            if fail_desc not in self.last_failed_roles:
                                self.last_failed_roles.append(fail_desc)
                    finally:
                        safe_unlink(cand_master)
                    continue

                if target_path.exists() and target_path.stat().st_size > 0:
                    if role_name not in written_roles:
                        written_roles.append(role_name)
                    self.log(f"  [Subtitles] Role '{role_name}' already exists in target; skipping re-extraction.")
                    if progress_callback and callable(progress_callback):
                        progress_callback(f"[Step 4/5 • Sidecar {role_name} ({idx}/{total_tracks})] Reusing cached {role_name}", sub_pct)
                    continue

                if track.id in self.last_failed_track_ids:
                    fail_desc = f"{role_name} (track #{track.id}, {track.codec})"
                    if fail_desc not in self.last_failed_roles:
                        self.last_failed_roles.append(fail_desc)
                    self.log(
                        f"  [Subtitles] Skipping '{role_name}' because track #{track.id} ({track.codec}) "
                        f"already failed earlier in this run."
                    )
                    if role_name == "Regular.srt" and (dest_folder / "Master.srt").exists():
                        if self.generate_regular_from_sdh(dest_folder / "Master.srt", target_path):
                            if "Regular.srt" not in written_roles:
                                written_roles.append("Regular.srt")
                            self.log("  [Subtitles] Fallback: generated Regular.srt from verified Master.srt.")
                    continue

                if _obtain_track_srt(track, target_path, role_name, idx, total_tracks, sub_pct):
                    # SDH Compliance verification and Regular.srt generation
                    if role_name == "Master.srt":
                        if not self.verify_sdh_compliance(target_path, probe.duration_seconds):
                            self.log(
                                f"  [Subtitles] Track #{track.id} did not pass verified SDH criteria; "
                                f"reclassifying as Regular.srt (Master.srt absent)."
                            )
                            reg_file = dest_folder / "Regular.srt"
                            if target_path.exists():
                                safe_unlink(reg_file)
                                shutil.move(str(target_path), str(reg_file))
                                master_reclassified_to_regular = True
                                if "Regular.srt" not in written_roles:
                                    written_roles.append("Regular.srt")
                        else:
                            if "Master.srt" not in written_roles:
                                written_roles.append("Master.srt")
                            # If a dedicated non-SDH disc track was not present, generate Regular.srt from Master.srt
                            reg_file = dest_folder / "Regular.srt"
                            if not reg_file.exists() and "Regular.srt" not in role_map:
                                if self.generate_regular_from_sdh(target_path, reg_file):
                                    if "Regular.srt" not in written_roles:
                                        written_roles.append("Regular.srt")
                                    self.log("  [Subtitles] Generated Regular.srt by stripping sound/music cues from Master.srt.")
                    else:
                        if role_name == "Regular.srt" and (dest_folder / "Master.srt").exists():
                            if self.verify_sdh_compliance(target_path, probe.duration_seconds):
                                self.generate_regular_from_sdh(target_path, target_path)
                        if role_name not in written_roles:
                            written_roles.append(role_name)
                else:
                    self.last_failed_track_ids.add(track.id)
                    fail_desc = f"{role_name} (track #{track.id}, {track.codec})"
                    if fail_desc not in self.last_failed_roles:
                        self.last_failed_roles.append(fail_desc)
                    self.log(
                        f"  ⚠️ [Subtitle Warning] Failed to generate '{role_name}' from track #{track.id} "
                        f"({track.codec}, {track.language}). Manual subtitle extraction or replacement may be needed."
                    )
                    if role_name == "Regular.srt" and (dest_folder / "Master.srt").exists():
                        if self.generate_regular_from_sdh(dest_folder / "Master.srt", target_path):
                            if "Regular.srt" not in written_roles:
                                written_roles.append("Regular.srt")
                            self.log("  [Subtitles] Fallback: generated Regular.srt from verified Master.srt.")

            # Include any pre-seeded canonical role SRTs already present in dest_folder (e.g. ASR Auto.srt)
            for canonical_role in self.config.suite_roles:
                role_file = dest_folder / canonical_role
                if role_file.exists() and role_file.stat().st_size > 0 and canonical_role not in written_roles:
                    written_roles.append(canonical_role)

            if progress_callback and callable(progress_callback):
                progress_callback(f"[Step 4/5 • Sidecar Subtitles] Subtitle Suite complete ({len(written_roles)} roles)", max_pct)
            return written_roles
        finally:
            stale_keys = [k for k in list(self._pre_demuxed_raw.keys()) if k[0] == str(mkv_path)]
            for k in stale_keys:
                leftover = self._pre_demuxed_raw.pop(k, None)
                if leftover is not None:
                    idx_p = leftover.with_suffix(".idx") if leftover.suffix.lower() == ".sub" else None
                    unregister_active_scratch(leftover, idx_p)
                    safe_unlink(leftover)
                    safe_unlink(idx_p)

    def project_sidecars_for_mkv(self, mkv_file: Path, target_folder: Optional[Path] = None) -> List[Path]:
        """[DEPRECATED in v1.1.0] Redroom strictly standardizes on root role names
        (Master.srt, Auto.srt, etc.) without creating <stem>.en.sdh.auto.srt sidecars.
        Returns an empty list for backwards compatibility.
        """
        return []

    def slice_srt(self, srt_path: Path, start_ms: int, end_ms: int, output_srt: Path) -> bool:
        """Slices an SRT file between start_ms and end_ms, resetting timestamps to 00:00:00,000."""
        if not srt_path.exists():
            return False

        try:
            with open(srt_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception:
            return False

        blocks = re.split(r"\n\s*\n", content.strip())
        new_blocks = []
        new_index = 1

        for block in blocks:
            lines = [l.strip() for l in block.split("\n") if l.strip()]
            if len(lines) < 2:
                continue
            
            # Find timestamp line
            time_line_idx = -1
            for idx, line in enumerate(lines):
                if "-->" in line:
                    time_line_idx = idx
                    break
            if time_line_idx == -1:
                continue

            time_match = re.search(r"(\d+:\d+:\d+[,\.]\d+)\s*-->\s*(\d+:\d+:\d+[,\.]\d+)", lines[time_line_idx])
            if not time_match:
                continue

            sub_start_ms = timestamp_to_ms(time_match.group(1))
            sub_end_ms = timestamp_to_ms(time_match.group(2))

            # Check if block falls within range
            if sub_end_ms <= start_ms or sub_start_ms >= end_ms:
                continue

            # Offset timestamps relative to split start
            rel_start = max(0, sub_start_ms - start_ms)
            rel_end = max(0, sub_end_ms - start_ms)
            
            text_lines = lines[time_line_idx + 1:]
            new_block = f"{new_index}\n{ms_to_timestamp(rel_start)} --> {ms_to_timestamp(rel_end)}\n" + "\n".join(text_lines)
            new_blocks.append(new_block)
            new_index += 1

        output_srt.parent.mkdir(parents=True, exist_ok=True)
        with open(output_srt, "w", encoding="utf-8") as f:
            f.write("\n\n".join(new_blocks) + "\n")
        return True

    def extract_dialogue_samples(self, srt_path: Path) -> Dict[str, str]:
        """Extracts cleaned dialogue samples partitioned across start, middle, and end segments.
        
        Used by the progressive multi-window matcher to expand dialogue windows until >=90% confidence.
        """
        if not srt_path.exists():
            return {"opening": "", "middle": "", "climax": "", "all": ""}

        try:
            with open(srt_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception:
            return {"opening": "", "middle": "", "climax": "", "all": ""}

        blocks = re.split(r"\n\s*\n", content.strip())
        timed_dialogue = []
        max_time_ms = 0

        for block in blocks:
            lines = [l.strip() for l in block.split("\n") if l.strip()]
            if len(lines) < 2:
                continue
            time_match = re.search(r"(\d+:\d+:\d+[,\.]\d+)\s*-->\s*(\d+:\d+:\d+[,\.]\d+)", block)
            if not time_match:
                continue
            start_ms = timestamp_to_ms(time_match.group(1))
            if start_ms > max_time_ms:
                max_time_ms = start_ms
            
            # Clean dialogue text (strip tags like <i>, [music], etc.)
            text = " ".join(lines[2:] if lines[0].isdigit() else lines[1:])
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\[[^\]]+\]", " ", text)
            text = re.sub(r"\([^\)]+\)", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                timed_dialogue.append((start_ms, text))

        if not timed_dialogue:
            return {"opening": "", "middle": "", "climax": "", "all": ""}

        # Opening: first 180 seconds
        opening = " ".join([d[1] for d in timed_dialogue if d[0] <= 180_000])
        # Middle: 40% - 60% of runtime
        mid_start = max_time_ms * 0.40
        mid_end = max_time_ms * 0.60
        middle = " ".join([d[1] for d in timed_dialogue if mid_start <= d[0] <= mid_end])
        # Climax / End: 75% - 95% of runtime
        climax_start = max_time_ms * 0.75
        climax_end = max_time_ms * 0.95
        climax = " ".join([d[1] for d in timed_dialogue if climax_start <= d[0] <= climax_end])
        # All dialogue
        all_text = " ".join([d[1] for d in timed_dialogue])

        return {
            "opening": opening,
            "middle": middle,
            "climax": climax,
            "all": all_text
        }

    def inject_role_srts_into_mkv(
        self,
        mkv_path: Path,
        subs_dir: Path,
        roles: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Mux generated UTF-8 role .srt files into an MKV container via subtitle_injector."""
        from redroom.core.subtitle_injector import inject_role_srts_into_mkv as _inject_srts

        return _inject_srts(
            mkv_path=mkv_path,
            subs_dir=subs_dir,
            config=self.config,
            roles=roles,
        )

