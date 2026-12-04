# @module: redroom.core.tmdb
# @purpose: Local-first TMDB metadata client with disk caching and query recovery.
# @depends-on: hashlib, json, pathlib, rapidfuzz, re, requests, redroom.core.config
# @exports: generate_query_variants, TMDBClient
"""Local-first TMDB metadata client with disk caching and query recovery."""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import requests
from rapidfuzz import fuzz

from redroom.core.config import CONFIG, RedroomConfig


def generate_query_variants(query: str) -> list[str]:
    """Generates ordered search variants to recover from trailing plural typos (e.g. 'Crypts' -> 'Crypt')
    and punctuation differences without sacrificing primary exact-query priority."""
    q = re.sub(r"\s+", " ", (query or "")).strip(" ._-:")
    if not q:
        return []

    variants: list[str] = [q]

    def _add(candidate: str) -> None:
        c = re.sub(r"\s+", " ", candidate).strip(" ._-:")
        if c and c.lower() not in {v.lower() for v in variants}:
            variants.append(c)

    # Punctuation-stripped variant (e.g. colons/hyphens removed)
    no_punct = re.sub(r"[:\-" "\u2013\u2014" r"]+", " ", q)
    _add(no_punct)

    # Singularize final word if it looks like an accidental plural (e.g., "Tales From The Crypts" -> "Tales From The
    # Crypt")
    words = q.split()
    last = words[-1]
    last_low = last.lower()
    if len(last) >= 4 and last.isalpha():
        prefix = " ".join(words[:-1])
        singular_forms: list[str] = []
        if last_low.endswith("ies") and len(last) >= 5:
            singular_forms.append(last[:-3] + ("Y" if last.isupper() else "y"))
        if last_low.endswith(("ches", "shes", "xes", "zes", "ses")) and len(last) >= 5:
            singular_forms.append(last[:-2])
        if last_low.endswith("s") and not last_low.endswith(("ss", "us", "is")):
            singular_forms.append(last[:-1])
        for sf in singular_forms:
            _add(f"{prefix} {sf}".strip() if prefix else sf)

    return variants


