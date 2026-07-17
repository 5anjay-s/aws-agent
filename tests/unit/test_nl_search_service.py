"""Unit tests for the NL Search Service.

Validates Bedrock prompt invocation, response parsing, filter execution,
and error handling for unparseable queries.

Requirements: 8.1, 8.2, 8.3
"""

import io
import json
from unittest.mock import MagicMock, patch

import pytest

from backend.nl_search.service import NLSearchError, NLSearchService


def _make_bedrock_response(output_text: str) -> dict:
    """Helper to build a mock Bedrock invoke_model response."""
    body_bytes = json.dumps({
        "results": [{"outputText": output_text}]
    }).encode()
    return {"body": io.BytesIO(body_bytes)}


def _make_table(items=None):
    """Helper to build a mock DynamoDB table resource."""
    table = MagicMock()
    table.query.return_value = {"Items": items or []}
    table.scan.return_value = {"Items": items or []}
    return table


class TestNLSearchServiceSearch:
    """Tests for NLSearchService.search() end-to-end."""

    def test_search_with_platform_filter(self):
        """Bedrock returns platform filter → GSI1 query is used."""
        bedrock_output = json.dumps({"platform": "devpost"})
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        items = [{"id": "1", "title": "Hack A", "platform": "devpost"}]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("show me devpost hackathons")

        assert result["count"] == 1
        assert result["items"] == items
        assert result["filter"] == {"platform": "devpost"}
        table.query.assert_called_once()

    def test_search_with_status_filter(self):
        """Bedrock returns status filter → GSI2 query is used."""
        bedrock_output = json.dumps({"status": "upcoming"})
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        items = [{"id": "2", "title": "Hack B", "status": "upcoming"}]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("upcoming hackathons")

        assert result["count"] == 1
        assert result["filter"] == {"status": "upcoming"}
        table.query.assert_called_once()

    def test_search_fallback_to_scan(self):
        """Bedrock returns only min_priority → table scan with post-filter."""
        bedrock_output = json.dumps({"min_priority": 70})
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        items = [
            {"id": "1", "title": "High", "priority_score": 80, "SK": "METADATA"},
            {"id": "2", "title": "Low", "priority_score": 50, "SK": "METADATA"},
        ]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("high priority hackathons")

        # Only the item with priority_score >= 70 should be returned
        assert result["count"] == 1
        assert result["items"][0]["id"] == "1"

    def test_search_with_difficulty_filter(self):
        """Bedrock returns difficulty → post-filter applied."""
        bedrock_output = json.dumps({"difficulty": "hard"})
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        items = [
            {"id": "1", "title": "Easy one", "difficulty": "easy", "SK": "METADATA"},
            {"id": "2", "title": "Hard one", "difficulty": "hard", "SK": "METADATA"},
        ]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("hard hackathons")

        assert result["count"] == 1
        assert result["items"][0]["id"] == "2"

    def test_search_with_date_range_and_platform(self):
        """Bedrock returns platform + date range → GSI1 with range key condition."""
        bedrock_output = json.dumps({
            "platform": "mlh",
            "date_from": "2024-06-01",
            "date_to": "2024-12-31",
        })
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        items = [{"id": "3", "title": "MLH Hack", "platform": "mlh"}]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("MLH hackathons in second half of 2024")

        assert result["count"] == 1
        assert result["filter"]["platform"] == "mlh"
        assert result["filter"]["date_from"] == "2024-06-01"
        table.query.assert_called_once()


class TestNLSearchServiceErrorHandling:
    """Tests for error handling and unparseable queries."""

    def test_unparseable_query_raises_error(self):
        """When Bedrock returns an error response, NLSearchError is raised."""
        bedrock_output = json.dumps({
            "error": "unparseable",
            "reason": "Query is too vague to extract meaningful filters",
        })
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(bedrock_output)

        table = _make_table()
        service = NLSearchService(table=table, bedrock_client=bedrock_client)

        with pytest.raises(NLSearchError) as exc_info:
            service.search("asdfghjkl gibberish")

        assert "Could not interpret query" in str(exc_info.value)
        assert exc_info.value.reason == "Query is too vague to extract meaningful filters"

    def test_invalid_json_response_raises_error(self):
        """When Bedrock returns non-JSON text, NLSearchError is raised."""
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(
            "I cannot understand that query"
        )

        table = _make_table()
        service = NLSearchService(table=table, bedrock_client=bedrock_client)

        with pytest.raises(NLSearchError) as exc_info:
            service.search("???")

        assert "not valid JSON" in str(exc_info.value)

    def test_empty_query_raises_value_error(self):
        """Empty query raises ValueError."""
        table = _make_table()
        bedrock_client = MagicMock()
        service = NLSearchService(table=table, bedrock_client=bedrock_client)

        with pytest.raises(ValueError, match="Query must not be empty"):
            service.search("")

    def test_whitespace_only_query_raises_value_error(self):
        """Whitespace-only query raises ValueError."""
        table = _make_table()
        bedrock_client = MagicMock()
        service = NLSearchService(table=table, bedrock_client=bedrock_client)

        with pytest.raises(ValueError, match="Query must not be empty"):
            service.search("   ")

    def test_malformed_bedrock_response_structure(self):
        """Unexpected Bedrock response structure raises NLSearchError."""
        body_bytes = json.dumps({"unexpected": "structure"}).encode()
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = {"body": io.BytesIO(body_bytes)}

        table = _make_table()
        service = NLSearchService(table=table, bedrock_client=bedrock_client)

        with pytest.raises(NLSearchError) as exc_info:
            service.search("something")

        assert "not valid JSON" in str(exc_info.value)

    def test_response_with_markdown_fencing(self):
        """JSON wrapped in markdown code fencing is parsed correctly."""
        fenced_output = '```json\n{"platform": "devpost"}\n```'
        bedrock_client = MagicMock()
        bedrock_client.invoke_model.return_value = _make_bedrock_response(fenced_output)

        items = [{"id": "1", "title": "Hack", "platform": "devpost"}]
        table = _make_table(items)

        service = NLSearchService(table=table, bedrock_client=bedrock_client)
        result = service.search("devpost events")

        assert result["filter"] == {"platform": "devpost"}
        assert result["count"] == 1
