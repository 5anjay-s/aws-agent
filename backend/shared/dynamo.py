"""DynamoDB CRUD helpers for the HackOps AI single-table design.

Provides put, get, query (GSI1/GSI2), and scan operations against the
hackathons table. All functions accept a boto3 DynamoDB Table resource.
"""

from typing import Any, Optional

import boto3
from boto3.dynamodb.conditions import Attr, Key


def get_table(table_name: str, region: str = "us-east-1"):
    """Get a boto3 DynamoDB Table resource.

    Args:
        table_name: Name of the DynamoDB table.
        region: AWS region. Defaults to us-east-1.

    Returns:
        A boto3 DynamoDB Table resource.
    """
    dynamodb = boto3.resource("dynamodb", region_name=region)
    return dynamodb.Table(table_name)


def put_item(table, item: dict[str, Any]) -> dict:
    """Write an item to DynamoDB.

    Args:
        table: boto3 DynamoDB Table resource.
        item: Dictionary representing the item to store.

    Returns:
        The DynamoDB PutItem response.
    """
    response = table.put_item(Item=item)
    return response


def get_item(table, pk: str, sk: str) -> Optional[dict]:
    """Retrieve a single item by primary key.

    Args:
        table: boto3 DynamoDB Table resource.
        pk: Partition key value (e.g., "HACKATHON#<id>").
        sk: Sort key value (e.g., "METADATA").

    Returns:
        The item dict if found, otherwise None.
    """
    response = table.get_item(Key={"PK": pk, "SK": sk})
    return response.get("Item")


def query_gsi1(
    table,
    platform: str,
    deadline_from: Optional[str] = None,
    deadline_to: Optional[str] = None,
) -> list[dict]:
    """Query GSI1 (platform + deadline) for hackathons on a given platform.

    Args:
        table: boto3 DynamoDB Table resource.
        platform: Platform name to filter by (GSI1 partition key).
        deadline_from: Optional ISO datetime lower bound for deadline range.
        deadline_to: Optional ISO datetime upper bound for deadline range.

    Returns:
        List of matching item dicts.
    """
    key_condition = Key("platform").eq(platform)

    if deadline_from and deadline_to:
        key_condition = key_condition & Key("deadline").between(deadline_from, deadline_to)
    elif deadline_from:
        key_condition = key_condition & Key("deadline").gte(deadline_from)
    elif deadline_to:
        key_condition = key_condition & Key("deadline").lte(deadline_to)

    response = table.query(
        IndexName="GSI1-platform-deadline",
        KeyConditionExpression=key_condition,
    )
    return response.get("Items", [])


def query_gsi2(
    table,
    status: str,
    min_priority: Optional[int] = None,
    max_priority: Optional[int] = None,
    scan_forward: bool = False,
) -> list[dict]:
    """Query GSI2 (status + priority_score) for hackathons by status.

    Args:
        table: boto3 DynamoDB Table resource.
        status: Hackathon status to filter by (GSI2 partition key).
        min_priority: Optional minimum priority score.
        max_priority: Optional maximum priority score.
        scan_forward: If True, sort ascending by priority_score. Defaults to False (descending).

    Returns:
        List of matching item dicts, sorted by priority_score.
    """
    key_condition = Key("status").eq(status)

    if min_priority is not None and max_priority is not None:
        key_condition = key_condition & Key("priority_score").between(min_priority, max_priority)
    elif min_priority is not None:
        key_condition = key_condition & Key("priority_score").gte(min_priority)
    elif max_priority is not None:
        key_condition = key_condition & Key("priority_score").lte(max_priority)

    response = table.query(
        IndexName="GSI2-status-priority",
        KeyConditionExpression=key_condition,
        ScanIndexForward=scan_forward,
    )
    return response.get("Items", [])


