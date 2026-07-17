"""Deduplication engine for cross-platform hackathon records."""

from backend.dedup.engine import DeduplicationEngine, normalize, select_most_complete

__all__ = ["DeduplicationEngine", "normalize", "select_most_complete"]
