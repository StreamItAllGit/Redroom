# @module: redroom.core.multipart
# @purpose: Plex terminal `* - * ptX.ext` normalizer, part grouper, and lossless mkvmerge merger.
# @depends-on: os, re, shutil, pathlib, typing, redroom.core.config, redroom.core.splitter
# @exports: MultipartFileInfo, detect_and_normalize_plex_part_filename, group_multipart_media_files

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config import CONFIG, RedroomConfig, safe_unlink
from redroom.core.splitter import LosslessSplitter

_MEDIA_EXTS = {".mkv", ".mp4", ".m4v", ".avi"}

_TERMINAL_PT_RE = re.compile(
    r"^(?P<base>.+?)(?:\s*-\s*|\s+)pt(?P<part>\d{1,2})$",
    re.IGNORECASE,
)

_MID_PART_PATTERNS = (
    re.compile(r"\(\s*(?:part|pt|cd|disc|disk)\.?\s*(?P<part>\d{1,2})\s*\)", re.IGNORECASE),
    re.compile(r"\[\s*(?:part|pt|cd|disc|disk)\.?\s*(?P<part>\d{1,2})\s*\]", re.IGNORECASE),
    re.compile(
        r"(?:\s*[-"
        "\u2013\u2014"
        r"]\s*|\s+)(?:part|pt|cd|disc|disk)\.?\s*(?P<part>\d{1,2})(?=\s*[-"
        "\u2013\u2014"
        r"]|\s*\{|\s*\(|\s*$)",
        re.IGNORECASE,
    ),
)

_ROMAN_PART_RE = re.compile(
    r"\(\s*part\s+(?P<roman>I|II|III|IV|V|VI)\s*\)",
    re.IGNORECASE,
)
_ROMAN_TO_INT = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6}


@dataclass
class MultipartFileInfo:
    source_path: Path
    part_num: int
    base_stem: str
    normalized_stem: str
    normalized_filename: str
    is_already_normalized: bool
    sidecars: list[Path] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        sidecar_strs = [str(p) for p in self.sidecars]
        return {
            "source_path": str(self.source_path),
            "sourcePath": str(self.source_path),
            "part_num": int(self.part_num),
            "partNum": int(self.part_num),
            "base_stem": self.base_stem,
            "baseStem": self.base_stem,
            "normalized_stem": self.normalized_stem,
            "normalizedStem": self.normalized_stem,
            "normalized_filename": self.normalized_filename,
            "normalizedFilename": self.normalized_filename,
            "is_already_normalized": bool(self.is_already_normalized),
            "isAlreadyNormalized": bool(self.is_already_normalized),
            "sidecars": sidecar_strs,
        }


def _collapse_separators(stem: str) -> str:
    cleaned = re.sub(r"\s*-\s*-\s*", " - ", stem)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned.rstrip("- ").strip()


def detect_and_normalize_plex_part_filename(path_or_name: str | Path) -> MultipartFileInfo | None:
    """Detects a multi-part media filename (`(Part 1)`, `- Part 2`, `CD1`, `- pt1`, ` pt1`) and returns
    its canonical Plex terminal `* - * ptX.ext` normalized representation."""
    p = Path(path_or_name)
    ext = p.suffix
    if ext.lower() not in _MEDIA_EXTS:
        return None
    raw_stem = p.stem
    part_num: int | None = None
    work_stem = raw_stem

    # 1. Check terminal ` ptX` or ` - ptX`
    m_term = _TERMINAL_PT_RE.match(work_stem)
    if m_term:
        part_num = int(m_term.group("part"))
        work_stem = m_term.group("base")

    # 2. Strip any mid-stem `(Part X)` / `- Part X` / `CDX` / `Disc X` tokens
    for pat in _MID_PART_PATTERNS:
        m_mid = pat.search(work_stem)
        if m_mid:
            if part_num is None:
                part_num = int(m_mid.group("part"))
            work_stem = pat.sub("", work_stem)

    m_rom = _ROMAN_PART_RE.search(work_stem)
    if m_rom:
        r_val = _ROMAN_TO_INT.get(m_rom.group("roman").upper())
        if r_val and part_num is None:
            part_num = r_val
        work_stem = _ROMAN_PART_RE.sub("", work_stem)

    if part_num is None or part_num < 1:
        return None

    base_stem = _collapse_separators(work_stem)
    if " - " not in base_stem:
        norm_stem = f"{base_stem} - pt{part_num}"
    else:
        norm_stem = f"{base_stem} pt{part_num}"
    norm_filename = f"{norm_stem}{ext}"
    sidecars: list[Path] = []
    if p.parent and p.parent.exists():
        prefix_dot = f"{raw_stem}."
        for child in p.parent.iterdir():
            if child.is_file() and child != p and child.name.startswith(prefix_dot):
                sidecars.append(child)

    return MultipartFileInfo(
        source_path=p,
        part_num=part_num,
        base_stem=base_stem,
        normalized_stem=norm_stem,
        normalized_filename=norm_filename,
        is_already_normalized=(p.name == norm_filename),
        sidecars=sorted(sidecars),
    )


