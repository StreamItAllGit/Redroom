# @module: redroom.core.library_scanner_parse
# @purpose: Media library title normalization, ExistingMasterEntry model, and MKV master metadata parsing
# @depends-on: os, re, dataclasses, functools, pathlib, typing, redroom.core.coexistence
# @exports: ExistingMasterEntry, normalize_lookup_title, normalize_edition_token, parse_mkv_master
"""Title normalization, master dataclass, and `.mkv` filename/folder parser for library indexing."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from redroom.core.coexistence import is_sister_temp_or_meta_file

_TITLE_YEAR_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<year>(?:19|20)\d{2})\)")
_EDITION_BRACE_RE = re.compile(r"\{edition-(?P<ed>[^}]+)\}", re.IGNORECASE)
_SXXEXX_RE = re.compile(
    r"[Ss](?P<season>(?:\d{1,2}|(?:19|20)\d{2}))[Ee](?P<ep1>\d{1,3})(?:[-" "\u2013" r"]?[Ee]?(?P<ep2>\d{1,3}))?"
)
_PART_NUM_RE = re.compile(r"(?:\s+-\s+|\s+)pt(?P<pt>\d+)$", re.IGNORECASE)
_SOURCE_TOKEN_RE = re.compile(
    r"(?:\b|\[|\{)(?P<tok>UHD|2160p|4K|BluRay|Blu-Ray|BDRip|BRRip|BR|BD|1080p|DVD|DVDRip|480p)(?:\b|\]|\})",
    re.IGNORECASE,
)
_MKV_TRANSCODE_RUNG_RE = re.compile(
    r"\((?:144p|240p|360p|480p|720p|1080p|1440p|2160p|4k)\)(?:\s*\{edition-[^}]+\})?(?:\s+(?:-\s+)?pt\d+)?\.mkv$",
    re.IGNORECASE,
)
_RES_TOKEN_STRIP_RE = re.compile(r"\((?:Original|144p|240p|360p|480p|720p|1080p|1440p|2160p|4K)\)", re.IGNORECASE)
_TRANSCODE_EXTS = {".mp4", ".m4v"}
_SIDECAR_SUB_EXTS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vtt"}
_EXTRA_FOLDER_NAMES = {
    "extras",
    "featurettes",
    "behind the scenes",
    "deleted scenes",
    "interviews",
    "scenes",
    "shorts",
    "trailers",
    "other",
}
_SKIP_FOLDER_NAMES = {
    "__pycache__",
    "scratch",
    "cache",
    "logs",
    "backup",
    ".backups",
    "music",
    "photos",
    "pictures",
    "images",
    "audiobooks",
    "podcasts",
    "books",
    "comics",
    "manga",
    "games",
    "software",
    "isos",
    "roms",
    "$recycle.bin",
    "system volume information",
    "found.000",
    "recycler",
} | _EXTRA_FOLDER_NAMES
_PRIORITY_VIDEO_CATEGORIES = (
    "movies",
    "tv shows",
    "japanese movies",
    "japanese tv shows",
    "anime",
    "series",
    "films",
    "videos",
)
_TV_CATEGORY_NAMES = {"tv shows", "japanese tv shows", "anime", "series", "shows", "television"}
_GENERIC_MOVIE_SIDECARS = {
    "master.srt",
    "regular.srt",
    "auto.srt",
    "translation.srt",
    "forced.srt",
    "commentary.srt",
    "jpn.srt",
    "extra.srt",
    "plain.srt",
    "sdh.srt",
    "tagged.srt",
    "master_sdh.srt",
    "transcript.srt",
    "hearing_impaired.srt",
}
_MAX_STAT_CACHE_ENTRIES = 25_000
_RECENT_FOLDER_MTIME_NS: dict[str, int] = {}
_RECENT_FILE_STATS: dict[str, tuple[int, int]] = {}


def _put_bounded(cache: dict[str, Any], key: str, val: Any) -> None:
    if key not in cache and len(cache) >= _MAX_STAT_CACHE_ENTRIES:
        for k in list(cache.keys())[: max(1, _MAX_STAT_CACHE_ENTRIES // 5)]:
            cache.pop(k, None)
    cache[key] = val


def _normalize_rung_base_stem(raw_stem: str) -> tuple[str, int | None]:
    pt_m = _PART_NUM_RE.search(raw_stem or "")
    pt_num = int(pt_m.group("pt")) if pt_m else None
    s = _RES_TOKEN_STRIP_RE.sub("", _EDITION_BRACE_RE.sub("", _PART_NUM_RE.sub("", raw_stem or "")))
    return re.sub(r"\s+", " ", s).strip(" -_.").lower(), pt_num


@lru_cache(maxsize=4096)
def normalize_lookup_title(title: str) -> str:
    cleaned = re.sub(r"\{edition-[^}]+\}", " ", (title or "").strip().lower(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\((?:19|20)\d{2}\)", " ", cleaned)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", cleaned)).strip()


@lru_cache(maxsize=4096)
def normalize_edition_token(edition_tag: str = "", source_type: str = "", filename: str = "") -> str:
    raw = (edition_tag or "").strip()
    if not raw and filename and (m_ed := _EDITION_BRACE_RE.search(filename)):
        raw = m_ed.group("ed").strip()
    if not raw:
        raw = (source_type or "").strip()
    if not raw and filename and (m_src := _SOURCE_TOKEN_RE.search(filename)):
        raw = m_src.group("tok").strip()
    upper = raw.upper().strip()
    if not upper or upper == "UNKNOWN":
        return "STANDARD"
    if upper in {"BLURAY", "BLU-RAY", "BDRIP", "BRRIP", "BD", "1080P", "BR"}:
        return "BR"
    if upper in {"UHD", "4K", "2160P"}:
        return "UHD"
    if upper in {"DVD", "DVDRIP", "480P"}:
        return "DVD"
    return upper


@dataclass
class ExistingMasterEntry:
    path: str
    filename: str
    library_root: str
    is_movie: bool
    title: str
    normalized_title: str
    year: int = 0
    season_num: int = 0
    episode_numbers: list[int] = field(default_factory=list)
    episode_title: str = ""
    part_num: int | None = None
    edition_tag: str = ""
    source_type: str = ""
    normalized_edition: str = "STANDARD"
    size_bytes: int = 0
    mtime_ns: int = 0
    companion_transcodes: list[str] = field(default_factory=list)
    sidecar_subtitles: list[str] = field(default_factory=list)

    @property
    def companion_subtitles(self) -> list[str]:
        return self.sidecar_subtitles

    @property
    def episode_num(self) -> int:
        return self.episode_numbers[0] if self.episode_numbers else 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(
            {
                "mkv_path": self.path,
                "mkv_name": self.filename,
                "episode_num": self.episode_num,
                "partNum": self.part_num,
                "companion_mp4_paths": list(self.companion_transcodes),
                "companion_srt_paths": list(self.sidecar_subtitles),
            }
        )
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ExistingMasterEntry:
        raw_pt = raw.get("part_num") if raw.get("part_num") is not None else raw.get("partNum")
        return cls(
            path=str(raw.get("path") or raw.get("mkv_path") or ""),
            filename=str(raw.get("filename") or raw.get("mkv_name") or ""),
            library_root=str(raw.get("library_root") or ""),
            is_movie=bool(raw.get("is_movie", False)),
            title=str(raw.get("title") or ""),
            normalized_title=str(raw.get("normalized_title") or ""),
            year=int(raw.get("year") or 0),
            season_num=int(raw.get("season_num") or 0),
            episode_numbers=list(raw.get("episode_numbers") or []),
            episode_title=str(raw.get("episode_title") or ""),
            part_num=int(raw_pt) if raw_pt is not None else None,
            edition_tag=str(raw.get("edition_tag") or ""),
            source_type=str(raw.get("source_type") or ""),
            normalized_edition=str(raw.get("normalized_edition") or "STANDARD"),
            size_bytes=int(raw.get("size_bytes") or 0),
            mtime_ns=int(raw.get("mtime_ns") or 0),
            companion_transcodes=list(raw.get("companion_transcodes") or raw.get("companion_mp4_paths") or []),
            sidecar_subtitles=list(raw.get("sidecar_subtitles") or raw.get("companion_srt_paths") or []),
        )


def _extract_tv_episode_fields(
    stem: str, folder: Path, lib_root: Path, ep_match: re.Match[str], edition_tag: str
) -> tuple[str, int, int, list[int], str, str]:
    season_num, ep1 = int(ep_match.group("season")), int(ep_match.group("ep1"))
    if ep2_raw := ep_match.group("ep2"):
        ep2 = int(ep2_raw)
        episode_numbers = list(range(ep1, ep2 + 1)) if (ep2 >= ep1 and (ep2 - ep1) <= 20) else [ep1, ep2]
    else:
        episode_numbers = [ep1]

    tail_after_ep = re.sub(r"^[-" "\u2013" r"_.\s]+", "", stem[ep_match.end() :].strip())
    tail_no_pt = _PART_NUM_RE.sub("", tail_after_ep).strip()
    tail_no_ed = re.sub(r"\s*\{edition-[^}]+\}.*$", "", tail_no_pt, flags=re.IGNORECASE).strip()
    tail_no_src = re.sub(
        r"\s*-\s*(?:DVD|BR|UHD|4K|Blu-?Ray|WEB|HD|SD)\s*(?:\([^)]+\))?.*$",
        "",
        tail_no_ed,
        flags=re.IGNORECASE,
    ).strip(" -_.")
    episode_title = (
        tail_no_src if (tail_no_src and not re.match(r"^(?:DVD|BR|UHD|4K)\b", tail_no_src, re.IGNORECASE)) else ""
    )

    season_dir = next(
        (anc for anc in [folder, *folder.parents] if anc != lib_root and anc.name.lower().startswith("season")), None
    )
    if season_dir is not None:
        show_folder = season_dir.parent
        folder_is_ed = folder != season_dir and folder.parent != season_dir
    else:
        show_folder = folder
        for anc in [folder, *folder.parents]:
            if anc == lib_root or anc.name.lower() in _TV_CATEGORY_NAMES:
                break
            if _TITLE_YEAR_RE.match(anc.name):
                show_folder = anc
                break
        folder_is_ed = folder != show_folder

    if (
        folder_is_ed
        and not _SXXEXX_RE.search(folder.name)
        and not _TITLE_YEAR_RE.match(folder.name)
        and not edition_tag
    ):
        edition_tag = folder.name.strip()

    if m_show := _TITLE_YEAR_RE.match(show_folder.name):
        title, year = m_show.group("title").strip(), int(m_show.group("year"))
    else:
        prefix = stem[: ep_match.start()].strip(" -_.")
        m_pref = _TITLE_YEAR_RE.match(prefix)
        title = m_pref.group("title").strip() if m_pref else (prefix or show_folder.name)
        year = int(m_pref.group("year")) if m_pref else 0
    return title, year, season_num, episode_numbers, episode_title, edition_tag


def _match_companion_files(
    stem: str,
    edition_tag: str,
    part_num: int | None,
    single_master_in_folder: bool,
    transcode_files: list[Path],
    subtitle_files: list[Path],
) -> tuple[list[str], list[str]]:
    stem_lower, master_ed_l = stem.lower(), edition_tag.lower()
    master_base, _ = _normalize_rung_base_stem(stem)
    matched_transcodes: list[str] = []
    for tf in transcode_files:
        tf_s, tf_low = tf.stem, tf.stem.lower()
        tf_base, tf_pt = _normalize_rung_base_stem(tf_s)
        tf_ed_l = m_ted.group("ed").strip().lower() if (m_ted := _EDITION_BRACE_RE.search(tf_s)) else ""
        ed_ok = not tf_ed_l or not master_ed_l or tf_ed_l == master_ed_l
        if (single_master_in_folder and (tf_pt is None or tf_pt == part_num)) or (
            ed_ok
            and tf_pt == part_num
            and (tf_low.startswith(stem_lower) or (bool(master_base) and tf_base.startswith(master_base)))
        ):
            matched_transcodes.append(str(tf))
    pt_token_low = f" pt{part_num}." if part_num is not None else ""
    matched_subtitles = [
        str(sf)
        for sf in subtitle_files
        if sf.stem.lower() == stem_lower
        or sf.stem.lower().startswith(stem_lower + ".")
        or sf.stem.lower().startswith(stem_lower + "_")
        or (pt_token_low and pt_token_low in sf.name.lower())
        or (single_master_in_folder and part_num is None and sf.name.lower() in _GENERIC_MOVIE_SIDECARS)
    ]
    return sorted(matched_transcodes), sorted(matched_subtitles)


def parse_mkv_master(
    mkv: Path,
    folder: Path,
    lib_root: Path,
    transcode_files: list[Path],
    subtitle_files: list[Path],
    single_master_in_folder: bool,
) -> ExistingMasterEntry | None:
    """Parses a library master `.mkv` and pairs companion transcode rungs and subtitle sidecars."""
    stem, filename = mkv.stem, mkv.name
    if is_sister_temp_or_meta_file(filename):
        return None
    for anc in mkv.parents:
        if anc == lib_root:
            break
        if anc.name.lower() in _EXTRA_FOLDER_NAMES:
            return None

    if (cached_st := _RECENT_FILE_STATS.get(str(mkv))) is not None:
        size_bytes, mtime_ns = cached_st
    else:
        try:
            st = mkv.stat()
            size_bytes, mtime_ns = int(st.st_size), int(st.st_mtime_ns)
        except OSError:
            return None

    edition_tag = m_ed.group("ed").strip() if (m_ed := _EDITION_BRACE_RE.search(stem)) else ""
    source_type = m_src.group("tok").upper() if (m_src := _SOURCE_TOKEN_RE.search(stem)) else ""
    if source_type in {"BLURAY", "BLU-RAY", "BDRIP", "BRRIP", "BD", "1080P"}:
        source_type = "BR"
    elif source_type in {"2160P", "4K"}:
        source_type = "UHD"
    elif source_type in {"DVDRIP", "480P"}:
        source_type = "DVD"

    ep_match = _SXXEXX_RE.search(stem)
    is_tv = ep_match is not None or any(p.name.lower() in _TV_CATEGORY_NAMES for p in mkv.parents)
    part_num = int(m_pt.group("pt")) if (m_pt := _PART_NUM_RE.search(stem)) else None
    season_num, episode_numbers, episode_title = 0, [], ""

    if is_tv and ep_match is not None:
        title, year, season_num, episode_numbers, episode_title, edition_tag = _extract_tv_episode_fields(
            stem, folder, lib_root, ep_match, edition_tag
        )
    else:
        is_tv = False
        m_file, m_folder = _TITLE_YEAR_RE.match(stem), _TITLE_YEAR_RE.match(folder.name)
        m_parent = _TITLE_YEAR_RE.match(folder.parent.name) if folder.parent != folder else None
        if m_parent and not m_folder:
            if not edition_tag:
                edition_tag = folder.name.strip()
            title, year = m_parent.group("title").strip(), int(m_parent.group("year"))
        elif m_file:
            title, year = m_file.group("title").strip(), int(m_file.group("year"))
        elif m_folder:
            title, year = m_folder.group("title").strip(), int(m_folder.group("year"))
        else:
            title, year = re.sub(r"\{edition-[^}]+\}", "", stem, flags=re.IGNORECASE).strip(), 0

    norm_ed = normalize_edition_token(edition_tag, source_type, filename)
    if not (norm_title := normalize_lookup_title(title)):
        return None
    matched_transcodes, matched_subtitles = _match_companion_files(
        stem, edition_tag, part_num, single_master_in_folder, transcode_files, subtitle_files
    )
    return ExistingMasterEntry(
        path=str(mkv),
        filename=filename,
        library_root=str(lib_root),
        is_movie=not is_tv,
        title=title,
        normalized_title=norm_title,
        year=year,
        season_num=season_num,
        episode_numbers=episode_numbers,
        episode_title=episode_title,
        part_num=part_num,
        edition_tag=edition_tag,
        source_type=source_type,
        normalized_edition=norm_ed,
        size_bytes=size_bytes,
        mtime_ns=mtime_ns,
        companion_transcodes=matched_transcodes,
        sidecar_subtitles=matched_subtitles,
    )
