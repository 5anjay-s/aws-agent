"""Unstop scraper implementation.

Unstop provides a public API for hackathon/competition listings,
so this scraper defaults to the API strategy with HTML fallbacks.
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

# Default Unstop configuration
UNSTOP_CONFIG = PlatformConfig(
    name="unstop",
    base_url="https://unstop.com",
    has_api=True,
    api_endpoint="https://unstop.com/api/public/opportunity/search-new",
    scrape_paths=["/hackathons"],
)

# Required fields that must be extracted for a valid record
REQUIRED_FIELDS = {"title", "organizer", "deadline"}


class UnstopScraper(BaseScraper):
    """Scraper for Unstop hackathon/competition listings.

    Unstop has a public API, so this scraper uses:
      1. API endpoint to fetch hackathon listings
      2. BeautifulSoup fallback if API is unavailable
      3. Playwright fallback if BeautifulSoup cannot extract fields

    The scraper is independently deployable as a Lambda function.
    """

    def __init__(self, config: Optional[PlatformConfig] = None):
        """Initialize the Unstop scraper.

        Args:
            config: Optional platform config override. Defaults to UNSTOP_CONFIG.
        """
        super().__init__(config or UNSTOP_CONFIG)
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "HackOpsAI/1.0",
            "Accept": "application/json",
        })

    def scrape(self) -> list[HackathonRecord]:
        """Scrape Unstop hackathon listings.

        Implements the strategy cascade:
          1. Try API (Unstop has a public API)
          2. If API fails, fall back to BeautifulSoup
          3. If BeautifulSoup has missing fields, fall back to Playwright
          4. On unrecoverable error, log to S3 and return empty list

        Returns:
            List of HackathonRecord instances, or empty list on failure.
        """
        try:
            # Check robots.txt compliance
            for path in self.config.scrape_paths:
                if not self.check_robots(path):
                    logger.warning("Skipping Unstop scrape — robots.txt disallows %s", path)
                    return []

            # Step 1: Try API strategy (Unstop has_api=True)
            strategy = self.get_strategy(html_result=None)
            assert strategy == ScraperStrategy.API

            try:
                records = self._scrape_with_api()
                if records:
                    return self._validate_records(records)
            except Exception as e:
                logger.warning("Unstop API failed, falling back to HTML: %s", e)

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
            logger.exception("Unexpected error scraping Unstop")
            unrecoverable = UnrecoverableError(
                f"Unexpected error: {e}",
                raw_html=getattr(e, "raw_html", None),
            )
            return self.handle_unrecoverable_error(unrecoverable)

    def _scrape_with_api(self) -> list[HackathonRecord]:
        """Scrape Unstop using their public API.

        Returns:
            List of HackathonRecord instances.

        Raises:
            Exception: If API request fails.
        """
        url = self.config.api_endpoint
        params = {
            "opportunity": "hackathon",
            "per_page": 50,
            "oppstatus": "open",
        }

        response = self._session.get(url, params=params, timeout=30)
        response.raise_for_status()
        data = response.json()

        records: list[HackathonRecord] = []
        opportunities = data.get("data", {}).get("data", [])

        for opp in opportunities:
            record = self._parse_api_record(opp)
            if record:
                records.append(record)

        return records

    def _parse_api_record(self, opp: dict) -> Optional[HackathonRecord]:
        """Parse a single API response record into a HackathonRecord.

        Args:
            opp: The opportunity dict from the API response.

        Returns:
            HackathonRecord or None if required fields are missing.
        """
        title = (opp.get("title") or "").strip()
        organizer = (
            opp.get("organisation", {}).get("name", "")
            or opp.get("organizer", "")
        ).strip()
        slug = opp.get("public_url") or opp.get("slug", "")

        # Parse deadline
        deadline = None
        for date_field in ["end_date", "regnDeadline", "deadline"]:
            date_val = opp.get(date_field)
            if date_val:
                deadline = self._parse_datetime(str(date_val))
                if deadline:
                    break

        if not title or not organizer or not deadline:
            return None

        # Parse optional fields
        start_date = None
        start_val = opp.get("start_date")
        if start_val:
            start_date = self._parse_datetime(str(start_val))

        description = opp.get("short_desc", "") or opp.get("description", "") or ""
        prizes = opp.get("prizes")
        if isinstance(prizes, list) and prizes:
            prizes = ", ".join(str(p.get("name", "")) for p in prizes if p.get("name"))
        elif isinstance(prizes, (int, float)):
            prizes = f"₹{prizes}"
        elif not isinstance(prizes, str):
            prizes = None

        themes = opp.get("filters", {}).get("themes", []) or []
        eligibility = opp.get("eligibility", "")

        url = f"{self.config.base_url}/{slug}" if slug else self.config.base_url

        return HackathonRecord(
            id=str(uuid.uuid4()),
            title=title,
            organizer=organizer,
            source_platforms=["unstop"],
            source_urls=[url],
            deadline=deadline,
            start_date=start_date,
            description=description if isinstance(description, str) else "",
            prizes=prizes if isinstance(prizes, str) else None,
            themes=themes if isinstance(themes, list) else [],
            eligibility=eligibility if isinstance(eligibility, str) else None,
            status=self._determine_status(deadline),
        )

    def _fetch_page(self, path: str, timeout: int = 30) -> str:
        """Fetch an HTML page from Unstop.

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
        """Parse hackathon listings from Unstop HTML using BeautifulSoup.

        Args:
            html_content: Raw HTML of the hackathons listing page.

        Returns:
            Tuple of (parsed records, list of missing field names).
        """
        soup = BeautifulSoup(html_content, "html.parser")
        records: list[HackathonRecord] = []
        all_missing_fields: set[str] = set()

        # Unstop competition cards
        hackathon_entries = soup.select(
            ".single_card, "
            ".opportunity-card, "
            "[class*='competition'], "
            "[class*='hackathon']"
        )

        if not hackathon_entries:
            hackathon_entries = soup.find_all("article") or soup.find_all(
                "div", class_=lambda c: c and ("card" in c.lower() or "opp" in c.lower()) if c else False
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
            entry: BeautifulSoup Tag representing an opportunity card.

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
        for selector in ["[class*='org']", "[class*='host']", "[class*='company']", "span"]:
            el = entry.select_one(selector)
            if el and el.get_text(strip=True):
                organizer = el.get_text(strip=True)
                break
        if not organizer:
            missing_fields.append("organizer")

        # Extract deadline
        deadline = None
        for selector in ["[class*='date']", "[class*='deadline']", "time", "[datetime]"]:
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
            source_platforms=["unstop"],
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
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
            "%b %d, %Y",
            "%B %d, %Y",
            "%d %b %Y",
            "%d %B %Y",
            "%m/%d/%Y",
            "%d-%m-%Y",
        ]
        text = text.strip()
        for fmt in formats:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue

        # Try Unix timestamp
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
