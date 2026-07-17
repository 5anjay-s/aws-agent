"""Unit tests for the Deduplication Engine."""

from datetime import datetime, timedelta

import pytest

from backend.dedup.engine import (
    DEADLINE_WINDOW,
    SIMILARITY_THRESHOLD,
    DeduplicationEngine,
    normalize,
    select_most_complete,
)
from backend.shared.models import HackathonRecord


class TestNormalize:
    """Tests for the normalize function."""

    def test_lowercase(self):
        assert normalize("Hello WORLD") == "hello world"

    def test_strip_whitespace(self):
        assert normalize("  hello  ") == "hello"

    def test_remove_special_chars(self):
        assert normalize("hello-world!@#") == "helloworld"

    def test_keep_alphanumeric_and_spaces(self):
        assert normalize("hack 2024 event") == "hack 2024 event"

    def test_complex_normalization(self):
        assert normalize("  AI/ML Hackathon (2024)  ") == "aiml hackathon 2024"

    def test_empty_string(self):
        assert normalize("") == ""


class TestSelectMostComplete:
    """Tests for the select_most_complete helper."""

    def test_both_none(self):
        assert select_most_complete(None, None) is None

    def test_a_none_b_value(self):
        assert select_most_complete(None, "hello") == "hello"

    def test_a_value_b_none(self):
        assert select_most_complete("hello", None) == "hello"

    def test_strings_longer_wins(self):
        assert select_most_complete("hi", "hello") == "hello"
        assert select_most_complete("longer string", "short") == "longer string"

    def test_strings_equal_length_prefers_primary(self):
        assert select_most_complete("abc", "xyz") == "abc"

    def test_lists_longer_wins(self):
        assert select_most_complete([1], [1, 2, 3]) == [1, 2, 3]
        assert select_most_complete([1, 2, 3], [1]) == [1, 2, 3]

    def test_lists_equal_length_prefers_primary(self):
        assert select_most_complete([1, 2], [3, 4]) == [1, 2]

    def test_non_string_non_list_prefers_primary(self):
        assert select_most_complete(42, 99) == 42


class TestIsDuplicate:
    """Tests for DeduplicationEngine.is_duplicate."""

    def setup_method(self):
        self.engine = DeduplicationEngine()
        self.base_deadline = datetime(2024, 6, 15, 12, 0, 0)

    _sentinel = object()

    def _make_record(self, title: str, deadline=_sentinel, **kwargs) -> HackathonRecord:
        if deadline is self._sentinel:
            deadline = self.base_deadline
        return HackathonRecord(
            id="test-id",
            title=title,
            organizer="Test Org",
            deadline=deadline,
            source_platforms=["devpost"],
            source_urls=["https://devpost.com/test"],
            **kwargs,
        )

    def test_identical_titles_same_deadline(self):
        a = self._make_record("AI Hackathon 2024")
        b = self._make_record("AI Hackathon 2024")
        assert self.engine.is_duplicate(a, b) is True

    def test_similar_titles_within_deadline_window(self):
        a = self._make_record("AI/ML Hackathon 2024")
        b = self._make_record("AI ML Hackathon 2024", self.base_deadline + timedelta(days=2))
        assert self.engine.is_duplicate(a, b) is True

    def test_similar_titles_outside_deadline_window(self):
        a = self._make_record("AI Hackathon 2024")
        b = self._make_record("AI Hackathon 2024", self.base_deadline + timedelta(days=4))
        assert self.engine.is_duplicate(a, b) is False

    def test_dissimilar_titles_same_deadline(self):
        a = self._make_record("AI Hackathon 2024")
        b = self._make_record("Web Development Challenge")
        assert self.engine.is_duplicate(a, b) is False

    def test_no_deadline_returns_false(self):
        a = self._make_record("AI Hackathon 2024", deadline=None)
        b = self._make_record("AI Hackathon 2024")
        assert self.engine.is_duplicate(a, b) is False

    def test_boundary_exactly_3_days(self):
        """Exactly 3 days difference should be classified as duplicate."""
        a = self._make_record("AI Hackathon 2024")
        b = self._make_record("AI Hackathon 2024", self.base_deadline + timedelta(days=3))
        assert self.engine.is_duplicate(a, b) is True

    def test_boundary_just_over_3_days(self):
        """Just over 3 days should NOT be classified as duplicate."""
        a = self._make_record("AI Hackathon 2024")
        b = self._make_record(
            "AI Hackathon 2024",
            self.base_deadline + timedelta(days=3, seconds=1),
        )
        assert self.engine.is_duplicate(a, b) is False


