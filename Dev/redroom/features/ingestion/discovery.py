# @module: redroom.features.ingestion.discovery
# @purpose: Source MKV discovery, title extraction, disc episode indexing, and Play-All detection.
# @depends-on: contextlib, pathlib, re, statistics, typing, redroom.core.tvdb_alignment
# @exports: NOISE_FOLDER_REGEX, GENERIC_STEM_REGEX, scan_source, infer_disc_episode_index
"""Discovery, path title parsing, and disc track heuristics for source MKV rips."""

from __future__ import annotations

import contextlib
import re
import statistics
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from redroom.core.tvdb_alignment import SEASON_TOKEN_PATTERN as _SEASON_TOK_PAT

NOISE_FOLDER_REGEX = re.compile(
    r"^(?:Season|Series|Specials|Extras|Featurettes|Bonus|Disc|Disk|DVD|BR|BD|Blu-?Ray|UHD|4K|HD|FHD|SD|"
    r"Remux|Widescreen|Fullscreen|Part|CD)\s*\d*$"
    r"|^(?:DVD|BR|BD|Blu-?Ray|UHD|4K)\s+(?:Widescreen|Fullscreen|Standard|Edition|Original|Remux)$"
    r"|^(?:Movies?|TV\s*Shows?|TV|Television|Shows?|Anime|Cartoons?|Documentaries|Unknown|Unsorted|Rips?|"
    r"Raw|MakeMKV|Staging|Completed|Processed)$",
    re.IGNORECASE,
)

GENERIC_STEM_REGEX = re.compile(
    r"^(?:title|track|vts|video|movie|episode|rip|disc|disk|dvd|br|bd|uhd|4k|part|b|c|d|t)[\s_\-\d]*$",
    re.IGNORECASE,
)

