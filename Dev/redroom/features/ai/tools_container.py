# @module: redroom.features.ai.tools_container
# @purpose: Container, chapter, disc folder topology, and MakeMKV SOURCE_ID forensic tools.
# @depends-on: json, os, subprocess, pathlib, redroom.features.ai.text_utils
# @exports: make_inspect_container_tool, make_inspect_topology_tool, make_inspect_makemkv_tool
"""Container metadata, holistic disc folder topology, and MakeMKV stream forensics tool builders."""

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.features.ai.text_utils import _seconds_to_hms
from redroom.features.ai.tools_context import ForensicToolContext


def make_inspect_container_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `inspect_container_and_chapters` AI investigative tool."""

    def inspect_container_and_chapters(target_file: str = "") -> str:
        """Probes exact MKV duration, chapter timestamps/titles, and audio/video/subtitle track metadata.

        Essential for checking chapter boundaries on multi-episode or irregularly split tracks!

        Args:
            target_file: Optional sibling .mkv filename; leave empty for the current item.
        """
        from redroom.core.prober import Prober

        mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."
        prober = Prober(ctx.bridge.config)
        if prober.is_file_locked(mkv_p):
            return json.dumps(
                {
                    "filename": mkv_p.name,
                    "writing_in_progress": True,
                    "note": "File is currently locked by an active rip/writer process; skip probing until complete.",
                }
            )
        try:
            p_res = prober.probe(mkv_p)
            chapters_payload = []
            for idx_c, ch in enumerate(p_res.chapters or []):
                s_sec = round(ch.start_time_ms / 1000.0, 2)
                e_sec = (
                    round(p_res.chapters[idx_c + 1].start_time_ms / 1000.0, 2)
                    if (idx_c + 1) < len(p_res.chapters)
                    else round(p_res.duration_seconds, 2)
                )
                chapters_payload.append(
                    {
                        "id": ch.id,
                        "start_sec": s_sec,
                        "start_hms": _seconds_to_hms(s_sec),
                        "end_sec": e_sec,
                        "end_hms": _seconds_to_hms(e_sec),
                        "duration_min": round(max(0.0, e_sec - s_sec) / 60.0, 2),
                        "title": ch.title or "",
                    }
                )
            payload = {
                "filename": mkv_p.name,
                "duration_seconds": round(p_res.duration_seconds, 2),
                "duration_hms": _seconds_to_hms(p_res.duration_seconds),
                "duration_min": round(p_res.duration_seconds / 60.0, 2),
                "disc_tag": p_res.disc_tag,
                "edition_tag": p_res.edition_tag,
                "chapter_count": len(chapters_payload),
                "chapters": chapters_payload,
                "audio_tracks": [
                    {"id": t.id, "codec": t.codec, "lang": t.language, "name": t.track_name, "channels": t.channels}
                    for t in (p_res.audio_tracks or [])
                ],
                "subtitle_tracks": [
                    {"id": t.id, "codec": t.codec, "lang": t.language, "name": t.track_name, "forced": t.is_forced}
                    for t in (p_res.subtitle_tracks or [])
                ],
            }
            return json.dumps(payload)
        except Exception as exc:
            return f"Container probe failed for '{mkv_p.name}': {exc}"

    return inspect_container_and_chapters


def make_inspect_topology_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `inspect_disc_folder_topology` AI investigative tool."""

    def inspect_disc_folder_topology() -> str:
        """Builds a complete holistic map of EVERY .mkv track in the disc/season folder.

        Shows each sibling file's probed duration, chapter timestamps, opening/closing dialogue cues,
        and currently verified SxxExx assignments so you can deduce exact episode sequences, missing gaps,
        multi-episode tracks, and cross-file split episodes (`pt1` / `pt2`)!
        """
        from redroom.core.prober import Prober

        prober = Prober(ctx.bridge.config)
        rows: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for sib in list(ctx.sibling_mkvs):
            if sib is None:
                continue
            seen_names.add(sib.name.lower())
            fi = ctx.folder_map_by_name.get(sib.name.lower(), {})
            row: dict[str, Any] = {
                "filename": sib.name,
                "size_mb": round(sib.stat().st_size / (1024 * 1024), 1) if sib.exists() else 0.0,
            }
            dur_s = float(fi.get("runtime_seconds") or 0.0)
            ch_starts: list[str] = []
            sib_nc = os.path.normcase(str(sib))
            is_target_sib = bool(
                (ctx.source_path and os.path.normcase(str(ctx.source_path)) == sib_nc)
                or (ctx.staged_mkv and os.path.normcase(str(ctx.staged_mkv)) == sib_nc)
            )
            needs_live_probe = sib.exists() and (
                is_target_sib or dur_s <= 0.0 or (not bool(fi.get("is_verified")) and dur_s >= 2520.0)
            )
            if needs_live_probe:
                if prober.is_file_locked(sib):
                    row["writing_in_progress"] = True
                else:
                    try:
                        pr = prober.probe(sib)
                        if pr.duration_seconds > 0:
                            dur_s = pr.duration_seconds
                        ch_starts = [_seconds_to_hms(c.start_time_ms / 1000.0) for c in (pr.chapters or [])[:32]]
                    except Exception as exc:
                        ctx.bridge.log(f"[Debug] Sibling probe skipped for '{sib.name}': {exc}")
            row["duration_min"] = round(dur_s / 60.0, 2)
            row["duration_hms"] = _seconds_to_hms(dur_s)
            row["chapter_count"] = len(ch_starts)
            if ch_starts:
                row["chapter_starts"] = ch_starts
            if fi:
                row["is_verified"] = bool(fi.get("is_verified"))
                row["claimed_match"] = fi.get("claimed_match") or ""
                row["confidence"] = fi.get("confidence", 0.0)
                if fi.get("opening_line"):
                    row["opening_line"] = str(fi["opening_line"])[:240]
                if fi.get("closing_line"):
                    row["closing_line"] = str(fi["closing_line"])[:240]
            rows.append(row)

        for fn_low, fi in ctx.folder_map_by_name.items():
            if fn_low in seen_names:
                continue
            dur_s = float(fi.get("runtime_seconds") or 0.0)
            rows.append(
                {
                    "filename": fi.get("filename"),
                    "duration_min": round(dur_s / 60.0, 2),
                    "duration_hms": _seconds_to_hms(dur_s),
                    "is_verified": bool(fi.get("is_verified")),
                    "claimed_match": fi.get("claimed_match") or "",
                    "confidence": fi.get("confidence", 0.0),
                    "opening_line": str(fi.get("opening_line") or "")[:240],
                    "closing_line": str(fi.get("closing_line") or "")[:240],
                }
            )

        return str(ctx.bridge._dump_valid_json_list(rows, max_chars=16000))

    return inspect_disc_folder_topology


