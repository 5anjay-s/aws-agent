"""Unit tests for platform scrapers.

Tests verify scraper initialization, strategy selection, error handling,
and record parsing for all platform scrapers.
"""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from backend.scrapers import (
    DevfolioScraper,
    HackerEarthScraper,
    MLHScraper,
    UnstopScraper,
)
from backend.scrapers.base import (
    PlatformConfig,
    ScraperStrategy,
    UnrecoverableError,
)
from backend.shared.models import HackathonRecord, HackathonStatus


class TestDevfolioScraper:
    """Tests for the Devfolio scraper."""

    def test_default_config(self):
        scraper = DevfolioScraper()
        assert scraper.config.name == "devfolio"
        assert scraper.config.base_url == "https://devfolio.co"
        assert scraper.config.has_api is True

    def test_strategy_is_api(self):
        scraper = DevfolioScraper()
        assert scraper.get_strategy() == ScraperStrategy.API

    def test_custom_config(self):
        config = PlatformConfig(
            name="devfolio-test",
            base_url="https://test.devfolio.co",
            has_api=True,
        )
        scraper = DevfolioScraper(config=config)
        assert scraper.config.name == "devfolio-test"

    def test_parse_api_record_valid(self):
        scraper = DevfolioScraper()
        source = {
            "name": "HackTheVerse",
            "org_name": "DevfolioCo",
            "slug": "hacktheverse",
            "application_closing_date": "2025-06-15T23:59:59",
            "desc": "A great hackathon",
            "themes": ["AI", "Web3"],
        }
        record = scraper._parse_api_record(source)
        assert record is not None
        assert record.title == "HackTheVerse"
        assert record.organizer == "DevfolioCo"
        assert record.source_platforms == ["devfolio"]
        assert "devfolio.co/hackathons/hacktheverse" in record.source_urls[0]
        assert record.deadline == datetime(2025, 6, 15, 23, 59, 59)

    def test_parse_api_record_missing_title(self):
        scraper = DevfolioScraper()
        source = {
            "name": "",
            "org_name": "Org",
            "application_closing_date": "2025-06-15",
        }
        record = scraper._parse_api_record(source)
        assert record is None

    @patch("backend.scrapers.devfolio.requests.Session")
    @patch("backend.shared.robots.requests.get")
    def test_scrape_returns_empty_on_error(self, mock_robots_get, mock_session_cls):
        """Scraping errors return empty list without raising."""
        mock_robots_response = MagicMock()
        mock_robots_response.status_code = 200
        mock_robots_response.text = "User-agent: *\nAllow: /"
        mock_robots_get.return_value = mock_robots_response

        mock_session = MagicMock()
        mock_session.post.side_effect = Exception("API down")
        mock_session.get.side_effect = Exception("Network error")
        mock_session_cls.return_value = mock_session

        # Clear robots cache
        from backend.shared.robots import clear_cache
        clear_cache()

        scraper = DevfolioScraper()
        scraper._session = mock_session
        with patch("backend.scrapers.base.boto3.client"):
            result = scraper.scrape()
        assert result == []


class TestMLHScraper:
    """Tests for the MLH scraper."""

    def test_default_config(self):
        scraper = MLHScraper()
        assert scraper.config.name == "mlh"
        assert scraper.config.base_url == "https://mlh.io"
        assert scraper.config.has_api is False

    def test_strategy_is_beautifulsoup(self):
        scraper = MLHScraper()
        assert scraper.get_strategy() == ScraperStrategy.BEAUTIFULSOUP

    def test_strategy_fallback_to_playwright(self):
        scraper = MLHScraper()
        strategy = scraper.get_strategy(html_result={"missing_fields": ["title"]})
        assert strategy == ScraperStrategy.PLAYWRIGHT

    def test_parse_mlh_html(self):
        """MLH HTML parsing extracts records with MLH as organizer."""
        scraper = MLHScraper()
        html = """
        <div class="event-wrapper">
            <h3>HackMIT 2025</h3>
            <time datetime="2025-09-15T00:00:00">Sep 15, 2025</time>
            <a href="/events/hackmit-2025">Details</a>
        </div>
        """
        records, missing = scraper._parse_with_beautifulsoup(html)
        assert len(records) == 1
        assert records[0].title == "HackMIT 2025"
        assert records[0].organizer == "MLH"
        assert records[0].source_platforms == ["mlh"]

    def test_parse_mlh_html_missing_deadline(self):
        """Missing deadline is reported correctly."""
        scraper = MLHScraper()
        html = """
        <div class="event-wrapper">
            <h3>HackMIT 2025</h3>
            <a href="/events/hackmit-2025">Details</a>
        </div>
        """
        records, missing = scraper._parse_with_beautifulsoup(html)
        assert len(records) == 0
        assert "deadline" in missing


