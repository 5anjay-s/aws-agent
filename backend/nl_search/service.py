"""NL Search Service — Natural language to DynamoDB filter translation.

Translates free-text user queries into structured DynamoDB filter expressions
using Amazon Nova Micro via Bedrock, then executes the filter and returns results.

Requirements: 8.1, 8.2, 8.3
"""

import json
import logging
from typing import Any, Optional

import boto3
from boto3.dynamodb.conditions import Attr, Key

logger = logging.getLogger(__name__)

MODEL_ID = "amazon.nova-micro-v1:0"

NL_SEARCH_PROMPT = """Parse the following search query into a DynamoDB filter expression.
Return a JSON object with fields: platform, status, date_from, date_to, min_priority, difficulty.
Only include fields that are explicitly or implicitly referenced in the query.
If the query cannot be parsed, return {{"error": "unparseable", "reason": "..."}}.

Query: {query}"""


class NLSearchError(Exception):
    """Raised when a natural language query cannot be interpreted."""

    def __init__(self, message: str, reason: Optional[str] = None):
        super().__init__(message)
        self.reason = reason


class NLSearchService:
    """Translate free-text queries into structured DynamoDB filters.

    Uses Amazon Nova Micro via Bedrock to parse natural language queries into
    a structured JSON filter expression, then executes the filter against
    DynamoDB and returns matching hackathon records.

    Args:
        table: A boto3 DynamoDB Table resource.
        bedrock_client: Optional boto3 bedrock-runtime client (created if not provided).
    """

    def __init__(self, table, bedrock_client=None):
        self.table = table
        self.bedrock_client = bedrock_client or boto3.client("bedrock-runtime")

    def search(self, query: str) -> dict[str, Any]:
        """Execute a natural language search against DynamoDB.

        Sends the query to Bedrock for filter extraction, parses the response,
        and executes the resulting filter against DynamoDB.

        Args:
            query: Free-text natural language query from the user.

        Returns:
            A dict with keys:
                - items: list of matching DynamoDB item dicts
                - count: number of results
                - filter: the structured filter extracted by Bedrock

        Raises:
            NLSearchError: If the query cannot be parsed into a valid filter.
            ValueError: If the query is empty or whitespace-only.
        """
        query = query.strip()
        if not query:
            raise ValueError("Query must not be empty")

        filter_expr = self._extract_filter(query)
        items = self._execute_filter(filter_expr)

        return {
            "items": items,
            "count": len(items),
            "filter": filter_expr,
        }

    def _extract_filter(self, query: str) -> dict[str, Any]:
        """Invoke Bedrock to extract a structured filter from a NL query.

        Args:
            query: The user's natural language query.

        Returns:
            A dict with filter fields (platform, status, date_from, date_to,
            min_priority, difficulty). Only fields referenced in the query
            are included.

        Raises:
            NLSearchError: If Bedrock indicates the query is unparseable or
                if the response is not valid JSON.
        """
        prompt = NL_SEARCH_PROMPT.format(query=query)
        response = self._invoke_bedrock(prompt)
        filter_expr = self._parse_response(response)

        if "error" in filter_expr:
            reason = filter_expr.get("reason", "unknown")
            raise NLSearchError(
                f"Could not interpret query: {reason}",
                reason=reason,
            )

        return filter_expr

    def _invoke_bedrock(self, prompt: str) -> dict[str, Any]:
        """Invoke Amazon Nova Micro via Bedrock Runtime API.

        Args:
            prompt: The formatted prompt to send to the model.

        Returns:
            The parsed JSON response body from Bedrock.
        """
        body = json.dumps({
            "inputText": prompt,
            "textGenerationConfig": {
                "maxTokenCount": 256,
                "temperature": 0.2,
                "topP": 0.9,
            },
        })

        response = self.bedrock_client.invoke_model(
            modelId=MODEL_ID,
            body=body,
        )

        response_body = json.loads(response["body"].read())
        return response_body

    def _parse_response(self, response: dict[str, Any]) -> dict[str, Any]:
        """Parse the Bedrock response and extract the filter JSON.

        Handles markdown code fencing and validates that the output is
        valid JSON.

        Args:
            response: The raw response body from Bedrock.

        Returns:
            The parsed filter dict.

        Raises:
            NLSearchError: If the response cannot be parsed as JSON.
        """
        try:
            output_text = response["results"][0]["outputText"]
        except (KeyError, IndexError) as e:
            raise NLSearchError(
                "Could not interpret query: AI response was not valid JSON",
                reason="unexpected_response_structure",
            ) from e

        # Strip any markdown fencing if present
        text = output_text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        try:
            result = json.loads(text)
        except json.JSONDecodeError as e:
            raise NLSearchError(
                "Could not interpret query: AI response was not valid JSON",
                reason="invalid_json",
            ) from e

        if not isinstance(result, dict):
            raise NLSearchError(
                "Could not interpret query: AI response was not a JSON object",
                reason="invalid_format",
            )

        return result

    def _execute_filter(self, filter_expr: dict[str, Any]) -> list[dict]:
        """Execute the structured filter against DynamoDB.

        Uses GSI1 (platform + deadline) or GSI2 (status + priority_score)
        when applicable, falling back to a table scan with filters.
        Additional fields are applied as in-memory post-filters.

        Args:
            filter_expr: The structured filter dict with optional keys:
                platform, status, date_from, date_to, min_priority, difficulty.

        Returns:
            List of matching DynamoDB item dicts.
        """
        platform = filter_expr.get("platform")
        status = filter_expr.get("status")
        date_from = filter_expr.get("date_from")
        date_to = filter_expr.get("date_to")
        min_priority = filter_expr.get("min_priority")
        difficulty = filter_expr.get("difficulty")

        # Use GSI1 if platform is specified (most selective index path)
        if platform:
            key_condition = Key("platform").eq(platform)
            if date_from and date_to:
                key_condition = key_condition & Key("deadline").between(
                    date_from, date_to
                )
            elif date_from:
                key_condition = key_condition & Key("deadline").gte(date_from)
            elif date_to:
                key_condition = key_condition & Key("deadline").lte(date_to)

            response = self.table.query(
                IndexName="GSI1-platform-deadline",
                KeyConditionExpression=key_condition,
            )
            items = response.get("Items", [])

        # Use GSI2 if status is specified (without platform)
        elif status:
            response = self.table.query(
                IndexName="GSI2-status-priority",
                KeyConditionExpression=Key("status").eq(status),
                ScanIndexForward=False,
            )
            items = response.get("Items", [])

        # Fallback to scan with METADATA filter
        else:
            response = self.table.scan(
                FilterExpression=Attr("SK").eq("METADATA")
            )
            items = response.get("Items", [])

        # Apply additional in-memory post-filters
        if min_priority is not None:
            items = [
                i for i in items
                if (i.get("priority_score") or 0) >= min_priority
            ]
        if difficulty:
            items = [i for i in items if i.get("difficulty") == difficulty]
        if not platform and date_from:
            items = [i for i in items if i.get("deadline", "") >= date_from]
        if not platform and date_to:
            items = [i for i in items if i.get("deadline", "") <= date_to]

        return items