class TestMergeRecords:
    """Tests for DeduplicationEngine.merge_records."""

    def setup_method(self):
        self.engine = DeduplicationEngine()

    def test_source_platforms_union(self):
        primary = HackathonRecord(
            id="id-1",
            title="Hack Event",
            organizer="Org A",
            source_platforms=["devpost"],
            source_urls=["https://devpost.com/hack"],
            deadline=datetime(2024, 6, 15),
        )
        duplicate = HackathonRecord(
            id="id-2",
            title="Hack Event",
            organizer="Org A",
            source_platforms=["devfolio"],
            source_urls=["https://devfolio.co/hack"],
            deadline=datetime(2024, 6, 15),
        )
        merged = self.engine.merge_records(primary, duplicate)
        assert set(merged.source_platforms) == {"devpost", "devfolio"}

    def test_source_urls_union(self):
        primary = HackathonRecord(
            id="id-1",
            title="Hack Event",
            organizer="Org A",
            source_platforms=["devpost"],
            source_urls=["https://devpost.com/hack"],
            deadline=datetime(2024, 6, 15),
        )
        duplicate = HackathonRecord(
            id="id-2",
            title="Hack Event",
            organizer="Org A",
            source_platforms=["devfolio"],
            source_urls=["https://devfolio.co/hack"],
            deadline=datetime(2024, 6, 15),
        )
        merged = self.engine.merge_records(primary, duplicate)
        assert set(merged.source_urls) == {
            "https://devpost.com/hack",
            "https://devfolio.co/hack",
        }

    def test_most_complete_description(self):
        primary = HackathonRecord(
            id="id-1",
            title="Hack",
            organizer="Org",
            description="Short",
            deadline=datetime(2024, 6, 15),
        )
        duplicate = HackathonRecord(
            id="id-2",
            title="Hack",
            organizer="Org",
            description="A much longer and more detailed description of the event",
            deadline=datetime(2024, 6, 15),
        )
        merged = self.engine.merge_records(primary, duplicate)
        assert merged.description == "A much longer and more detailed description of the event"

    def test_non_null_wins_over_null(self):
        primary = HackathonRecord(
            id="id-1",
            title="Hack",
            organizer="Org",
            prizes=None,
            deadline=datetime(2024, 6, 15),
        )
        duplicate = HackathonRecord(
            id="id-2",
            title="Hack",
            organizer="Org",
            prizes="$10,000 in prizes",
            deadline=datetime(2024, 6, 15),
        )
        merged = self.engine.merge_records(primary, duplicate)
        assert merged.prizes == "$10,000 in prizes"


class TestDeduplicate:
    """Tests for the full deduplicate workflow."""

    def setup_method(self):
        self.engine = DeduplicationEngine()
        self.base_deadline = datetime(2024, 6, 15, 12, 0, 0)

    def test_no_duplicates_all_pass_through(self):
        new_records = [
            HackathonRecord(
                id="new-1",
                title="Hackathon A",
                organizer="Org A",
                deadline=self.base_deadline,
                source_platforms=["devpost"],
            ),
            HackathonRecord(
                id="new-2",
                title="Hackathon B",
                organizer="Org B",
                deadline=self.base_deadline + timedelta(days=30),
                source_platforms=["devfolio"],
            ),
        ]
        existing_records = [
            HackathonRecord(
                id="existing-1",
                title="Totally Different Event",
                organizer="Other Org",
                deadline=self.base_deadline + timedelta(days=60),
                source_platforms=["mlh"],
            ),
        ]
        result = self.engine.deduplicate(new_records, existing_records)
        assert len(result) == 2
        assert result[0].id == "new-1"
        assert result[1].id == "new-2"

    def test_duplicate_found_and_merged(self):
        new_records = [
            HackathonRecord(
                id="new-1",
                title="AI Hackathon 2024",
                organizer="Tech Corp",
                deadline=self.base_deadline + timedelta(days=1),
                source_platforms=["devfolio"],
                source_urls=["https://devfolio.co/ai-hack"],
                description="Join our AI hackathon",
            ),
        ]
        existing_records = [
            HackathonRecord(
                id="existing-1",
                title="AI Hackathon 2024",
                organizer="Tech Corp",
                deadline=self.base_deadline,
                source_platforms=["devpost"],
                source_urls=["https://devpost.com/ai-hack"],
                description="Join our exciting AI hackathon with amazing prizes",
            ),
        ]
        result = self.engine.deduplicate(new_records, existing_records)
        assert len(result) == 1
        merged = result[0]
        # source_platforms is the union
        assert set(merged.source_platforms) == {"devpost", "devfolio"}
        # source_urls is the union
        assert set(merged.source_urls) == {
            "https://devpost.com/ai-hack",
            "https://devfolio.co/ai-hack",
        }
        # Longer description wins
        assert merged.description == "Join our exciting AI hackathon with amazing prizes"

    def test_empty_new_records(self):
        result = self.engine.deduplicate([], [])
        assert result == []

    def test_empty_existing_records(self):
        new_records = [
            HackathonRecord(
                id="new-1",
                title="Hack",
                organizer="Org",
                deadline=self.base_deadline,
                source_platforms=["devpost"],
            ),
        ]
        result = self.engine.deduplicate(new_records, [])
        assert len(result) == 1
        assert result[0].id == "new-1"
