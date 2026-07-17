"""Lambda handler: GET /analytics — dashboard analytics.

Computes totals, platform breakdown, and discovery trends.

Requirements: 13.6
"""

import json
import os
from collections import defaultdict

import boto3
from boto3.dynamodb.conditions import Attr

TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "")

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)


def handler(event, context):
    """Compute dashboard analytics.

    Returns:
        total: Total number of hackathons
        by_platform: Breakdown by platform
        by_status: Breakdown by status
        by_difficulty: Breakdown by difficulty
        trends: Discovery counts by date (last 30 entries)
    """
    try:
        # Scan all hackathon records
        response = table.scan(
            FilterExpression=Attr("SK").eq("METADATA"),
        )
        items = response.get("Items", [])

        # Handle pagination for large datasets
        while "LastEvaluatedKey" in response:
            response = table.scan(
                FilterExpression=Attr("SK").eq("METADATA"),
                ExclusiveStartKey=response["LastEvaluatedKey"],
            )
            items.extend(response.get("Items", []))

        # Compute analytics
        total = len(items)
        by_platform = defaultdict(int)
        by_status = defaultdict(int)
        by_difficulty = defaultdict(int)
        trends = defaultdict(int)

        for item in items:
            # Platform breakdown (each record may have multiple source_platforms)
            platforms = item.get("source_platforms", [])
            if isinstance(platforms, list):
                for p in platforms:
                    by_platform[p] += 1
            elif isinstance(platforms, str):
                by_platform[platforms] += 1

            # Status breakdown
            status = item.get("status", "unknown")
            by_status[status] += 1

            # Difficulty breakdown
            difficulty = item.get("difficulty")
            if difficulty:
                by_difficulty[difficulty] += 1

            # Trends by created_at date
            created_at = item.get("created_at", "")
            if created_at:
                date_part = str(created_at)[:10]  # YYYY-MM-DD
                trends[date_part] += 1

        # Sort trends by date and limit to last 30 entries
        sorted_trends = sorted(trends.items(), key=lambda x: x[0])[-30:]

        analytics = {
            "total": total,
            "by_platform": dict(by_platform),
            "by_status": dict(by_status),
            "by_difficulty": dict(by_difficulty),
            "trends": [{"date": d, "count": c} for d, c in sorted_trends],
        }

        return _response(200, analytics)
    except Exception as e:
        print(f"Error computing analytics: {e}")
        return _response(500, {"message": "Internal server error"})


def _response(status_code: int, body: dict) -> dict:
    """Build API Gateway HTTP API response."""
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body, default=str),
    }
