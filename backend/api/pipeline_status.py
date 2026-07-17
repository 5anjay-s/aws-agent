"""Lambda handler: GET /pipeline/status — pipeline execution statuses.

Retrieves recent Step Functions execution history with status and timing.

Requirements: 13.5
"""

import json
import os

import boto3

STATE_MACHINE_ARN = os.environ.get("STATE_MACHINE_ARN", "")

sfn_client = boto3.client("stepfunctions")


def handler(event, context):
    """Get pipeline execution statuses.

    Query Parameters:
        limit: Maximum number of executions to return (default: 10)
    """
    params = event.get("queryStringParameters") or {}
    limit = min(int(params.get("limit", "10")), 50)

    try:
        response = sfn_client.list_executions(
            stateMachineArn=STATE_MACHINE_ARN,
            maxResults=limit,
        )

        executions = []
        for execution in response.get("executions", []):
            executions.append({
                "execution_arn": execution["executionArn"],
                "name": execution["name"],
                "status": execution["status"],
                "start_date": execution["startDate"].isoformat(),
                "stop_date": execution.get("stopDate", "").isoformat() if execution.get("stopDate") else None,
            })

        return _response(200, {"executions": executions, "count": len(executions)})
    except Exception as e:
        print(f"Error getting pipeline status: {e}")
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
