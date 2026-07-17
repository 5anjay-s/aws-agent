"""Cost Guardian — Bedrock API call budget enforcement.

Manages a daily call counter in DynamoDB and enforces a configurable daily cap.
When the cap is reached, further Bedrock requests are rejected for the remainder
of the calendar day. The counter implicitly resets on a new day via a new sort key.

DynamoDB storage:
    PK: COST#bedrock
    SK: DATE#YYYY-MM-DD
"""

import logging
from datetime import date, datetime, timezone

logger = logging.getLogger(__name__)

# DynamoDB key constants
COST_PK = "COST#bedrock"
DATE_SK_PREFIX = "DATE#"

DEFAULT_DAILY_CAP = 100


class CostGuardian:
    """Manage Bedrock API call budget with a daily counter in DynamoDB.

    The counter uses a date-based sort key (DATE#YYYY-MM-DD) so each new
    calendar day automatically starts with a fresh counter — no explicit
    reset logic is needed.

    Args:
        table: A boto3 DynamoDB Table resource.
        daily_cap: Maximum number of Bedrock API calls allowed per day.
    """

    def __init__(self, table, daily_cap: int = DEFAULT_DAILY_CAP):
        self.table = table
        self.daily_cap = daily_cap

    def _today_sk(self) -> str:
        """Return the sort key for today's date."""
        return f"{DATE_SK_PREFIX}{date.today().isoformat()}"

    def _get_current_count(self) -> int:
        """Retrieve today's call count from DynamoDB.

        Returns:
            The current call_count for today, or 0 if no record exists yet.
        """
        response = self.table.get_item(
            Key={"PK": COST_PK, "SK": self._today_sk()}
        )
        item = response.get("Item")
        if item is None:
            return 0
        return int(item.get("call_count", 0))

    def check_budget(self) -> bool:
        """Check whether the daily Bedrock call budget is still available.

        Returns:
            True if the current count is below the daily cap (budget available).
            False if the daily cap has been reached.
        """
        count = self._get_current_count()
        if count >= self.daily_cap:
            logger.warning(
                "Daily Bedrock cap reached: %d/%d calls used",
                count,
                self.daily_cap,
            )
            return False
        return True

    def increment_counter(self) -> None:
        """Increment today's Bedrock call counter using an atomic ADD expression.

        Creates the item if it doesn't exist yet (ADD on a missing attribute
        treats the existing value as 0).
        """
        self.table.update_item(
            Key={"PK": COST_PK, "SK": self._today_sk()},
            UpdateExpression="ADD call_count :inc SET last_updated = :ts, daily_cap = :cap",
            ExpressionAttributeValues={
                ":inc": 1,
                ":ts": datetime.now(timezone.utc).isoformat(),
                ":cap": self.daily_cap,
            },
        )

    def get_usage_ratio(self) -> float:
        """Return the current usage as a fraction of the daily cap.

        Used for CloudWatch alarm threshold checks (e.g., trigger at 80%).

        Returns:
            A float between 0.0 and 1.0+ representing count / daily_cap.
            Returns 0.0 if no calls have been made today.
        """
        count = self._get_current_count()
        if self.daily_cap <= 0:
            return 1.0
        return count / self.daily_cap
