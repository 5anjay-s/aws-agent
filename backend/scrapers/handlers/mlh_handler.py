"""Lambda handler for MLH scraper.

Entry point for the MLH scraper Lambda function.
Instantiates the MLHScraper and invokes scrape().
"""

import json
import logging

from backend.scrapers.mlh import MLHScraper

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event, context):
    """AWS Lambda handler for MLH scraper.

    Args:
        event: Lambda event payload (unused for scheduled invocations).
        context: Lambda execution context.

    Returns:
        Dict with statusCode, platform, and records found.
    """
    logger.info("Starting MLH scraper invocation")
    scraper = MLHScraper()
    records = scraper.scrape()

    result = {
        "statusCode": 200,
        "platform": "mlh",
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

    logger.info("MLH scraper completed: %d records found", len(records))
    return result
