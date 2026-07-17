"""Unit tests for the Telegram Bot webhook handler."""

import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from backend.telegram.handler import (
    _create_hackathon_record,
    _format_validation_errors,
    _has_document,
    _has_photo,
    _parse_nova_response,
    _prepare_validation_data,
    handler,
)
from backend.shared.schema import ValidationError, ValidationResult


class TestMessageTypeDetection:
    """Tests for message type detection helpers."""

    def test_has_document_with_pdf(self):
        message = {"document": {"file_id": "abc123", "mime_type": "application/pdf"}}
        assert _has_document(message) is True

    def test_has_document_with_non_pdf(self):
        message = {"document": {"file_id": "abc123", "mime_type": "application/zip"}}
        assert _has_document(message) is False

    def test_has_document_without_document(self):
        message = {"text": "hello"}
        assert _has_document(message) is False

    def test_has_photo_with_photos(self):
        message = {"photo": [{"file_id": "photo1", "width": 100, "height": 100}]}
        assert _has_photo(message) is True

    def test_has_photo_empty(self):
        message = {"photo": []}
        assert _has_photo(message) is False

    def test_has_photo_missing(self):
        message = {"text": "hello"}
        assert _has_photo(message) is False


class TestNovaResponseParsing:
    """Tests for Nova Lite response parsing."""

    def test_parse_valid_response(self):
        response_body = {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": json.dumps({
                                "title": "HackAI 2025",
                                "organizer": "TechCo",
                                "deadline": "2025-03-15T00:00:00",
                            })
                        }
                    ]
                }
            }
        }
        result = _parse_nova_response(response_body)
        assert result is not None
        assert result["title"] == "HackAI 2025"
        assert result["organizer"] == "TechCo"

    def test_parse_response_with_markdown_fencing(self):
        response_body = {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '```json\n{"title": "HackAI", "organizer": "Org"}\n```'
                        }
                    ]
                }
            }
        }
        result = _parse_nova_response(response_body)
        assert result is not None
        assert result["title"] == "HackAI"

    def test_parse_invalid_json(self):
        response_body = {
            "output": {
                "message": {
                    "content": [{"text": "This is not JSON"}]
                }
            }
        }
        result = _parse_nova_response(response_body)
        assert result is None

    def test_parse_missing_content(self):
        response_body = {"output": {}}
        result = _parse_nova_response(response_body)
        assert result is None


class TestPrepareValidationData:
    """Tests for validation data preparation."""

    def test_adds_source_platforms_when_missing(self):
        data = {"title": "Hack", "organizer": "Org", "deadline": "2025-01-01"}
        result = _prepare_validation_data(data)
        assert result["source_platforms"] == ["telegram"]

    def test_adds_source_urls_from_source_url(self):
        data = {
            "title": "Hack",
            "organizer": "Org",
            "deadline": "2025-01-01",
            "source_url": "https://example.com/hack",
        }
        result = _prepare_validation_data(data)
        assert result["source_urls"] == ["https://example.com/hack"]
        assert "source_url" not in result

    def test_adds_default_source_urls_when_missing(self):
        data = {"title": "Hack", "organizer": "Org", "deadline": "2025-01-01"}
        result = _prepare_validation_data(data)
        assert result["source_urls"] == ["telegram://direct-submission"]

    def test_preserves_existing_source_platforms(self):
        data = {
            "title": "Hack",
            "organizer": "Org",
            "deadline": "2025-01-01",
            "source_platforms": ["devpost"],
            "source_urls": ["https://devpost.com/hack"],
        }
        result = _prepare_validation_data(data)
        assert result["source_platforms"] == ["devpost"]


class TestFormatValidationErrors:
    """Tests for validation error formatting."""

    def test_format_single_error(self):
        result = ValidationResult(
            is_valid=False,
            errors=[ValidationError(field="title", message="title is required")],
        )
        msg = _format_validation_errors(result)
        assert "title" in msg
        assert "title is required" in msg
        assert "❌" in msg

    def test_format_multiple_errors(self):
        result = ValidationResult(
            is_valid=False,
            errors=[
                ValidationError(field="title", message="title is required"),
                ValidationError(field="deadline", message="deadline is required"),
            ],
        )
        msg = _format_validation_errors(result)
        assert "title" in msg
        assert "deadline" in msg
        assert msg.count("•") == 2


class TestCreateHackathonRecord:
    """Tests for HackathonRecord creation from validated data."""

    def test_creates_record_with_all_fields(self):
        data = {
            "title": "HackAI 2025",
            "organizer": "TechCo",
            "deadline": "2025-03-15T00:00:00",
            "source_platforms": ["telegram"],
            "source_urls": ["telegram://direct-submission"],
            "description": "An AI hackathon",
            "themes": ["AI", "ML"],
        }
        record = _create_hackathon_record(data)
        assert record.title == "HackAI 2025"
        assert record.organizer == "TechCo"
        assert record.deadline == datetime(2025, 3, 15)
        assert record.source_platforms == ["telegram"]
        assert record.description == "An AI hackathon"
        assert record.themes == ["AI", "ML"]
        assert record.id  # UUID is generated
        assert record.PK == f"HACKATHON#{record.id}"

    def test_creates_record_with_minimal_fields(self):
        data = {
            "title": "Hack",
            "organizer": "Org",
            "deadline": "2025-01-01T00:00:00",
            "source_platforms": ["telegram"],
            "source_urls": ["telegram://direct-submission"],
        }
        record = _create_hackathon_record(data)
        assert record.title == "Hack"
        assert record.organizer == "Org"
        assert record.description == ""
        assert record.themes == []


