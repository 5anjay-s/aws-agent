"""Devfolio scraper implementation.

Devfolio provides a public API for hackathon listings, so this scraper
defaults to the API strategy with BeautifulSoup/Playwright fallbacks.
"""

import json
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

# Default Devfolio configuration
DEVFOLIO_CONFIG = PlatformConfig(
    name="devfolio",
    base_url="https://devfolio.co",
    has_api=True,
    api_endpoint="https://api.devfolio.co/api/search/hackathons",
    scrape_paths=["/hackathons"],
)

# Required fields that must be extracted for a valid record
REQUIRED_FIELDS = {"title", "organizer", "deadline"}


class DevfolioScraper(BaseScraper):
    """Scraper for Devfolio hackathon listings.

    Devfolio has a public API, so this scraper uses:
      1. API endpoint to fetch hackathon listings
      2. BeautifulSoup fallback if API is unavailable
      3. Playwright fallback if BeautifulSoup cannot extract required fields

    The scraper is independently deployable as a Lambda function.
    """

    def __init__(self, config: Optional[PlatformConfig] = None):
        """Initialize the Devfolio scraper.

        Args:
            config: Optional platform config override. Defaults to DEVFOLIO_CONFIG.
        """
        super().__init__(config or DEVFOLIO_CONFIG)
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "HackOpsAI/1.0",
            "Accept": "application/json",
        })

    def scrape(self) -> list[HackathonRecord]:
        """Scrape Devfolio hackathon listings.

        Implements the strategy cascade:
          1. Try API (Devfolio has a public API)
          2. If API fails, fall back to BeautifulSoup
          3. If BeautifulSoup has missing fields, fall back to Playwright
          4. On unrecoverable error, log to S3 and return empty list

        Returns:
            List of HackathonRecord instances, or empty list on failure.
        """
        try:
            # Check robots.txt compliance for scrape paths
            for path in self.config.scrape_paths:
                if not self.check_robots(path):
                    logger.warning("Skipping Devfolio scrape — robots.txt disallows %s", path)
                    return []

            # Step 1: Try API strategy (Devfolio has_api=True)
            strategy = self.get_strategy(html_result=None)
            assert strategy == ScraperStrategy.API

            try:
                records = self._scrape_with_api()
                if records:
                    return self._validate_records(records)
            except Exception as e:
                logger.warning("Devfolio API failed, falling back to HTML: %s", e)

            # Step 2: Fall back to BeautifulSoup
            html_content = self._fetch_page("/hackathons")
            records, missing_fields = self._parse_with_beautifulsoup(html_content)

            # Step 3: If missing fields, try Playwright fallback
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
            logger.exception("Unexpected error scraping Devfolio")
            unrecoverable = UnrecoverableError(
                f"Unexpected error: {e}",
                raw_html=getattr(e, "raw_html", None),
            )
            return self.handle_unrecoverable_error(unrecoverable)

    def _scrape_with_api(self) -> list[HackathonRecord]:
        """Scrape Devfolio using their public API.

        Returns:
            List of HackathonRecord instances.

        Raises:
            Exception: If API request fails.
        """
        url = self.config.api_endpoint
        payload = {
            "type": "hackathon",
            "from": 0,
            "size": 50,
        }

        response = self._session.post(url, json=payload, timeout=30)
        response.raise_for_status()
        data = response.json()

        records: list[HackathonRecord] = []
        hits = data.get("hits", {}).get("hits", [])

        for hit in hits:
            source = hit.get("_source", {})
            record = self._parse_api_record(source)
            if record:
                records.append(record)

        return records

    def _parse_api_record(self, source: dict) -> Optional[HackathonRecord]:
        """Parse a single API response record into a HackathonRecord.

        Args:
            source: The _source dict from an API hit.

        Returns:
            HackathonRecord or None if required fields are missing.
        """
        title = source.get("name", "").strip()
        organizer = source.get("org_name", "").strip() or source.get("organizer", "").strip()
        slug = source.get("slug", "")

        # Parse deadline from ends_at or application_closing_date
        deadline = None
        for date_field in ["application_closing_date", "ends_at", "end_date"]:
            date_val = source.get(date_field)
            if date_val:
                deadline = self._parse_datetime(str(date_val))
                if deadline:
                    break

        if not title or not organizer or not deadline:
            return None

        # Parse optional fields
        start_date = None
        start_val = source.get("starts_at") or source.get("start_date")
        if start_val:
            start_date = self._parse_datetime(str(start_val))

        themes = source.get("themes", []) or []
        if isinstance(themes, str):
            themes = [themes]

        description = source.get("desc", "") or source.get("tagline", "") or ""
        prizes = source.get("prize_amount")
        if prizes:
            prizes = f"${prizes}" if isinstance(prizes, (int, float)) else str(prizes)

        url = f"{self.config.base_url}/hackathons/{slug}" if slug else self.config.base_url

        return HackathonRecord(
            id=str(uuid.uuid4()),
            title=title,
            organizer=organizer,
            source_platforms=["devfolio"],
            source_urls=[url],
            deadline=deadline,
            start_date=start_date,
            description=description,
            prizes=prizes,
            themes=themes,
            status=self._determine_status(deadline),
        )

    def _fetch_page(self, path: str, timeout: int = 30) -> str:
        """Fetch an HTML page from Devfolio.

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
                response = self._session.get(
                    url, timeout=timeout,
                    headers={"Accept": "text/html,application/xhtml+xml"},
                )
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
        """Parse hackathon listings from Devfolio HTML using BeautifulSoup.

        Args:
            html_content: Raw HTML of the hackathons listing page.

        Returns:
            Tuple of (parsed records, list of missing field names).
        """
        soup = BeautifulSoup(html_content, "html.parser")
        records: list[HackathonRecord] = []
        all_missing_fields: set[str] = set()

        # Devfolio hackathon cards
        hackathon_entries = soup.select(
            "[class*='hackathon-card'], "
            "[class*='HackathonCard'], "
            "[data-hackathon], "
            ".explore-card"
        )

        if not hackathon_entries:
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
            entry: BeautifulSoup Tag representing a hackathon card.

        Returns:
            Tuple of (HackathonRecord or None, list of missing required fields).
        """
        missing_fields: list[str] = []

        # Extract title
        title = None
        for selector in ["h2", "h3", "h4", "[class*='title']", "[class*='name']"]:
            el = entry.select_one(selector)
            if el and el.get_text(strip=True):
                title = el.get_text(strip=True)
                break
        if not title:
            missing_fields.append("title")

        # Extract organizer
        organizer = None
        for selector in ["[class*='organizer']", "[class*='org']", ".host", "span"]:
            el = entry.select_one(selector)
            if el and el.get_text(strip=True):
                organizer = el.get_text(strip=True)
                break
        if not organizer:
            missing_fields.append("organizer")

        # Extract deadline
        deadline = None
        for selector in ["time", "[class*='date']", "[class*='deadline']", "[datetime]"]:
            el = entry.select_one(selector)
            if el:
                dt_str = el.get("datetime") or el.get_text(strip=True)
                deadline = self._parse_datetime(dt_str)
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
            source_platforms=["devfolio"],
            source_urls=[url or f"{self.config.base_url}/hackathons"],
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
                    f"{self.config.base_url}/hackathons",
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
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%dT%H:%M:%S.%fZ",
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

        # Try Unix timestamp (Devfolio sometimes uses epoch seconds)
        try:
            ts = int(text)
            if ts > 1_000_000_000:
                return datetime.utcfromtimestamp(ts)
        except (ValueError, OSError):
            pass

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
