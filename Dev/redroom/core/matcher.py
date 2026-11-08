"""Multi-Signal Algorithmic Matcher with Progressive Dialogue Sampling.

Calibrated to the user's 90% confidence threshold. Progressively expands
the dialogue window (opening -> middle -> climax) until confidence >= 0.90
or all checks are exhausted.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple

try:
    from rapidfuzz import fuzz
except ImportError:
    import difflib

    class _FuzzFallback:
        @staticmethod
        def token_set_ratio(s1: str, s2: str) -> float:
            t1 = sorted(set(re.findall(r"\w+", str(s1).lower())))
            t2 = sorted(set(re.findall(r"\w+", str(s2).lower())))
            if not t1 or not t2:
                return 0.0
            inter = sorted(set(t1) & set(t2))
            inter_s = " ".join(inter)
            comb1 = " ".join(inter + [w for w in t1 if w not in inter])
            comb2 = " ".join(inter + [w for w in t2 if w not in inter])
            return max(
                difflib.SequenceMatcher(None, inter_s, comb1).ratio(),
                difflib.SequenceMatcher(None, inter_s, comb2).ratio(),
                difflib.SequenceMatcher(None, comb1, comb2).ratio(),
            ) * 100.0

    fuzz = _FuzzFallback()

from redroom.core.config import CONFIG, RedroomConfig, sanitize_filename
from redroom.core.prober import MediaProbeResult

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "with",
    "by", "about", "against", "between", "into", "through", "during", "before",
    "after", "above", "below", "from", "up", "down", "is", "are", "was", "were",
    "be", "been", "being", "have", "has", "had", "do", "does", "did", "can",
    "could", "should", "would", "may", "might", "must", "shall", "will", "this",
    "that", "these", "those", "he", "she", "it", "they", "them", "his", "her",
    "their", "him", "who", "whom", "whose", "which", "what", "where", "when",
    "why", "how", "all", "any", "both", "each", "few", "more", "most", "other",
    "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than",
    "too", "very", "s", "t", "just", "don", "now"
}


@dataclass
class ConfidenceFactor:
    name: str
    delta: float
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "delta": round(float(self.delta), 4),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ConfidenceFactor":
        return cls(
            name=str(data.get("name", "")),
            delta=float(data.get("delta", 0.0)),
            description=str(data.get("description", "")),
        )


@dataclass
class ConfidenceBreakdown:
    base_score: float = 0.0
    final_score: float = 0.0
    factors: List[ConfidenceFactor] = field(default_factory=list)
    verdict: str = "ESCALATE_TO_ROUNDTABLE"
    dialogue_score: float = 0.0
    dialogue_stage: str = "opening"
    keyword_hits: int = 0
    keyword_total: int = 0
    entity_hits: int = 0
    fuzzy_ratio: float = 0.0
    runtime_score: float = 0.0
    runtime_probed_s: float = 0.0
    runtime_expected_s: float = 0.0
    runtime_delta_s: float = 0.0

    @property
    def total_score(self) -> float:
        """Backwards-compatible alias for `final_score`."""
        return self.final_score

    @total_score.setter
    def total_score(self, value: float) -> None:
        self.final_score = float(value)
    sequence_score: float = 0.0
    name_score: float = 0.0
    consensus_boost: bool = False
    title_bonus: bool = False
    escalation_reasoning: str = ""

    def summary_str(self) -> str:
        """Concise 1-line evidence summary for GUI table and CLI report."""
        if self.escalation_reasoning:
            snippet = self.escalation_reasoning.strip()
            if len(snippet) > 42:
                snippet = snippet[:39] + "..."
            return f"AI: {snippet}"
        parts = []
        if self.name_score > 0:
            parts.append(f"Title: {int(round(self.name_score * 100))}%")
        if self.keyword_total > 0:
            if self.title_bonus and self.keyword_hits == 0:
                parts.append(f"Diag: {int(round(self.dialogue_score * 100))}% (Spoken Title, 0/{self.keyword_total} kw)")
            elif self.title_bonus:
                parts.append(f"Diag: {int(round(self.dialogue_score * 100))}% (Title Hit, {self.keyword_hits}/{self.keyword_total} hits)")
            else:
                parts.append(f"Diag: {int(round(self.dialogue_score * 100))}% ({self.keyword_hits}/{self.keyword_total} hits)")
        elif self.dialogue_score > 0:
            if self.title_bonus:
                parts.append(f"Diag: {int(round(self.dialogue_score * 100))}% (Spoken Title)")
            else:
                parts.append(f"Diag: {int(round(self.dialogue_score * 100))}%")
        if self.runtime_expected_s > 0:
            parts.append(f"Run: {int(round(self.runtime_score * 100))}% (Δ{int(round(self.runtime_delta_s))}s)")
        elif self.runtime_score > 0:
            parts.append(f"Run: {int(round(self.runtime_score * 100))}%")
        if self.sequence_score > 0:
            parts.append(f"Seq: {int(round(self.sequence_score * 100))}%")
        if self.consensus_boost:
            parts.append("+Consensus")
        if self.title_bonus:
            parts.append("+TitleHit")
        return " | ".join(parts) if parts else "Algorithmic match"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "base_score": round(float(self.base_score), 4),
            "final_score": round(float(self.final_score), 4),
            "factors": [f.to_dict() for f in self.factors],
            "verdict": self.verdict,
            "dialogue_score": round(float(self.dialogue_score), 4),
            "dialogue_stage": self.dialogue_stage,
            "keyword_hits": int(self.keyword_hits),
            "keyword_total": int(self.keyword_total),
            "entity_hits": int(self.entity_hits),
            "fuzzy_ratio": round(float(self.fuzzy_ratio), 4),
            "runtime_score": round(float(self.runtime_score), 4),
            "runtime_probed_s": round(float(self.runtime_probed_s), 2),
            "runtime_expected_s": round(float(self.runtime_expected_s), 2),
            "runtime_delta_s": round(float(self.runtime_delta_s), 2),
            "sequence_score": round(float(self.sequence_score), 4),
            "name_score": round(float(self.name_score), 4),
            "consensus_boost": bool(self.consensus_boost),
            "title_bonus": bool(self.title_bonus),
            "escalation_reasoning": self.escalation_reasoning,
            "summary": self.summary_str(),
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> Optional["ConfidenceBreakdown"]:
        if not data or not isinstance(data, dict):
            return None
        raw_factors = data.get("factors", [])
        factors = [ConfidenceFactor.from_dict(f) for f in raw_factors if isinstance(f, dict)]
        return cls(
            base_score=float(data.get("base_score", 0.0)),
            final_score=float(data.get("final_score", 0.0)),
            factors=factors,
            verdict=str(data.get("verdict", "ESCALATE_TO_ROUNDTABLE")),
            dialogue_score=float(data.get("dialogue_score", 0.0)),
            dialogue_stage=str(data.get("dialogue_stage", "opening")),
            keyword_hits=int(data.get("keyword_hits", 0)),
            keyword_total=int(data.get("keyword_total", 0)),
            entity_hits=int(data.get("entity_hits", 0)),
            fuzzy_ratio=float(data.get("fuzzy_ratio", 0.0)),
            runtime_score=float(data.get("runtime_score", 0.0)),
            runtime_probed_s=float(data.get("runtime_probed_s", 0.0)),
            runtime_expected_s=float(data.get("runtime_expected_s", 0.0)),
            runtime_delta_s=float(data.get("runtime_delta_s", 0.0)),
            sequence_score=float(data.get("sequence_score", 0.0)),
            name_score=float(data.get("name_score", 0.0)),
            consensus_boost=bool(data.get("consensus_boost", False)),
            title_bonus=bool(data.get("title_bonus", False)),
            escalation_reasoning=str(data.get("escalation_reasoning", "")),
        )


@dataclass
class MatchResult:
    matched: bool
    confidence: float
    is_verified: bool  # True if confidence >= threshold
    title: str
    year: int
    is_movie: bool
    season_num: Optional[int] = None
    episode_num: Optional[int] = None
    episode_title: Optional[str] = None
    edition_tag: Optional[str] = None
    source_type: str = "DVD"
    method: str = "Algorithmic (Local 0-Token)"
    requires_escalation: bool = False
    candidates_ranked: List[Dict[str, Any]] = field(default_factory=list)
    tmdb_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    confidence_breakdown: Optional[ConfidenceBreakdown] = None
    episode_end_num: Optional[int] = None
    part_num: Optional[int] = None
    extra_category: Optional[str] = None

    @property
    def breakdown(self) -> Optional[ConfidenceBreakdown]:
        return self.confidence_breakdown

    @breakdown.setter
    def breakdown(self, val: Optional[ConfidenceBreakdown]):
        self.confidence_breakdown = val

    @staticmethod
    def _normalize_extra_folder(category: Optional[str]) -> str:
        """Maps any extra/bonus category label to the unified 'Extras' directory name."""
        _ = category
        return "Extras"

    @property
    def edition_folder_name(self) -> str:
        """Returns the sanitized <Edition> subfolder name (e.g. 'BR', 'DVD', 'DVD Widescreen', 'Director's Cut')."""
        raw_ed = (self.edition_tag or "").strip()
        if raw_ed:
            cleaned = sanitize_filename(raw_ed)
            if cleaned:
                return cleaned
        raw_src = (self.source_type or "DVD").strip()
        return sanitize_filename(raw_src) or "DVD"

    @staticmethod
    def _strip_mid_stem_part_tokens(raw_text: Optional[str]) -> str:
        """Strips redundant mid-stem `(Part X)`, `- Part X`, `CDX`, `Disc X`, and `- ptX` tokens when `part_num >= 1`."""
        if not raw_text:
            return ""
        cleaned = str(raw_text)
        cleaned = re.sub(
            r"(?:\s*[-–—]\s*|\s+)"
            r"(?:\(\s*(?:part|pt|cd|disc|disk)\.?\s*\d+\s*\)|\[\s*(?:part|pt|cd|disk|disc)\.?\s*\d+\s*\]|(?:part|pt|cd|disc|disk)\.?\s*\d+)\s*$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r"\s*\(\s*(?:part|pt|cd|disc|disk)\.?\s*\d+\s*\)",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        return sanitize_filename(cleaned)

    @property
    def standard_stem(self) -> str:
        """Generates standard Plex-compliant filename stem (NoneType hardened & Windows path sanitized).
        When `part_num >= 1`, emits terminal ` ptX` immediately before `.ext` (after `{edition-<Ed>}`).
        """
        has_part = self.part_num is not None and int(self.part_num) >= 1
        raw_title = self._strip_mid_stem_part_tokens(self.title) if has_part else self.title
        safe_title = sanitize_filename(raw_title) or "Unknown"
        safe_edition = sanitize_filename(self.edition_tag)
        safe_source = sanitize_filename(self.source_type) or "DVD"
        edition_str = f" {{edition-{safe_edition}}}" if safe_edition else f" {{edition-{safe_source}}}"
        part_suffix = f" pt{int(self.part_num)}" if has_part else ""

        if self.extra_category:
            raw_ep = self._strip_mid_stem_part_tokens(self.episode_title) if has_part else self.episode_title
            extra_label = sanitize_filename(raw_ep) or safe_title
            return f"{extra_label} - {safe_source} (Original){edition_str}{part_suffix}"

        if self.is_movie:
            return f"{safe_title} ({self.year}) - {safe_source} (Original){edition_str}{part_suffix}"
        else:
            s_val = self.season_num or 0
            e_val = self.episode_num or 0
            s_str = f"S{s_val:04d}" if s_val >= 1900 else f"S{s_val:02d}"
            if self.episode_end_num is not None and int(self.episode_end_num) > e_val:
                e_str = f"E{e_val:02d}-E{int(self.episode_end_num):02d}"
            else:
                e_str = f"E{e_val:02d}"
            raw_ep = self._strip_mid_stem_part_tokens(self.episode_title) if has_part else self.episode_title
            safe_ep_title = sanitize_filename(raw_ep)
            ep_title_part = f" - {safe_ep_title}" if safe_ep_title else ""
            return f"{safe_title} ({self.year}) - {s_str}{e_str}{ep_title_part} - {safe_source} (Original){edition_str}{part_suffix}"

    @property
    def standard_folder_path(self) -> str:
        """Generates standard relative destination directory path (NoneType hardened & Windows path sanitized)."""
        has_part = self.part_num is not None and int(self.part_num) >= 1
        raw_title = self._strip_mid_stem_part_tokens(self.title) if has_part else self.title
        safe_title = sanitize_filename(raw_title) or "Unknown"
        if self.extra_category:
            cat_folder = self._normalize_extra_folder(self.extra_category)
            root_cat = "Movies" if self.is_movie else "TV Shows"
            return f"{root_cat}\\{safe_title} ({self.year})\\{cat_folder}"
        ed_folder = self.edition_folder_name
        if self.is_movie:
            return f"Movies\\{safe_title} ({self.year})\\{ed_folder}"
        else:
            s_val = self.season_num or 0
            e_val = self.episode_num or 0
            s_str = f"Season {s_val:04d}" if s_val >= 1900 else f"Season {s_val:02d}"
            s_code = f"S{s_val:04d}" if s_val >= 1900 else f"S{s_val:02d}"
            if self.episode_end_num is not None and int(self.episode_end_num) > e_val:
                e_code = f"E{e_val:02d}-E{int(self.episode_end_num):02d}"
            else:
                e_code = f"E{e_val:02d}"
            e_str = f"{safe_title} ({self.year}) - {s_code}{e_code}"
            return f"TV Shows\\{safe_title} ({self.year})\\{s_str}\\{e_str}\\{ed_folder}"


class ProgressiveMatcher:
    def __init__(self, config: Optional[RedroomConfig] = None):
        self.config = config or CONFIG

    @property
    def threshold(self) -> float:
        return self.config.confidence_threshold

    @threshold.setter
    def threshold(self, value: float):
        self.config.set_confidence_threshold(float(value), persist=False)

    def extract_keywords(self, text: str) -> set[str]:
        """Extracts significant keywords from text (lowercased, words >= 3 chars, no stopwords)."""
        words = re.findall(r"\b[A-Za-z0-9]{3,}\b", text.lower())
        return {w for w in words if w not in STOPWORDS}

    def score_runtime(self, probed_seconds: float, expected_minutes: float) -> float:
        """Scores runtime alignment."""
        if expected_minutes <= 0:
            return 0.5
        expected_seconds = expected_minutes * 60.0
        delta = abs(probed_seconds - expected_seconds)
        if delta <= 45.0:
            return 1.0
        elif delta <= 90.0:
            return 0.85
        elif delta <= 180.0:
            return 0.60
        elif delta <= 300.0:
            return 0.35
        return 0.10

    def score_dialogue_detailed(self, dialogue_text: str, synopsis: str, title: str) -> Dict[str, Any]:
        """Scores dialogue against synopsis and returns full attribution metrics."""
        if not dialogue_text or not synopsis:
            return {
                "score": 0.30,
                "keyword_hits": 0,
                "keyword_total": 0,
                "entity_hits": 0,
                "fuzzy_ratio": 0.0,
                "title_bonus": False,
            }

        d_lower = dialogue_text.lower()
        d_keywords = self.extract_keywords(dialogue_text)
        s_keywords = self.extract_keywords(synopsis)
        if not s_keywords:
            return {
                "score": 0.50,
                "keyword_hits": 0,
                "keyword_total": 0,
                "entity_hits": 0,
                "fuzzy_ratio": 0.0,
                "title_bonus": False,
            }

        hits = sum(1 for kw in s_keywords if kw in d_keywords)
        keyword_ratio = hits / len(s_keywords)

        raw_entities = re.findall(r"\b[A-Z][a-z]{2,}\b", synopsis)
        entities = {e.lower() for e in raw_entities if e.lower() not in STOPWORDS}
        entity_hits = sum(1 for e in entities if e in d_keywords) if entities else 0
        entity_score = (entity_hits / len(entities)) if entities else keyword_ratio

        fuzzy_ratio = fuzz.token_set_ratio(synopsis, dialogue_text) / 100.0
        score = (0.35 * fuzzy_ratio) + (0.35 * keyword_ratio) + (0.30 * entity_score)

        if entity_hits >= 2 or (entities and entity_hits == len(entities)):
            score = min(1.0, score + 0.25)

        clean_t = title.strip().lower() if title else ""
        title_bonus = False
        if len(clean_t) >= 4 and re.search(rf"\b{re.escape(clean_t)}\b", d_lower):
            score = min(1.0, score + 0.15)
            title_bonus = True

        return {
            "score": min(1.0, score),
            "keyword_hits": hits,
            "keyword_total": len(s_keywords),
            "entity_hits": entity_hits,
            "fuzzy_ratio": fuzzy_ratio,
            "title_bonus": title_bonus,
        }

    def score_dialogue(self, dialogue_text: str, synopsis: str, title: str) -> float:
        """Scores dialogue against synopsis using RapidFuzz, token-set keyword intersection, and entity hits."""
        return self.score_dialogue_detailed(dialogue_text, synopsis, title)["score"]

    @staticmethod
    def _normalize_phrase_for_title_match(text: str) -> str:
        """Collapses punctuation (ellipsis, colons, hyphens) to single spaces for verbatim title-card matching."""
        if not text:
            return ""
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s']", " ", text.lower())).strip()

    def match_episode(
        self,
        probe: MediaProbeResult,
        dialogue_samples: Dict[str, str],
        show_title: str,
        year: int,
        season_num: int,
        candidates: List[Dict[str, Any]],
        file_index: int = 1,
        probed_seconds: Optional[float] = None,
        inferred_ep_index: Optional[int] = None,
    ) -> MatchResult:
        """Progressively matches a TV episode against candidate season episodes."""
        ranked_candidates = []

        # Disc track / sequence score hint (guarding multi-disc rips where DISC 2-C1 != Episode 1)
        disc_num = None
        multi_disc_num = None
        m_multi_disc = re.search(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", probe.filename or "", re.IGNORECASE)
        if m_multi_disc:
            multi_disc_num = int(m_multi_disc.group(1))

        if inferred_ep_index is None and probe.disc_tag:
            tag_up = probe.disc_tag.upper()
            # Only treat raw C/t track number as direct 1-based episode index on Disc 1 (or single-disc)
            # and ignore D-prefixed bonus featurette tags
            if not tag_up.endswith(tuple()) or True:
                if not re.search(r"(?:^|-)D\d+$", tag_up) and (multi_disc_num is None or multi_disc_num == 1):
                    m = re.search(r"\d+", tag_up)
                    if m:
                        disc_num = int(m.group(0))

        effective_duration = probed_seconds if probed_seconds is not None else probe.duration_seconds

        # Progressive stages:
        # Stage 1: opening
        # Stage 2: opening + middle
        # Stage 3: all
        stages = [
            ("opening", dialogue_samples.get("opening", "")),
            ("opening + middle", f"{dialogue_samples.get('opening', '')} {dialogue_samples.get('middle', '')}".strip()),
            ("all windows", dialogue_samples.get("all", ""))
        ]

        best_result = None

        for stage_name, current_dialogue in stages:
            stage_rankings = []
            curr_d_lower = current_dialogue.lower()
            curr_d_norm = self._normalize_phrase_for_title_match(current_dialogue)

            # Precompute which candidate episode titles appear verbatim in this dialogue window
            verbatim_title_ep_nums: set[int] = set()
            if curr_d_norm:
                for cand_pre in candidates:
                    ep_n_pre = int(cand_pre.get("episode_number") or 0)
                    ep_t_norm = self._normalize_phrase_for_title_match(cand_pre.get("name") or cand_pre.get("title") or "")
                    if len(ep_t_norm) >= 5 and re.search(rf"\b{re.escape(ep_t_norm)}\b", curr_d_norm):
                        verbatim_title_ep_nums.add(ep_n_pre)

            for cand in candidates:
                ep_num = int(cand.get("episode_number") or 0)
                ep_title = cand.get("name") or cand.get("title") or ""
                synopsis = cand.get("overview") or ""
                runtime = cand.get("runtime", 0) or 0

                s_runtime = self.score_runtime(effective_duration, runtime)
                d_info = self.score_dialogue_detailed(current_dialogue, synopsis, ep_title)
                raw_dialogue_score = float(d_info["score"])
                s_dialogue = raw_dialogue_score

                # Unique verbatim episode title-card / spoken title boost (when uniquely 1 candidate title appears)
                ep_t_norm = self._normalize_phrase_for_title_match(ep_title)
                non_stop_title_words = [w for w in ep_t_norm.split() if len(w) >= 3 and w not in STOPWORDS]
                unique_title_hit = (ep_num in verbatim_title_ep_nums) and (len(verbatim_title_ep_nums) == 1)
                unique_title_boosted = False
                if unique_title_hit and s_runtime >= 0.75:
                    # When early-exiting in Stage 1 ("opening") or Stage 2 ("opening + middle") via spoken title,
                    # also evaluate full-window ("all") dialogue in memory so plot synopsis keyword hits are not
                    # truncated to 0/N by a 90s cold-open host intro.
                    full_dialogue_str = dialogue_samples.get("all", "") if isinstance(dialogue_samples, dict) else ""
                    if stage_name != "all windows" and full_dialogue_str and full_dialogue_str != current_dialogue:
                        all_d_info = self.score_dialogue_detailed(full_dialogue_str, synopsis, ep_title)
                        raw_dialogue_score = max(raw_dialogue_score, float(all_d_info["score"]))
                        s_dialogue = max(s_dialogue, raw_dialogue_score)
                        if all_d_info["keyword_hits"] > d_info["keyword_hits"]:
                            d_info["keyword_hits"] = all_d_info["keyword_hits"]
                            d_info["keyword_total"] = all_d_info["keyword_total"]
                        d_info["entity_hits"] = max(d_info["entity_hits"], all_d_info["entity_hits"])
                        d_info["fuzzy_ratio"] = max(d_info["fuzzy_ratio"], all_d_info["fuzzy_ratio"])
                        d_info["title_bonus"] = bool(d_info["title_bonus"] or all_d_info["title_bonus"])

                    if len(ep_t_norm) >= 8 or len(non_stop_title_words) >= 2:
                        s_dialogue = max(s_dialogue, 0.90)
                        unique_title_boosted = True
                    elif len(ep_t_norm) >= 5 and d_info["keyword_hits"] >= 3 and s_runtime >= 0.85:
                        s_dialogue = max(s_dialogue, 0.86)
                        unique_title_boosted = True

                # Sequence alignment
                seq_desc = f"File index #{file_index} vs Episode #{ep_num}"
                if inferred_ep_index is not None:
                    if inferred_ep_index < 0:
                        # Explicit compilation / bonus track (e.g. Play-All B1 or Bonus D2)
                        s_seq = 0.40
                        seq_desc = f"Play-All / Bonus track vs Episode #{ep_num}"
                    elif inferred_ep_index == ep_num:
                        s_seq = 1.0
                        seq_desc = f"Disc track index #{inferred_ep_index} vs Episode #{ep_num}"
                    else:
                        s_seq = 0.40
                        seq_desc = f"Disc track index #{inferred_ep_index} vs Episode #{ep_num}"
                elif disc_num is not None and disc_num == ep_num:
                    s_seq = 1.0
                    seq_desc = f"Disc track #{disc_num} vs Episode #{ep_num}"
                elif multi_disc_num is not None and multi_disc_num >= 2:
                    s_seq = 0.40
                    seq_desc = f"Multi-disc (Disc {multi_disc_num}) vs Episode #{ep_num}"
                elif file_index == ep_num:
                    s_seq = 0.85
                else:
                    s_seq = 0.40

                # Composite score
                base_composite = (0.50 * s_dialogue) + (0.30 * s_runtime) + (0.20 * s_seq)
                composite = base_composite
                
                # Consensus boost: when sequence, runtime, and synopsis dialogue all corroborate the same candidate
                consensus_boost = False
                if (
                    s_seq >= 0.85
                    and s_runtime >= 0.85
                    and s_dialogue >= 0.55
                    and (raw_dialogue_score >= 0.45 or d_info["keyword_hits"] >= 2)
                ):
                    composite = min(1.0, composite * 1.15)
                    consensus_boost = True
                
                # Check for multi-char phrase title match (guarded against empty or <5-char common words)
                clean_ep = ep_title.strip().lower()
                title_phrase_hit = (ep_num in verbatim_title_ep_nums) or (
                    len(clean_ep) >= 5 and bool(curr_d_lower) and bool(re.search(rf"\b{re.escape(clean_ep)}\b", curr_d_lower))
                )
                if title_phrase_hit:
                    composite = min(1.0, composite * 1.15)

                expected_s = float(runtime) * 60.0 if runtime > 0 else 0.0
                delta_s = abs(effective_duration - expected_s) if expected_s > 0 else 0.0

                diag_factor_desc = (
                    f"Verbatim spoken title card matched; {d_info['keyword_hits']}/{d_info['keyword_total']} synopsis keywords ({stage_name})"
                    if unique_title_boosted
                    else f"{d_info['keyword_hits']}/{d_info['keyword_total']} synopsis keywords ({stage_name})"
                )

                factors = [
                    ConfidenceFactor(
                        name="Dialogue Alignment",
                        delta=round(0.50 * s_dialogue, 4),
                        description=diag_factor_desc
                    ),
                    ConfidenceFactor(
                        name="Runtime Alignment",
                        delta=round(0.30 * s_runtime, 4),
                        description=f"Probed {int(effective_duration)}s vs expected {int(expected_s)}s (Δ{int(delta_s)}s)"
                    ),
                    ConfidenceFactor(
                        name="Sequence / Disc Index",
                        delta=round(0.20 * s_seq, 4),
                        description=seq_desc
                    ),
                ]
                if consensus_boost:
                    factors.append(ConfidenceFactor(
                        name="Multi-Signal Consensus Boost",
                        delta=round(composite - base_composite, 4),
                        description="Dialogue, runtime, and sequence all corroborate candidate (+15%)"
                    ))
                if unique_title_boosted or title_phrase_hit or d_info["title_bonus"]:
                    factors.append(ConfidenceFactor(
                        name="Episode Title Spoken",
                        delta=0.10,
                        description=f"Exact episode title '{ep_title}' matched in transcript"
                    ))

                verdict = "AUTO_MATCH" if composite >= self.threshold else "ESCALATE_TO_ROUNDTABLE"
                breakdown = ConfidenceBreakdown(
                    base_score=round(base_composite, 4),
                    final_score=round(composite, 4),
                    factors=factors,
                    verdict=verdict,
                    dialogue_score=s_dialogue,
                    dialogue_stage=stage_name,
                    keyword_hits=d_info["keyword_hits"],
                    keyword_total=d_info["keyword_total"],
                    entity_hits=d_info["entity_hits"],
                    fuzzy_ratio=d_info["fuzzy_ratio"],
                    runtime_score=s_runtime,
                    runtime_probed_s=effective_duration,
                    runtime_expected_s=expected_s,
                    runtime_delta_s=delta_s,
                    sequence_score=s_seq,
                    consensus_boost=consensus_boost,
                    title_bonus=bool(unique_title_boosted or title_phrase_hit or d_info["title_bonus"]),
                )

                c_tmdb_id = cand.get("tmdb_id") or cand.get("show_id") or cand.get("id")
                c_tvdb_id = cand.get("tvdb_id")
                c_show_title = cand.get("show_title") or show_title
                c_year = cand.get("year") or year
                raw_s_num = cand.get("season_number")
                c_season_num = int(raw_s_num) if raw_s_num is not None else int(season_num or 0)

                stage_rankings.append({
                    "id": cand.get("id") or f"S{c_season_num:02d}E{ep_num:02d}",
                    "episode_number": ep_num,
                    "title": ep_title,
                    "overview": synopsis,
                    "runtime": runtime,
                    "composite": composite,
                    "runtime_score": s_runtime,
                    "dialogue_score": s_dialogue,
                    "seq_score": s_seq,
                    "stage": stage_name,
                    "season_number": c_season_num,
                    "show_title": c_show_title,
                    "year": c_year,
                    "tmdb_id": c_tmdb_id,
                    "tvdb_id": c_tvdb_id,
                    "breakdown": breakdown.to_dict(),
                })

            stage_rankings.sort(key=lambda x: x["composite"], reverse=True)
            top = stage_rankings[0] if stage_rankings else None

            if top:
                if best_result is None or top["composite"] > best_result["composite"]:
                    best_result = top
                    ranked_candidates = stage_rankings
                # If we achieved >= threshold confidence, ensure full-window keyword hits are reflected before breaking
                if top["composite"] >= self.threshold:
                    full_dialogue_str = dialogue_samples.get("all", "") if isinstance(dialogue_samples, dict) else ""
                    if stage_name != "all windows" and full_dialogue_str and full_dialogue_str != current_dialogue:
                        all_d_info = self.score_dialogue_detailed(
                            full_dialogue_str,
                            top.get("overview") or "",
                            top.get("title") or "",
                        )
                        bd = top.get("breakdown")
                        if isinstance(bd, dict) and all_d_info["keyword_hits"] > int(bd.get("keyword_hits") or 0):
                            bd["keyword_hits"] = int(all_d_info["keyword_hits"])
                            bd["keyword_total"] = int(all_d_info["keyword_total"])
                            bd["entity_hits"] = max(int(bd.get("entity_hits") or 0), int(all_d_info["entity_hits"]))
                            bd["fuzzy_ratio"] = round(max(float(bd.get("fuzzy_ratio") or 0.0), float(all_d_info["fuzzy_ratio"])), 4)
                            for f_item in bd.get("factors") or []:
                                if isinstance(f_item, dict) and f_item.get("name") == "Dialogue Alignment":
                                    if "Verbatim spoken title card matched" in str(f_item.get("description") or ""):
                                        f_item["description"] = f"Verbatim spoken title card matched; {bd['keyword_hits']}/{bd['keyword_total']} synopsis keywords ({stage_name})"
                                    else:
                                        f_item["description"] = f"{bd['keyword_hits']}/{bd['keyword_total']} synopsis keywords ({stage_name})"
                            rebuilt = ConfidenceBreakdown.from_dict(bd)
                            if rebuilt:
                                bd["summary"] = rebuilt.summary_str()
                    break

        if not best_result:
            return MatchResult(
                matched=False,
                confidence=0.0,
                is_verified=False,
                title=show_title,
                year=year,
                is_movie=False,
                season_num=season_num,
                source_type=probe.source_hint,
                requires_escalation=True,
                tmdb_id=candidates[0].get("tmdb_id") if candidates else None,
                tvdb_id=candidates[0].get("tvdb_id") if candidates else None,
                confidence_breakdown=ConfidenceBreakdown(verdict="MANUAL_REVIEW"),
            )

        confidence = round(best_result["composite"], 3)
        is_verified = confidence >= self.threshold
        best_breakdown = ConfidenceBreakdown.from_dict(best_result.get("breakdown"))
        if best_breakdown:
            best_breakdown.verdict = "AUTO_MATCH" if is_verified else "ESCALATE_TO_ROUNDTABLE"

        res_obj = MatchResult(
            matched=True,
            confidence=confidence,
            is_verified=is_verified,
            title=best_result.get("show_title", show_title),
            year=best_result.get("year", year),
            is_movie=False,
            season_num=best_result.get("season_number", season_num),
            episode_num=best_result["episode_number"],
            episode_title=best_result["title"],
            edition_tag=probe.edition_tag,
            source_type=probe.source_hint,
            method=f"Progressive Dialogue ({best_result.get('stage', 'multi-window')}) + Runtime + Sequence",
            requires_escalation=not is_verified,
            candidates_ranked=ranked_candidates[:30],
            tmdb_id=best_result.get("tmdb_id"),
            tvdb_id=best_result.get("tvdb_id"),
            confidence_breakdown=best_breakdown,
        )
        try:
            from redroom.core.tvdb_alignment import hydrate_episode_match_result

            ordering_src = str(getattr(self.config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
            hydrate_episode_match_result(res_obj, candidates, ordering_source=ordering_src)
        except Exception:
            pass
        return res_obj

    def match_movie(
        self,
        probe: MediaProbeResult,
        dialogue_samples: Dict[str, str],
        candidate_movies: List[Dict[str, Any]],
        clean_title_hint: Optional[str] = None
    ) -> MatchResult:
        """Matches a movie against candidate movie releases."""
        if not candidate_movies:
            return MatchResult(
                matched=False,
                confidence=0.0,
                is_verified=False,
                title=probe.filename,
                year=0,
                is_movie=True,
                source_type=probe.source_hint,
                requires_escalation=True,
                confidence_breakdown=ConfidenceBreakdown(verdict="MANUAL_REVIEW"),
            )

        ranked = []
        dialogue_text = dialogue_samples.get("all", "") or dialogue_samples.get("opening", "")

        for cand in candidate_movies:
            title = cand.get("title", "")
            release_date = cand.get("release_date", "")
            year = int(release_date.split("-")[0]) if "-" in release_date else 0
            overview = cand.get("overview", "")
            runtime = cand.get("runtime", 0) or 0
            tmdb_id = cand.get("id") or cand.get("tmdb_id")
            tvdb_id = cand.get("tvdb_id")

            s_runtime = self.score_runtime(probe.duration_seconds, runtime)
            d_info = self.score_dialogue_detailed(dialogue_text, overview, title)
            s_dialogue = d_info["score"]
            
            # Filename and folder-hint fuzzy match
            clean_filename = re.sub(r"[\._\-]", " ", probe.filename)
            s_name = fuzz.token_set_ratio(title, clean_filename) / 100.0
            if clean_title_hint:
                s_hint = fuzz.token_set_ratio(title, clean_title_hint) / 100.0
                s_name = max(s_name, s_hint)

            composite = (0.45 * s_name) + (0.35 * s_dialogue) + (0.20 * s_runtime)
            expected_s = float(runtime) * 60.0 if runtime > 0 else 0.0
            delta_s = abs(probe.duration_seconds - expected_s) if expected_s > 0 else 0.0

            factors = [
                ConfidenceFactor(
                    name="Title & Hint Match",
                    delta=round(0.45 * s_name, 4),
                    description=f"Filename/folder similarity to '{title}' ({int(round(s_name * 100))}%)"
                ),
                ConfidenceFactor(
                    name="Dialogue Alignment",
                    delta=round(0.35 * s_dialogue, 4),
                    description=f"{d_info['keyword_hits']}/{d_info['keyword_total']} synopsis keywords"
                ),
                ConfidenceFactor(
                    name="Runtime Alignment",
                    delta=round(0.20 * s_runtime, 4),
                    description=f"Probed {int(probe.duration_seconds)}s vs expected {int(expected_s)}s (Δ{int(delta_s)}s)"
                ),
            ]
            breakdown = ConfidenceBreakdown(
                base_score=round(composite, 4),
                final_score=round(composite, 4),
                factors=factors,
                verdict="AUTO_MATCH" if composite >= self.threshold else "ESCALATE_TO_ROUNDTABLE",
                dialogue_score=s_dialogue,
                dialogue_stage="all" if dialogue_samples.get("all") else "opening",
                keyword_hits=d_info["keyword_hits"],
                keyword_total=d_info["keyword_total"],
                entity_hits=d_info["entity_hits"],
                fuzzy_ratio=d_info["fuzzy_ratio"],
                runtime_score=s_runtime,
                runtime_probed_s=probe.duration_seconds,
                runtime_expected_s=expected_s,
                runtime_delta_s=delta_s,
                name_score=s_name,
                title_bonus=d_info["title_bonus"],
            )

            ranked.append({
                "id": str(tmdb_id) if tmdb_id else title,
                "title": title,
                "year": year,
                "runtime": runtime,
                "composite": composite,
                "overview": overview,
                "tmdb_id": tmdb_id,
                "tvdb_id": tvdb_id,
                "breakdown": breakdown.to_dict(),
            })

        ranked.sort(key=lambda x: x["composite"], reverse=True)
        top = ranked[0]
        confidence = round(top["composite"], 3)
        is_verified = confidence >= self.threshold
        top_breakdown = ConfidenceBreakdown.from_dict(top.get("breakdown"))
        if top_breakdown:
            top_breakdown.verdict = "AUTO_MATCH" if is_verified else "ESCALATE_TO_ROUNDTABLE"

        return MatchResult(
            matched=True,
            confidence=confidence,
            is_verified=is_verified,
            title=top["title"],
            year=top["year"],
            is_movie=True,
            edition_tag=probe.edition_tag,
            source_type=probe.source_hint,
            method="Progressive Multi-Signal Matcher (Local 0-Token)",
            requires_escalation=not is_verified,
            candidates_ranked=ranked[:8],
            tmdb_id=top.get("tmdb_id"),
            tvdb_id=top.get("tvdb_id"),
            confidence_breakdown=top_breakdown,
        )

    @staticmethod
    def is_generic_rip_name(filename: str, clean_title: Optional[str] = None) -> bool:
        """Returns True if the filename/title is a generic disc rip name (e.g., title_t00, track1, video_ts)."""
        stem = Path(filename).stem.strip()
        generic_stem_re = re.compile(
            r"^(?:title[_\s-]*t?\d+|track[_\s-]*\d+|disc[_\s-]*\d+(?:[_\s-]*[bc]\d+)?(?:[_\s-]*t\d+)?|"
            r"video_ts|bdmv|stream[_\s-]*\d+|main[_\s-]*movie|t\d{2})$",
            re.IGNORECASE,
        )
        if generic_stem_re.match(stem):
            if not clean_title or generic_stem_re.match(clean_title.strip()):
                return True
        if clean_title is not None and len(clean_title.strip()) < 2:
            return True
        return False

    @staticmethod
    def extract_explicit_episode_number(filename: str, season_num: Optional[int] = None) -> Optional[int]:
        """Extracts an explicit episode number from a filename (e.g. S07E01, 7x01, Episode 01, E01).
        
        Intentionally ignores raw disc/MakeMKV track tags like C1, B2, or _t00.
        """
        stem = Path(filename).stem
        # 1. S07E01 or s7e12
        m_se = re.search(r"\bS(\d{1,2})\s*E(\d{1,3})\b", stem, re.IGNORECASE)
        if m_se:
            s_found = int(m_se.group(1))
            e_found = int(m_se.group(2))
            if season_num is None or s_found == season_num:
                return e_found
        # 2. 7x01
        m_x = re.search(r"\b(\d{1,2})x(\d{1,3})\b", stem, re.IGNORECASE)
        if m_x:
            s_found = int(m_x.group(1))
            e_found = int(m_x.group(2))
            if season_num is None or s_found == season_num:
                return e_found
        # 3. Episode 01 / Ep 01 / Ep.01
        m_ep = re.search(r"\b(?:Episode|Ep\.?)\s*(\d{1,3})\b", stem, re.IGNORECASE)
        if m_ep:
            return int(m_ep.group(1))
        # 4. Standalone - E01 (not preceded by DISC/BR/DVD)
        m_e = re.search(r"(?:^|[\s_-])E(\d{2,3})\b", stem, re.IGNORECASE)
        if m_e:
            return int(m_e.group(1))
        return None

    def is_vague_runtime_match(
        self,
        probed_seconds: float,
        expected_minutes: float,
        is_movie: bool = True
    ) -> tuple[bool, float, float]:
        """Checks whether probed_seconds vaguely matches expected_minutes.

        Movies: within ±15% (configurable via movie_runtime_tolerance_pct) or ±12 minutes (720s).
        TV Episodes: within ±20% (configurable via tv_runtime_tolerance_pct) or ±5 minutes (300s).
        Returns (is_match, runtime_score, delta_seconds).
        """
        if probed_seconds <= 0 or expected_minutes <= 0:
            return (False, 0.0, 0.0)
        expected_s = float(expected_minutes) * 60.0
        delta_s = abs(probed_seconds - expected_s)
        if is_movie:
            tol_pct = getattr(self.config, "movie_runtime_tolerance_pct", 0.15)
            max_delta_s = max(720.0, expected_s * tol_pct)
        else:
            tol_pct = getattr(self.config, "tv_runtime_tolerance_pct", 0.20)
            max_delta_s = max(300.0, expected_s * tol_pct)

        if delta_s > max_delta_s:
            return (False, 0.10, delta_s)

        # Compute smooth score between 0.85 and 1.0 within vague tolerance window
        ratio = 1.0 - (delta_s / max(1.0, max_delta_s)) * 0.15
        return (True, round(max(0.85, min(1.0, ratio)), 4), delta_s)

    def try_fast_match_movie(
        self,
        probe: MediaProbeResult,
        candidate_movies: List[Dict[str, Any]],
        clean_title_hint: str,
        inferred_year: Optional[int] = None
    ) -> Optional[MatchResult]:
        """Fast-Path movie matcher using clean Title (+ optional Year) and vague Runtime alignment.

        Skips pre-match subtitle demuxing/OCR when a properly named movie rip's runtime vaguely matches TMDB.
        """
        if not candidate_movies or self.is_generic_rip_name(probe.filename, clean_title_hint):
            return None

        best_cand = None
        best_composite = 0.0
        best_breakdown = None
        ranked = []

        norm_hint = re.sub(r"[^a-z0-9]+", " ", clean_title_hint.lower()).strip()

        for cand in candidate_movies:
            title = cand.get("title", "")
            release_date = cand.get("release_date", "")
            c_year = int(release_date.split("-")[0]) if "-" in release_date else int(cand.get("year") or 0)
            runtime = float(cand.get("runtime") or 0)
            overview = cand.get("overview", "")
            tmdb_id = cand.get("id") or cand.get("tmdb_id")
            tvdb_id = cand.get("tvdb_id")

            norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
            s_ratio = fuzz.ratio(norm_hint, norm_title) / 100.0
            s_token = fuzz.token_sort_ratio(norm_hint, norm_title) / 100.0
            s_name = max(s_ratio, s_token)

            if s_name < 0.88:
                continue

            if inferred_year and c_year and abs(inferred_year - c_year) > 1:
                continue

            rt_ok, s_runtime, delta_s = self.is_vague_runtime_match(
                probe.duration_seconds, runtime, is_movie=True
            )
            if not rt_ok:
                continue

            year_bonus = 0.05 if (inferred_year and c_year and abs(inferred_year - c_year) <= 1) else 0.0
            composite = min(1.0, round((0.60 * s_name) + (0.35 * s_runtime) + year_bonus, 4))
            expected_s = runtime * 60.0

            factors = [
                ConfidenceFactor(
                    name="Fast-Path Title Match",
                    delta=round(0.60 * s_name + year_bonus, 4),
                    description=f"Properly named '{clean_title_hint}' matched '{title}' ({c_year}) ({int(round(s_name * 100))}%)"
                ),
                ConfidenceFactor(
                    name="Vague Runtime Alignment",
                    delta=round(0.35 * s_runtime, 4),
                    description=f"Probed {int(probe.duration_seconds // 60)}m ({int(probe.duration_seconds)}s) vs expected {int(runtime)}m (Δ{int(delta_s)}s)"
                ),
            ]
            breakdown = ConfidenceBreakdown(
                base_score=composite,
                final_score=composite,
                factors=factors,
                verdict="AUTO_MATCH",
                dialogue_score=0.0,
                dialogue_stage="fast-path (skipped)",
                runtime_score=s_runtime,
                runtime_probed_s=probe.duration_seconds,
                runtime_expected_s=expected_s,
                runtime_delta_s=delta_s,
                name_score=s_name,
            )
            entry = {
                "id": str(tmdb_id) if tmdb_id else title,
                "title": title,
                "year": c_year,
                "runtime": runtime,
                "composite": composite,
                "overview": overview,
                "tmdb_id": tmdb_id,
                "tvdb_id": tvdb_id,
                "breakdown": breakdown.to_dict(),
            }
            ranked.append(entry)
            if composite > best_composite:
                best_composite = composite
                best_cand = entry
                best_breakdown = breakdown

        if not best_cand or best_composite < max(0.85, self.threshold):
            return None

        ranked.sort(key=lambda x: x["composite"], reverse=True)
        return MatchResult(
            matched=True,
            confidence=round(best_composite, 3),
            is_verified=True,
            title=best_cand["title"],
            year=best_cand["year"],
            is_movie=True,
            edition_tag=probe.edition_tag,
            source_type=probe.source_hint,
            method="Fast-Path (Name + Runtime Match)",
            requires_escalation=False,
            candidates_ranked=ranked[:8],
            tmdb_id=best_cand.get("tmdb_id"),
            tvdb_id=best_cand.get("tvdb_id"),
            confidence_breakdown=best_breakdown,
        )

    def try_fast_match_episode(
        self,
        probe: MediaProbeResult,
        show_title: str,
        year: int,
        season_num: int,
        candidates: List[Dict[str, Any]],
        probed_seconds: Optional[float] = None
    ) -> Optional[MatchResult]:
        """Fast-Path TV episode matcher when the filename explicitly specifies SxxExx or the episode title
        and the container runtime vaguely matches the TMDB episode runtime.
        """
        if not candidates:
            return None

        effective_duration = probed_seconds if probed_seconds is not None else probe.duration_seconds
        explicit_ep = self.extract_explicit_episode_number(probe.filename, season_num=season_num)
        stem_lower = re.sub(r"[\._\-]+", " ", Path(probe.filename).stem).lower()

        matched_cand = None
        match_reason = ""

        if explicit_ep is not None:
            for cand in candidates:
                if int(cand.get("episode_number") or 0) == explicit_ep:
                    matched_cand = cand
                    match_reason = f"Explicit S{season_num:02d}E{explicit_ep:02d} tag in filename"
                    break
        else:
            # Check if an unambiguous episode title (>= 5 chars) appears directly in the filename
            for cand in candidates:
                ep_title = (cand.get("name") or cand.get("title") or "").strip()
                clean_ep = re.sub(r"[\._\-]+", " ", ep_title).lower().strip()
                if len(clean_ep) >= 5 and re.search(rf"\b{re.escape(clean_ep)}\b", stem_lower):
                    matched_cand = cand
                    ep_num = int(cand.get("episode_number") or 0)
                    match_reason = f"Episode title '{ep_title}' (S{season_num:02d}E{ep_num:02d}) in filename"
                    break

        if not matched_cand:
            return None

        runtime = float(matched_cand.get("runtime") or 0)
        rt_ok, s_runtime, delta_s = self.is_vague_runtime_match(
            effective_duration, runtime, is_movie=False
        )
        if not rt_ok:
            return None

        ep_num = int(matched_cand.get("episode_number") or 0)
        ep_title = matched_cand.get("name") or matched_cand.get("title") or ""
        c_show_title = matched_cand.get("show_title") or show_title
        c_year = int(matched_cand.get("year") or year or 0)
        raw_s_num = matched_cand.get("season_number")
        c_season_num = int(raw_s_num) if raw_s_num is not None else int(season_num or 0)
        c_tmdb_id = matched_cand.get("tmdb_id") or matched_cand.get("show_id") or matched_cand.get("id")
        c_tvdb_id = matched_cand.get("tvdb_id")

        composite = min(1.0, round(0.60 + (0.35 * s_runtime), 4))
        if composite < max(0.85, self.threshold):
            composite = max(0.92, self.threshold)

        expected_s = runtime * 60.0
        factors = [
            ConfidenceFactor(
                name="Fast-Path Episode Identifier",
                delta=0.60,
                description=match_reason
            ),
            ConfidenceFactor(
                name="Vague Runtime Alignment",
                delta=round(0.35 * s_runtime, 4),
                description=f"Probed {int(effective_duration // 60)}m ({int(effective_duration)}s) vs expected {int(runtime)}m (Δ{int(delta_s)}s)"
            ),
        ]
        breakdown = ConfidenceBreakdown(
            base_score=composite,
            final_score=composite,
            factors=factors,
            verdict="AUTO_MATCH",
            dialogue_score=0.0,
            dialogue_stage="fast-path (skipped)",
            runtime_score=s_runtime,
            runtime_probed_s=effective_duration,
            runtime_expected_s=expected_s,
            runtime_delta_s=delta_s,
            sequence_score=1.0,
        )
        cand_entry = {
            "id": f"S{c_season_num:02d}E{ep_num:02d}",
            "episode_number": ep_num,
            "title": ep_title,
            "overview": matched_cand.get("overview", ""),
            "runtime": runtime,
            "composite": composite,
            "runtime_score": s_runtime,
            "dialogue_score": 0.0,
            "seq_score": 1.0,
            "stage": "fast-path",
            "season_number": c_season_num,
            "show_title": c_show_title,
            "year": c_year,
            "tmdb_id": c_tmdb_id,
            "tvdb_id": c_tvdb_id,
            "breakdown": breakdown.to_dict(),
        }
        return MatchResult(
            matched=True,
            confidence=round(composite, 3),
            is_verified=True,
            title=c_show_title,
            year=c_year,
            is_movie=False,
            season_num=c_season_num,
            episode_num=ep_num,
            episode_title=ep_title,
            edition_tag=probe.edition_tag,
            source_type=probe.source_hint,
            method="Fast-Path (Explicit Episode + Runtime Match)",
            requires_escalation=False,
            candidates_ranked=[cand_entry],
            tmdb_id=c_tmdb_id,
            tvdb_id=c_tvdb_id,
            confidence_breakdown=breakdown,
        )
