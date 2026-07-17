"""Deduplication engine for cross-platform hackathon records.

Identifies and merges duplicate hackathon entries across platforms using
fuzzy title matching (thefuzz token-set ratio) and deadline proximity.
"""

import re
from datetime import timedelta

from thefuzz import fuzz

from backend.shared.models import HackathonRecord

# Classification thresholds
SIMILARITY_THRESHOLD = 0.85
DEADLINE_WINDOW = timedelta(days=3)


def normalize(text: str) -> str:
    """Normalize text for fuzzy comparison.

    Lowercases, strips whitespace, and removes special characters
    (keeps only alphanumeric characters and spaces).

    Args:
        text: Raw text string to normalize.

    Returns:
        Normalized string suitable for fuzzy matching.
    """
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return text


def select_most_complete(val_a, val_b):
    """Select the most complete value between two field values.

    Rules:
    - If one is None and the other isn't, pick the non-None value.
    - For strings, pick the longer one.
    - For lists, pick the longer one.
    - Otherwise, prefer val_a (primary).

    Args:
        val_a: Value from the primary record.
        val_b: Value from the duplicate record.

    Returns:
        The most complete value.
    """
    if val_a is None and val_b is None:
        return None
    if val_a is None:
        return val_b
    if val_b is None:
        return val_a

    # For strings, prefer the longer (more complete) one
    if isinstance(val_a, str) and isinstance(val_b, str):
        return val_a if len(val_a) >= len(val_b) else val_b

    # For lists, prefer the longer one
    if isinstance(val_a, list) and isinstance(val_b, list):
        return val_a if len(val_a) >= len(val_b) else val_b

    # Default: prefer the primary record's value
    return val_a


class DeduplicationEngine:
    """Engine for identifying and merging duplicate hackathon records.

    Uses fuzzy title matching via thefuzz token-set ratio combined with
    deadline proximity to classify duplicates. Merges duplicate pairs by
    retaining the most complete value for each field.
    """

    def is_duplicate(
        self, record_a: HackathonRecord, record_b: HackathonRecord
    ) -> bool:
        """Determine if two records represent the same hackathon.

        Two records are classified as duplicates when:
        - The token-set ratio of their normalized titles >= 0.85
        - The absolute difference between their deadlines <= 3 days

        Both conditions must be satisfied. If either record has no deadline,
        they cannot be classified as duplicates.

        Args:
            record_a: First hackathon record.
            record_b: Second hackathon record.

        Returns:
            True if the records are duplicates, False otherwise.
        """
        # Both records must have deadlines for comparison
        if record_a.deadline is None or record_b.deadline is None:
            return False

        # Fuzzy title comparison
        title_ratio = (
            fuzz.token_set_ratio(
                normalize(record_a.title), normalize(record_b.title)
            )
            / 100.0
        )

        # Deadline proximity check
        deadline_diff = abs(record_a.deadline - record_b.deadline)

        return (
            title_ratio >= SIMILARITY_THRESHOLD
            and deadline_diff <= DEADLINE_WINDOW
        )

    def merge_records(
        self, primary: HackathonRecord, duplicate: HackathonRecord
    ) -> HackathonRecord:
        """Merge two duplicate records, retaining the most complete data.

        For each field, the most complete value is selected (non-null,
        longest string, longest list). Special handling for source_platforms
        and source_urls which are unioned.

        Args:
            primary: The primary record (preferred on ties).
            duplicate: The duplicate record to merge into primary.

        Returns:
            A new merged HackathonRecord.
        """
        # Fields that get special union treatment
        union_fields = {"source_platforms", "source_urls"}
        # Fields to skip (auto-generated or identity)
        skip_fields = {"PK", "SK"}

        merged_kwargs = {}

        # Get all field names from the dataclass
        field_names = [f.name for f in primary.__dataclass_fields__.values()]

        for field_name in field_names:
            if field_name in skip_fields:
                continue

            val_a = getattr(primary, field_name)
            val_b = getattr(duplicate, field_name)

            if field_name in union_fields:
                # Union of both lists, deduplicated
                list_a = val_a if val_a else []
                list_b = val_b if val_b else []
                merged_kwargs[field_name] = list(set(list_a + list_b))
            else:
                merged_kwargs[field_name] = select_most_complete(val_a, val_b)

        return HackathonRecord(**merged_kwargs)

    def deduplicate(
        self,
        new_records: list[HackathonRecord],
        existing_records: list[HackathonRecord],
    ) -> list[HackathonRecord]:
        """Deduplicate new records against existing records.

        For each new record, checks if it is a duplicate of any existing
        record. If a duplicate is found, merges them (existing record is
        primary). If no duplicate is found, the new record passes through.

        Args:
            new_records: Newly scraped hackathon records.
            existing_records: Records already stored in the database.

        Returns:
            List of deduplicated HackathonRecords (merged or new).
        """
        result: list[HackathonRecord] = []
        # Track which existing records have been merged (by index)
        merged_existing_indices: set[int] = set()

        for new_record in new_records:
            duplicate_found = False

            for idx, existing_record in enumerate(existing_records):
                if idx in merged_existing_indices:
                    continue

                if self.is_duplicate(new_record, existing_record):
                    # Merge: existing is primary, new is duplicate
                    merged = self.merge_records(existing_record, new_record)
                    result.append(merged)
                    merged_existing_indices.add(idx)
                    duplicate_found = True
                    break

            if not duplicate_found:
                result.append(new_record)

        return result
