# @module: redroom.web.library_catalog
# @purpose: Unified media library catalog builder, root/category/source filtering, and multi-column sorting
# @depends-on: os, time, datetime, pathlib, redroom.core.integrity
# @exports: build_unified_library_response
"""Unified media library catalog builder and multi-column filter/sort engine for Redroom."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Optional

from redroom.core.integrity import IntegrityLedger


def _norm_root_prefix(raw_root: str) -> str:
    cleaned = (raw_root or "").strip()
    return os.path.normcase(os.path.normpath(cleaned)) if cleaned else ""


def build_unified_library_response(
    orch: Any,
    format_subtitle_badge_fn: Callable[[Optional[List[str]]], str],
    *,
    page: int = 1,
    limit: int = 100,
    category: str = "all",
    source_filter: str = "all",
    query: str = "",
    sort_by: str = "date",
    sort_dir: str = "desc",
    refresh: bool = False,
    library_root_filter: str = "all",
) -> Dict[str, Any]:
    """Builds a paginated, sorted, and root-filtered view of all indexed media across configured libraries."""
    now = time.monotonic()
    all_items: List[Dict[str, Any]] = []
    with orch._lock:
        ts, cached_all = orch._unified_library_cache
        if not refresh and cached_all and (now - ts) < 60.0:
            all_items = list(cached_all)

    eff_libs = orch.config.get_effective_media_libraries()
    configured_roots = [str(p) for p in eff_libs]

    if not all_items:
        ledger = IntegrityLedger(orch.config)
        ledger_map = ledger.load_all()
        proc_root: Optional[Path] = None
        if orch.config.processed_dir:
            try:
                proc_root = Path(orch.config.processed_dir).resolve()
            except Exception:
                proc_root = Path(orch.config.processed_dir)

        has_other_libs = False
        if proc_root is not None:
            for lib_p in eff_libs:
                try:
                    if Path(lib_p).resolve() != proc_root:
                        has_other_libs = True
                        break
                except Exception:
                    has_other_libs = True
                    break

        if refresh:
            orch.sse.publish("library_progress", {"active": True, "text": "Scanning media libraries...", "pct": 0.0})

            def _on_lib_prog(msg: str, pct: float) -> None:
                orch.sse.publish("library_progress", {"active": True, "text": msg, "pct": round(pct, 1)})

            try:
                raw_entries = orch.pipeline.library_index.refresh(force=True, root_timeout_seconds=10.0, progress_callback=_on_lib_prog)
            except Exception as exc:
                orch.log(f"[Warning] Library refresh encountered error: {exc}", level="WARNING")
                raw_entries = orch.pipeline.library_index.load_from_cache_or_refresh()
            finally:
                orch.sse.publish("library_progress", {"active": False, "text": "Library index complete.", "pct": 100.0})
            with orch._lock:
                orch._history_cache = (0.0, [])
        else:
            raw_entries = orch.pipeline.library_index.load_from_cache_or_refresh()

        merged_by_key: Dict[str, Dict[str, Any]] = {}
        for ent in raw_entries:
            mkv_p = Path(ent.path)
            norm_k = ledger._norm_key(mkv_p)
            rec = ledger_map.get(norm_k) or {}
            in_proc_root, rel_p, display_p = False, str(mkv_p), mkv_p.name
            if proc_root is not None:
                try:
                    rel_p = str(mkv_p.resolve().relative_to(proc_root))
                    display_p, in_proc_root = rel_p, True
                except Exception:
                    pass
            if display_p == mkv_p.name and ent.library_root:
                try:
                    display_p = str(mkv_p.relative_to(Path(ent.library_root)))
                except Exception:
                    display_p = str(mkv_p)

            is_promoted = bool(rec) or (in_proc_root and (not has_other_libs or (proc_root is not None and proc_root.name.lower() == "processed")))
            mtime_s = float(ent.mtime_ns / 1_000_000_000.0) if ent.mtime_ns > 0 else 0.0
            if mtime_s <= 0.0:
                try:
                    mtime_s = float(mkv_p.stat().st_mtime)
                except OSError:
                    mtime_s = 0.0

            sidecar_names = sorted(Path(s).name for s in (ent.sidecar_subtitles or []))
            transcode_names = sorted(Path(t).name for t in (ent.companion_transcodes or []))
            cat_label = "Movies" if ent.is_movie else "TV Shows"
            date_str = datetime.fromtimestamp(mtime_s).strftime("%Y-%m-%d %H:%M") if mtime_s > 0 else "Unknown"
            crc_val = str(rec.get("crc32") or "") if rec else None
            lib_root_str = str(ent.library_root or (proc_root if proc_root else mkv_p.parent))
            sz_bytes = int(ent.size_bytes or 0)

            merged_by_key[norm_k] = {
                "name": mkv_p.name, "stem": mkv_p.stem, "title": ent.title or mkv_p.stem, "year": int(ent.year or 0),
                "season_num": int(ent.season_num or 0), "seasonNum": int(ent.season_num or 0),
                "episode_numbers": list(ent.episode_numbers or []), "episodeNumbers": list(ent.episode_numbers or []),
                "part_num": ent.part_num, "partNum": ent.part_num,
                "is_multipart": ent.part_num is not None, "isMultipart": ent.part_num is not None,
                "path": str(mkv_p), "relative_path": rel_p, "display_path": display_p,
                "library_root": lib_root_str, "libraryRoot": lib_root_str, "folder": str(mkv_p.parent),
                "category": cat_label, "edition": ent.normalized_edition or "STANDARD",
                "size_bytes": sz_bytes, "fileSizeBytes": sz_bytes, "size_gb": round(float(sz_bytes) / (1024 ** 3), 2),
                "is_promoted": is_promoted, "source": "promoted" if is_promoted else "library",
                "promoted_at": str(rec.get("verified_at") or date_str) if is_promoted else date_str,
                "added_at": date_str, "mtime": mtime_s, "subtitles": sidecar_names,
                "subtitles_badge": format_subtitle_badge_fn(sidecar_names),
                "companion_transcodes": transcode_names, "companionTranscodes": transcode_names,
                "rungs_count": len(transcode_names), "rungsCount": len(transcode_names),
                "crc32": crc_val, "crc_verified": bool(rec.get("verified")) if rec else False,
                "crc_verified_at": str(rec.get("verified_at") or ""), "crc_repaired": bool(rec.get("repaired")),
            }

        for h_it in orch.list_promoted_history(limit=2000):
            mkv_p = (proc_root / str(h_it.get("relative_path") or h_it.get("name") or "")) if proc_root is not None else (Path(str(h_it.get("folder") or "")) / str(h_it.get("name") or ""))
            norm_k = ledger._norm_key(mkv_p)
            rec = ledger_map.get(norm_k) or {}
            is_prom = bool(rec) or (not has_other_libs or (proc_root is not None and proc_root.name.lower() == "processed"))
            if norm_k in merged_by_key:
                existing_item = merged_by_key[norm_k]
                if is_prom:
                    existing_item["is_promoted"], existing_item["source"] = True, "promoted"
                    if h_it.get("crc32") or rec.get("crc32"):
                        existing_item["crc32"] = str(h_it.get("crc32") or rec.get("crc32") or "")
                    if h_it.get("crc_verified") or rec.get("verified"):
                        existing_item["crc_verified"] = True
                    if h_it.get("crc_verified_at") or rec.get("verified_at"):
                        existing_item["crc_verified_at"] = str(h_it.get("crc_verified_at") or rec.get("verified_at") or "")
                    if h_it.get("crc_repaired") or rec.get("repaired"):
                        existing_item["crc_repaired"] = True
                if h_it.get("subtitles"):
                    existing_item["subtitles"] = list(h_it["subtitles"])
                    existing_item["subtitles_badge"] = str(h_it.get("subtitles_badge") or "None")
                if h_it.get("companion_transcodes"):
                    rungs_l = list(h_it["companion_transcodes"])
                    existing_item["companion_transcodes"] = rungs_l
                    existing_item["companionTranscodes"] = rungs_l
                    existing_item["rungs_count"] = len(rungs_l)
                    existing_item["rungsCount"] = len(rungs_l)
                continue

            sz_gb = float(h_it.get("size_gb") or 0.0)
            sz_bytes = int(round(sz_gb * (1024 ** 3)))
            lib_root_str = str(proc_root or mkv_p.parent)
            rungs_l = list(h_it.get("companion_transcodes") or [])
            merged_by_key[norm_k] = {
                "name": str(h_it.get("name") or mkv_p.name), "stem": str(h_it.get("stem") or mkv_p.stem),
                "title": str(h_it.get("stem") or mkv_p.stem), "year": 0, "season_num": 0, "seasonNum": 0,
                "episode_numbers": [], "episodeNumbers": [], "path": str(mkv_p),
                "relative_path": str(h_it.get("relative_path") or mkv_p.name), "display_path": str(h_it.get("relative_path") or mkv_p.name),
                "library_root": lib_root_str, "libraryRoot": lib_root_str, "folder": str(h_it.get("folder") or mkv_p.parent),
                "category": str(h_it.get("category") or "Library"), "edition": "STANDARD",
                "size_bytes": sz_bytes, "fileSizeBytes": sz_bytes, "size_gb": sz_gb,
                "is_promoted": is_prom, "source": "promoted" if is_prom else "library",
                "promoted_at": str(h_it.get("promoted_at") or ""), "added_at": str(h_it.get("promoted_at") or ""),
                "mtime": float(h_it.get("mtime") or 0.0), "subtitles": list(h_it.get("subtitles") or []),
                "subtitles_badge": str(h_it.get("subtitles_badge") or "None"),
                "companion_transcodes": rungs_l, "companionTranscodes": rungs_l, "rungs_count": len(rungs_l), "rungsCount": len(rungs_l),
                "crc32": str(h_it.get("crc32") or "") if is_prom else None, "crc_verified": bool(h_it.get("crc_verified")) if is_prom else False,
                "crc_verified_at": str(h_it.get("crc_verified_at") or ""), "crc_repaired": bool(h_it.get("crc_repaired")),
            }

        all_items = list(merged_by_key.values())
        with orch._lock:
            orch._unified_library_cache = (time.monotonic(), all_items)

    promoted_total = sum(1 for it in all_items if it.get("is_promoted"))
    existing_total = len(all_items) - promoted_total
    cat_norm = (category or "all").strip().lower()
    src_norm = (source_filter or "all").strip().lower()
    root_norm = _norm_root_prefix(library_root_filter) if (library_root_filter or "all").strip().lower() not in ("all", "") else ""
    q_norm = (query or "").strip().lower()

    filtered: List[Dict[str, Any]] = []
    for it in all_items:
        if cat_norm not in ("all", ""):
            it_cat = str(it.get("category") or "").lower()
            if (cat_norm in ("movies", "movie") and it_cat != "movies") or (cat_norm in ("tv shows", "tv", "tv_shows") and it_cat != "tv shows"):
                continue
        if (src_norm == "promoted" and not it.get("is_promoted")) or (src_norm in ("library", "existing", "external") and it.get("is_promoted")):
            continue
        if root_norm:
            it_root, it_path = _norm_root_prefix(str(it.get("library_root") or "")), _norm_root_prefix(str(it.get("path") or ""))
            if it_root != root_norm and not it_path.startswith(root_norm + os.sep):
                continue
        if q_norm:
            haystack = " ".join(str(it.get(k) or "") for k in ("name", "title", "display_path", "relative_path", "library_root", "edition", "crc32")).lower()
            if q_norm not in haystack:
                continue
        filtered.append(it)

    reverse_sort = (sort_dir or "desc").strip().lower() != "asc"
    s_by = (sort_by or "date").strip().lower()
    if s_by in ("title", "name"):
        filtered.sort(key=lambda x: (str(x.get("title") or "").lower(), str(x.get("name") or "").lower()), reverse=reverse_sort)
    elif s_by == "category":
        filtered.sort(key=lambda x: (str(x.get("category") or "").lower(), str(x.get("title") or "").lower()), reverse=reverse_sort)
    elif s_by == "source":
        filtered.sort(key=lambda x: (str(x.get("source") or "").lower(), str(x.get("library_root") or "").lower(), str(x.get("title") or "").lower()), reverse=reverse_sort)
    elif s_by == "size":
        filtered.sort(key=lambda x: int(x.get("size_bytes") or 0), reverse=reverse_sort)
    elif s_by == "status":
        filtered.sort(key=lambda x: (bool(x.get("crc_verified")), str(x.get("source") or "")), reverse=reverse_sort)
    else:
        filtered.sort(key=lambda x: float(x.get("mtime") or 0.0), reverse=reverse_sort)

    eff_limit = max(1, min(500, int(limit or 100)))
    total_filtered = len(filtered)
    total_pages = max(1, (total_filtered + eff_limit - 1) // eff_limit)
    eff_page = max(1, min(int(page or 1), total_pages))
    start_idx = (eff_page - 1) * eff_limit
    return {
        "ok": True, "page": eff_page, "limit": eff_limit, "total": total_filtered, "total_pages": total_pages,
        "total_library_count": len(all_items), "promoted_count": promoted_total, "promoted_total": promoted_total,
        "existing_count": existing_total, "library_total": existing_total,
        "configured_roots": configured_roots, "configuredRoots": configured_roots,
        "items": filtered[start_idx : start_idx + eff_limit],
    }
