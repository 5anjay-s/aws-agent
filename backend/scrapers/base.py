"""Base scraper with strategy cascade logic.

Defines the BaseScraper abstract base class that all platform scrapers extend,
and the strategy cascade logic (API → BeautifulSoup → Playwright).
"""

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

import boto3
from botocore.exceptions import ClientError

from backend.shared.models import HackathonRecord
from backend.shared.robots import is_path_allowed

logger = logging.getLogger(__name__)


class ScraperStrategy(Enum):
    """Scraping strategy in order of preference."""

    API = "api"
    BEAUTIFULSOUP = "beautifulsoup"
    PLAYWRIGHT = "playwright"


@dataclass
class PlatformConfig:
    """Configuration for a scraping platform."""

    name: str
    base_url: str
    has_api: bool = False
    api_endpoint: Optional[str] = None
    scrape_paths: list[str] = None

    def __post_init__(self):
        if self.scrape_paths is None:
            self.scrape_paths = []


class UnrecoverableError(Exception):
    """Raised when scraping fails in a way that cannot be retried."""

    def __init__(self, message: str, raw_html: Optional[str] = None):
        super().__init__(message)
        self.raw_html = raw_html


def select_strategy(
    platform_config: PlatformConfig, html_result: Optional[dict] = None
) -> ScraperStrategy:
    """Select scraping strategy based on platform capabilities and prior results.

    Strategy cascade:
      1. If platform has an API → use API
      2. If no API and no prior HTML result → try BeautifulSoup
      3. If HTML result has missing fields → fall back to Playwright
      4. Otherwise → stick with BeautifulSoup

    Args:
        platform_config: Configuration for the target platform.
        html_result: Result from a prior BeautifulSoup attempt (if any).
            Should contain a "missing_fields" key if fields were missing.

    Returns:
        The selected ScraperStrategy.
    """
    if platform_config.has_api:
        return ScraperStrategy.API
    if html_result is None:
        return ScraperStrategy.BEAUTIFULSOUP
    if html_result.get("missing_fields"):
        return ScraperStrategy.PLAYWRIGHT
    return ScraperStrategy.BEAUTIFULSOUP


def log_raw_html_to_s3(
    platform: str,
    raw_html: str,
    bucket_name: Optional[str] = None,
) -> Optional[str]:
    """Log raw HTML to S3 on unrecoverable errors.

    Key format: errors/<platform>/<timestamp>.html

    Args:
        platform: The platform name (e.g., "devpost").
        raw_html: The raw HTML content to log.
        bucket_name: S3 bucket name. Defaults to env var or "hackops-error-logs".

    Returns:
        The S3 key if successful, None otherwise.
    """
    import os

    if bucket_name is None:
        bucket_name = os.environ.get("ERROR_LOG_BUCKET", "hackops-error-logs")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    key = f"errors/{platform}/{timestamp}.html"

    try:
        s3_client = boto3.client("s3")
        s3_client.put_object(
            Bucket=bucket_name,
            Key=key,
            Body=raw_html.encode("utf-8"),
            ContentType="text/html",
        )
        logger.info("Logged raw HTML to s3://%s/%s", bucket_name, key)
        return key
    except ClientError as e:
        logger.error("Failed to log raw HTML to S3: %s", e)
        return None


class BaseScraper(ABC):
    """Abstract base class for platform scrapers.

    Each platform scraper must implement the `scrape()` method.
    The base class provides:
      - Strategy selection via `select_strategy()`
      - robots.txt compliance checking
      - Error handling with S3 logging on unrecoverable failures
    """

    def __init__(self, config: PlatformConfig):
        """Initialize the scraper with platform configuration.

        Args:
            config: Platform-specific configuration.
        """
        self.config = config

    def check_robots(self, path: str) -> bool:
        """Check if a path is allowed by the platform's robots.txt.

        Args:
            path: URL path to check.

        Returns:
            True if allowed, False if disallowed.
        """
        allowed = is_path_allowed(self.config.base_url, path)
        if not allowed:
            logger.warning(
                "robots.txt disallows path %s on %s — skipping",
                path,
                self.config.base_url,
            )
        return allowed

    def get_strategy(self, html_result: Optional[dict] = None) -> ScraperStrategy:
        """Get the appropriate scraping strategy for this platform.

        Args:
            html_result: Prior HTML scraping result (if any).

        Returns:
            The selected ScraperStrategy.
        """
        return select_strategy(self.config, html_result)

    def handle_unrecoverable_error(self, error: UnrecoverableError) -> list[HackathonRecord]:
        """Handle an unrecoverable scraping error.

        Logs raw HTML to S3, emits structured error, and returns empty list.

        Args:
            error: The unrecoverable error with optional raw HTML.

        Returns:
            Empty list of HackathonRecord.
        """
        if error.raw_html:
            log_raw_html_to_s3(self.config.name, error.raw_html)

        # Emit structured error event
        logger.error(
            json.dumps({
                "event": "scraper_unrecoverable_error",
                "platform": self.config.name,
                "error": str(error),
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        )

        return []

    @abstractmethod
    def scrape(self) -> list[HackathonRecord]:
        """Scrape the platform and return hackathon records.

        Must be implemented by each platform scraper.

        Returns:
            A list of HackathonRecord instances conforming to the canonical schema.
            Returns an empty list on unrecoverable errors (after logging to S3).
        """
        ...
