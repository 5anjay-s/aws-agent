"""Telegram Bot webhook handler for HackOps AI.

Processes incoming Telegram messages (text, images, PDFs) via a Lambda function
triggered by API Gateway. Extracts hackathon details using Amazon Nova Lite
(multimodal) via Bedrock, validates against the canonical schema, stores valid
records in DynamoDB, and triggers enrichment.

Environment variables:
    TELEGRAM_BOT_TOKEN: Bot API token for sending replies.
    DYNAMODB_TABLE_NAME: Name of the DynamoDB hackathons table.
"""

import base64
import json
import logging
import os
import uuid
from datetime import datetime
from typing import Any, Optional

import boto3
import requests

from backend.shared.dynamo import get_table, put_item
from backend.shared.models import HackathonRecord
from backend.shared.schema import ValidationResult, validate_hackathon_schema

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# Nova Lite model for text and multimodal extraction
NOVA_LITE_MODEL_ID = "amazon.nova-lite-v1:0"

# Telegram API base URL
TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}"

# Extraction prompt for text messages
TEXT_EXTRACTION_PROMPT = """\
You are an AI assistant that extracts hackathon event details from user messages.

Extract the following fields from the message below. Return a JSON object with exactly these fields:
- "title": The hackathon name/title (string, required)
- "organizer": The organization or company running the hackathon (string, required)
- "deadline": The submission deadline in ISO 8601 format (string, required)
- "description": A brief description of the hackathon (string, optional)
- "prizes": Prize information (string, optional)
- "eligibility": Who can participate (string, optional)
- "themes": List of themes or tracks (list of strings, optional)
- "source_url": The URL where this hackathon was found (string, optional)

If a required field cannot be determined from the message, set it to null.
Respond ONLY with a valid JSON object. Do not include any other text or markdown formatting.

User message:
{message_text}
"""

# Extraction prompt for multimodal (image/PDF) messages
MULTIMODAL_EXTRACTION_PROMPT = """\
You are an AI assistant that extracts hackathon event details from images and documents.

Analyze the provided image/document and extract the following fields. Return a JSON object with exactly these fields:
- "title": The hackathon name/title (string, required)
- "organizer": The organization or company running the hackathon (string, required)
- "deadline": The submission deadline in ISO 8601 format (string, required)
- "description": A brief description of the hackathon (string, optional)
- "prizes": Prize information (string, optional)
- "eligibility": Who can participate (string, optional)
- "themes": List of themes or tracks (list of strings, optional)
- "source_url": The URL where this hackathon was found (string, optional)

If a required field cannot be determined from the content, set it to null.
Respond ONLY with a valid JSON object. Do not include any other text or markdown formatting.
"""


def handler(event: dict, context: Any) -> dict:
    """Lambda handler for Telegram webhook.

    Processes incoming Telegram updates, extracts hackathon details,
    validates them, and either stores the record or replies with errors.

    Args:
        event: API Gateway event containing the Telegram update in the body.
        context: Lambda context (unused).

    Returns:
        API Gateway response dict with statusCode 200.
    """
    try:
        body = event.get("body", "{}")
        if isinstance(body, str):
            update = json.loads(body)
        else:
            update = body

        logger.info("Received Telegram update: %s", json.dumps(update, default=str))

        message = update.get("message")
        if not message:
            logger.info("No message in update, skipping")
            return _api_response(200, {"ok": True})

        chat_id = message["chat"]["id"]

        # Determine message type and extract accordingly
        if _has_document(message) or _has_photo(message):
            extracted = _handle_multimodal_message(message)
        elif message.get("text"):
            extracted = _handle_text_message(message)
        else:
            _send_reply(chat_id, "⚠️ Please send a text message, image, or PDF with hackathon details.")
            return _api_response(200, {"ok": True})

        if extracted is None:
            _send_reply(chat_id, "❌ Could not extract hackathon details from your message. Please try again with more information.")
            return _api_response(200, {"ok": True})

        # Prepare data for validation
        validation_data = _prepare_validation_data(extracted)

        # Validate against canonical schema
        validation_result = validate_hackathon_schema(validation_data)

        if not validation_result.is_valid:
            error_message = _format_validation_errors(validation_result)
            _send_reply(chat_id, error_message)
            return _api_response(200, {"ok": True})

        # Store the record in DynamoDB
        record = _create_hackathon_record(validation_data)
        _store_record(record)

        # Trigger enrichment
        _trigger_enrichment(record.id)

        _send_reply(chat_id, f"✅ Added: {record.title}")
        return _api_response(200, {"ok": True})

    except Exception as e:
        logger.error("Error processing Telegram webhook: %s", str(e), exc_info=True)
        return _api_response(200, {"ok": True})


