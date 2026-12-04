"""Shared data models and confidence evidence structures for Redroom."""

from redroom.core.config import RedroomConfig
from redroom.core.matcher import (
    ConfidenceBreakdown,
    ConfidenceFactor,
    MatchResult,
)

__all__ = [
    "ConfidenceBreakdown",
    "ConfidenceFactor",
    "MatchResult",
    "RedroomConfig",
]