_TECH_NOISE_REGEX = re.compile(
    r"\((?:1080p|720p|480p|2160p|4k|original|rip|uncut|remux|bluray|blu-ray|dvd|web-dl|h264|h265|hevc|x264|x265)\)",
    re.IGNORECASE,
)
_DISC_FOLDER_RE = re.compile(r"^(?:disc|disk|dvd|bd)\s*(\d+)$", re.IGNORECASE)
_DISC_INLINE_WITH_D_RE = re.compile(
    r"(?:\b(?:disc|disk|dvd|bd)\s*(\d+)\b|[\s_-][Dd](\d+)(?=[\s_-]+(?:DVD|BR|UHD|4K)?-?[BCDbcdTt]\d+\b))",
    re.IGNORECASE,
)
_DISC_INLINE_RE = re.compile(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", re.IGNORECASE)
_TRK_TAIL_RE = re.compile(
    r"(?:[\s_-](?:DVD|BR|UHD|4K)?-?([BCDbcd])(\d+)\b|[\s_-](t)(\d{2})\b)"
    r"(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)"
)
_TRK_B_RE = re.compile(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb](\d+)\b(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)")
_TRK_C_RE = re.compile(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)")


def clean_raw_title_token(raw_name: str) -> tuple[str, int | None]:
    """Cleans MakeMKV track/disc suffixes, technical tags, and inline Season/Disc/SxxExx tails."""
    chosen_name = str(raw_name or "")
    year_match = re.search(r"\((\d{4})\)", chosen_name)
    year = int(year_match.group(1)) if year_match else None
    if year:
        chosen_name = re.sub(r"\(\d{4}\)", "", chosen_name)

    chosen_name = re.sub(r"[\s_-]t\d{2}\b", "", chosen_name, flags=re.IGNORECASE)
    chosen_name = re.sub(r"[\s_-](?:DVD|BR|UHD|4K)?-?[BCbc]\d+\b", "", chosen_name, flags=re.IGNORECASE)
    chosen_name = re.sub(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Dd]\d+\b", "", chosen_name, flags=re.IGNORECASE)

    name = _TECH_NOISE_REGEX.sub("", chosen_name)
    name = re.sub(r"\{[^}]+\}", "", name)
    name = re.sub(r"\[[^\]]+\]", "", name)
    name = re.sub(r"\s*-\s*(?:DVD|BR|UHD|4K|Blu-?Ray)\b", "", name, flags=re.IGNORECASE)

    tail_match = re.search(
        rf"[\s._-]+(?:Season\s*\d+|Series\s*\d+|S{_SEASON_TOK_PAT}E\d{{1,3}}|S{_SEASON_TOK_PAT}|"
        r"Disc\s*\d+|Disk\s*\d+)\b.*$",
        name,
        flags=re.IGNORECASE,
    )
    if tail_match:
        prefix = name[: tail_match.start()].strip(" ._-")
        if len(prefix) >= 2 and not GENERIC_STEM_REGEX.match(prefix):
            name = prefix

    clean_title = re.sub(r"\s+", " ", name).strip(" ._-")
    return clean_title, year


def extract_title_candidates_from_path(source_dir: Path, path: Path) -> tuple[list[str], int | None]:
    """Extracts ordered show/movie title hints from parent folders and the filename stem."""
    try:
        src_dir = source_dir.resolve()
    except (OSError, RuntimeError):
        src_dir = source_dir

    folder_raw: str | None = None
    for parent in path.parents:
        try:
            if parent.resolve() == src_dir or parent.parent == parent:
                break
        except (OSError, RuntimeError):
            if parent == source_dir or parent.parent == parent:
                break

        p_name = parent.name.strip()
        if p_name and not NOISE_FOLDER_REGEX.match(p_name):
            folder_raw = p_name
            break

    candidates: list[str] = []
    inferred_year: int | None = None

    if folder_raw:
        f_title, f_year = clean_raw_title_token(folder_raw)
        if f_year is not None:
            inferred_year = f_year
        if f_title and not GENERIC_STEM_REGEX.match(f_title):
            candidates.append(f_title)

    stem_title, stem_year = clean_raw_title_token(path.stem)
    if inferred_year is None and stem_year is not None:
        inferred_year = stem_year
    if stem_title and not GENERIC_STEM_REGEX.match(stem_title):
        if stem_title.lower() not in {c.lower() for c in candidates}:
            candidates.append(stem_title)

    if not candidates:
        fallback_t, fallback_y = clean_raw_title_token(folder_raw or path.stem)
        if inferred_year is None:
            inferred_year = fallback_y
        if fallback_t:
            candidates.append(fallback_t)

    return candidates, inferred_year


def clean_title_from_path(source_dir: Path, path: Path) -> tuple[str, int | None]:
    """Infers primary show/movie title and optional year from folder or file name."""
    candidates, year = extract_title_candidates_from_path(source_dir, path)
    return (candidates[0] if candidates else path.stem), year


def _parse_disc_number(stem: str, parent: Path | None, *, allow_short_d: bool = True) -> int:
    pattern = _DISC_INLINE_WITH_D_RE if allow_short_d else _DISC_INLINE_RE
    m_disc = pattern.search(stem)
    if m_disc is not None:
        raw_val = m_disc.group(1) or (m_disc.group(2) if allow_short_d and m_disc.lastindex == 2 else None)
        if raw_val:
            return int(raw_val)
    if parent:
        m_parent_disc = _DISC_FOLDER_RE.match(parent.name.strip())
        if m_parent_disc:
            return int(m_parent_disc.group(1))
    return 1


def _collect_sibling_mkvs(mkv_path: Path) -> list[Path]:
    sibling_mkvs: list[Path] = []
    with contextlib.suppress(OSError):
        if mkv_path.parent and mkv_path.parent.exists():
            sibling_mkvs.extend(p for p in mkv_path.parent.glob("*.mkv") if p.is_file())
            if _DISC_FOLDER_RE.match(mkv_path.parent.name.strip()):
                season_parent = mkv_path.parent.parent
                if season_parent and season_parent.exists():
                    for d_sub in season_parent.iterdir():
                        if d_sub.is_dir() and d_sub != mkv_path.parent and _DISC_FOLDER_RE.match(d_sub.name.strip()):
                            sibling_mkvs.extend(p for p in d_sub.glob("*.mkv") if p.is_file())
    return sibling_mkvs


def _collect_disc_track_sets(sibling_mkvs: Sequence[Path]) -> tuple[dict[int, set[int]], dict[int, set[int]]]:
    b_tracks_by_disc: dict[int, set[int]] = {}
    c_tracks_by_disc: dict[int, set[int]] = {}
    for sib in sibling_mkvs:
        s_name = sib.stem
        s_disc = _parse_disc_number(s_name, sib.parent, allow_short_d=True)
        if sm_b := _TRK_B_RE.search(s_name):
            b_tracks_by_disc.setdefault(s_disc, set()).add(int(sm_b.group(1)))
        if sm_c := _TRK_C_RE.search(s_name):
            c_tracks_by_disc.setdefault(s_disc, set()).add(int(sm_c.group(1)))
    return b_tracks_by_disc, c_tracks_by_disc


def _resolve_bc_track_index(
    trk_num: int,
    disc_num: int,
    primary_by_disc: dict[int, set[int]],
    other_by_disc: dict[int, set[int]],
) -> int | None:
    p_on_disc = primary_by_disc.get(disc_num, set())
    o_on_disc = other_by_disc.get(disc_num, set())
    other_multi = any(len(v) >= 2 for d, v in other_by_disc.items() if d != disc_num)
    primary_multi = any(len(v) >= 2 for d, v in primary_by_disc.items() if d != disc_num)

    if len(p_on_disc) <= 1 and (
        len(o_on_disc) >= 2 or (not p_on_disc and len(o_on_disc) >= 1) or (not o_on_disc and other_multi)
    ):
        return -1
    if len(p_on_disc) >= 2 or (len(p_on_disc) == 1 and not o_on_disc and primary_multi):
        prior_offset = 0
        if disc_num > 1:
            for prev_d in range(1, disc_num):
                prev_p = primary_by_disc.get(prev_d, set())
                prev_o = other_by_disc.get(prev_d, set())
                prev_eps = prev_p if len(prev_p) >= len(prev_o) else prev_o
                if not prev_eps:
                    return None
                prior_offset += max(len(prev_eps), max(prev_eps))
        return prior_offset + trk_num
    return trk_num if disc_num == 1 else None


def infer_disc_episode_index(mkv_path: Path) -> int | None:
    """Computes a multi-disc-aware 1-based episode index from MakeMKV disc/track filenames."""
    name = mkv_path.stem
    m_ep = re.search(rf"\bS{_SEASON_TOK_PAT}E(\d{{1,3}})\b", name, re.IGNORECASE)
    if m_ep:
        return int(m_ep.group(1))

    disc_num = _parse_disc_number(name, mkv_path.parent, allow_short_d=True)
    m_trk = _TRK_TAIL_RE.search(name)
    if not m_trk:
        return None

    if m_trk.group(1):
        trk_kind = m_trk.group(1).upper()
        trk_num = int(m_trk.group(2))
    else:
        trk_kind = "T"
        raw_t = int(m_trk.group(4))
        trk_num = raw_t + 1 if raw_t == 0 else raw_t

    if trk_kind == "D":
        return -1

    if trk_kind in ("B", "C"):
        b_by_disc, c_by_disc = _collect_disc_track_sets(_collect_sibling_mkvs(mkv_path))
        if trk_kind == "B":
            return _resolve_bc_track_index(trk_num, disc_num, b_by_disc, c_by_disc)
        return _resolve_bc_track_index(trk_num, disc_num, c_by_disc, b_by_disc)

    return trk_num if disc_num == 1 else None


def has_individual_disc_episode_siblings(
    mkv_path: Path,
    expected_episode_count: int | None = None,
) -> bool:
    """Returns True when mkv_path is a Play-All track whose individual disc episodes already exist."""
    name = mkv_path.stem
    m_trk = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?([BbCc])(\d+)\b", name)
    if not m_trk:
        return False
    trk_kind = m_trk.group(1).upper()
    trk_idx = int(m_trk.group(2))
    disc_num = _parse_disc_number(name, mkv_path.parent, allow_short_d=False)

    b_tracks: set[int] = {trk_idx} if trk_kind == "B" else set()
    c_tracks: set[int] = {trk_idx} if trk_kind == "C" else set()
    sum_b_bytes = 0
    sum_c_bytes = 0
    playall_bytes = 0
    try:
        if mkv_path.exists() and mkv_path.is_file():
            playall_bytes = mkv_path.stat().st_size
        if mkv_path.parent and mkv_path.parent.exists():
            for sib in mkv_path.parent.glob("*.mkv"):
                if sib == mkv_path or not sib.is_file():
                    continue
                if _parse_disc_number(sib.stem, sib.parent, allow_short_d=False) != disc_num:
                    continue
                if sm_b := re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb](\d+)\b", sib.stem):
                    b_idx = int(sm_b.group(1))
                    if b_idx not in b_tracks:
                        b_tracks.add(b_idx)
                        with contextlib.suppress(OSError):
                            sum_b_bytes += sib.stat().st_size
                if sm_c := re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b", sib.stem):
                    c_idx = int(sm_c.group(1))
                    if c_idx not in c_tracks:
                        c_tracks.add(c_idx)
                        with contextlib.suppress(OSError):
                            sum_c_bytes += sib.stat().st_size
    except OSError:
        return False

    if trk_kind == "B":
        if len(b_tracks) > 1:
            return False
        ep_tracks, sum_ep_bytes = c_tracks, sum_c_bytes
    else:
        if len(c_tracks) > 1:
            return False
        ep_tracks, sum_ep_bytes = b_tracks, sum_b_bytes

    if len(ep_tracks) < 2 or ep_tracks != set(range(1, max(ep_tracks) + 1)):
        return False
    if playall_bytes >= 1_048_576 and sum_ep_bytes > 0:
        return sum_ep_bytes >= int(playall_bytes * 0.85)
    if expected_episode_count is not None and int(expected_episode_count) >= 2:
        return len(ep_tracks) >= int(expected_episode_count)
    return True


