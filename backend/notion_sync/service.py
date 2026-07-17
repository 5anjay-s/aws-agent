"""Notion Sync Service for HackOps AI platform.

Synchronizes hackathon records to a Notion database with rate limiting,
exponential backoff retry, and Dead Letter Queue (DLQ) fallback.

Requirements: 6.1, 6.2, 6.3, 6.4
"""

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from backend.shared.models import HackathonRecord

logger = logging.getLogger(__name__)


class NotionClient(Protocol):
    """Protocol for Notion API client (injectable for testing)."""

    def create_page(self, database_id: str, properties: dict[str, Any]) -> dict:
        """Create a new page in a Notion database.

        Args:
            database_id: The ID of the Notion database.
            properties: Page properties to set.

        Returns:
            The created page dict containing at least an 'id' field.
        """
        ...

    def update_page(self, page_id: str, properties: dict[str, Any]) -> dict:
        """Update an existing Notion page.

        Args:
            page_id: The ID of the existing Notion page.
            properties: Page properties to update.

        Returns:
            The updated page dict.
        """
        ...


class SQSClient(Protocol):
    """Protocol for SQS client (injectable for testing)."""

    def send_message(self, QueueUrl: str, MessageBody: str, **kwargs) -> dict:
        """Send a message to an SQS queue."""
        ...


class DynamoTable(Protocol):
    """Protocol for DynamoDB table (injectable for testing)."""

    def update_item(self, **kwargs) -> dict:
        """Update an item in the DynamoDB table."""
        ...


@dataclass
class SyncResult:
    """Result of a Notion sync batch operation.

    Attributes:
        synced_count: Number of records successfully synced to Notion.
        failed_count: Number of records that failed all retries.
        dlq_count: Number of records routed to the Dead Letter Queue.
    """

    synced_count: int = 0
    failed_count: int = 0
    dlq_count: int = 0


class NotionRateLimiter:
    """Token-bucket rate limiter: max N requests per second.

    Uses a deque of timestamps to track when requests were made.
    Before each request, removes timestamps older than 1 second and
    sleeps if at capacity.

    Args:
        max_rps: Maximum requests per second. Defaults to 3.
    """

    def __init__(self, max_rps: int = 3):
        self.max_rps = max_rps
        self.timestamps: deque[float] = deque()

    def acquire(self):
        """Acquire a rate limit token, blocking if necessary.

        Removes timestamps older than 1 second from the window.
        If the window is at capacity, sleeps until a slot opens.
        Records the current timestamp after acquisition.
        """
        now = time.monotonic()
        # Remove timestamps older than 1 second
        while self.timestamps and now - self.timestamps[0] > 1.0:
            self.timestamps.popleft()
        # If at capacity, sleep until the oldest timestamp expires
        if len(self.timestamps) >= self.max_rps:
            sleep_time = 1.0 - (now - self.timestamps[0])
            if sleep_time > 0:
                time.sleep(sleep_time)
        self.timestamps.append(time.monotonic())


