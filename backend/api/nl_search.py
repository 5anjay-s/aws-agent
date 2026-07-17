"""Lambda handler: POST /hackathons/nl-search — natural language search.

Translates free-text queries into structured DynamoDB filters using Bedrock Nova Micro.

Requirements: 13.3, 8.1, 8.2, 8.3
"""

import json
import os

import boto3
from boto3.dynamodb.conditions import Attr, Key

TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "")

dynamodb_resource = boto3.resource("dynamodb")
table = dynamodb_resource.Table(TABLE_NAME)
bedrock = boto3.client("bedrock-runtime")

NL_SEARCH_PROMPT = """Parse the following search query into a DynamoDB filter expression.
Return a JSON object with fields: platform, status, date_from, date_to, min_priority, difficulty.
Only include fields that are explicitly or implicitly referenced in the query.
If the query cannot be parsed, return {{"error": "unparseable", "reason": "..."}}.

Query: {query}"""


def handler(event, context):
    """Natural language search for hackathons.

    Request Body (JSON):
        query: Free-text natural language query string
    """
    try:
        body = json.loads(event.get("body", "{}"))
    except (json.JSONDecodeError, TypeError):
        return _response(400, {"message": "Invalid JSON body"})

    query = body.get("query", "").strip()
    if not query:
        return _response(400, {"message": "Field 'query' is required"})

    try:
        # Invoke Bedrock Nova Micro for NL → structured filter
        prompt = NL_SEARCH_PROMPT.format(query=query)
        bedrock_response = bedrock.invoke_model(
            modelId="amazon.nova-micro-v1:0",
            body=json.dumps({
                "inputText": prompt,
                "textGenerationConfig": {"maxTokenCount": 256},
            }),
        )
        response_body = json.loads(bedrock_response["body"].read())
        result_text = response_body.get("results", [{}])[0].get("outputText", "{}")
        filter_expr = json.loads(result_text)

        if "error" in filter_expr:
            return _response(400, {
                "message": f"Could not interpret query: {filter_expr.get('reason', 'unknown')}",
            })

        # Execute the structured filter against DynamoDB
        items = _execute_filter(filter_expr)
        return _response(200, {"items": items, "count": len(items), "filter": filter_expr})

    except json.JSONDecodeError:
        return _response(400, {"message": "Could not interpret query: AI response was not valid JSON"})
    except Exception as e:
        print(f"Error in NL search: {e}")
        return _response(500, {"message": "Internal server error"})


def _execute_filter(filter_expr: dict) -> list:
    """Execute a structured filter against DynamoDB."""
    platform = filter_expr.get("platform")
    status = filter_expr.get("status")
    date_from = filter_expr.get("date_from")
    date_to = filter_expr.get("date_to")
    min_priority = filter_expr.get("min_priority")
    difficulty = filter_expr.get("difficulty")

    # Use GSI if platform or status is specified
    if platform:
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
        items = response.get("Items", [])
    elif status:
        response = table.query(
            IndexName="GSI2-status-priority",
            KeyConditionExpression=Key("status").eq(status),
            ScanIndexForward=False,
        )
        items = response.get("Items", [])
    else:
        response = table.scan(FilterExpression=Attr("SK").eq("METADATA"))
        items = response.get("Items", [])

    # Apply additional in-memory filters
    if min_priority is not None:
        items = [i for i in items if (i.get("priority_score") or 0) >= min_priority]
    if difficulty:
        items = [i for i in items if i.get("difficulty") == difficulty]
    if not platform and date_from:
        items = [i for i in items if i.get("deadline", "") >= date_from]
    if not platform and date_to:
        items = [i for i in items if i.get("deadline", "") <= date_to]

    return items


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