def is_probable_compilation_file(
    mkv_path: Path,
    sibling_paths: Sequence[Path] | None = None,
) -> bool:
    """Heuristically identifies Play-All / multi-episode compilation files."""
    p = Path(mkv_path)
    stem = p.stem
    if re.search(r"play[\s_-]*all", stem, re.IGNORECASE):
        return True

    with contextlib.suppress(Exception):
        if infer_disc_episode_index(p) == -1:
            return True

    siblings: list[Path] = []
    if sibling_paths is not None:
        siblings = [Path(s) for s in sibling_paths if Path(s).parent == p.parent]
    elif p.parent and p.parent.exists():
        with contextlib.suppress(OSError):
            siblings = [s for s in p.parent.glob("*.mkv") if s.is_file()]

    if re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb]\d+\b", stem):
        if any(s != p and bool(re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc]\d+\b", s.stem)) for s in siblings):
            return True

    my_size = 0
    with contextlib.suppress(OSError):
        if p.exists() and p.is_file():
            my_size = p.stat().st_size

    sizes: list[int] = []
    for s in siblings:
        with contextlib.suppress(OSError):
            sz = s.stat().st_size if s.exists() else 0
            if sz > 0:
                sizes.append(sz)

    if my_size > 0 and len(sizes) >= 2:
        med = float(statistics.median_low(sizes))
        if med > 0 and my_size >= (2.2 * med):
            return True

    return False


def order_standalone_before_compilations(paths: Sequence[Path]) -> list[Path]:
    """Partitions candidate MKV paths into [standalone_files..., compilation_files...] in natural order."""
    path_list = [Path(p) for p in paths]
    if len(path_list) <= 1:
        return path_list

    def _nat_key(p: Path) -> list[Any]:
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]

    standalone: list[Path] = []
    compilations: list[Path] = []
    for p in sorted(path_list, key=_nat_key):
        if is_probable_compilation_file(p, sibling_paths=path_list):
            compilations.append(p)
        else:
            standalone.append(p)
    return standalone + compilations


def scan_source(source_dir: Path) -> list[Path]:
    """Scans source tree for MKV rips, excluding hidden/scratch dirs, ordering standalone first."""
    if not source_dir.exists():
        return []

    candidates: list[Path] = []
    for p in source_dir.rglob("*.mkv"):
        try:
            rel_parts = p.relative_to(source_dir).parts
        except ValueError:
            rel_parts = p.parts
        if any(
            part.startswith(".") or part.lower() in ("_trash", "scratch", "temp", "processed") for part in rel_parts
        ):
            continue
        candidates.append(p)

    return order_standalone_before_compilations(sorted(candidates))
