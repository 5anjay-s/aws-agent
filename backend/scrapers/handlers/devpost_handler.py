"""Lambda handler for Devpost scraper.

Entry point for the Devpost scraper Lambda function.
Instantiates the DevpostScraper and invokes scrape().
"""

import json
import logging

from backend.scrapers.devpost import DevpostScraper

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event, context):
    """AWS Lambda handler for Devpost scraper.

    Args:
        event: Lambda event payload (unused for scheduled invocations).
        context: Lambda execution context.

    Returns:
        Dict with statusCode, platform, and records found.
    """
    logger.info("Starting Devpost scraper invocation")
    scraper = DevpostScraper()
    records = scraper.scrape()

    result = {
        "statusCode": 200,
        "platform": "devpost",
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

    logger.info("Devpost scraper completed: %d records found", len(records))
    return result