def make_inspect_makemkv_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `inspect_makemkv_and_disc_forensics` Tier 4 AI tool."""

    def inspect_makemkv_and_disc_forensics(target_file: str = "") -> str:
        """Extracts deep non-destructive Matroska, MakeMKV (`SOURCE_ID` / `.mpls` / DVD VTS ID), and stream tags!

        On Blu-rays and DVDs ripped with MakeMKV, `SOURCE_ID` frequently reveals the exact sequential episode
        authoring order even when track filenames are scrambled. Also lists every `audio_track_index` and
        `subtitle_stream_index`.

        Args:
            target_file: Optional sibling .mkv filename; leave empty for the current item.
        """
        if not str(target_file or "").strip() and ctx.source_path and Path(ctx.source_path).exists():
            mkv_p: Path | None = Path(ctx.source_path)
        else:
            mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

        cmd = [
            ctx.bridge.config.ffprobe_path,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            str(mkv_p),
        ]
        try:
            res = ctx.bridge.config.run_cmd(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
            if res.returncode != 0 or not (res.stdout or "").strip():
                return f"ffprobe forensic tag inspection failed for '{mkv_p.name}'."
            raw = json.loads(res.stdout)
            fmt = raw.get("format") or {}
            audio_ord = 0
            streams_summary = []
            source_ids_seen = []
            for st in raw.get("streams") or []:
                ctype = str(st.get("codec_type") or "")
                tags = st.get("tags") or {}
                src_id = tags.get("SOURCE_ID") or tags.get("SOURCE_ID-eng") or ""
                if src_id and src_id not in source_ids_seen:
                    source_ids_seen.append(src_id)
                disp = st.get("disposition") or {}
                entry: dict[str, Any] = {
                    "stream_index": st.get("index"),
                    "codec_type": ctype,
                    "codec_name": st.get("codec_name"),
                    "language": tags.get("language") or "und",
                    "title": tags.get("title") or "",
                    "source_id": src_id,
                    "dispositions": [k for k, v in disp.items() if v == 1],
                }
                if ctype == "audio":
                    entry["audio_track_index"] = audio_ord
                    entry["channels"] = st.get("channels")
                    audio_ord += 1
                elif ctype == "video":
                    entry["resolution"] = f"{st.get('width', 0)}x{st.get('height', 0)}"
                elif ctype == "attachment":
                    entry["filename"] = tags.get("filename") or ""
                streams_summary.append(entry)

            chapters_out = [
                {
                    "id": ch.get("id"),
                    "start_hms": _seconds_to_hms(float(ch.get("start_time") or 0.0)),
                    "end_hms": _seconds_to_hms(float(ch.get("end_time") or 0.0)),
                    "title": (ch.get("tags") or {}).get("title") or "",
                }
                for ch in (raw.get("chapters") or [])[:40]
            ]

            report = {
                "file": mkv_p.name,
                "duration_sec": round(float(fmt.get("duration") or 0.0), 2),
                "size_mb": round(int(fmt.get("size") or mkv_p.stat().st_size) / (1024 * 1024), 2),
                "format_tags": fmt.get("tags") or {},
                "makemkv_source_ids": source_ids_seen,
                "streams": streams_summary,
                "chapters": chapters_out,
            }
            return json.dumps(report)[:14000]
        except Exception as exc:
            return f"Container & MakeMKV forensic inspection failed: {exc}"

    return inspect_makemkv_and_disc_forensics
