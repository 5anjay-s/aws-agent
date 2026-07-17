"""Lambda handler: GET /hackathons/search — text search hackathons.

Searches hackathon titles and descriptions using case-insensitive substring matching.

Requirements: 13.3
"""

import json
import os

import boto3
from boto3.dynamodb.conditions import Attr

TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "")

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)


def handler(event, context):
    """Search hackathons by text query.

    Query Parameters:
        q: Search term (case-insensitive substring match on title and description)
    """
    params = event.get("queryStringParameters") or {}
    query = params.get("q", "").strip()

    if not query:
        return _response(400, {"message": "Query parameter 'q' is required"})

    try:
        # Scan with filter expression for case-insensitive substring match
        # DynamoDB `contains` is case-sensitive, so we store and compare lowercase
        # In practice, for small datasets this scan is acceptable for a single-user app
        response = table.scan(
            FilterExpression=Attr("SK").eq("METADATA")
        )
        items = response.get("Items", [])

        # Filter in-memory for case-insensitive substring matching
        query_lower = query.lower()
        matching = [
            item for item in items
            if query_lower in item.get("title", "").lower()
            or query_lower in item.get("description", "").lower()
        ]

        return _response(200, {"items": matching, "count": len(matching), "query": query})
    except Exception as e:
        print(f"Error searching hackathons: {e}")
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
