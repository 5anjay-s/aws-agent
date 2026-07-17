"""Unit tests for CostGuardian budget enforcement."""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from backend.cost_guardian.guardian import (
    COST_PK,
    DATE_SK_PREFIX,
    DEFAULT_DAILY_CAP,
    CostGuardian,
)


@pytest.fixture
def mock_table():
    """Create a mock DynamoDB table resource."""
    return MagicMock()


@pytest.fixture
def guardian(mock_table):
    """Create a CostGuardian with default daily cap."""
    return CostGuardian(table=mock_table, daily_cap=100)


class TestCheckBudget:
    """Tests for CostGuardian.check_budget()."""

    def test_returns_true_when_no_record_exists(self, guardian, mock_table):
        """Budget is available when no counter exists for today."""
        mock_table.get_item.return_value = {}
        assert guardian.check_budget() is True

    def test_returns_true_when_below_cap(self, guardian, mock_table):
        """Budget is available when count is below the daily cap."""
        mock_table.get_item.return_value = {"Item": {"call_count": 50}}
        assert guardian.check_budget() is True

    def test_returns_false_when_at_cap(self, guardian, mock_table):
        """Budget is exhausted when count equals the daily cap."""
        mock_table.get_item.return_value = {"Item": {"call_count": 100}}
        assert guardian.check_budget() is False

    def test_returns_false_when_over_cap(self, guardian, mock_table):
        """Budget is exhausted when count exceeds the daily cap (safety)."""
        mock_table.get_item.return_value = {"Item": {"call_count": 150}}
        assert guardian.check_budget() is False

    def test_uses_correct_key_for_today(self, guardian, mock_table):
        """Queries DynamoDB with the correct PK and today's date SK."""
        mock_table.get_item.return_value = {}
        guardian.check_budget()

        expected_sk = f"{DATE_SK_PREFIX}{date.today().isoformat()}"
        mock_table.get_item.assert_called_once_with(
            Key={"PK": COST_PK, "SK": expected_sk}
        )


class TestIncrementCounter:
    """Tests for CostGuardian.increment_counter()."""

    def test_calls_update_item_with_add_expression(self, guardian, mock_table):
        """Increment uses DynamoDB ADD expression for atomic increment."""
        guardian.increment_counter()

        mock_table.update_item.assert_called_once()
        call_kwargs = mock_table.update_item.call_args[1]
        assert call_kwargs["Key"] == {
            "PK": COST_PK,
            "SK": f"{DATE_SK_PREFIX}{date.today().isoformat()}",
        }
        assert "ADD call_count :inc" in call_kwargs["UpdateExpression"]
        assert call_kwargs["ExpressionAttributeValues"][":inc"] == 1

    def test_sets_daily_cap_and_timestamp(self, guardian, mock_table):
        """Increment also persists daily_cap and last_updated timestamp."""
        guardian.increment_counter()

        call_kwargs = mock_table.update_item.call_args[1]
        assert call_kwargs["ExpressionAttributeValues"][":cap"] == 100
        assert ":ts" in call_kwargs["ExpressionAttributeValues"]


class TestGetUsageRatio:
    """Tests for CostGuardian.get_usage_ratio()."""

    def test_returns_zero_when_no_calls(self, guardian, mock_table):
        """Ratio is 0.0 when no calls have been made."""
        mock_table.get_item.return_value = {}
        assert guardian.get_usage_ratio() == 0.0

    def test_returns_half_at_50_percent(self, guardian, mock_table):
        """Ratio is 0.5 when half the cap is consumed."""
        mock_table.get_item.return_value = {"Item": {"call_count": 50}}
        assert guardian.get_usage_ratio() == 0.5

    def test_returns_0_8_at_80_calls(self, guardian, mock_table):
        """Ratio is 0.8 at the 80% alarm threshold."""
        mock_table.get_item.return_value = {"Item": {"call_count": 80}}
        assert guardian.get_usage_ratio() == 0.8

    def test_returns_one_at_full_cap(self, guardian, mock_table):
        """Ratio is 1.0 when cap is fully consumed."""
        mock_table.get_item.return_value = {"Item": {"call_count": 100}}
        assert guardian.get_usage_ratio() == 1.0

    def test_returns_above_one_if_over_cap(self, guardian, mock_table):
        """Ratio can exceed 1.0 if counter somehow exceeds cap."""
        mock_table.get_item.return_value = {"Item": {"call_count": 120}}
        assert guardian.get_usage_ratio() == 1.2

    def test_handles_zero_cap_gracefully(self, mock_table):
        """Returns 1.0 if daily_cap is zero to avoid division by zero."""
        guardian = CostGuardian(table=mock_table, daily_cap=0)
        mock_table.get_item.return_value = {}
        assert guardian.get_usage_ratio() == 1.0


class TestDayReset:
    """Tests for implicit day reset behavior."""

    @patch("backend.cost_guardian.guardian.date")
    def test_different_days_use_different_keys(self, mock_date, mock_table):
        """Counter resets implicitly because a new day uses a new SK."""
        mock_date.today.return_value = date(2024, 6, 15)
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)

        guardian = CostGuardian(table=mock_table, daily_cap=100)
        guardian.check_budget()

        expected_sk = f"{DATE_SK_PREFIX}2024-06-15"
        mock_table.get_item.assert_called_with(
            Key={"PK": COST_PK, "SK": expected_sk}
        )


class TestConfigurableCap:
    """Tests for configurable daily_cap."""

    def test_default_cap_is_100(self, mock_table):
        """Default daily cap is 100 when not specified."""
        guardian = CostGuardian(table=mock_table)
        assert guardian.daily_cap == DEFAULT_DAILY_CAP
        assert guardian.daily_cap == 100

    def test_custom_cap(self, mock_table):
        """Daily cap can be configured to a custom value."""
        guardian = CostGuardian(table=mock_table, daily_cap=50)
        mock_table.get_item.return_value = {"Item": {"call_count": 49}}
        assert guardian.check_budget() is True

        mock_table.get_item.return_value = {"Item": {"call_count": 50}}
        assert guardian.check_budget() is False
