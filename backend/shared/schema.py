"""Schema validation for the canonical HackathonRecord.

Provides validation functions used by scrapers, Telegram bot, and API handlers
to ensure data conforms to the expected schema before storage.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class ValidationError:
    """A single validation failure."""

    field: str
    message: str


@dataclass
class ValidationResult:
    """Result of schema validation."""

    is_valid: bool
    errors: list[ValidationError]


def validate_hackathon_schema(data: dict[str, Any]) -> ValidationResult:
    """Validate a dict against the canonical HackathonRecord schema.

    Checks:
      - title: must be a non-empty string
      - organizer: must be a non-empty string
      - deadline: must be a valid datetime (string parseable or datetime object)
      - source_platforms: must be a non-empty list of strings
      - source_urls: must be a non-empty list of strings

    Args:
        data: Dictionary of hackathon fields to validate.

    Returns:
        ValidationResult with is_valid=True if all checks pass,
        otherwise is_valid=False with a list of errors.
    """
    errors: list[ValidationError] = []

    # Title validation
    title = data.get("title")
    if not title or not isinstance(title, str) or not title.strip():
        errors.append(ValidationError(
            field="title",
            message="title is required and must be a non-empty string",
        ))

    # Organizer validation
    organizer = data.get("organizer")
    if not organizer or not isinstance(organizer, str) or not organizer.strip():
        errors.append(ValidationError(
            field="organizer",
            message="organizer is required and must be a non-empty string",
        ))

    # Deadline validation
    deadline = data.get("deadline")
    if deadline is None:
        errors.append(ValidationError(
            field="deadline",
            message="deadline is required",
        ))
    elif isinstance(deadline, str):
        try:
            datetime.fromisoformat(deadline)
        except (ValueError, TypeError):
            errors.append(ValidationError(
                field="deadline",
                message="deadline must be a valid ISO 8601 datetime string",
            ))
    elif not isinstance(deadline, datetime):
        errors.append(ValidationError(
            field="deadline",
            message="deadline must be a datetime object or ISO 8601 string",
        ))

    # Source platforms validation
    source_platforms = data.get("source_platforms")
    if not source_platforms or not isinstance(source_platforms, list) or len(source_platforms) == 0:
        errors.append(ValidationError(
            field="source_platforms",
            message="source_platforms is required and must be a non-empty list",
        ))
    elif not all(isinstance(p, str) and p.strip() for p in source_platforms):
        errors.append(ValidationError(
            field="source_platforms",
            message="all source_platforms entries must be non-empty strings",
        ))

    # Source URLs validation
    source_urls = data.get("source_urls")
    if not source_urls or not isinstance(source_urls, list) or len(source_urls) == 0:
        errors.append(ValidationError(
            field="source_urls",
            message="source_urls is required and must be a non-empty list",
        ))
    elif not all(isinstance(u, str) and u.strip() for u in source_urls):
        errors.append(ValidationError(
            field="source_urls",
            message="all source_urls entries must be non-empty strings",
        ))

    return ValidationResult(is_valid=len(errors) == 0, errors=errors)


def validate_priority_score(score: Any) -> bool:
    """Validate that a priority score is an integer in [0, 100]."""
    if not isinstance(score, int):
        return False
    return 0 <= score <= 100


def validate_difficulty(difficulty: Any) -> bool:
    """Validate that difficulty is one of the allowed values."""
    valid_values = {"easy", "medium", "hard"}
    if isinstance(difficulty, str):
        return difficulty in valid_values
    return False
