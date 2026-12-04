# @module: redroom.features.ai.consult_eval
# @purpose: Shared ConsultState container, dynamic TMDB backfill, topology validation, and best-result tracking.
# @depends-on: dataclasses, json, re, pathlib
# @exports: ConsultState, init_consult_state, is_redundant_play_all_b1
"""Consult session state, dynamic TMDB candidate enrichment, topology validation, and B1 guard."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ConsultState:
    """Mutable orchestration state passed across Tier 1-4 disambiguation stages."""

    bridge: Any
    brief: dict[str, Any]
    candidates: list[dict[str, Any]]
    item_meta: dict[str, Any]
    fname: str
    probed_rt: float
    api_key: str
    has_sdk_live: bool
    has_cli_live: bool
    max_tier: int
    eff_min_tier: int
    tier_denom: str
    target_conf: float
    discovered_pool: dict[str, dict[str, Any]] = field(default_factory=dict)
    tmdb_client: Any | None = None
    progress_callback: Callable[[str, float], None] | None = None
    current_pct: float = 60.0
    cumulative_tokens: int = 0
    best_result: dict[str, Any] | None = None

    def report_tier(self, msg: str, pct_offset: float) -> None:
        """Forwards monotonic percentage progress updates to the UI callback if supplied."""
        if self.progress_callback and callable(self.progress_callback):
            self.progress_callback(msg, min(99.0, self.current_pct + pct_offset))

    def meets_target(self, res_obj: dict[str, Any] | None) -> bool:
        """Returns True if `res_obj` passes topology rules at `target_conf`."""
        return bool(self.bridge._is_valid_topology_resolution(res_obj, self.target_conf))

    def record_best(self, cand_res: dict[str, Any] | None) -> None:
        """Updates `best_result` when `cand_res` beats the current candidate by validity or confidence."""
        if cand_res is None:
            return
        if self.best_result is None:
            self.best_result = cand_res
            return
        cur_meets = self.meets_target(cand_res)
        prev_meets = self.meets_target(self.best_result)
        if cur_meets != prev_meets:
            if cur_meets:
                self.best_result = cand_res
            return
        cur_valid = str(cand_res.get("matched_id", "")) not in ("", "Unknown", "NONE", "null", "None")
        prev_valid = str(self.best_result.get("matched_id", "")) not in ("", "Unknown", "NONE", "null", "None")
        if (cur_valid and not prev_valid) or (
            cur_valid == prev_valid
            and float(cand_res.get("confidence", 0.0) or 0.0) > float(self.best_result.get("confidence", 0.0) or 0.0)
        ):
            self.best_result = cand_res

    def evaluate_candidate_hit(
        self, res_obj: dict[str, Any] | None, tier_no: int, tier_lbl: str
    ) -> dict[str, Any] | None:
        """Resolves candidate metadata (with live TMDB lookup fallback) and normalizes split segments."""
        if not isinstance(res_obj, dict) or "matched_id" not in res_obj:
            return None
        res_obj = dict(res_obj)
        res_obj["resolution_type"] = self.bridge._normalize_resolution_type(res_obj.get("resolution_type"))
        matched_c = self.bridge._lookup_candidate_in_pool(
            self.discovered_pool,
            self.candidates,
            str(res_obj.get("matched_id", "")),
            tmdb_id=res_obj.get("tmdb_id"),
            season_num=res_obj.get("season_number"),
            episode_num=res_obj.get("episode_number"),
            title_hint=str(res_obj.get("title") or ""),
        )
        if (
            matched_c is None
            and self.tmdb_client is not None
            and res_obj["resolution_type"] in ("single", "multi_episode", "part_continuation")
            and (res_obj.get("episode_number") is not None or res_obj.get("title"))
        ):
            matched_c = self._backfill_tmdb_season_candidate(res_obj)

        enriched: dict[str, Any] = dict(self.bridge._enrich_from_candidate(res_obj, matched_c))
        if str(enriched.get("matched_id") or "").strip() in ("", "Unknown", "NONE", "null", "None"):
            if matched_c is not None:
                mc_s = int(matched_c.get("season_number") or enriched.get("season_number") or 1)
                mc_e = int(matched_c.get("episode_number") or enriched.get("episode_number") or 1)
                enriched["matched_id"] = str(matched_c.get("id") or f"S{mc_s:02d}E{mc_e:02d}")
            elif enriched.get("season_number") is not None and enriched.get("episode_number") is not None:
                enriched["matched_id"] = f"S{int(enriched['season_number']):02d}E{int(enriched['episode_number']):02d}"
            else:
                enriched["matched_id"] = "Unknown"
        if isinstance(enriched.get("segments"), list):
            norm_segs = []
            for seg in enriched["segments"]:
                seg_d = seg.model_dump() if hasattr(seg, "model_dump") else (dict(seg) if isinstance(seg, dict) else {})
                if seg_d:
                    self.bridge._normalize_segment_timestamps_dict(seg_d)
                    s_cand = self.bridge._lookup_candidate_in_pool(
                        self.discovered_pool,
                        self.candidates,
                        str(seg_d.get("matched_id") or ""),
                        tmdb_id=enriched.get("tmdb_id"),
                        season_num=seg_d.get("season_number") or enriched.get("season_number"),
                        episode_num=seg_d.get("episode_number"),
                        title_hint=str(seg_d.get("title") or ""),
                    )
                    if s_cand:
                        if not seg_d.get("title"):
                            seg_d["title"] = s_cand.get("title") or s_cand.get("name", "")
                        if seg_d.get("season_number") is None:
                            seg_d["season_number"] = s_cand.get("season_number")
                        if seg_d.get("episode_number") is None:
                            seg_d["episode_number"] = s_cand.get("episode_number")
                    norm_segs.append(seg_d)
            enriched["segments"] = norm_segs
        enriched["tier_used"] = tier_no
        enriched["tier_label"] = tier_lbl
        enriched["tokens_used"] = self.cumulative_tokens
        return enriched

    def _backfill_tmdb_season_candidate(self, res_obj: dict[str, Any]) -> dict[str, Any] | None:
        """Lazily pulls an off-brief season from TMDB when AI identifies an unlisted season/episode."""
        try:
            t_id = res_obj.get("tmdb_id")
            s_title = str(res_obj.get("show_title") or "").strip()
            if not s_title and self.fname:
                m_show = re.match(r"^(.+?)\s+(?:SEASON|S\d+|DISC|D\d+)\b", self.fname, re.I)
                if m_show:
                    s_title = m_show.group(1).strip(" -_.")
            if not t_id and s_title and self.tmdb_client is not None and hasattr(self.tmdb_client, "search_tv"):
                tv_hits = self.tmdb_client.search_tv(s_title) or []
                if tv_hits:
                    t_id = tv_hits[0].get("id")
                    if not s_title:
                        s_title = str(tv_hits[0].get("name") or "")
            s_num = res_obj.get("season_number")
            if s_num is None and self.fname:
                m_sn = re.search(r"(?:season|s)\s*(\d{1,2})\b", self.fname, re.I)
                if m_sn:
                    s_num = int(m_sn.group(1))
            if (
                t_id is not None
                and s_num is not None
                and self.tmdb_client is not None
                and hasattr(self.tmdb_client, "get_tv_season")
            ):
                s_data = self.tmdb_client.get_tv_season(int(t_id), int(s_num)) or {}
                from redroom.core.pipeline import _expand_multi_story_episodes

                for ep in _expand_multi_story_episodes(s_data.get("episodes", []) or []):
                    ep_no = ep.get("episode_number")
                    if ep_no is None:
                        continue
                    cid = f"S{int(s_num):02d}E{int(ep_no):02d}"
                    new_c = {
                        "id": cid,
                        "title": ep.get("name", ""),
                        "name": ep.get("name", ""),
                        "show_title": s_title or str(res_obj.get("show_title") or ""),
                        "tmdb_id": int(t_id),
                        "season_number": int(s_num),
                        "episode_number": int(ep_no),
                        "expected_min": ep.get("runtime") or 0,
                        "runtime": ep.get("runtime") or 0,
                        "overview": ep.get("overview", ""),
                        "is_movie": False,
                    }
                    self.bridge._register_candidate_in_pool(self.discovered_pool, new_c)
                    if not any(str(xc.get("id")) == cid for xc in self.candidates):
                        self.candidates.append(new_c)
                res_mc: dict[str, Any] | None = self.bridge._lookup_candidate_in_pool(
                    self.discovered_pool,
                    self.candidates,
                    str(res_obj.get("matched_id", "")),
                    tmdb_id=t_id,
                    season_num=s_num,
                    episode_num=res_obj.get("episode_number"),
                    title_hint=str(res_obj.get("title") or ""),
                )
                return res_mc
        except Exception as exc:
            self.bridge.log(f"[AI Consult] Dynamic TMDB candidate lookup warning: {exc}")
        return None


def init_consult_state(
    bridge: Any,
    brief: dict[str, Any],
    *,
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
    escalation_mode: str | None,
    target_confidence: float | None,
    source_path: Path | None,
    tmdb_client: Any | None,
    warn_if_unauthenticated: bool,
    max_tier_override: int | None,
    min_tier: int,
) -> ConsultState:
    """Initializes runtime detection, pool registration, and ladder thresholds for `consult()`."""
    candidates = list(brief.get("candidates", []) or [])
    api_key = bridge._resolve_gemini_api_key()
    has_sdk_live = bridge._has_live_sdk_backend(api_key)
    has_cli_live = bool(bridge.antigravity_bin and bridge.antigravity_bin.exists())
    raw_mode = (
        str(escalation_mode or getattr(bridge.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
    )
    if max_tier_override is not None:
        max_tier = max(1, min(4, int(max_tier_override)))
    elif raw_mode in ("micro", "frugal", "tier1"):
        max_tier = 1
    elif raw_mode in ("tier4", "tiered4", "unleashed", "uncapped"):
        max_tier = 4
    elif raw_mode == "tiered" and bool(getattr(bridge.config, "enable_tier4_auto", False)):
        max_tier = 4
    else:
        max_tier = 3
    eff_min_tier = max(1, min(max_tier, int(min_tier or 1)))
    target_conf = float(
        target_confidence if target_confidence is not None else getattr(bridge.config, "confidence_threshold", 0.90)
    )

    if warn_if_unauthenticated and not has_sdk_live and not has_cli_live:
        bridge.log(
            "⚠️ [AI Engine] No Gemini API Key, Local OpenAI URL, or standalone 'agy' CLI configured — "
            "running 0-token local heuristics only. Configure an API key in Settings to unlock live Tier 2-4 "
            "multimodal vision OCR, web script research, and generative split reasoning."
        )

    discovered_pool: dict[str, dict[str, Any]] = {}
    for c in candidates:
        bridge._register_candidate_in_pool(discovered_pool, c)

    item_meta = brief.get("item", {}) or {}
    probed_rt = float(item_meta.get("probed_runtime_min") or 0.0)
    fname = str(item_meta.get("filename") or (source_path.name if source_path else ""))
    rt_status = bridge.discover_runtime_environment(
        bridge.config,
        cli_bin_override=bridge.antigravity_bin if bridge.antigravity_bin is not None else Path("__disabled__"),
    )
    backend_lbl = rt_status.get("status_label") or rt_status.get("active_backend") or "Offline Heuristics"
    bridge.log(
        f"🧠 [AI Consult] File='{fname or 'Unknown'}' | Probed={probed_rt:.1f}m | "
        f"Candidates={len(candidates)} | Ladder=Tier {eff_min_tier}->{max_tier} | "
        f"Target>={round(target_conf * 100)}% | Backend={backend_lbl}"
    )
    return ConsultState(
        bridge=bridge,
        brief=brief,
        candidates=candidates,
        item_meta=item_meta,
        fname=fname,
        probed_rt=probed_rt,
        api_key=api_key,
        has_sdk_live=has_sdk_live,
        has_cli_live=has_cli_live,
        max_tier=max_tier,
        eff_min_tier=eff_min_tier,
        tier_denom=f"{max_tier}",
        target_conf=target_conf,
        discovered_pool=discovered_pool,
        tmdb_client=tmdb_client,
        progress_callback=progress_callback,
        current_pct=current_pct,
    )


def is_redundant_play_all_b1(
    state: ConsultState,
    *,
    allow_compilation_split: bool,
    max_tier_override: int | None,
    source_path: Path | None,
) -> bool:
    """Returns True when an explicit B1/C1 compilation track already has individual episode siblings on disk."""
    exp_rts = [
        float(c.get("expected_min") or c.get("runtime") or 0.0)
        for c in state.candidates
        if (c.get("expected_min") or c.get("runtime"))
    ]
    avg_exp_rt = (sum(exp_rts) / len(exp_rts)) if exp_rts else 0.0
    if (
        allow_compilation_split
        or max_tier_override == 4
        or avg_exp_rt <= 0
        or state.probed_rt < 1.8 * avg_exp_rt
        or not re.search(r"[\s_-][BbCc]\d+\b", state.fname)
    ):
        return False
    if source_path and Path(source_path).exists():
        from redroom.core.pipeline import MediaPipeline

        est_b1_eps = max(2, round(state.probed_rt / max(1.0, avg_exp_rt)))
        return MediaPipeline.has_individual_disc_episode_siblings(Path(source_path), expected_episode_count=est_b1_eps)
    return True
