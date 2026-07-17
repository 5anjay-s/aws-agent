"""Lambda handler: POST /pipeline/trigger — manual pipeline trigger.

Starts a Step Functions execution for the discovery pipeline.

Requirements: 13.4
"""

import json
import os
from datetime import datetime, timezone

import boto3

STATE_MACHINE_ARN = os.environ.get("STATE_MACHINE_ARN", "")

sfn_client = boto3.client("stepfunctions")


def handler(event, context):
    """Trigger the discovery pipeline manually.

    Starts a new Step Functions execution with trigger source 'manual'.
    """
    try:
        execution_name = f"manual-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"

        response = sfn_client.start_execution(
            stateMachineArn=STATE_MACHINE_ARN,
            name=execution_name,
            input=json.dumps({
                "trigger": "manual",
                "source": "dashboard",
                "triggered_at": datetime.now(timezone.utc).isoformat(),
            }),
        )

        return _response(200, {
            "message": "Pipeline triggered successfully",
            "execution_arn": response["executionArn"],
            "start_date": response["startDate"].isoformat(),
        })
    except Exception as e:
        print(f"Error triggering pipeline: {e}")
        return _response(500, {"message": f"Failed to trigger pipeline: {str(e)}"})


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