def scan_table(
    table,
    filters: Optional[dict[str, Any]] = None,
) -> list[dict]:
    """Scan the table with optional attribute filters.

    Use sparingly — prefer GSI queries for known access patterns.

    Args:
        table: boto3 DynamoDB Table resource.
        filters: Optional dict of attribute_name -> value to filter by equality.

    Returns:
        List of matching item dicts.
    """
    scan_kwargs: dict[str, Any] = {}

    if filters:
        filter_expression = None
        for attr_name, attr_value in filters.items():
            condition = Attr(attr_name).eq(attr_value)
            if filter_expression is None:
                filter_expression = condition
            else:
                filter_expression = filter_expression & condition
        if filter_expression is not None:
            scan_kwargs["FilterExpression"] = filter_expression

    response = table.scan(**scan_kwargs)
    items = response.get("Items", [])

    # Handle pagination
    while "LastEvaluatedKey" in response:
        scan_kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))

    return items


def get_top_hackathons(table, status: str, limit: int = 10) -> list[dict]:
    """Get the top-priority hackathons for a given status, sorted descending by priority_score.

    Uses GSI2 (status + priority_score) with ScanIndexForward=False (descending)
    and a Limit parameter to return at most `limit` results.

    Args:
        table: boto3 DynamoDB Table resource.
        status: Hackathon status to filter by (e.g., "upcoming", "active").
        limit: Maximum number of results to return. Defaults to 10.

    Returns:
        List of item dicts sorted by priority_score descending, up to `limit` items.
    """
    key_condition = Key("status").eq(status)

    response = table.query(
        IndexName="GSI2-status-priority",
        KeyConditionExpression=key_condition,
        ScanIndexForward=False,
        Limit=limit,
    )
    return response.get("Items", [])


def get_hackathons_by_priority_range(
    table,
    status: str,
    min_score: int,
    max_score: int,
) -> list[dict]:
    """Get hackathons within a specific priority score range for a given status.

    Uses GSI2 (status + priority_score) with a BETWEEN key condition on priority_score.
    Results are returned in descending priority order.

    Args:
        table: boto3 DynamoDB Table resource.
        status: Hackathon status to filter by (e.g., "upcoming", "active").
        min_score: Minimum priority score (inclusive), must be >= 0.
        max_score: Maximum priority score (inclusive), must be <= 100.

    Returns:
        List of item dicts with priority_score between min_score and max_score (inclusive),
        sorted by priority_score descending.
    """
    key_condition = Key("status").eq(status) & Key("priority_score").between(
        min_score, max_score
    )

    response = table.query(
        IndexName="GSI2-status-priority",
        KeyConditionExpression=key_condition,
        ScanIndexForward=False,
    )
    return response.get("Items", [])


def delete_item(table, pk: str, sk: str) -> dict:
    """Delete an item by primary key.

    Args:
        table: boto3 DynamoDB Table resource.
        pk: Partition key value.
        sk: Sort key value.

    Returns:
        The DynamoDB DeleteItem response.
    """
    response = table.delete_item(Key={"PK": pk, "SK": sk})
    return response


def update_item(
    table,
    pk: str,
    sk: str,
    update_expression: str,
    expression_values: dict[str, Any],
    expression_names: Optional[dict[str, str]] = None,
) -> dict:
    """Update an item with an update expression.

    Args:
        table: boto3 DynamoDB Table resource.
        pk: Partition key value.
        sk: Sort key value.
        update_expression: DynamoDB UpdateExpression string.
        expression_values: ExpressionAttributeValues dict.
        expression_names: Optional ExpressionAttributeNames dict.

    Returns:
        The DynamoDB UpdateItem response.
    """
    kwargs: dict[str, Any] = {
        "Key": {"PK": pk, "SK": sk},
        "UpdateExpression": update_expression,
        "ExpressionAttributeValues": expression_values,
    }
    if expression_names:
        kwargs["ExpressionAttributeNames"] = expression_names

    response = table.update_item(**kwargs)
    return response