class TMDBClient:
    BASE_URL = "https://api.themoviedb.org/3"

    def __init__(self, config: RedroomConfig | None = None):
        self.config = config or CONFIG
        self.api_key = self.config.tmdb_api_key
        self.cache_dir = self.config.cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _get_cache_path(self, endpoint: str, params: dict[str, Any]) -> Path:
        """Computes a stable cache filename for the request."""
        param_str = "&".join(f"{k}={v}" for k, v in sorted(params.items()) if k != "api_key")
        key = f"{endpoint}?{param_str}"
        hashed = hashlib.md5(key.encode("utf-8")).hexdigest()
        sanitized_endpoint = endpoint.replace("/", "_")
        return self.cache_dir / f"tmdb_{sanitized_endpoint}_{hashed}.json"

    def _request(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Performs a GET request with automatic disk cache fallback."""
        params = params or {}
        cache_file = self._get_cache_path(endpoint, params)

        # 1. Check disk cache
        if cache_file.exists():
            try:
                with open(cache_file, encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                print(f"[Warning] Corrupted TMDB cache file removed ({cache_file.name}): {e}")
                try:
                    cache_file.unlink(missing_ok=True)
                except OSError:
                    pass

        # 2. Make network call
        if not self.api_key:
            return {}

        req_params = dict(params)
        req_params["api_key"] = self.api_key
        url = f"{self.BASE_URL}/{endpoint.lstrip('/')}"

        try:
            resp = requests.get(url, params=req_params, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                return data
        except Exception as e:
            print(f"[Warning] TMDB request failed ({endpoint}): {e}")

        return {}

    def search_tv(self, query: str, first_air_date_year: int | None = None) -> list[dict[str, Any]]:
        """Searches for a TV show by title and optional year."""
        params = {"query": query}
        if first_air_date_year:
            params["first_air_date_year"] = first_air_date_year
        res = self._request("search/tv", params)
        return res.get("results", [])

    def search_tv_resilient(
        self,
        queries: list[str],
        first_air_date_year: int | None = None,
        required_season: int | None = None,
    ) -> list[dict[str, Any]]:
        """Searches TMDB TV across primary & filename hints with plural/typo recovery and season checks."""
        clean_queries: list[str] = []
        for q in queries:
            q_norm = re.sub(r"\s+", " ", (q or "")).strip(" ._-:")
            if q_norm and q_norm.lower() not in {x.lower() for x in clean_queries}:
                clean_queries.append(q_norm)
        if not clean_queries:
            return []

        merged: list[dict[str, Any]] = []
        seen_ids: set = set()

        def _ingest(results: list[dict[str, Any]]) -> None:
            for item in results or []:
                sid = item.get("id")
                key = sid if sid is not None else item.get("name")
                if key not in seen_ids:
                    seen_ids.add(key)
                    merged.append(item)

        # 1. Run primary hints (e.g. parent folder title + filename stem title)
        for q in clean_queries:
            _ingest(self.search_tv(q, first_air_date_year=first_air_date_year))
            if first_air_date_year and not merged:
                _ingest(self.search_tv(q, first_air_date_year=None))

        # 2. Check if any top result has the requested season (or if merged is empty / poor title similarity)
        season_hits: dict[Any, bool] = {}

        def _check_has_season(item: dict[str, Any]) -> bool:
            if not required_season or required_season < 1:
                return True
            sid = item.get("id")
            if sid is None:
                return False
            if sid in season_hits:
                return season_hits[sid]
            s_data = self.get_tv_season(sid, required_season) or {}
            has_eps = bool(s_data.get("episodes"))
            season_hits[sid] = has_eps
            return has_eps

        all_variants: list[str] = list(clean_queries)
        for q in clean_queries:
            for v in generate_query_variants(q):
                if v.lower() not in {x.lower() for x in all_variants}:
                    all_variants.append(v)

        need_variants = not merged
        if not need_variants and len(all_variants) > len(clean_queries):
            top_sim = max(
                (fuzz.ratio(q.lower(), (it.get("name") or "").lower()) for it in merged[:3] for q in all_variants),
                default=0.0,
            )
            if top_sim < 88.0:
                need_variants = True
            elif required_season and required_season >= 2:
                if not any(_check_has_season(it) for it in merged[:3]):
                    need_variants = True

        if need_variants:
            for v in all_variants[len(clean_queries) :]:
                _ingest(self.search_tv(v, first_air_date_year=first_air_date_year))
                if first_air_date_year and not merged:
                    _ingest(self.search_tv(v, first_air_date_year=None))

        if len(merged) <= 1:
            return merged

        # 3. Rank merged shows by (has_requested_season, best_title_similarity, year_match)
        any_season_data_observed = False
        if required_season and required_season >= 1:
            for it in merged[:6]:
                if _check_has_season(it):
                    any_season_data_observed = True

        def _rank_key(idx_and_item: tuple[int, dict[str, Any]]) -> tuple[float, float, int]:
            idx, it = idx_and_item
            name_low = (it.get("name") or it.get("original_name") or "").strip().lower()
            best_sim = max(
                (
                    0.65 * fuzz.ratio(q.lower(), name_low) + 0.35 * fuzz.WRatio(q.lower(), name_low)
                    for q in all_variants
                ),
                default=0.0,
            )
            score = best_sim
            if any_season_data_observed and _check_has_season(it):
                score += 45.0
            if first_air_date_year:
                fad = str(it.get("first_air_date") or "")
                if fad.startswith(str(first_air_date_year)):
                    score += 20.0
            return (score, float(it.get("vote_count") or 0), -idx)

        ranked = [it for _, it in sorted(enumerate(merged), key=_rank_key, reverse=True)]
        return ranked

    def get_tv_details(self, tv_id: int) -> dict[str, Any]:
        """Gets show details including seasons list."""
        return self._request(f"tv/{tv_id}")

    def get_tv_season(self, tv_id: int, season_number: int) -> dict[str, Any]:
        """Fetches all episodes, runtimes, and synopses for a season."""
        return self._request(f"tv/{tv_id}/season/{season_number}")

    def get_tv_episode_groups(self, tv_id: int) -> list[dict[str, Any]]:
        """Fetches alternate episode ordering groups (DVD Order, Production Order, Absolute Order, etc.)."""
        res = self._request(f"tv/{tv_id}/episode_groups")
        return res.get("results", []) if isinstance(res, dict) else []

    def get_tv_episode_group_details(self, group_id: str) -> dict[str, Any]:
        """Fetches full episode lists and group/season divisions for a specific TMDB episode_group ID."""
        if not group_id:
            return {}
        res = self._request(f"tv/episode_group/{group_id}")
        return res if isinstance(res, dict) else {}

    def search_movie(self, query: str, primary_release_year: int | None = None) -> list[dict[str, Any]]:
        """Searches for a movie by title and optional release year."""
        params = {"query": query}
        if primary_release_year:
            params["primary_release_year"] = primary_release_year
        res = self._request("search/movie", params)
        return res.get("results", [])

    def search_movie_resilient(
        self,
        queries: list[str],
        primary_release_year: int | None = None,
    ) -> list[dict[str, Any]]:
        """Searches TMDB Movies across primary & filename hints with plural/typo recovery."""
        clean_queries: list[str] = []
        for q in queries:
            q_norm = re.sub(r"\s+", " ", (q or "")).strip(" ._-:")
            if q_norm and q_norm.lower() not in {x.lower() for x in clean_queries}:
                clean_queries.append(q_norm)
        if not clean_queries:
            return []

        merged: list[dict[str, Any]] = []
        seen_ids: set = set()

        def _ingest(results: list[dict[str, Any]]) -> None:
            for item in results or []:
                mid = item.get("id")
                key = mid if mid is not None else item.get("title")
                if key not in seen_ids:
                    seen_ids.add(key)
                    merged.append(item)

        for q in clean_queries:
            _ingest(self.search_movie(q, primary_release_year=primary_release_year))
            if primary_release_year and not merged:
                _ingest(self.search_movie(q, primary_release_year=None))

        all_variants: list[str] = list(clean_queries)
        for q in clean_queries:
            for v in generate_query_variants(q):
                if v.lower() not in {x.lower() for x in all_variants}:
                    all_variants.append(v)

        if not merged and len(all_variants) > len(clean_queries):
            for v in all_variants[len(clean_queries) :]:
                _ingest(self.search_movie(v, primary_release_year=primary_release_year))
                if primary_release_year and not merged:
                    _ingest(self.search_movie(v, primary_release_year=None))

        return merged

    def get_movie_details(self, movie_id: int) -> dict[str, Any]:
        """Gets detailed movie information including runtime and overview."""
        return self._request(f"movie/{movie_id}")

    def get_tv_external_ids(self, tv_id: int) -> dict[str, Any]:
        """Gets external IDs (including tvdb_id and imdb_id) for a TV show."""
        return self._request(f"tv/{tv_id}/external_ids")

    def get_movie_external_ids(self, movie_id: int) -> dict[str, Any]:
        """Gets external IDs (including imdb_id and wikidata_id) for a movie."""
        return self._request(f"movie/{movie_id}/external_ids")
