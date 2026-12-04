# @module: redroom.features.matching
# @purpose: Modular algorithmic matching package for models, scoring, TV, movie, and fast-path matchers.
# @depends-on: episode_matcher, episode_scoring, fast_matcher, models, movie_matcher, progressive, scoring
# @exports: STOPWORDS, ConfidenceFactor, ConfidenceBreakdown, MatchResult, ProgressiveMatcher
"""Modular algorithmic episode and movie matching package for Redroom."""

from redroom.features.matching import (
    episode_matcher,
    episode_scoring,
    fast_matcher,
    models,
    movie_matcher,
    progressive,
    scoring,
)
from redroom.features.matching.models import (
    ConfidenceBreakdown as ConfidenceBreakdown,
    ConfidenceFactor as ConfidenceFactor,
    MatchResult as MatchResult,
)
from redroom.features.matching.progressive import ProgressiveMatcher as ProgressiveMatcher
from redroom.features.matching.scoring import (
    STOPWORDS as STOPWORDS,
    _FuzzFallback as _FuzzFallback,
    fuzz as fuzz,
)

__all__ = [
    "STOPWORDS",
    "ConfidenceBreakdown",
    "ConfidenceFactor",
    "MatchResult",
    "ProgressiveMatcher",
    "_FuzzFallback",
    "episode_matcher",
    "episode_scoring",
    "fast_matcher",
    "fuzz",
    "models",
    "movie_matcher",
    "progressive",
    "scoring",
]
