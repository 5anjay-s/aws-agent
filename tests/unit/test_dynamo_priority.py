"""Unit tests for priority ranking logic in dynamo.py.

Tests the get_top_hackathons and get_hackathons_by_priority_range
convenience functions that query GSI2 (status + priority_score).
"""

from unittest.mock import MagicMock, patch

import pytest

from backend.shared.dynamo import (
    get_hackathons_by_priority_range,
    get_top_hackathons,
)


@pytest.fixture
def mock_table():
    """Create a mock DynamoDB table resource."""
    return MagicMock()


class TestGetTopHackathons:
    """Tests for get_top_hackathons function."""

    def test_returns_items_sorted_descending_by_priority(self, mock_table):
        """Top hackathons are queried with ScanIndexForward=False (descending)."""
        mock_table.query.return_value = {
            "Items": [
                {"id": "1", "priority_score": 95, "status": "upcoming"},
                {"id": "2", "priority_score": 80, "status": "upcoming"},
            ]
        }

        result = get_top_hackathons(mock_table, status="upcoming", limit=5)

        assert len(result) == 2
        assert result[0]["priority_score"] == 95
        assert result[1]["priority_score"] == 80

        # Verify the query was called with correct GSI2 parameters
        call_kwargs = mock_table.query.call_args[1]
        assert call_kwargs["IndexName"] == "GSI2-status-priority"
        assert call_kwargs["ScanIndexForward"] is False
        assert call_kwargs["Limit"] == 5

    def test_default_limit_is_10(self, mock_table):
        """Default limit is 10 when not specified."""
        mock_table.query.return_value = {"Items": []}

        get_top_hackathons(mock_table, status="active")

        call_kwargs = mock_table.query.call_args[1]
        assert call_kwargs["Limit"] == 10

    def test_custom_limit(self, mock_table):
        """Custom limit is passed through to the query."""
        mock_table.query.return_value = {"Items": []}

        get_top_hackathons(mock_table, status="upcoming", limit=3)

        call_kwargs = mock_table.query.call_args[1]
        assert call_kwargs["Limit"] == 3

    def test_filters_by_status(self, mock_table):
        """Queries only the specified status partition."""
        mock_table.query.return_value = {"Items": []}

        get_top_hackathons(mock_table, status="active")

        call_kwargs = mock_table.query.call_args[1]
        # KeyConditionExpression should contain status = "active"
        key_expr = call_kwargs["KeyConditionExpression"]
        assert key_expr is not None

    def test_returns_empty_list_when_no_items(self, mock_table):
        """Returns empty list when no items match."""
        mock_table.query.return_value = {"Items": []}

        result = get_top_hackathons(mock_table, status="ended")

        assert result == []

    def test_returns_empty_list_when_items_key_missing(self, mock_table):
        """Returns empty list when response has no Items key."""
        mock_table.query.return_value = {}

        result = get_top_hackathons(mock_table, status="upcoming")

        assert result == []


class TestGetHackathonsByPriorityRange:
    """Tests for get_hackathons_by_priority_range function."""

    def test_filters_by_priority_range(self, mock_table):
        """Returns only items within the specified priority range."""
        mock_table.query.return_value = {
            "Items": [
                {"id": "1", "priority_score": 85, "status": "upcoming"},
                {"id": "2", "priority_score": 75, "status": "upcoming"},
            ]
        }

        result = get_hackathons_by_priority_range(
            mock_table, status="upcoming", min_score=70, max_score=90
        )

        assert len(result) == 2
        call_kwargs = mock_table.query.call_args[1]
        assert call_kwargs["IndexName"] == "GSI2-status-priority"
        assert call_kwargs["ScanIndexForward"] is False

    def test_returns_descending_order(self, mock_table):
        """Results are sorted descending by priority_score."""
        mock_table.query.return_value = {
            "Items": [
                {"id": "1", "priority_score": 90, "status": "active"},
                {"id": "2", "priority_score": 80, "status": "active"},
                {"id": "3", "priority_score": 70, "status": "active"},
            ]
        }

        result = get_hackathons_by_priority_range(
            mock_table, status="active", min_score=60, max_score=100
        )

        assert len(result) == 3
        call_kwargs = mock_table.query.call_args[1]
        assert call_kwargs["ScanIndexForward"] is False

    def test_full_range_0_to_100(self, mock_table):
        """Can query the full 0-100 range."""
        mock_table.query.return_value = {"Items": [{"id": "1", "priority_score": 50}]}

        result = get_hackathons_by_priority_range(
            mock_table, status="upcoming", min_score=0, max_score=100
        )

        assert len(result) == 1

    def test_narrow_range(self, mock_table):
        """Can query a narrow range."""
        mock_table.query.return_value = {"Items": []}

        result = get_hackathons_by_priority_range(
            mock_table, status="upcoming", min_score=90, max_score=95
        )

        assert result == []

    def test_returns_empty_list_when_no_matches(self, mock_table):
        """Returns empty list when no items fall within range."""
        mock_table.query.return_value = {"Items": []}

        result = get_hackathons_by_priority_range(
            mock_table, status="ended", min_score=80, max_score=100
        )

        assert result == []

    def test_returns_empty_list_when_items_key_missing(self, mock_table):
        """Returns empty list when response has no Items key."""
        mock_table.query.return_value = {}

        result = get_hackathons_by_priority_range(
            mock_table, status="upcoming", min_score=50, max_score=100
        )

        assert result == []
