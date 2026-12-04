# @module: redroom.core.matcher
# @purpose: Backward-compatible facade re-exporting matching models, constants, and ProgressiveMatcher.
# @depends-on: redroom.features.matching
# @exports: STOPWORDS, ConfidenceFactor, ConfidenceBreakdown, MatchResult, ProgressiveMatcher
"""Multi-signal algorithmic matcher facade re-exporting `redroom.features.matching`."""

from redroom.features.matching.models import (
    ConfidenceBreakdown as ConfidenceBreakdown,
    ConfidenceFactor as ConfidenceFactor,
    MatchResult as MatchResult,
)
from redroom.features.matching.progressive import ProgressiveMatcher as ProgressiveMatcher
from redroom.features.matching.scoring import (
    STOPWORDS as STOPWORDS,
    _FuzzFallback as _FuzzFallback,
    extract_explicit_episode_number as extract_explicit_episode_number,
    extract_keywords as extract_keywords,
    fuzz as fuzz,
    is_generic_rip_name as is_generic_rip_name,
    is_vague_runtime_match as is_vague_runtime_match,
    normalize_alnum_phrase as normalize_alnum_phrase,
    normalize_phrase_for_title_match as normalize_phrase_for_title_match,
    normalize_stem_words as normalize_stem_words,
    score_dialogue as score_dialogue,
    score_dialogue_detailed as score_dialogue_detailed,
    score_runtime as score_runtime,
)

__all__ = [
    "STOPWORDS",
    "ConfidenceBreakdown",
    "ConfidenceFactor",
    "MatchResult",
    "ProgressiveMatcher",
    "_FuzzFallback",
    "extract_explicit_episode_number",
    "extract_keywords",
    "fuzz",
    "is_generic_rip_name",
    "is_vague_runtime_match",
    "normalize_alnum_phrase",
    "normalize_phrase_for_title_match",
    "normalize_stem_words",
    "score_dialogue",
    "score_dialogue_detailed",
    "score_runtime",
]
