"""Devpost scraper implementation.

Devpost does not provide a public API, so this scraper defaults to
BeautifulSoup HTML parsing with Playwright fallback if required fields
are missing from the parsed HTML.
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

# Default Devpost configuration
DEVPOST_CONFIG = PlatformConfig(
    name="devpost",
    base_url="https://devpost.com",
    has_api=False,
    scrape_paths=["/hackathons"],
)

# Required fields that must be extracted for a valid record
REQUIRED_FIELDS = {"title", "organizer", "deadline"}


class DevpostScraper(BaseScraper):
    """Scraper for Devpost hackathon listings.

    Devpost has no public API, so this scraper uses:
      1. BeautifulSoup to parse hackathon listing pages
      2. Playwright fallback if BeautifulSoup cannot extract required fields

    The scraper fetches the hackathon listing page and extracts individual
    hackathon entries with their title, organizer, deadline, and other metadata.
    """

    def __init__(self, config: Optional[PlatformConfig] = None):
        """Initialize the Devpost scraper.

        Args:
            config: Optional platform config override. Defaults to DEVPOST_CONFIG.
        """
        super().__init__(config or DEVPOST_CONFIG)
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "HackOpsAI/1.0",
            "Accept": "text/html,application/xhtml+xml",
        })

    def scrape(self) -> list[HackathonRecord]:
        """Scrape Devpost hackathon listings.

        Implements the strategy cascade:
          1. Try BeautifulSoup HTML parsing
          2. If required fields are missing, fall back to Playwright
          3. On unrecoverable error, log to S3 and return empty list

        Returns:
            List of HackathonRecord instances, or empty list on failure.
        """
        try:
            # Check robots.txt compliance for each scrape path
            for path in self.config.scrape_paths:
                if not self.check_robots(path):
                    logger.warning("Skipping Devpost scrape — robots.txt disallows %s", path)
                    return []

            # Step 1: Try BeautifulSoup strategy
            strategy = self.get_strategy(html_result=None)
            assert strategy == ScraperStrategy.BEAUTIFULSOUP

            html_content = self._fetch_page("/hackathons")
            records, missing_fields = self._parse_with_beautifulsoup(html_content)

            # Step 2: If missing fields, try Playwright fallback
            if missing_fields:
                fallback_strategy = self.get_strategy(
                    html_result={"missing_fields": missing_fields}
                )
                if fallback_strategy == ScraperStrategy.PLAYWRIGHT:
                    records = self._scrape_with_playwright()

            # Validate all records
            validated_records = self._validate_records(records)
            return validated_records

        except UnrecoverableError as e:
            return self.handle_unrecoverable_error(e)
        except Exception as e:
            # Wrap unexpected errors as unrecoverable
            logger.exception("Unexpected error scraping Devpost")
            unrecoverable = UnrecoverableError(
                f"Unexpected error: {e}",
                raw_html=getattr(e, "raw_html", None),
            )
            return self.handle_unrecoverable_error(unrecoverable)

    def _fetch_page(self, path: str, timeout: int = 30) -> str:
        """Fetch an HTML page from Devpost.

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
        """Parse hackathon listings from Devpost HTML using BeautifulSoup.

        Extracts hackathon cards from the listings page. Each card typically
        contains: title, organizer, deadline, prize info, and submission count.

        Args:
            html_content: Raw HTML of the hackathons listing page.

        Returns:
            Tuple of (parsed records, list of missing field names).
            Missing fields indicate fields that couldn't be extracted from any entry.
        """
        soup = BeautifulSoup(html_content, "html.parser")
        records: list[HackathonRecord] = []
        all_missing_fields: set[str] = set()

        # Devpost uses challenge cards in the listing
        # Common selectors for hackathon entries
        hackathon_entries = soup.select(
            ".challenge-listing .challenge-card, "
            "[data-hackathon], "
            ".hackathon-tile, "
            ".software-list-content .software"
        )

        if not hackathon_entries:
            # Try broader selectors
            hackathon_entries = soup.find_all("article") or soup.find_all(
                "div", class_=lambda c: c and "hackathon" in c.lower() if c else False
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
        """Extract a HackathonRecord from a single HTML entry element.

        Args:
            entry: BeautifulSoup Tag representing a hackathon card/entry.

        Returns:
            Tuple of (HackathonRecord or None, list of missing required fields).
        """
        missing_fields: list[str] = []

        # Extract title
        title = self._extract_title(entry)
        if not title:
            missing_fields.append("title")

        # Extract organizer
        organizer = self._extract_organizer(entry)
        if not organizer:
            missing_fields.append("organizer")

        # Extract deadline
        deadline = self._extract_deadline(entry)
        if not deadline:
            missing_fields.append("deadline")

        # Extract URL
        url = self._extract_url(entry)

        # Extract optional fields
        description = self._extract_description(entry)
        prizes = self._extract_prizes(entry)
        themes = self._extract_themes(entry)
        status = self._determine_status(deadline)

        # If any required field is missing, return partial result with missing info
        if missing_fields:
            return None, missing_fields

        record = HackathonRecord(
            id=str(uuid.uuid4()),
            title=title,
            organizer=organizer,
            source_platforms=["devpost"],
            source_urls=[url] if url else [f"{self.config.base_url}/hackathons"],
            deadline=deadline,
            description=description or "",
            prizes=prizes,
            themes=themes,
            status=status,
        )
        return record, []

    def _extract_title(self, entry: Tag) -> Optional[str]:
        """Extract hackathon title from an entry element."""
        # Try common title selectors
        selectors = [
            "h2", "h3", "h4",
            ".title", ".challenge-title", ".hackathon-title",
            "[data-title]", "a.link-to-software",
        ]
        for selector in selectors:
            element = entry.select_one(selector)
            if element and element.get_text(strip=True):
                return element.get_text(strip=True)

        # Try the first link text as title
        link = entry.find("a")
        if link and link.get_text(strip=True):
            return link.get_text(strip=True)

        return None

    def _extract_organizer(self, entry: Tag) -> Optional[str]:
        """Extract organizer name from an entry element."""
        selectors = [
            ".host", ".organizer", ".challenge-organizer",
            "[data-organizer]", ".company",
            ".host-label + span", ".host-label + a",
        ]
        for selector in selectors:
            element = entry.select_one(selector)
            if element and element.get_text(strip=True):
                return element.get_text(strip=True)

        # Look for "by" or "hosted by" text patterns
        text = entry.get_text()
        for marker in ["Hosted by ", "by ", "Organized by "]:
            if marker in text:
                idx = text.index(marker) + len(marker)
                organizer_text = text[idx:].split("\n")[0].strip()
                if organizer_text:
                    return organizer_text

        return None

    def _extract_deadline(self, entry: Tag) -> Optional[datetime]:
        """Extract submission deadline from an entry element."""
        selectors = [
            "time", ".deadline", ".submission-period",
            "[data-deadline]", "[datetime]",
            ".date", ".challenge-date",
        ]
        for selector in selectors:
            element = entry.select_one(selector)
            if element:
                # Try datetime attribute first
                dt_str = element.get("datetime") or element.get("data-deadline")
                if dt_str:
                    parsed = self._parse_datetime(dt_str)
                    if parsed:
                        return parsed

                # Try text content
                text = element.get_text(strip=True)
                parsed = self._parse_datetime(text)
                if parsed:
                    return parsed

        return None

    def _extract_url(self, entry: Tag) -> Optional[str]:
        """Extract the hackathon page URL from an entry element."""
        link = entry.find("a", href=True)
        if link:
            href = link["href"]
            if href.startswith("/"):
                return f"{self.config.base_url}{href}"
            if href.startswith("http"):
                return href
        return None

    def _extract_description(self, entry: Tag) -> Optional[str]:
        """Extract hackathon description from an entry element."""
        selectors = [".tagline", ".description", ".challenge-description", "p"]
        for selector in selectors:
            element = entry.select_one(selector)
            if element and element.get_text(strip=True):
                return element.get_text(strip=True)
        return None

    def _extract_prizes(self, entry: Tag) -> Optional[str]:
        """Extract prize information from an entry element."""
        selectors = [".prize", ".prizes", "[data-prize]", ".prize-amount"]
        for selector in selectors:
            element = entry.select_one(selector)
            if element and element.get_text(strip=True):
                return element.get_text(strip=True)
        return None

    def _extract_themes(self, entry: Tag) -> list[str]:
        """Extract hackathon themes/tags from an entry element."""
        themes = []
        selectors = [".tag", ".theme", ".challenge-tag", ".label"]
        for selector in selectors:
            elements = entry.select(selector)
            for el in elements:
                text = el.get_text(strip=True)
                if text:
                    themes.append(text)
        return themes

    def _parse_datetime(self, text: str) -> Optional[datetime]:
        """Attempt to parse a datetime string in various formats.

        Args:
            text: Date/time string to parse.

        Returns:
            Parsed datetime or None if parsing fails.
        """
        formats = [
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%d",
            "%b %d, %Y",
            "%B %d, %Y",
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
        """Determine hackathon status based on deadline.

        Args:
            deadline: The submission deadline.

        Returns:
            HackathonStatus enum value.
        """
        if deadline is None:
            return HackathonStatus.UPCOMING

        now = datetime.utcnow()
        if deadline > now:
            return HackathonStatus.UPCOMING
        return HackathonStatus.ENDED

    def _scrape_with_playwright(self) -> list[HackathonRecord]:
        """Fallback: scrape using Playwright headless browser.

        This method is called when BeautifulSoup fails to extract required
        fields, suggesting the page requires JavaScript rendering.

        Returns:
            List of HackathonRecord instances.

        Raises:
            UnrecoverableError: If Playwright scraping also fails.
        """
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            logger.warning(
                "Playwright not available for fallback — returning partial results"
            )
            raise UnrecoverableError(
                "Playwright not installed for headless browser fallback"
            )

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.set_extra_http_headers({"User-Agent": "HackOpsAI/1.0"})
                page.goto(
                    f"{self.config.base_url}/hackathons",
                    wait_until="networkidle",
                    timeout=60000,
                )

                # Get rendered HTML and re-parse with BeautifulSoup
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
            raise UnrecoverableError(
                f"Playwright scraping failed: {e}"
            )

    def _validate_records(self, records: list[HackathonRecord]) -> list[HackathonRecord]:
        """Validate scraped records against the canonical schema.

        Records that fail validation are logged and excluded from results.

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