def _has_document(message: dict) -> bool:
    """Check if the message contains a document (PDF)."""
    doc = message.get("document")
    if doc and doc.get("mime_type", "").startswith("application/pdf"):
        return True
    return False


def _has_photo(message: dict) -> bool:
    """Check if the message contains a photo."""
    return bool(message.get("photo"))


def _handle_text_message(message: dict) -> Optional[dict]:
    """Extract hackathon details from a text message using Nova Lite.

    Args:
        message: Telegram message dict containing 'text' field.

    Returns:
        Extracted hackathon data dict, or None if extraction fails.
    """
    text = message.get("text", "")
    if not text.strip():
        return None

    prompt = TEXT_EXTRACTION_PROMPT.format(message_text=text)
    return _invoke_nova_lite_text(prompt)


def _handle_multimodal_message(message: dict) -> Optional[dict]:
    """Extract hackathon details from an image or PDF using Nova Lite multimodal.

    Downloads the file from Telegram servers and sends it to Nova Lite's
    multimodal endpoint for content extraction.

    Args:
        message: Telegram message dict containing 'photo' or 'document'.

    Returns:
        Extracted hackathon data dict, or None if extraction fails.
    """
    file_id = _get_file_id(message)
    if not file_id:
        return None

    # Download the file from Telegram
    file_bytes = _download_telegram_file(file_id)
    if not file_bytes:
        return None

    # Determine media type
    media_type = _get_media_type(message)

    # Get caption if available (provides additional context)
    caption = message.get("caption", "")

    return _invoke_nova_lite_multimodal(file_bytes, media_type, caption)


def _get_file_id(message: dict) -> Optional[str]:
    """Get the file_id from a photo or document message."""
    if message.get("document"):
        return message["document"]["file_id"]
    if message.get("photo"):
        # Photos come as array of sizes; pick the largest
        photos = message["photo"]
        return photos[-1]["file_id"] if photos else None
    return None


def _get_media_type(message: dict) -> str:
    """Determine the media type of the attachment."""
    if message.get("document"):
        mime = message["document"].get("mime_type", "application/pdf")
        return mime
    return "image/jpeg"


