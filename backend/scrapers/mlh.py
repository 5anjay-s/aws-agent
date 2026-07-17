"""MLH (Major League Hacking) scraper implementation.

MLH does not provide a public API, so this scraper uses BeautifulSoup
HTML parsing of the season page with Playwright fallback.
"""

import logging
import uuid
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup, Tag

from backend.scrapers.base import (
    BaseScraper,
    PlatformConfig,
    ScraperStrategy,
    UnrecoverableError,
)
from backend.shared.models import HackathonRecord, HackathonStatus
from backend.shared.schema import validate_hackathon_schema

logger = logging.getLogger(__name__)

# Default MLH configuration
MLH_CONFIG = PlatformConfig(
    name="mlh",
    base_url="https://mlh.io",
    has_api=False,
    scrape_paths=["/seasons/2025/events"],
)

# Required fields that must be extracted for a valid record
REQUIRED_FIELDS = {"title", "organizer", "deadline"}


class MLHScraper(BaseScraper):
    """Scraper for MLH hackathon listings.

    MLH has no public API, so this scraper uses:
      1. BeautifulSoup to parse the season events page
      2. Playwright fallback if BeautifulSoup cannot extract required fields

    The scraper is independently deployable as a Lambda function.
    """

    def __init__(self, config: Optional[PlatformConfig] = None):
        """Initialize the MLH scraper.

        Args:
            config: Optional platform config override. Defaults to MLH_CONFIG.
        """
        super().__init__(config or MLH_CONFIG)
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "HackOpsAI/1.0",
            "Accept": "text/html,application/xhtml+xml",
        })

    def scrape(self) -> list[HackathonRecord]:
        """Scrape MLH hackathon listings.

        Implements the strategy cascade:
          1. Try BeautifulSoup HTML parsing (MLH has no API)
          2. If required fields are missing, fall back to Playwright
          3. On unrecoverable error, log to S3 and return empty list

        Returns:
            List of HackathonRecord instances, or empty list on failure.
        """
        try:
            # Check robots.txt compliance
            for path in self.config.scrape_paths:
                if not self.check_robots(path):
                    logger.warning("Skipping MLH scrape — robots.txt disallows %s", path)
                    return []

            # Step 1: Try BeautifulSoup strategy (MLH has_api=False)
            strategy = self.get_strategy(html_result=None)
            assert strategy == ScraperStrategy.BEAUTIFULSOUP

            html_content = self._fetch_page(self.config.scrape_paths[0])
            records, missing_fields = self._parse_with_beautifulsoup(html_content)

            # Step 2: If missing fields, try Playwright fallback
            if missing_fields:
                fallback_strategy = self.get_strategy(
                    html_result={"missing_fields": missing_fields}
                )
                if fallback_strategy == ScraperStrategy.PLAYWRIGHT:
                    records = self._scrape_with_playwright()

            return self._validate_records(records)

        except UnrecoverableError as e:
            return self.handle_unrecoverable_error(e)
        except Exception as e:
            logger.exception("Unexpected error scraping MLH")
            unrecoverable = UnrecoverableError(
                f"Unexpected error: {e}",
                raw_html=getattr(e, "raw_html", None),
            )
            return self.handle_unrecoverable_error(unrecoverable)

    def _fetch_page(self, path: str, timeout: int = 30) -> str:
        """Fetch an HTML page from MLH.

        Args:
            path: The URL path to fetch.
            timeout: Request timeout in seconds.

        Returns:
            Raw HTML content as string.

        Raises:
            UnrecoverableError: If the request fails after retries.
        """
        url = f"{self.config.base_url}{path}"
        retries = 2

        for attempt in range(retries + 1):
            try:
                response = self._session.get(url, timeout=timeout)
                response.raise_for_status()
                return response.text
            except requests.Timeout:
                if attempt == retries:
                    raise UnrecoverableError(f"Timeout fetching {url} after {retries + 1} attempts")
                logger.warning("Timeout fetching %s, attempt %d/%d", url, attempt + 1, retries + 1)
            except requests.HTTPError as e:
                raw_html = e.response.text if e.response is not None else None
                raise UnrecoverableError(
                    f"HTTP error {e.response.status_code} fetching {url}",
                    raw_html=raw_html,
                )
            except requests.RequestException as e:
                if attempt == retries:
                    raise UnrecoverableError(f"Request failed for {url}: {e}")
                logger.warning("Request error for %s, attempt %d/%d: %s", url, attempt + 1, retries + 1, e)

        raise UnrecoverableError(f"Failed to fetch {url} after all retries")

    def _parse_with_beautifulsoup(
        self, html_content: str
    ) -> tuple[list[HackathonRecord], list[str]]:
        """Parse hackathon listings from MLH season page HTML.

        MLH lists events on their season page with event cards containing
        name, date, location, and a link to the event page.

        Args:
            html_content: Raw HTML of the season events page.

        Returns:
            Tuple of (parsed records, list of missing field names).
        """
        soup = BeautifulSoup(html_content, "html.parser")
        records: list[HackathonRecord] = []
        all_missing_fields: set[str] = set()

        # MLH event cards
        hackathon_entries = soup.select(
            ".event-wrapper, "
            ".event, "
            "[class*='EventCard'], "
            ".container .row .event-card"
        )

        if not hackathon_entries:
            hackathon_entries = soup.find_all("article") or soup.find_all(
                "div", class_=lambda c: c and "event" in c.lower() if c else False
            )

        for entry in hackathon_entries:
            record, missing = self._extract_record_from_entry(entry)
            if record:
                records.append(record)
            if missing:
                all_missing_fields.update(missing)

        return records, list(all_missing_fields)

    def _extract_record_from_entry(
        self, entry: Tag
    ) -> tuple[Optional[HackathonRecord], list[str]]:
        """Extract a HackathonRecord from a single MLH event entry.

        Args:
            entry: BeautifulSoup Tag representing an event card.

        Returns:
            Tuple of (HackathonRecord or None, list of missing required fields).
        """
        missing_fields: list[str] = []

        # Extract title
        title = None
        for selector in ["h3", "h4", "h2", "[class*='name']", "[class*='title']"]:
            el = entry.select_one(selector)
            if el and el.get_text(strip=True):
                title = el.get_text(strip=True)
                break
        if not title:
            link = entry.find("a")
            if link and link.get_text(strip=True):
                title = link.get_text(strip=True)
        if not title:
            missing_fields.append("title")

        # MLH is the organizer for all MLH events
        organizer = "MLH"

        # Extract deadline (MLH uses event date as deadline)
        deadline = None
        for selector in ["[class*='date']", "time", "[datetime]", "p", "span"]:
            elements = entry.select(selector)
            for el in elements:
                dt_str = el.get("datetime") or el.get_text(strip=True)
                deadline = self._parse_datetime(dt_str)
                if deadline:
                    break
            if deadline:
                break
        if not deadline:
            missing_fields.append("deadline")

        if missing_fields:
            return None, missing_fields

        # Extract URL
        link = entry.find("a", href=True)
        url = ""
        if link:
            href = link["href"]
            url = href if href.startswith("http") else f"{self.config.base_url}{href}"

        record = HackathonRecord(
            id=str(uuid.uuid4()),
            title=title,
            organizer=organizer,
            source_platforms=["mlh"],
            source_urls=[url or f"{self.config.base_url}/seasons/2025/events"],
            deadline=deadline,
            status=self._determine_status(deadline),
        )
        return record, []

    def _scrape_with_playwright(self) -> list[HackathonRecord]:
        """Fallback: scrape using Playwright headless browser.

        Returns:
            List of HackathonRecord instances.

        Raises:
            UnrecoverableError: If Playwright scraping also fails.
        """
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise UnrecoverableError(
                "Playwright not installed for headless browser fallback"
            )

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.set_extra_http_headers({"User-Agent": "HackOpsAI/1.0"})
                page.goto(
                    f"{self.config.base_url}{self.config.scrape_paths[0]}",
                    wait_until="networkidle",
                    timeout=60000,
                )
                html_content = page.content()
                browser.close()

                records, missing = self._parse_with_beautifulsoup(html_content)
                if missing:
                    raise UnrecoverableError(
                        f"Playwright fallback still missing fields: {missing}",
                        raw_html=html_content,
                    )
                return records
        except UnrecoverableError:
            raise
        except Exception as e:
            raise UnrecoverableError(f"Playwright scraping failed: {e}")

    def _parse_datetime(self, text: str) -> Optional[datetime]:
        """Attempt to parse a datetime string in various formats.

        Args:
            text: Date/time string to parse.

        Returns:
            Parsed datetime or None if parsing fails.
        """
        if not text:
            return None

        formats = [
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%d",
            "%b %d, %Y",
            "%B %d, %Y",
            "%b %d - %d, %Y",
            "%m/%d/%Y",
            "%d %b %Y",
            "%d %B %Y",
        ]
        text = text.strip()
        for fmt in formats:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        return None

    def _determine_status(self, deadline: Optional[datetime]) -> HackathonStatus:
        """Determine hackathon status based on deadline."""
        if deadline is None:
            return HackathonStatus.UPCOMING
        now = datetime.utcnow()
        if deadline > now:
            return HackathonStatus.UPCOMING
        return HackathonStatus.ENDED

    def _validate_records(self, records: list[HackathonRecord]) -> list[HackathonRecord]:
        """Validate scraped records against the canonical schema.

        Args:
            records: List of scraped HackathonRecord instances.

        Returns:
            List of validated HackathonRecord instances.
        """
        validated = []
        for record in records:
            data = {
                "title": record.title,
                "organizer": record.organizer,
                "deadline": record.deadline,
                "source_platforms": record.source_platforms,
                "source_urls": record.source_urls,
            }
            result = validate_hackathon_schema(data)
            if result.is_valid:
                validated.append(record)
            else:
                logger.warning(
                    "Record failed validation (title=%s): %s",
                    record.title,
                    [e.message for e in result.errors],
                )
        return validated