def consolidated_media_path_for_part(path_or_name: str | Path) -> Path:
    """Returns the consolidated single-file path (stripping ` ptX` and mid-stem part tokens) for a part file."""
    p = Path(path_or_name)
    info = detect_and_normalize_plex_part_filename(p)
    if info is None:
        return p
    return p.with_name(f"{info.base_stem}{p.suffix}")


def group_multipart_media_files(files_or_dir: Sequence[str | Path] | str | Path) -> dict[str, list[MultipartFileInfo]]:
    """Scans a directory or file list and groups complementary `pt1..ptN` media files by canonical base stem."""
    candidates: list[Path] = []
    if isinstance(files_or_dir, (str, Path)):
        root = Path(files_or_dir)
        if root.is_file():
            candidates.append(root)
        elif root.exists():
            candidates.extend(
                f
                for f in root.rglob("*")
                if f.is_file() and f.suffix.lower() in _MEDIA_EXTS and not f.name.startswith(".")
            )
    else:
        for item in files_or_dir:
            p = Path(item)
            if p.is_dir():
                candidates.extend(
                    f
                    for f in p.rglob("*")
                    if f.is_file() and f.suffix.lower() in _MEDIA_EXTS and not f.name.startswith(".")
                )
            else:
                candidates.append(p)

    groups: dict[str, list[MultipartFileInfo]] = {}
    for f in candidates:
        info = detect_and_normalize_plex_part_filename(f)
        if info is None:
            continue
        parent_key = os.path.normcase(str(f.parent.resolve())) if f.parent.exists() else str(f.parent)
        g_key = f"{parent_key}::{info.base_stem.lower()}"
        groups.setdefault(g_key, []).append(info)

    ordered_groups: dict[str, list[MultipartFileInfo]] = {}
    for g_key, items in groups.items():
        by_part: dict[int, MultipartFileInfo] = {}
        for it in sorted(items, key=lambda x: (x.part_num, x.source_path.name.lower())):
            if it.part_num not in by_part:
                by_part[it.part_num] = it
        if len(by_part) >= 1:
            ordered_groups[g_key] = [by_part[k] for k in sorted(by_part.keys())]
    return ordered_groups


