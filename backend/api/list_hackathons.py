"""Lambda handler: GET /hackathons — list/filter hackathons.

Supports filtering by platform, status, date_from, date_to via query parameters.
Uses GSI1 (platform+deadline) or GSI2 (status+priority) depending on filters.

Requirements: 13.3
"""

import json
import os

import boto3
from boto3.dynamodb.conditions import Attr, Key

TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "")

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)


def handler(event, context):
    """List hackathons with optional filters.

    Query Parameters:
        platform: Filter by platform (uses GSI1)
        status: Filter by status (uses GSI2)
        date_from: Filter hackathons with deadline >= date_from (ISO format)
        date_to: Filter hackathons with deadline <= date_to (ISO format)
    """
    params = event.get("queryStringParameters") or {}
    platform = params.get("platform")
    status = params.get("status")
    date_from = params.get("date_from")
    date_to = params.get("date_to")

    try:
        if platform:
            items = _query_by_platform(platform, date_from, date_to)
        elif status:
            items = _query_by_status(status)
        else:
            items = _scan_with_filters(params)

        return _response(200, {"items": items, "count": len(items)})
    except Exception as e:
        print(f"Error listing hackathons: {e}")
        return _response(500, {"message": "Internal server error"})


def _query_by_platform(platform: str, date_from: str | None, date_to: str | None) -> list:
    """Query GSI1 by platform with optional deadline range."""
    key_condition = Key("platform").eq(platform)
    if date_from and date_to:
        key_condition = key_condition & Key("deadline").between(date_from, date_to)
    elif date_from:
        key_condition = key_condition & Key("deadline").gte(date_from)
    elif date_to:
        key_condition = key_condition & Key("deadline").lte(date_to)

    response = table.query(
        IndexName="GSI1-platform-deadline",
        KeyConditionExpression=key_condition,
    )
    return response.get("Items", [])


def _query_by_status(status: str) -> list:
    """Query GSI2 by status, sorted by priority_score descending."""
    response = table.query(
        IndexName="GSI2-status-priority",
        KeyConditionExpression=Key("status").eq(status),
        ScanIndexForward=False,  # Descending priority_score
    )
    return response.get("Items", [])


def _scan_with_filters(params: dict) -> list:
    """Scan table with optional filter expressions."""
    scan_kwargs = {}
    filter_expressions = []

    for key, value in params.items():
        if value:
            filter_expressions.append(Attr(key).eq(value))

    if filter_expressions:
        combined = filter_expressions[0]
        for expr in filter_expressions[1:]:
            combined = combined & expr
        scan_kwargs["FilterExpression"] = combined

    response = table.scan(**scan_kwargs)
    return response.get("Items", [])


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
