"""Lambda handler for HackerEarth scraper.

Entry point for the HackerEarth scraper Lambda function.
Instantiates the HackerEarthScraper and invokes scrape().
"""

import json
import logging

from backend.scrapers.hackerearth import HackerEarthScraper

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event, context):
    """AWS Lambda handler for HackerEarth scraper.

    Args:
        event: Lambda event payload (unused for scheduled invocations).
        context: Lambda execution context.

    Returns:
        Dict with statusCode, platform, and records found.
    """
    logger.info("Starting HackerEarth scraper invocation")
    scraper = HackerEarthScraper()
    records = scraper.scrape()

    result = {
        "statusCode": 200,
        "platform": "hackerearth",
        "records_found": len(records),
        "records": [
            {
                "id": r.id,
                "title": r.title,
                "organizer": r.organizer,
                "deadline": r.deadline.isoformat() if r.deadline else None,
                "source_platforms": r.source_platforms,
                "source_urls": r.source_urls,
            }
            for r in records
        ],
    }

    logger.info("HackerEarth scraper completed: %d records found", len(records))
    return result