class TestUnstopScraper:
    """Tests for the Unstop scraper."""

    def test_default_config(self):
        scraper = UnstopScraper()
        assert scraper.config.name == "unstop"
        assert scraper.config.base_url == "https://unstop.com"
        assert scraper.config.has_api is True

    def test_strategy_is_api(self):
        scraper = UnstopScraper()
        assert scraper.get_strategy() == ScraperStrategy.API

    def test_parse_api_record_valid(self):
        scraper = UnstopScraper()
        opp = {
            "title": "AI Innovate Hackathon",
            "organisation": {"name": "TechCorp"},
            "end_date": "2025-07-20T23:59:59",
            "public_url": "hackathons/ai-innovate",
            "short_desc": "Build innovative AI solutions",
        }
        record = scraper._parse_api_record(opp)
        assert record is not None
        assert record.title == "AI Innovate Hackathon"
        assert record.organizer == "TechCorp"
        assert record.source_platforms == ["unstop"]
        assert record.deadline == datetime(2025, 7, 20, 23, 59, 59)

    def test_parse_api_record_missing_organizer(self):
        scraper = UnstopScraper()
        opp = {
            "title": "Some Hack",
            "organisation": {"name": ""},
            "end_date": "2025-07-20",
        }
        record = scraper._parse_api_record(opp)
        assert record is None


class TestHackerEarthScraper:
    """Tests for the HackerEarth scraper."""

    def test_default_config(self):
        scraper = HackerEarthScraper()
        assert scraper.config.name == "hackerearth"
        assert scraper.config.base_url == "https://www.hackerearth.com"
        assert scraper.config.has_api is False

    def test_strategy_is_beautifulsoup(self):
        scraper = HackerEarthScraper()
        assert scraper.get_strategy() == ScraperStrategy.BEAUTIFULSOUP

    def test_strategy_fallback_to_playwright(self):
        scraper = HackerEarthScraper()
        strategy = scraper.get_strategy(html_result={"missing_fields": ["deadline"]})
        assert strategy == ScraperStrategy.PLAYWRIGHT

    def test_parse_hackerearth_html(self):
        """HackerEarth HTML parsing extracts records."""
        scraper = HackerEarthScraper()
        html = """
        <div class="challenge-card">
            <h3 class="challenge-name">ML Challenge 2025</h3>
            <span class="company-name">DataOrg Inc</span>
            <time datetime="2025-08-01T00:00:00">Aug 1, 2025</time>
            <a href="/challenges/hackathon/ml-challenge-2025/">View</a>
            <p class="challenge-description">Build ML models</p>
        </div>
        """
        records, missing = scraper._parse_with_beautifulsoup(html)
        assert len(records) == 1
        assert records[0].title == "ML Challenge 2025"
        assert records[0].organizer == "DataOrg Inc"
        assert records[0].source_platforms == ["hackerearth"]
        assert records[0].deadline == datetime(2025, 8, 1, 0, 0, 0)

    def test_parse_hackerearth_html_no_organizer_defaults_to_hackerearth(self):
        """When organizer can't be extracted, defaults to 'HackerEarth'."""
        scraper = HackerEarthScraper()
        html = """
        <div class="challenge-card">
            <h3>Code Sprint</h3>
            <time datetime="2025-10-01">Oct 1, 2025</time>
            <a href="/challenges/code-sprint/">View</a>
        </div>
        """
        records, missing = scraper._parse_with_beautifulsoup(html)
        assert len(records) == 1
        assert records[0].organizer == "HackerEarth"


class TestScraperIndependentDeployability:
    """Tests verifying each scraper can be independently instantiated."""

    def test_all_scrapers_independently_instantiable(self):
        """Each scraper can be created without dependencies on other scrapers."""
        scrapers = [
            DevfolioScraper(),
            MLHScraper(),
            UnstopScraper(),
            HackerEarthScraper(),
        ]
        for scraper in scrapers:
            assert hasattr(scraper, "scrape")
            assert hasattr(scraper, "config")
            assert hasattr(scraper, "check_robots")
            assert hasattr(scraper, "get_strategy")
            assert hasattr(scraper, "handle_unrecoverable_error")

    def test_all_scrapers_return_list_on_error(self):
        """All scrapers return empty list on unrecoverable errors."""
        scrapers = [
            DevfolioScraper(),
            MLHScraper(),
            UnstopScraper(),
            HackerEarthScraper(),
        ]
        with patch("backend.scrapers.base.boto3.client"):
            for scraper in scrapers:
                error = UnrecoverableError("test", raw_html="<html></html>")
                result = scraper.handle_unrecoverable_error(error)
                assert result == [], f"{scraper.config.name} failed"