class NotionSyncService:
    """Synchronize hackathon records to a Notion database.

    Handles rate limiting, upsert logic (create vs update based on
    notion_page_id), exponential backoff retry on failures, and
    DLQ routing for exhausted retries.

    Args:
        notion_client: Injectable Notion API client.
        database_id: The target Notion database ID.
        dynamo_table: DynamoDB table resource for persisting notion_page_id.
        sqs_client: SQS client for DLQ routing.
        dlq_url: URL of the Dead Letter Queue.
        rate_limiter: Optional rate limiter instance. Defaults to 3 req/s.
        max_retries: Maximum number of retries per record. Defaults to 3.
        base_delay: Base delay in seconds for exponential backoff. Defaults to 1.
    """

    def __init__(
        self,
        notion_client: NotionClient,
        database_id: str,
        dynamo_table: DynamoTable,
        sqs_client: SQSClient,
        dlq_url: str,
        rate_limiter: Optional[NotionRateLimiter] = None,
        max_retries: int = 3,
        base_delay: float = 1.0,
    ):
        self.notion_client = notion_client
        self.database_id = database_id
        self.dynamo_table = dynamo_table
        self.sqs_client = sqs_client
        self.dlq_url = dlq_url
        self.rate_limiter = rate_limiter or NotionRateLimiter(max_rps=3)
        self.max_retries = max_retries
        self.base_delay = base_delay

    def sync(self, records: list[HackathonRecord]) -> SyncResult:
        """Sync a batch of hackathon records to Notion.

        For each record:
        - If record.notion_page_id is set, update the existing page.
        - Otherwise, create a new page and store the returned notion_page_id.
        - On failure, retry with exponential backoff (1s, 2s, 4s).
        - If all retries fail, route the record to the DLQ.

        Args:
            records: List of HackathonRecord instances to sync.

        Returns:
            SyncResult with counts of synced, failed, and DLQ-routed records.
        """
        result = SyncResult()

        for record in records:
            success = self._sync_single_record(record)
            if success:
                result.synced_count += 1
            else:
                result.failed_count += 1
                result.dlq_count += 1

        return result

    def _sync_single_record(self, record: HackathonRecord) -> bool:
        """Attempt to sync a single record with retries.

        Args:
            record: The HackathonRecord to sync.

        Returns:
            True if sync succeeded, False if all retries exhausted.
        """
        last_error: Optional[Exception] = None

        for attempt in range(1 + self.max_retries):
            try:
                self.rate_limiter.acquire()
                properties = self._build_notion_properties(record)

                if record.notion_page_id:
                    # Update existing page
                    self.notion_client.update_page(record.notion_page_id, properties)
                    logger.info(
                        "Updated Notion page %s for record %s",
                        record.notion_page_id,
                        record.id,
                    )
                else:
                    # Create new page
                    page = self.notion_client.create_page(
                        self.database_id, properties
                    )
                    record.notion_page_id = page["id"]
                    self._store_notion_page_id(record)
                    logger.info(
                        "Created Notion page %s for record %s",
                        record.notion_page_id,
                        record.id,
                    )

                return True

            except Exception as e:
                last_error = e
                if attempt < self.max_retries:
                    delay = self.base_delay * (2**attempt)
                    logger.warning(
                        "Notion sync failed for record %s (attempt %d/%d), "
                        "retrying in %.1fs: %s",
                        record.id,
                        attempt + 1,
                        1 + self.max_retries,
                        delay,
                        str(e),
                    )
                    time.sleep(delay)
                else:
                    logger.error(
                        "All retries exhausted for record %s, routing to DLQ: %s",
                        record.id,
                        str(e),
                    )

        # All retries exhausted — route to DLQ
        self._route_to_dlq(record, last_error)
        return False

    def _build_notion_properties(self, record: HackathonRecord) -> dict[str, Any]:
        """Build Notion page properties from a HackathonRecord.

        Args:
            record: The HackathonRecord to convert.

        Returns:
            Dict of Notion-compatible property values.
        """
        properties: dict[str, Any] = {
            "Title": {
                "title": [{"text": {"content": record.title}}],
            },
            "Organizer": {
                "rich_text": [{"text": {"content": record.organizer}}],
            },
            "Status": {
                "select": {"name": record.status.value if hasattr(record.status, "value") else str(record.status)},
            },
        }

        if record.deadline:
            properties["Deadline"] = {
                "date": {"start": record.deadline.isoformat()},
            }

        if record.description:
            properties["Description"] = {
                "rich_text": [{"text": {"content": record.description[:2000]}}],
            }

        if record.ai_summary:
            properties["AI Summary"] = {
                "rich_text": [{"text": {"content": record.ai_summary[:2000]}}],
            }

        if record.difficulty:
            properties["Difficulty"] = {
                "select": {"name": record.difficulty.value if hasattr(record.difficulty, "value") else str(record.difficulty)},
            }

        if record.priority_score is not None:
            properties["Priority Score"] = {
                "number": record.priority_score,
            }

        if record.tech_stack:
            properties["Tech Stack"] = {
                "multi_select": [{"name": tech} for tech in record.tech_stack[:10]],
            }

        if record.source_platforms:
            properties["Platforms"] = {
                "multi_select": [{"name": p} for p in record.source_platforms],
            }

        if record.source_urls:
            properties["Source URL"] = {
                "url": record.source_urls[0],
            }

        return properties

    def _store_notion_page_id(self, record: HackathonRecord) -> None:
        """Persist the notion_page_id back to DynamoDB.

        Args:
            record: The HackathonRecord with notion_page_id set.
        """
        try:
            self.dynamo_table.update_item(
                Key={"PK": record.PK, "SK": record.SK},
                UpdateExpression="SET notion_page_id = :nid",
                ExpressionAttributeValues={":nid": record.notion_page_id},
            )
            logger.info(
                "Stored notion_page_id %s for record %s",
                record.notion_page_id,
                record.id,
            )
        except Exception as e:
            logger.error(
                "Failed to store notion_page_id for record %s: %s",
                record.id,
                str(e),
            )

    def _route_to_dlq(
        self, record: HackathonRecord, error: Optional[Exception]
    ) -> None:
        """Route a failed record to the Dead Letter Queue.

        Args:
            record: The HackathonRecord that failed to sync.
            error: The last exception encountered.
        """
        import json

        message_body = json.dumps(
            {
                "record_id": record.id,
                "title": record.title,
                "source_component": "notion_sync",
                "error": str(error) if error else "Unknown error",
                "timestamp": time.time(),
            }
        )

        try:
            self.sqs_client.send_message(
                QueueUrl=self.dlq_url,
                MessageBody=message_body,
            )
            logger.info("Routed record %s to DLQ", record.id)
        except Exception as e:
            logger.error(
                "Failed to route record %s to DLQ: %s", record.id, str(e)
            )
