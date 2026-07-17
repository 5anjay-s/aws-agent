"""Robots.txt compliance utility.

Fetches and parses robots.txt for a given domain and checks whether
a given path is allowed for our user-agent.
"""

import logging
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

logger = logging.getLogger(__name__)

# User-agent used by HackOps AI scrapers
USER_AGENT = "HackOpsAI/1.0"

# Cache of RobotFileParser instances keyed by domain
_robots_cache: dict[str, RobotFileParser] = {}


def _get_robots_parser(base_url: str, timeout: int = 10) -> RobotFileParser:
    """Fetch and parse robots.txt for the given base URL.

    Results are cached per domain to avoid redundant network calls.

    Args:
        base_url: The base URL of the site (e.g., "https://devpost.com").
        timeout: HTTP request timeout in seconds.

    Returns:
        A configured RobotFileParser instance.
    """
    parsed = urlparse(base_url)
    domain = f"{parsed.scheme}://{parsed.netloc}"

    if domain in _robots_cache:
        return _robots_cache[domain]

    robots_url = f"{domain}/robots.txt"
    parser = RobotFileParser()
    parser.set_url(robots_url)

    try:
        response = requests.get(robots_url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        if response.status_code == 200:
            parser.parse(response.text.splitlines())
        else:
            # If robots.txt is not found (404) or other error, allow all
            logger.warning(
                "robots.txt returned status %d for %s, allowing all paths",
                response.status_code,
                domain,
            )
            parser.parse([])
    except requests.RequestException as e:
        # Network error fetching robots.txt — allow all (fail open)
        logger.warning("Failed to fetch robots.txt for %s: %s", domain, e)
        parser.parse([])

    _robots_cache[domain] = parser
    return parser


def is_path_allowed(base_url: str, path: str, timeout: int = 10) -> bool:
    """Check if a given path is allowed by the site's robots.txt.

    Args:
        base_url: The base URL of the site (e.g., "https://devpost.com").
        path: The path to check (e.g., "/hackathons").
        timeout: HTTP request timeout in seconds.

    Returns:
        True if the path is allowed for our user-agent, False otherwise.
    """
    parser = _get_robots_parser(base_url, timeout=timeout)
    parsed = urlparse(base_url)
    full_url = f"{parsed.scheme}://{parsed.netloc}{path}"
    return parser.can_fetch(USER_AGENT, full_url)


def clear_cache() -> None:
    """Clear the robots.txt parser cache. Useful for testing."""
    _robots_cache.clear()
