"""Lambda handler for Playwright headless browser fallback.

This handler runs inside a container Lambda with Playwright installed.
It accepts a platform name and URL, renders the page with a headless
Chromium browser, and returns the rendered HTML for parsing.
"""

import json
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event, context):
    """AWS Lambda handler for Playwright headless browser scraping.

    This Lambda runs as a container image with Playwright and Chromium
    pre-installed. It accepts requests to render pages that require
    JavaScript execution.

    Args:
        event: Lambda event payload with:
            - platform (str): Platform name (e.g., "devpost")
            - url (str): Full URL to render
            - wait_until (str): Playwright wait condition (default: "networkidle")
            - timeout (int): Page load timeout in ms (default: 60000)
        context: Lambda execution context.

    Returns:
        Dict with statusCode, platform, rendered HTML content, and metadata.
    """
    platform = event.get("platform", "unknown")
    url = event.get("url")
    wait_until = event.get("wait_until", "networkidle")
    timeout = event.get("timeout", 60000)

    if not url:
        return {
            "statusCode": 400,
            "platform": platform,
            "error": "Missing required 'url' parameter",
        }

    logger.info("Playwright rendering: platform=%s, url=%s", platform, url)

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_extra_http_headers({"User-Agent": "HackOpsAI/1.0"})
            page.goto(url, wait_until=wait_until, timeout=timeout)

            html_content = page.content()
            final_url = page.url

            browser.close()

        logger.info(
            "Playwright render complete: platform=%s, html_length=%d",
            platform, len(html_content),
        )

        return {
            "statusCode": 200,
            "platform": platform,
            "html": html_content,
            "final_url": final_url,
            "html_length": len(html_content),
        }

    except Exception as e:
        logger.exception("Playwright rendering failed for %s", url)
        return {
            "statusCode": 500,
            "platform": platform,
            "error": str(e),
        }
