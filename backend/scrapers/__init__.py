"""Platform scrapers for HackOps AI.

Each scraper is independently deployable and extends BaseScraper.
"""

from backend.scrapers.base import (
    BaseScraper,
    PlatformConfig,
    ScraperStrategy,
    UnrecoverableError,
    log_raw_html_to_s3,
    select_strategy,
)
from backend.scrapers.devfolio import DevfolioScraper
from backend.scrapers.devpost import DevpostScraper
from backend.scrapers.hackerearth import HackerEarthScraper
from backend.scrapers.mlh import MLHScraper
from backend.scrapers.unstop import UnstopScraper

__all__ = [
    "BaseScraper",
    "DevfolioScraper",
    "DevpostScraper",
    "HackerEarthScraper",
    "MLHScraper",
    "PlatformConfig",
    "ScraperStrategy",
    "UnrecoverableError",
    "UnstopScraper",
    "log_raw_html_to_s3",
    "select_strategy",
]