def _download_telegram_file(file_id: str) -> Optional[bytes]:
    """Download a file from Telegram servers.

    Uses the Telegram Bot API to get the file path, then downloads the content.

    Args:
        file_id: Telegram file identifier.

    Returns:
        File content as bytes, or None if download fails.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    base_url = TELEGRAM_API_BASE.format(token=token)

    try:
        # Get file path from Telegram API
        response = requests.get(
            f"{base_url}/getFile",
            params={"file_id": file_id},
            timeout=30,
        )
        response.raise_for_status()
        result = response.json()

        if not result.get("ok"):
            logger.error("Telegram getFile failed: %s", result)
            return None

        file_path = result["result"]["file_path"]

        # Download the file
        download_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
        file_response = requests.get(download_url, timeout=60)
        file_response.raise_for_status()

        return file_response.content

    except Exception as e:
        logger.error("Failed to download Telegram file: %s", str(e))
        return None


def _invoke_nova_lite_text(prompt: str) -> Optional[dict]:
    """Invoke Nova Lite for text-based hackathon extraction.

    Args:
        prompt: The formatted extraction prompt.

    Returns:
        Parsed JSON dict of extracted hackathon fields, or None on failure.
    """
    try:
        bedrock_client = boto3.client("bedrock-runtime")

        body = json.dumps({
            "messages": [
                {
                    "role": "user",
                    "content": [{"text": prompt}],
                }
            ],
            "inferenceConfig": {
                "maxTokens": 1024,
                "temperature": 0.2,
                "topP": 0.9,
            },
        })

        response = bedrock_client.invoke_model(
            modelId=NOVA_LITE_MODEL_ID,
            body=body,
        )

        response_body = json.loads(response["body"].read())
        return _parse_nova_response(response_body)

    except Exception as e:
        logger.error("Nova Lite text invocation failed: %s", str(e))
        return None


def _invoke_nova_lite_multimodal(
    file_bytes: bytes, media_type: str, caption: str = ""
) -> Optional[dict]:
    """Invoke Nova Lite multimodal for image/PDF hackathon extraction.

    Args:
        file_bytes: Raw file content bytes.
        media_type: MIME type of the file (e.g., 'image/jpeg', 'application/pdf').
        caption: Optional caption text providing additional context.

    Returns:
        Parsed JSON dict of extracted hackathon fields, or None on failure.
    """
    try:
        bedrock_client = boto3.client("bedrock-runtime")

        # Build the content blocks for multimodal input
        content_blocks = []

        # Map media types for Nova Lite
        # Nova Lite supports image types: jpeg, png, gif, webp
        # For PDFs, we use the document format
        if media_type.startswith("application/pdf"):
            content_blocks.append({
                "document": {
                    "format": "pdf",
                    "name": "hackathon_document",
                    "source": {
                        "bytes": base64.b64encode(file_bytes).decode("utf-8"),
                    },
                },
            })
        else:
            # Image format: strip 'image/' prefix
            image_format = media_type.split("/")[-1] if "/" in media_type else "jpeg"
            # Map common formats
            format_map = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif", "webp": "webp"}
            image_format = format_map.get(image_format, "jpeg")

            content_blocks.append({
                "image": {
                    "format": image_format,
                    "source": {
                        "bytes": base64.b64encode(file_bytes).decode("utf-8"),
                    },
                },
            })

        # Add the extraction prompt
        prompt_text = MULTIMODAL_EXTRACTION_PROMPT
        if caption:
            prompt_text += f"\n\nAdditional context from user: {caption}"

        content_blocks.append({"text": prompt_text})

        body = json.dumps({
            "messages": [
                {
                    "role": "user",
                    "content": content_blocks,
                }
            ],
            "inferenceConfig": {
                "maxTokens": 1024,
                "temperature": 0.2,
                "topP": 0.9,
            },
        })

        response = bedrock_client.invoke_model(
            modelId=NOVA_LITE_MODEL_ID,
            body=body,
        )

        response_body = json.loads(response["body"].read())
        return _parse_nova_response(response_body)

    except Exception as e:
        logger.error("Nova Lite multimodal invocation failed: %s", str(e))
        return None


def _parse_nova_response(response_body: dict) -> Optional[dict]:
    """Parse the Nova Lite response body to extract the JSON result.

    Nova Lite uses the Messages API format with output in:
    response_body["output"]["message"]["content"][0]["text"]

    Args:
        response_body: Parsed JSON response from Bedrock.

    Returns:
        Extracted hackathon data dict, or None if parsing fails.
    """
    try:
        output_text = response_body["output"]["message"]["content"][0]["text"]
    except (KeyError, IndexError) as e:
        logger.error("Unexpected Nova Lite response structure: %s", str(e))
        return None

    # Strip markdown fencing if present
    text = output_text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    try:
        result = json.loads(text)
        return result
    except json.JSONDecodeError as e:
        logger.error("Failed to parse JSON from Nova Lite response: %s", str(e))
        return None


def _prepare_validation_data(extracted: dict) -> dict:
    """Prepare extracted data for schema validation.

    Ensures the data has the fields expected by validate_hackathon_schema,
    including source_platforms and source_urls.

    Args:
        extracted: Raw extracted data from Nova Lite.

    Returns:
        Data dict ready for validation.
    """
    data = dict(extracted)

    # Ensure source_platforms is set for Telegram ingestion
    if "source_platforms" not in data or not data["source_platforms"]:
        data["source_platforms"] = ["telegram"]

    # Ensure source_urls is populated
    if "source_urls" not in data or not data["source_urls"]:
        source_url = data.pop("source_url", None)
        if source_url:
            data["source_urls"] = [source_url]
        else:
            data["source_urls"] = ["telegram://direct-submission"]

    return data


def _format_validation_errors(validation_result: ValidationResult) -> str:
    """Format validation errors into a user-friendly Telegram reply.

    Args:
        validation_result: The ValidationResult with errors.

    Returns:
        Formatted error message string.
    """
    lines = ["❌ Could not add hackathon. The following fields are missing or invalid:\n"]
    for error in validation_result.errors:
        lines.append(f"• {error.field}: {error.message}")
    lines.append("\nPlease resend with the missing information.")
    return "\n".join(lines)


def _create_hackathon_record(data: dict) -> HackathonRecord:
    """Create a HackathonRecord from validated extraction data.

    Args:
        data: Validated hackathon data dict.

    Returns:
        A new HackathonRecord instance.
    """
    record_id = str(uuid.uuid4())
    now = datetime.utcnow()

    # Parse deadline if it's a string
    deadline = data.get("deadline")
    if isinstance(deadline, str):
        try:
            deadline = datetime.fromisoformat(deadline)
        except ValueError:
            deadline = None

    record = HackathonRecord(
        id=record_id,
        title=data["title"],
        organizer=data["organizer"],
        source_platforms=data.get("source_platforms", ["telegram"]),
        source_urls=data.get("source_urls", ["telegram://direct-submission"]),
        deadline=deadline,
        description=data.get("description", ""),
        prizes=data.get("prizes"),
        eligibility=data.get("eligibility"),
        themes=data.get("themes", []),
        created_at=now,
        updated_at=now,
    )

    return record


def _store_record(record: HackathonRecord) -> None:
    """Store a HackathonRecord in DynamoDB.

    Args:
        record: The HackathonRecord to persist.
    """
    table_name = os.environ.get("DYNAMODB_TABLE_NAME", "hackops-hackathons")
    table = get_table(table_name)
    item = record.to_dynamo_item()
    put_item(table, item)
    logger.info("Stored hackathon record: %s (id=%s)", record.title, record.id)


def _trigger_enrichment(record_id: str) -> None:
    """Trigger the enrichment service for a new record.

    Invokes the enrichment Lambda asynchronously via Lambda invoke.

    Args:
        record_id: The ID of the record to enrich.
    """
    try:
        lambda_client = boto3.client("lambda")
        enrichment_function = os.environ.get("ENRICHMENT_FUNCTION_NAME", "hackops-enrichment")

        lambda_client.invoke(
            FunctionName=enrichment_function,
            InvocationType="Event",  # Asynchronous invocation
            Payload=json.dumps({"record_id": record_id}),
        )
        logger.info("Triggered enrichment for record: %s", record_id)
    except Exception as e:
        # Enrichment failure should not block the response
        logger.error("Failed to trigger enrichment for %s: %s", record_id, str(e))


def _send_reply(chat_id: int, text: str) -> None:
    """Send a reply message to the Telegram user.

    Args:
        chat_id: Telegram chat ID to reply to.
        text: Message text to send.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    url = f"{TELEGRAM_API_BASE.format(token=token)}/sendMessage"

    try:
        response = requests.post(
            url,
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
        if not response.ok:
            logger.error("Failed to send Telegram reply: %s", response.text)
    except Exception as e:
        logger.error("Error sending Telegram reply: %s", str(e))


def _api_response(status_code: int, body: dict) -> dict:
    """Build an API Gateway response dict.

    Args:
        status_code: HTTP status code.
        body: Response body dict to serialize as JSON.

    Returns:
        API Gateway proxy response dict.
    """
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }
