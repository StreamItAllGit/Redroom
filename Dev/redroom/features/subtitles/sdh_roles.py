# @module: redroom.features.subtitles.sdh_roles
# @purpose: 8-role subtitle track classification, SDH compliance verification, and Regular.srt stripping.
# @depends-on: re, collections.abc, pathlib, redroom.core.prober, redroom.features.subtitles.srt_utils
# @exports: is_on_disc_subtitle, classify_subtitle_tracks, verify_sdh_compliance, generate_regular_from_sdh
"""Subtitle role classification, SDH empirical verification, and dialogue-only Regular.srt generation."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from redroom.core.prober import TrackInfo
from redroom.features.subtitles.srt_utils import timestamp_to_ms

SRT_TIMECODE_LINE_RE = re.compile(r"(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3})")
SDH_PAREN_KEYWORDS_RE = re.compile(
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
SDH_ALLCAPS_PAREN_RE = re.compile(r"\([A-Z][A-Z0-9\s\,\.\-\!\'\:\#]{2,55}\)")
SPEAKER_PREFIX_LINE_RE = re.compile(r"^(?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}:[ \t]+\S", re.MULTILINE)
ORPHAN_SPEAKER_ONLY_RE = re.compile(r"^(?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}:\s*$")
ORPHAN_DASH_ONLY_RE = re.compile(r"^[-" "\u2013\u2014" r"]+\s*$")


def is_on_disc_subtitle(track: TrackInfo) -> bool:
    """Return True when a subtitle track uses an optical bitmap format (Blu-ray/UHD PGS or DVD VobSub)."""
    codec = (track.codec or "").lower()
    return any(c in codec for c in ("pgs", "hdmv", "vobsub", "dvd"))


def _assign_tagged_roles(tracks: list[TrackInfo], role_map: dict[str, TrackInfo], is_foreign_media: bool) -> None:
    """Assign JPN, Commentary, Forced, and explicit Translation roles in priority order."""
    for track in tracks:
        lang = (track.language or "und").lower()
        name = (track.track_name or "").lower()

        if lang in ("ja", "jpn", "japanese") or "japan" in name:
            if "JPN.srt" not in role_map:
                role_map["JPN.srt"] = track
            continue

        if track.is_commentary or "commentary" in name or "director" in name:
            if "Commentary.srt" not in role_map:
                role_map["Commentary.srt"] = track
            continue

        if track.is_forced or "forced" in name or "alien" in name:
            if "Forced.srt" not in role_map:
                role_map["Forced.srt"] = track
            continue

        is_translation_named = (
            "translation" in name
            or "literal" in name
            or "signs" in name
            or (is_foreign_media and ("dialogue" in name or "sub" in name))
        )
        if is_translation_named and "Translation.srt" not in role_map:
            role_map["Translation.srt"] = track


def _assign_english_roles(
    tracks: list[TrackInfo],
    role_map: dict[str, TrackInfo],
    is_foreign_media: bool,
    is_on_disc_fn: Callable[[TrackInfo], bool],
) -> None:
    """Partition unclaimed English/undetermined tracks by on-disc vs non-disc provenance."""
    claimed_ids = {t.id for t in role_map.values()}
    unclaimed_eng = [
        t
        for t in tracks
        if t.id not in claimed_ids
        and (t.language or "und").lower() in ("en", "eng", "english", "und")
        and not t.is_commentary
        and "commentary" not in (t.track_name or "").lower()
    ]

    on_disc_eng = [t for t in unclaimed_eng if is_on_disc_fn(t)]
    non_disc_eng = [t for t in unclaimed_eng if not is_on_disc_fn(t)]

    sdh_candidates = [
        t
        for t in on_disc_eng
        if t.is_hearing_impaired or bool(re.search(r"\b(?:sdh|cc|dubtitle)\b", (t.track_name or "").lower()))
    ]
    non_sdh_candidates = [t for t in on_disc_eng if t not in sdh_candidates]

    if is_foreign_media and "Translation.srt" not in role_map and non_sdh_candidates:
        role_map["Translation.srt"] = non_sdh_candidates.pop(0)

    still_claimed = {trk.id for trk in role_map.values()}
    remaining_on_disc = [t for t in on_disc_eng if t.id not in still_claimed]
    sdh_candidates = [t for t in sdh_candidates if t in remaining_on_disc]
    non_sdh_candidates = [t for t in non_sdh_candidates if t in remaining_on_disc]

    if sdh_candidates:
        role_map["Master.srt"] = sdh_candidates.pop(0)
        if non_sdh_candidates:
            role_map["Regular.srt"] = non_sdh_candidates.pop(0)
        elif sdh_candidates:
            role_map["Regular.srt"] = sdh_candidates.pop(0)
    elif remaining_on_disc:
        role_map["Master.srt"] = remaining_on_disc.pop(0)
        if remaining_on_disc:
            role_map["Regular.srt"] = remaining_on_disc.pop(0)

    if non_disc_eng and "Auto.srt" not in role_map:
        role_map["Auto.srt"] = non_disc_eng.pop(0)


def classify_subtitle_tracks(
    tracks: list[TrackInfo],
    primary_audio_lang: str | None = None,
    is_on_disc_fn: Callable[[TrackInfo], bool] = is_on_disc_subtitle,
) -> dict[str, TrackInfo]:
    """Map detected subtitle tracks to Redroom's canonical 8-role suite."""
    role_map: dict[str, TrackInfo] = {}
    if not tracks:
        return role_map

    is_foreign_media = bool(primary_audio_lang and primary_audio_lang.lower() not in ("en", "eng", "english", "und"))
    _assign_tagged_roles(tracks, role_map, is_foreign_media)
    _assign_english_roles(tracks, role_map, is_foreign_media, is_on_disc_fn)

    final_claimed_ids = {t.id for t in role_map.values()}
    remaining_tracks = [t for t in tracks if t.id not in final_claimed_ids]
    if remaining_tracks and "Extra.srt" not in role_map:
        role_map["Extra.srt"] = remaining_tracks[0]

    return role_map