def normalize_multipart_directory(
    target_path: str | Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Renames non-compliant multi-part files (and their `.srt` / `.hash` sidecars) to strict Plex `* - * ptX.ext`."""
    target = Path(target_path)
    files: list[Path] = []
    if target.is_file():
        files = [target]
    elif target.exists():
        files = [
            f
            for f in target.rglob("*")
            if f.is_file() and f.suffix.lower() in _MEDIA_EXTS and not f.name.startswith(".")
        ]

    renamed: list[dict[str, str]] = []
    already_compliant = 0
    for f in sorted(files):
        info = detect_and_normalize_plex_part_filename(f)
        if info is None:
            continue
        if info.is_already_normalized:
            already_compliant += 1
            continue
        new_media = f.with_name(info.normalized_filename)
        old_prefix = f"{f.stem}."
        new_prefix = f"{info.normalized_stem}."
        sidecar_renames: list[tuple[Path, Path]] = []
        for sc in info.sidecars:
            suffix_tail = sc.name[len(old_prefix) :]
            sidecar_renames.append((sc, sc.with_name(f"{new_prefix}{suffix_tail}")))

        if not dry_run:
            if new_media != f and not new_media.exists():
                f.rename(new_media)
            for old_sc, new_sc in sidecar_renames:
                if old_sc.exists() and not new_sc.exists():
                    old_sc.rename(new_sc)
        renamed.append(
            {
                "old_path": str(f),
                "new_path": str(new_media),
                "part_num": str(info.part_num),
                "sidecars_renamed": str(len(sidecar_renames)),
            }
        )

    return {
        "ok": True,
        "dry_run": dry_run,
        "renamed_count": len(renamed),
        "renamedCount": len(renamed),
        "already_compliant_count": already_compliant,
        "alreadyCompliantCount": already_compliant,
        "renamed": renamed,
    }


def merge_multipart_media_group(
    part_files_or_dir: Sequence[str | Path] | str | Path,
    config: RedroomConfig | None = None,
    delete_source_parts: bool = True,
    progress_callback: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """Losslessly merges a group of `pt1..ptN` MKV files and shifts/concatenates their `.srt` sidecars."""
    cfg = config or CONFIG
    splitter = LosslessSplitter(cfg)
    groups = group_multipart_media_files(part_files_or_dir)
    merged_outputs: list[dict[str, Any]] = []

    for _, parts in groups.items():
        if len(parts) < 2:
            continue
        part_nums = [p.part_num for p in parts]
        if part_nums != list(range(1, len(parts) + 1)):
            continue
        part_mkvs = [p.source_path for p in parts if p.source_path.exists()]
        if len(part_mkvs) < 2:
            continue

        output_mkv = consolidated_media_path_for_part(part_mkvs[0])
        temp_sub_dirs: list[Path] = []
        try:
            for p_info in parts:
                td = cfg.scratch_dir / f"mp_subs_p{os.getpid()}_pt{p_info.part_num}"
                shutil.rmtree(td, ignore_errors=True)
                td.mkdir(parents=True, exist_ok=True)
                temp_sub_dirs.append(td)
                p_stem = p_info.source_path.stem
                for role in cfg.suite_roles:
                    role_short = role[:-4].lower() if role.lower().endswith(".srt") else role.lower()
                    candidates = [
                        p_info.source_path.parent / f"{p_stem}.{role_short}.srt",
                        p_info.source_path.parent / f"{p_stem}.{role}",
                        p_info.source_path.parent / role,
                    ]
                    if role_short in ("regular", "master"):
                        candidates.append(p_info.source_path.parent / f"{p_stem}.en.srt")
                    for cand in candidates:
                        if cand.exists() and cand.stat().st_size > 0:
                            shutil.copy2(str(cand), str(td / role))
                            break

            splitter.merge_mkv_parts(
                part_mkvs=part_mkvs,
                output_mkv=output_mkv,
                part_subs_dirs=temp_sub_dirs,
                progress_callback=progress_callback,
            )

            # Copy merged role SRTs to Plex-named sidecars alongside output_mkv
            out_stem = output_mkv.stem
            for role in cfg.suite_roles:
                merged_role = output_mkv.parent / role
                if merged_role.exists() and merged_role.stat().st_size > 0:
                    role_short = role[:-4].lower() if role.lower().endswith(".srt") else role.lower()
                    shutil.copy2(str(merged_role), str(output_mkv.parent / f"{out_stem}.{role_short}.srt"))

            removed_parts: list[str] = []
            if delete_source_parts:
                for p_info in parts:
                    if p_info.source_path != output_mkv and p_info.source_path.exists():
                        safe_unlink(p_info.source_path)
                        removed_parts.append(str(p_info.source_path))
                    for sc in p_info.sidecars:
                        if sc.exists():
                            safe_unlink(sc)

            merged_outputs.append(
                {
                    "output_mkv": str(output_mkv),
                    "outputMkv": str(output_mkv),
                    "parts_merged": len(part_mkvs),
                    "partsMerged": len(part_mkvs),
                    "removed_parts": removed_parts,
                }
            )
        finally:
            for td in temp_sub_dirs:
                shutil.rmtree(td, ignore_errors=True)

    return {
        "ok": len(merged_outputs) > 0,
        "merged_count": len(merged_outputs),
        "mergedCount": len(merged_outputs),
        "merged": merged_outputs,
    }
