"""Unit tests for the Notion Sync Service.

Tests cover:
- Token-bucket rate limiter behavior
- Upsert logic (create vs update based on notion_page_id)
- Exponential backoff retry on failures
- DLQ routing when all retries are exhausted
- Storing notion_page_id on successful sync
"""

import time
from datetime import datetime
from unittest.mock import MagicMock, call, patch

import pytest

from backend.notion_sync.service import (
    NotionRateLimiter,
    NotionSyncService,
    SyncResult,
)
from backend.shared.models import HackathonRecord, HackathonStatus


@pytest.fixture
def sample_record():
    """Create a sample HackathonRecord for testing."""
    return HackathonRecord(
        id="test-123",
        title="Test Hackathon",
        organizer="Test Org",
        source_platforms=["devpost"],
        source_urls=["https://devpost.com/test"],
        deadline=datetime(2024, 6, 15),
        status=HackathonStatus.UPCOMING,
        description="A test hackathon event",
    )


@pytest.fixture
def sample_record_with_notion_id():
    """Create a sample HackathonRecord that already has a notion_page_id."""
    return HackathonRecord(
        id="test-456",
        title="Existing Hackathon",
        organizer="Existing Org",
        source_platforms=["mlh"],
        source_urls=["https://mlh.io/test"],
        deadline=datetime(2024, 7, 1),
        status=HackathonStatus.ACTIVE,
        notion_page_id="notion-page-abc",
    )


@pytest.fixture
def mock_notion_client():
    """Create a mock Notion client."""
    client = MagicMock()
    client.create_page.return_value = {"id": "new-notion-page-id"}
    client.update_page.return_value = {"id": "notion-page-abc"}
    return client


@pytest.fixture
def mock_dynamo_table():
    """Create a mock DynamoDB table."""
    return MagicMock()


@pytest.fixture
def mock_sqs_client():
    """Create a mock SQS client."""
    return MagicMock()


@pytest.fixture
def sync_service(mock_notion_client, mock_dynamo_table, mock_sqs_client):
    """Create a NotionSyncService with mocked dependencies and fast rate limiter."""
    return NotionSyncService(
        notion_client=mock_notion_client,
        database_id="test-database-id",
        dynamo_table=mock_dynamo_table,
        sqs_client=mock_sqs_client,
        dlq_url="https://sqs.us-east-1.amazonaws.com/123456789/dlq",
        rate_limiter=NotionRateLimiter(max_rps=100),  # high limit to avoid sleeps in tests
        max_retries=3,
        base_delay=0.01,  # very short delays for tests
    )


class TestNotionRateLimiter:
    """Tests for the NotionRateLimiter class."""

    def test_acquire_below_capacity(self):
        """Requests below capacity should not block."""
        limiter = NotionRateLimiter(max_rps=3)
        start = time.monotonic()
        limiter.acquire()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1  # Should be near-instant

    def test_acquire_at_capacity_blocks(self):
        """Fourth request within 1 second should block."""
        limiter = NotionRateLimiter(max_rps=3)
        # Fill up the bucket
        for _ in range(3):
            limiter.acquire()
        # The 4th should block
        start = time.monotonic()
        limiter.acquire()
        elapsed = time.monotonic() - start
        # Should have waited close to 1 second (minus time already passed)
        assert elapsed >= 0.5  # Conservative check

    def test_acquire_cleans_old_timestamps(self):
        """Timestamps older than 1s should be pruned, freeing capacity."""
        limiter = NotionRateLimiter(max_rps=3)
        # Manually add old timestamps
        old_time = time.monotonic() - 2.0
        limiter.timestamps.append(old_time)
        limiter.timestamps.append(old_time)
        limiter.timestamps.append(old_time)
        # Should not block because old timestamps will be removed
        start = time.monotonic()
        limiter.acquire()
        elapsed = time.monotonic() - start
        assert elapsed < 0.1


class TestSyncResult:
    """Tests for the SyncResult dataclass."""

    def test_default_values(self):
        """SyncResult defaults to all zeros."""
        result = SyncResult()
        assert result.synced_count == 0
        assert result.failed_count == 0
        assert result.dlq_count == 0

    def test_custom_values(self):
        """SyncResult can be created with custom values."""
        result = SyncResult(synced_count=5, failed_count=2, dlq_count=2)
        assert result.synced_count == 5
        assert result.failed_count == 2
        assert result.dlq_count == 2


class TestNotionSyncServiceCreate:
    """Tests for creating new Notion pages."""

    def test_create_page_on_new_record(self, sync_service, sample_record, mock_notion_client, mock_dynamo_table):
        """Records without notion_page_id should trigger create_page."""
        result = sync_service.sync([sample_record])

        assert result.synced_count == 1
        assert result.failed_count == 0
        assert result.dlq_count == 0
        mock_notion_client.create_page.assert_called_once()
        # Verify notion_page_id was stored
        assert sample_record.notion_page_id == "new-notion-page-id"
        mock_dynamo_table.update_item.assert_called_once()

    def test_stores_notion_page_id_in_dynamo(self, sync_service, sample_record, mock_dynamo_table):
        """After successful create, notion_page_id is persisted to DynamoDB."""
        sync_service.sync([sample_record])

        mock_dynamo_table.update_item.assert_called_once_with(
            Key={"PK": "HACKATHON#test-123", "SK": "METADATA"},
            UpdateExpression="SET notion_page_id = :nid",
            ExpressionAttributeValues={":nid": "new-notion-page-id"},
        )