def _parse_valid_srt_events(text: str) -> list[tuple[int, int]]:
    """Extract valid non-inverted ``(start_ms, end_ms)`` SRT events from raw text."""
    valid_events: list[tuple[int, int]] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        tc_line_idx = 1 if (len(lines) >= 2 and "-->" in lines[1]) else (0 if "-->" in lines[0] else -1)
        if tc_line_idx < 0 or len(lines) <= tc_line_idx + 1:
            continue
        match = SRT_TIMECODE_LINE_RE.search(lines[tc_line_idx])
        if not match:
            continue
        start_ms = timestamp_to_ms(match.group(1))
        end_ms = timestamp_to_ms(match.group(2))
        if end_ms >= start_ms:
            valid_events.append((start_ms, end_ms))
    return valid_events


def verify_sdh_compliance(srt_path: Path, duration_seconds: float = 0.0) -> bool:
    """Verify whether an SRT file contains valid, complete SDH subtitles matching runtime bounds."""
    if not srt_path.exists() or srt_path.stat().st_size < 10:
        return False
    try:
        text = srt_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    valid_events = _parse_valid_srt_events(text)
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
    has_parentheticals = bool(SDH_PAREN_KEYWORDS_RE.search(text) or SDH_ALLCAPS_PAREN_RE.search(text))
    has_speakers = bool(SPEAKER_PREFIX_LINE_RE.search(text))
    return has_brackets or has_music or has_parentheticals or has_speakers


def _clean_sdh_line(raw_line: str) -> str:
    """Strip sound/music SDH markers from a subtitle line while keeping spoken parentheticals and speakers."""
    stripped = re.sub(r"\[[^\]\r\n]*\]", "", raw_line)
    stripped = SDH_ALLCAPS_PAREN_RE.sub("", stripped)
    stripped = SDH_PAREN_KEYWORDS_RE.sub("", stripped)
    stripped = re.sub(r"[♪♫][^♪♫\r\n]*[♪♫]?", "", stripped)
    stripped = re.sub(r"[♪♫]", "", stripped)

    cleaned_line = re.sub(r"[ \t]+", " ", stripped).strip()
    cleaned_line = re.sub(
        r"^((?:-\s*)?[A-Z][A-Z0-9\s\.\-\#]{1,22}):\s*",
        r"\1: ",
        cleaned_line,
    ).strip()
    if not cleaned_line:
        return ""
    if ORPHAN_SPEAKER_ONLY_RE.match(cleaned_line) or ORPHAN_DASH_ONLY_RE.match(cleaned_line):
        return ""
    return cleaned_line


def generate_regular_from_sdh(master_srt: Path, regular_srt: Path) -> bool:
    """Generate dialogue-only ``Regular.srt`` from ``Master.srt`` while preserving speaker labels."""
    if not master_srt.exists() or master_srt.stat().st_size == 0:
        return False
    try:
        content = master_srt.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    cleaned_blocks: list[str] = []
    block_idx = 1
    for block in re.split(r"\r?\n\s*\r?\n", content.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        text_lines = [cleaned for raw_line in lines[2:] if (cleaned := _clean_sdh_line(raw_line))]
        if text_lines:
            cleaned_blocks.append(f"{block_idx}\n{lines[1]}\n" + "\n".join(text_lines))
            block_idx += 1

    if not cleaned_blocks:
        return False

    regular_srt.parent.mkdir(parents=True, exist_ok=True)
    try:
        regular_srt.write_text("\n\n".join(cleaned_blocks) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True
