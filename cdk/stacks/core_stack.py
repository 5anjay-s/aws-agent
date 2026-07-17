"""Core infrastructure stack: DynamoDB, SQS Dead Letter Queue, EventBridge Scheduler.

Requirements: 5.1, 5.2, 5.3, 10.3, 1.1, 12.1, 12.2
"""

from aws_cdk import (
    Duration,
    RemovalPolicy,
    Stack,
    aws_dynamodb as dynamodb,
    aws_events as events,
    aws_sqs as sqs,
)
from constructs import Construct


class CoreStack(Stack):
    """Core stack providing shared infrastructure for HackOps AI.

    Resources:
    - DynamoDB single-table with GSI1 (platform+deadline) and GSI2 (status+priority_score)
    - SQS Dead Letter Queue with 14-day message retention
    - EventBridge Scheduler rule (6-hour rate) — target will be wired in pipeline stack
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- DynamoDB Single Table ---
        self.table = dynamodb.Table(
            self,
            "HackathonsTable",
            partition_key=dynamodb.Attribute(
                name="PK", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="SK", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # GSI1: Filter by platform + deadline
        self.table.add_global_secondary_index(
            index_name="GSI1-platform-deadline",
            partition_key=dynamodb.Attribute(
                name="platform", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="deadline", type=dynamodb.AttributeType.STRING
            ),
        )

        # GSI2: Filter by status + priority_score
        self.table.add_global_secondary_index(
            index_name="GSI2-status-priority",
            partition_key=dynamodb.Attribute(
                name="status", type=dynamodb.AttributeType.STRING
            ),
            sort_key=dynamodb.Attribute(
                name="priority_score", type=dynamodb.AttributeType.NUMBER
            ),
        )

        # --- SQS Dead Letter Queue ---
        self.dlq = sqs.Queue(
            self,
            "DeadLetterQueue",
            retention_period=Duration.days(14),
        )

        # --- EventBridge Scheduler Rule (6-hour rate) ---
        # The target (Step Functions state machine) will be added by the pipeline stack.
        # We expose the rule so other stacks can attach targets.
        self.scheduler_rule = events.Rule(
            self,
            "DiscoverySchedulerRule",
            schedule=events.Schedule.rate(Duration.hours(6)),
            description="Triggers the HackOps discovery pipeline every 6 hours",
        )