class TestNotionSyncServiceUpdate:
    """Tests for updating existing Notion pages."""

    def test_update_page_on_existing_record(
        self, sync_service, sample_record_with_notion_id, mock_notion_client, mock_dynamo_table
    ):
        """Records with notion_page_id should trigger update_page."""
        result = sync_service.sync([sample_record_with_notion_id])

        assert result.synced_count == 1
        assert result.failed_count == 0
        mock_notion_client.update_page.assert_called_once()
        mock_notion_client.create_page.assert_not_called()
        # Should NOT try to store notion_page_id (it already exists)
        mock_dynamo_table.update_item.assert_not_called()


class TestNotionSyncServiceRetry:
    """Tests for exponential backoff retry logic."""

    def test_retries_on_failure_then_succeeds(self, sync_service, sample_record, mock_notion_client):
        """Should retry on failure and succeed on subsequent attempt."""
        # Fail twice, then succeed
        mock_notion_client.create_page.side_effect = [
            Exception("Notion API error"),
            Exception("Notion API error"),
            {"id": "new-notion-page-id"},
        ]

        result = sync_service.sync([sample_record])

        assert result.synced_count == 1
        assert result.failed_count == 0
        assert mock_notion_client.create_page.call_count == 3

    @patch("backend.notion_sync.service.time.sleep")
    def test_exponential_backoff_delays(self, mock_sleep, mock_notion_client, mock_dynamo_table, mock_sqs_client, sample_record):
        """Retry delays should follow exponential backoff: 1s, 2s, 4s."""
        service = NotionSyncService(
            notion_client=mock_notion_client,
            database_id="test-db",
            dynamo_table=mock_dynamo_table,
            sqs_client=mock_sqs_client,
            dlq_url="https://sqs/dlq",
            rate_limiter=NotionRateLimiter(max_rps=100),
            max_retries=3,
            base_delay=1.0,
        )
        # Fail all attempts
        mock_notion_client.create_page.side_effect = Exception("API error")

        service.sync([sample_record])

        # Check that sleep was called with exponential delays
        sleep_calls = [c for c in mock_sleep.call_args_list if c[0][0] >= 1.0]
        delays = [c[0][0] for c in sleep_calls]
        assert delays == [1.0, 2.0, 4.0]


class TestNotionSyncServiceDLQ:
    """Tests for Dead Letter Queue routing."""

    def test_routes_to_dlq_after_all_retries_exhausted(
        self, sync_service, sample_record, mock_notion_client, mock_sqs_client
    ):
        """When all retries are exhausted, record should be routed to DLQ."""
        mock_notion_client.create_page.side_effect = Exception("Persistent error")

        result = sync_service.sync([sample_record])

        assert result.synced_count == 0
        assert result.failed_count == 1
        assert result.dlq_count == 1
        mock_sqs_client.send_message.assert_called_once()
        # Verify DLQ message contains record info
        call_kwargs = mock_sqs_client.send_message.call_args[1]
        assert "test-123" in call_kwargs["MessageBody"]
        assert "notion_sync" in call_kwargs["MessageBody"]

    def test_dlq_message_contains_error_details(
        self, sync_service, sample_record, mock_notion_client, mock_sqs_client
    ):
        """DLQ message should include the error details."""
        import json

        mock_notion_client.create_page.side_effect = Exception("Rate limit exceeded")

        sync_service.sync([sample_record])

        call_kwargs = mock_sqs_client.send_message.call_args[1]
        body = json.loads(call_kwargs["MessageBody"])
        assert body["record_id"] == "test-123"
        assert body["source_component"] == "notion_sync"
        assert "Rate limit exceeded" in body["error"]


class TestNotionSyncServiceBatch:
    """Tests for batch sync operations."""

    def test_sync_multiple_records(self, sync_service, mock_notion_client, mock_dynamo_table):
        """Should process all records in a batch."""
        records = [
            HackathonRecord(
                id=f"rec-{i}",
                title=f"Hack {i}",
                organizer="Org",
                source_platforms=["devpost"],
            )
            for i in range(5)
        ]
        mock_notion_client.create_page.return_value = {"id": "page-id"}

        result = sync_service.sync(records)

        assert result.synced_count == 5
        assert result.failed_count == 0
        assert mock_notion_client.create_page.call_count == 5

    def test_mixed_success_and_failure(self, sync_service, mock_notion_client, mock_sqs_client):
        """Batch with some successes and some failures."""
        records = [
            HackathonRecord(id="ok-1", title="Good", organizer="Org"),
            HackathonRecord(id="fail-1", title="Bad", organizer="Org"),
            HackathonRecord(id="ok-2", title="Also Good", organizer="Org"),
        ]

        # First call succeeds, second always fails, third succeeds
        call_count = {"n": 0}
        def side_effect(*args, **kwargs):
            call_count["n"] += 1
            # Calls 1 = ok-1 (success)
            # Calls 2-5 = fail-1 (4 attempts, all fail)
            # Call 6 = ok-2 (success)
            if 2 <= call_count["n"] <= 5:
                raise Exception("API error")
            return {"id": f"page-{call_count['n']}"}

        mock_notion_client.create_page.side_effect = side_effect

        result = sync_service.sync(records)

        assert result.synced_count == 2
        assert result.failed_count == 1
        assert result.dlq_count == 1
