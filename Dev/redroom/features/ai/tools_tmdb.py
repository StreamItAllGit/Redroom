# @module: redroom.features.ai.tools_tmdb
# @purpose: Live TMDB catalog search, season/specials fetcher, and alternate episode-group ordering tools.
# @depends-on: json, re
# @exports: make_search_tmdb_tool, make_fetch_tmdb_candidates_tool, make_fetch_tmdb_episode_groups_tool
"""Live TMDB catalog search, season/movie fetching, and alternate episode-group tools."""

import json
import re
from collections.abc import Callable
from typing import Any

from redroom.features.ai.tools_context import ForensicToolContext


def make_search_tmdb_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `search_tmdb_catalog` AI tool."""

    def search_tmdb_catalog(query: str, media_type: str = "tv", year: int = 0) -> str:
        """Searches TMDB for TV shows or movies when the initial candidate show/movie may be wrong or missing.

        Args:
            query: Clean show or movie title to search on TMDB.
            media_type: 'tv' or 'movie'.
            year: Optional release/first-air year (pass 0 if unknown).
        """
        if ctx.tmdb_client is None:
            return "TMDB client is not attached in this session."
        q = str(query or "").strip()
        if not q:
            return "Empty query."
        yr = int(year) if year and int(year) > 1880 else None
        mtype = str(media_type or "tv").strip().lower()

        if mtype == "movie":
            res = (
                ctx.tmdb_client.search_movie_resilient([q], primary_release_year=yr)
                if hasattr(ctx.tmdb_client, "search_movie_resilient")
                else ctx.tmdb_client.search_movie(q, primary_release_year=yr)
            )
            out = []
            for m in (res or [])[:6]:
                mid = m.get("id")
                det = ctx.tmdb_client.get_movie_details(mid) if hasattr(ctx.tmdb_client, "get_movie_details") else {}
                rt = (det or {}).get("runtime") or m.get("runtime") or 0
                rel_yr = int(str(m.get("release_date") or "0000")[:4] or 0)
                cand_obj = {
                    "id": str(mid),
                    "tmdb_id": mid,
                    "is_movie": True,
                    "title": m.get("title") or m.get("name", ""),
                    "year": rel_yr or yr or 2000,
                    "runtime": rt,
                    "expected_min": float(rt or 0),
                    "overview": (m.get("overview") or (det or {}).get("overview") or "")[:350],
                }
                ctx.bridge._register_candidate_in_pool(ctx.discovered_pool, cand_obj)
                out.append(cand_obj)
            return json.dumps(out)

        res = (
            ctx.tmdb_client.search_tv_resilient([q], first_air_date_year=yr)
            if hasattr(ctx.tmdb_client, "search_tv_resilient")
            else ctx.tmdb_client.search_tv(q, first_air_date_year=yr)
        )
        out_tv = [
            {
                "tmdb_id": s.get("id"),
                "name": s.get("name"),
                "first_air_date": s.get("first_air_date"),
                "overview": (s.get("overview") or "")[:240],
            }
            for s in (res or [])[:6]
        ]
        return json.dumps(out_tv)

    return search_tmdb_catalog


def make_fetch_tmdb_candidates_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `fetch_tmdb_candidates` AI tool."""

    def fetch_tmdb_candidates(tmdb_id: int, media_type: str = "tv", season_number: int = 1) -> str:
        """Fetches full episode details for a TMDB TV season (including season_number=0 Specials) or a Movie.

        Automatically registers all fetched candidates so you can return any of their IDs as matched_id!

        Args:
            tmdb_id: Numeric TMDB show ID or movie ID.
            media_type: 'tv' or 'movie'.
            season_number: Season number to fetch for TV shows (use 0 for Specials/OVAs).
        """
        if ctx.tmdb_client is None:
            return "TMDB client is not attached in this session."
        tid = int(tmdb_id)
        mtype = str(media_type or "tv").strip().lower()

        if mtype == "movie":
            det = ctx.tmdb_client.get_movie_details(tid) or {}
            if not det:
                return f"No TMDB movie found for id={tid}."
            raw_rel = str(det.get("release_date") or "")[:4]
            rel_yr = int(raw_rel) if raw_rel.isdigit() else 2000
            rt = float(det.get("runtime") or 0)
            cand_obj = {
                "id": str(tid),
                "tmdb_id": tid,
                "is_movie": True,
                "title": det.get("title") or "",
                "year": rel_yr,
                "runtime": rt,
                "expected_min": rt,
                "tagline": det.get("tagline") or "",
                "overview": (det.get("overview") or "")[:500],
            }
            ctx.bridge._register_candidate_in_pool(ctx.discovered_pool, cand_obj)
            return json.dumps(cand_obj)

        s_num = int(season_number)
        s_data = ctx.tmdb_client.get_tv_season(tid, s_num) or {}
        from redroom.core.pipeline import _expand_multi_story_episodes

        eps = _expand_multi_story_episodes(s_data.get("episodes") or [])
        if not eps:
            return f"TMDB TV show {tid} has 0 episodes in season {s_num}."

        show_det = ctx.tmdb_client.get_tv_details(tid) if hasattr(ctx.tmdb_client, "get_tv_details") else {}
        show_name = (show_det or {}).get("name") or ""
        first_air = (show_det or {}).get("first_air_date") or s_data.get("air_date") or "2000"
        raw_yr = str(first_air)[:4]
        show_yr = int(raw_yr) if raw_yr.isdigit() else 2000
        ext = ctx.tmdb_client.get_tv_external_ids(tid) if hasattr(ctx.tmdb_client, "get_tv_external_ids") else {}
        tvdb_id = (ext or {}).get("tvdb_id")

        ov_cap = 360 if len(eps) <= 16 else (220 if len(eps) <= 28 else 120)
        compact_eps = []
        for ep in eps:
            ep_no = int(ep.get("episode_number") or 0)
            ep_id = str(ep.get("id") or f"S{s_num:02d}E{ep_no:02d}")
            rt = float(ep.get("runtime") or 0)
            guests = [g.get("name") for g in (ep.get("guest_stars") or [])[:4] if g.get("name")]
            cand_obj = {
                "id": ep_id,
                "tmdb_id": tid,
                "tvdb_id": tvdb_id,
                "is_movie": False,
                "show_title": show_name,
                "year": show_yr,
                "season_number": s_num,
                "episode_number": ep_no,
                "title": ep.get("name") or "",
                "name": ep.get("name") or "",
                "runtime": rt,
                "expected_min": rt,
                "guest_stars": guests,
                "overview": (ep.get("overview") or "")[:ov_cap],
            }
            if not show_name:
                cand_obj.pop("show_title", None)
            ctx.bridge._register_candidate_in_pool(ctx.discovered_pool, cand_obj)
            compact_eps.append(cand_obj)
        return str(ctx.bridge._dump_valid_json_list(compact_eps, max_chars=16000))

    return fetch_tmdb_candidates