class TestWebhookHandler:
    """Integration tests for the main webhook handler."""

    @patch("backend.telegram.handler._send_reply")
    @patch("backend.telegram.handler._trigger_enrichment")
    @patch("backend.telegram.handler._store_record")
    @patch("backend.telegram.handler._invoke_nova_lite_text")
    def test_successful_text_message(
        self, mock_nova, mock_store, mock_enrich, mock_reply
    ):
        mock_nova.return_value = {
            "title": "AI Hack 2025",
            "organizer": "Google",
            "deadline": "2025-06-01T00:00:00",
            "source_url": "https://aihack.com",
        }

        event = {
            "body": json.dumps({
                "message": {
                    "chat": {"id": 12345},
                    "text": "Check out AI Hack 2025 by Google, deadline June 1 2025",
                }
            })
        }

        result = handler(event, None)

        assert result["statusCode"] == 200
        mock_store.assert_called_once()
        mock_enrich.assert_called_once()
        mock_reply.assert_called_once()
        reply_text = mock_reply.call_args[0][1]
        assert "✅" in reply_text
        assert "AI Hack 2025" in reply_text

    @patch("backend.telegram.handler._send_reply")
    @patch("backend.telegram.handler._invoke_nova_lite_text")
    def test_failed_validation_replies_errors(self, mock_nova, mock_reply):
        # Missing organizer and deadline
        mock_nova.return_value = {
            "title": "Some Hack",
            "organizer": None,
            "deadline": None,
        }

        event = {
            "body": json.dumps({
                "message": {
                    "chat": {"id": 12345},
                    "text": "hackathon happening",
                }
            })
        }

        result = handler(event, None)

        assert result["statusCode"] == 200
        mock_reply.assert_called_once()
        reply_text = mock_reply.call_args[0][1]
        assert "❌" in reply_text
        assert "organizer" in reply_text

    @patch("backend.telegram.handler._send_reply")
    @patch("backend.telegram.handler._invoke_nova_lite_text")
    def test_extraction_failure_replies_error(self, mock_nova, mock_reply):
        mock_nova.return_value = None

        event = {
            "body": json.dumps({
                "message": {
                    "chat": {"id": 12345},
                    "text": "random text",
                }
            })
        }

        result = handler(event, None)

        assert result["statusCode"] == 200
        mock_reply.assert_called_once()
        reply_text = mock_reply.call_args[0][1]
        assert "Could not extract" in reply_text

    def test_no_message_in_update(self):
        event = {"body": json.dumps({"update_id": 123})}
        result = handler(event, None)
        assert result["statusCode"] == 200

    @patch("backend.telegram.handler._send_reply")
    @patch("backend.telegram.handler._trigger_enrichment")
    @patch("backend.telegram.handler._store_record")
    @patch("backend.telegram.handler._invoke_nova_lite_multimodal")
    @patch("backend.telegram.handler._download_telegram_file")
    def test_photo_message_uses_multimodal(
        self, mock_download, mock_nova, mock_store, mock_enrich, mock_reply
    ):
        mock_download.return_value = b"fake_image_bytes"
        mock_nova.return_value = {
            "title": "Photo Hack",
            "organizer": "PhotoOrg",
            "deadline": "2025-07-01T00:00:00",
        }

        event = {
            "body": json.dumps({
                "message": {
                    "chat": {"id": 12345},
                    "photo": [
                        {"file_id": "small", "width": 100, "height": 100},
                        {"file_id": "large", "width": 800, "height": 600},
                    ],
                    "caption": "Check this hackathon",
                }
            })
        }

        result = handler(event, None)

        assert result["statusCode"] == 200
        mock_download.assert_called_once_with("large")
        mock_nova.assert_called_once()
        mock_store.assert_called_once()
        reply_text = mock_reply.call_args[0][1]
        assert "Photo Hack" in reply_text

    @patch("backend.telegram.handler._send_reply")
    @patch("backend.telegram.handler._trigger_enrichment")
    @patch("backend.telegram.handler._store_record")
    @patch("backend.telegram.handler._invoke_nova_lite_multimodal")
    @patch("backend.telegram.handler._download_telegram_file")
    def test_pdf_document_uses_multimodal(
        self, mock_download, mock_nova, mock_store, mock_enrich, mock_reply
    ):
        mock_download.return_value = b"fake_pdf_bytes"
        mock_nova.return_value = {
            "title": "PDF Hack",
            "organizer": "PDFOrg",
            "deadline": "2025-08-01T00:00:00",
        }

        event = {
            "body": json.dumps({
                "message": {
                    "chat": {"id": 12345},
                    "document": {
                        "file_id": "doc123",
                        "mime_type": "application/pdf",
                    },
                }
            })
        }

        result = handler(event, None)

        assert result["statusCode"] == 200
        mock_download.assert_called_once_with("doc123")
        mock_store.assert_called_once()
        reply_text = mock_reply.call_args[0][1]
        assert "PDF Hack" in reply_text
