# @module: redroom.features.matching.scoring
# @purpose: Stopwords, text normalization, runtime alignment, and dialogue-to-synopsis scoring.
# @depends-on: difflib, pathlib, re, typing, rapidfuzz, redroom.core.config
# @exports: STOPWORDS, fuzz, extract_keywords, score_runtime, score_dialogue_detailed, score_dialogue
"""Stopword filtering, text normalization, runtime alignment, and dialogue scoring primitives."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig

_WORD_RE = re.compile(r"\w+")


class _FuzzFallback:
    """Pure-stdlib RapidFuzz fallback used when `rapidfuzz` is unavailable."""

    @staticmethod
    def token_set_ratio(s1: str, s2: str) -> float:
        t1 = sorted(set(_WORD_RE.findall(str(s1).lower())))
        t2 = sorted(set(_WORD_RE.findall(str(s2).lower())))
        if not t1 or not t2:
            return 0.0
        inter_set = set(t1) & set(t2)
        inter = sorted(inter_set)
        inter_s = " ".join(inter)
        comb1 = " ".join(inter + [w for w in t1 if w not in inter_set])
        comb2 = " ".join(inter + [w for w in t2 if w not in inter_set])
        return (
            max(
                difflib.SequenceMatcher(None, inter_s, comb1).ratio(),
                difflib.SequenceMatcher(None, inter_s, comb2).ratio(),
                difflib.SequenceMatcher(None, comb1, comb2).ratio(),
            )
            * 100.0
        )

    @staticmethod
    def ratio(s1: str, s2: str) -> float:
        return difflib.SequenceMatcher(None, str(s1), str(s2)).ratio() * 100.0

    @staticmethod
    def token_sort_ratio(s1: str, s2: str) -> float:
        t1 = " ".join(sorted(_WORD_RE.findall(str(s1).lower())))
        t2 = " ".join(sorted(_WORD_RE.findall(str(s2).lower())))
        if not t1 or not t2:
            return 0.0
        return difflib.SequenceMatcher(None, t1, t2).ratio() * 100.0


fuzz: Any
try:
    from rapidfuzz import fuzz as _rapidfuzz_fuzz

    fuzz = _rapidfuzz_fuzz
except ImportError:
    fuzz = _FuzzFallback()

STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "but",
    "in",
    "on",
    "at",
    "to",
    "for",
    "with",
    "by",
    "about",
    "against",
    "between",
    "into",
    "through",
    "during",
    "before",
    "after",
    "above",
    "below",
    "from",
    "up",
    "down",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "have",
    "has",
    "had",
    "do",
    "does",
    "did",
    "can",
    "could",
    "should",
    "would",
    "may",
    "might",
    "must",
    "shall",
    "will",
    "this",
    "that",
    "these",
    "those",
    "he",
    "she",
    "it",
    "they",
    "them",
    "his",
    "her",
    "their",
    "him",
    "who",
    "whom",
    "whose",
    "which",
    "what",
    "where",
    "when",
    "why",
    "how",
    "all",
    "any",
    "both",
    "each",
    "few",
    "more",
    "most",
    "other",
    "some",
    "such",
    "no",
    "nor",
    "not",
    "only",
    "own",
    "same",
    "so",
    "than",
    "too",
    "very",
    "s",
    "t",
    "just",
    "don",
    "now",
}

_GENERIC_RIP_STEM_RE = re.compile(
    r"^(?:title[_\s-]*t?\d+|track[_\s-]*\d+|disc[_\s-]*\d+(?:[_\s-]*[bc]\d+)?(?:[_\s-]*t\d+)?|"
    r"video_ts|bdmv|stream[_\s-]*\d+|main[_\s-]*movie|t\d{2})$",
    re.IGNORECASE,
)
_EXPLICIT_SEASON_EP_RE = re.compile(r"\bS(\d{1,2})\s*E(\d{1,3})\b", re.IGNORECASE)
_EXPLICIT_X_EP_RE = re.compile(r"\b(\d{1,2})x(\d{1,3})\b", re.IGNORECASE)
_EXPLICIT_WORD_EP_RE = re.compile(r"\b(?:Episode|Ep\.?)\s*(\d{1,3})\b", re.IGNORECASE)
_EXPLICIT_STANDALONE_E_RE = re.compile(r"(?:^|[\s_-])E(\d{2,3})\b", re.IGNORECASE)
_COLLAPSE_WS_RE = re.compile(r"\s+")
_TITLE_PUNCT_RE = re.compile(r"[^a-z0-9\s']")
_ALNUM_SEP_RE = re.compile(r"[^a-z0-9]+")
_STEM_SEP_RE = re.compile(r"[\._\-]+")
_KEYWORD_RE = re.compile(r"\b[a-z0-9]{3,}\b")
_ENTITY_RE = re.compile(r"\b[A-Z][a-z]{2,}\b")


def normalize_phrase_for_title_match(text: str) -> str:
    """Collapses punctuation (ellipsis, colons, hyphens) to single spaces for verbatim title-card matching."""
    if not text:
        return ""
    return _COLLAPSE_WS_RE.sub(" ", _TITLE_PUNCT_RE.sub(" ", text.lower())).strip()


def normalize_alnum_phrase(text: str) -> str:
    """Normalizes text to lowercase alphanumeric tokens separated by single spaces."""
    if not text:
        return ""
    return _ALNUM_SEP_RE.sub(" ", text.lower()).strip()


def normalize_stem_words(text: str) -> str:
    """Replaces filename separators (`.`, `_`, `-`) with spaces and lowercases."""
    if not text:
        return ""
    return _STEM_SEP_RE.sub(" ", text).lower().strip()


def extract_keywords(text: str) -> set[str]:
    """Extracts significant keywords from text (lowercased, words >= 3 chars, no stopwords)."""
    return set(_KEYWORD_RE.findall(text.lower())) - STOPWORDS


def score_runtime(probed_seconds: float, expected_minutes: float) -> float:
    """Scores runtime alignment."""
    if expected_minutes <= 0:
        return 0.5
    expected_seconds = expected_minutes * 60.0
    delta = abs(probed_seconds - expected_seconds)
    if delta <= 45.0:
        return 1.0
    if delta <= 90.0:
        return 0.85
    if delta <= 180.0:
        return 0.60
    if delta <= 300.0:
        return 0.35
    return 0.10


def is_vague_runtime_match(
    config: RedroomConfig, probed_seconds: float, expected_minutes: float, is_movie: bool = True
) -> tuple[bool, float, float]:
    """Checks whether probed_seconds vaguely matches expected_minutes.

    Movies: within +/-15% (configurable via movie_runtime_tolerance_pct) or +/-12 minutes (720s).
    TV Episodes: within +/-20% (configurable via tv_runtime_tolerance_pct) or +/-5 minutes (300s).
    Returns (is_match, runtime_score, delta_seconds).
    """
    if probed_seconds <= 0 or expected_minutes <= 0:
        return (False, 0.0, 0.0)
    expected_s = float(expected_minutes) * 60.0
    delta_s = abs(probed_seconds - expected_s)
    if is_movie:
        tol_pct = float(getattr(config, "movie_runtime_tolerance_pct", 0.15))
        max_delta_s = max(720.0, expected_s * tol_pct)
    else:
        tol_pct = float(getattr(config, "tv_runtime_tolerance_pct", 0.20))
        max_delta_s = max(300.0, expected_s * tol_pct)

    if delta_s > max_delta_s:
        return (False, 0.10, delta_s)

    ratio = 1.0 - (delta_s / max(1.0, max_delta_s)) * 0.15
    return (True, round(max(0.85, min(1.0, ratio)), 4), delta_s)


def score_dialogue_detailed(dialogue_text: str, synopsis: str, title: str) -> dict[str, Any]:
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

    d_keywords = extract_keywords(dialogue_text)
    s_keywords = extract_keywords(synopsis)
    if not s_keywords:
        return {
            "score": 0.50,
            "keyword_hits": 0,
            "keyword_total": 0,
            "entity_hits": 0,
            "fuzzy_ratio": 0.0,
            "title_bonus": False,
        }

    hits = len(s_keywords & d_keywords)
    keyword_ratio = hits / len(s_keywords)

    entities = {e.lower() for e in _ENTITY_RE.findall(synopsis)} - STOPWORDS
    entity_hits = len(entities & d_keywords) if entities else 0
    entity_score = (entity_hits / len(entities)) if entities else keyword_ratio

    fuzzy_ratio = float(fuzz.token_set_ratio(synopsis, dialogue_text)) / 100.0
    score = (0.35 * fuzzy_ratio) + (0.35 * keyword_ratio) + (0.30 * entity_score)

    if entity_hits >= 2 or (entities and entity_hits == len(entities)):
        score = min(1.0, score + 0.25)

    clean_t = title.strip().lower() if title else ""
    title_bonus = False
    if len(clean_t) >= 4 and re.search(rf"\b{re.escape(clean_t)}\b", dialogue_text.lower()):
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


def score_dialogue(dialogue_text: str, synopsis: str, title: str) -> float:
    """Scores dialogue against synopsis using RapidFuzz, token-set keyword intersection, and entity hits."""
    return float(score_dialogue_detailed(dialogue_text, synopsis, title)["score"])


def is_generic_rip_name(filename: str, clean_title: str | None = None) -> bool:
    """Returns True if the filename/title is a generic disc rip name (e.g., title_t00, track1, video_ts)."""
    stem = Path(filename).stem.strip()
    if _GENERIC_RIP_STEM_RE.match(stem):
        if not clean_title or _GENERIC_RIP_STEM_RE.match(clean_title.strip()):
            return True
    return clean_title is not None and len(clean_title.strip()) < 2


def extract_explicit_episode_number(filename: str, season_num: int | None = None) -> int | None:
    """Extracts an explicit episode number from a filename (e.g. S07E01, 7x01, Episode 01, E01).

    Intentionally ignores raw disc/MakeMKV track tags like C1, B2, or _t00.
    """
    stem = Path(filename).stem
    for pattern in (_EXPLICIT_SEASON_EP_RE, _EXPLICIT_X_EP_RE):
        match = pattern.search(stem)
        if match:
            s_found, e_found = int(match.group(1)), int(match.group(2))
            if season_num is None or s_found == season_num:
                return e_found

    for pattern in (_EXPLICIT_WORD_EP_RE, _EXPLICIT_STANDALONE_E_RE):
        match = pattern.search(stem)
        if match:
            return int(match.group(1))
    return None