def make_fetch_tmdb_episode_groups_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `fetch_tmdb_episode_groups` AI tool."""

    def fetch_tmdb_episode_groups(tmdb_id: int, group_id: str = "") -> str:
        """Fetches TMDB alternate episode orderings (DVD Order, Production Order, Absolute Order) for a TV show.

        Call first with `group_id=''` to list available groups, then call with a specific `group_id` to load and
        register its episodes!

        Args:
            tmdb_id: Numeric TMDB TV show ID.
            group_id: Leave empty to list available ordering groups, or pass a group ID string to fetch its episodes.
        """
        if ctx.tmdb_client is None or not hasattr(ctx.tmdb_client, "get_tv_episode_groups"):
            return "TMDB episode_groups API is not available in this session."
        tid = int(tmdb_id)
        gid = str(group_id or "").strip()
        type_names = {
            1: "Original Air Date",
            2: "Absolute",
            3: "DVD Order",
            4: "Digital",
            5: "Story Arc",
            6: "Production Order",
            7: "TV",
        }
        if not gid:
            groups = ctx.tmdb_client.get_tv_episode_groups(tid) or []
            if not groups:
                return f"TMDB TV show {tid} has no alternate episode ordering groups."
            summary = []
            for g in groups:
                g_type = int(g.get("type") or 0)
                summary.append(
                    {
                        "group_id": str(g.get("id") or ""),
                        "name": g.get("name") or "",
                        "order_type": type_names.get(g_type, f"Type {g_type}"),
                        "group_count": g.get("group_count", 0),
                        "episode_count": g.get("episode_count", 0),
                        "description": (g.get("description") or "")[:200],
                    }
                )
            return json.dumps(summary)

        det = ctx.tmdb_client.get_tv_episode_group_details(gid) or {}
        groups_list = det.get("groups") or []
        if not groups_list:
            return f"No episode group details returned for group_id='{gid}'."

        show_det = ctx.tmdb_client.get_tv_details(tid) if hasattr(ctx.tmdb_client, "get_tv_details") else {}
        show_name = (show_det or {}).get("name") or ""
        raw_grp_yr = str((show_det or {}).get("first_air_date") or "")[:4]
        show_yr = int(raw_grp_yr) if raw_grp_yr.isdigit() else 2000
        ext = ctx.tmdb_client.get_tv_external_ids(tid) if hasattr(ctx.tmdb_client, "get_tv_external_ids") else {}
        tvdb_id = (ext or {}).get("tvdb_id")

        out_eps: list[dict[str, Any]] = []
        for grp in groups_list:
            grp_order = int(grp.get("order") if grp.get("order") is not None else 1)
            grp_name = grp.get("name") or f"Group {grp_order}"
            m_s = re.search(r"season\s*(\d+)", grp_name, re.IGNORECASE)
            eff_season = int(m_s.group(1)) if m_s else grp_order
            for idx_e, ep in enumerate(grp.get("episodes") or [], start=1):
                dvd_ep_no = int(ep.get("order") + 1) if isinstance(ep.get("order"), int) else idx_e
                aired_s = ep.get("season_number", eff_season)
                aired_e = ep.get("episode_number", dvd_ep_no)
                ep_id = str(ep.get("id") or f"DVD_S{eff_season:02d}E{dvd_ep_no:02d}")
                rt = float(ep.get("runtime") or 0)
                cand_obj = {
                    "id": ep_id,
                    "dvd_code": f"DVD_S{eff_season:02d}E{dvd_ep_no:02d}",
                    "tmdb_id": tid,
                    "tvdb_id": tvdb_id,
                    "is_movie": False,
                    "show_title": show_name,
                    "year": show_yr,
                    "season_number": eff_season,
                    "episode_number": dvd_ep_no,
                    "aired_season": aired_s,
                    "aired_episode": aired_e,
                    "group_name": grp_name,
                    "title": ep.get("name") or "",
                    "name": ep.get("name") or "",
                    "runtime": rt,
                    "expected_min": rt,
                    "overview": (ep.get("overview") or "")[:200],
                }
                ctx.discovered_pool[cand_obj["dvd_code"]] = cand_obj
                ctx.bridge._register_candidate_in_pool(ctx.discovered_pool, cand_obj)
                out_eps.append(cand_obj)
        if not out_eps:
            return (
                f"TMDB episode group '{det.get('name', gid)}' ({len(groups_list)} sub-groups) "
                "contains 0 populated episode entries on TMDB — do not retry this group_id; "
                "use standard season candidates or web search instead."
            )
        return str(ctx.bridge._dump_valid_json_list(out_eps, max_chars=16000))

    return fetch_tmdb_episode_groups
