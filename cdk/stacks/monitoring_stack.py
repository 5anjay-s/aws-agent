"""Monitoring stack: AWS Budgets, CloudWatch alarms, and log retention.

Defines cost guardrails and observability infrastructure:
- AWS Budget alarm at $200 monthly threshold with email notification
- CloudWatch alarm for Bedrock daily call count exceeding 80% of cap
- CloudWatch Logs retention set to 14 days for all Lambda log groups

Requirements: 11.1, 11.4, 11.5, 12.2
"""

from aws_cdk import (
    Duration,
    Stack,
    aws_budgets as budgets,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_logs as logs,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
)
from constructs import Construct

# Default daily Bedrock call cap
DEFAULT_BEDROCK_DAILY_CAP = 100

# Alarm threshold is 80% of cap
BEDROCK_ALARM_THRESHOLD_PERCENT = 0.80

# Lambda function names for log retention
LAMBDA_FUNCTION_NAMES = [
    "hackops-scraper-devpost",
    "hackops-scraper-devfolio",
    "hackops-scraper-mlh",
    "hackops-scraper-unstop",
    "hackops-scraper-hackerearth",
    "hackops-scraper-playwright",
]


class MonitoringStack(Stack):
    """Monitoring and cost guardrails stack for HackOps AI.

    Resources:
    - SNS topic for alarm notifications
    - AWS Budget: $200 monthly threshold with email alert
    - CloudWatch Alarm: triggers when custom metric DailyBedrockCalls > 80% of cap
    - CloudWatch Logs retention: 14 days for all Lambda log groups

    Props:
        notification_email: Email address for budget/alarm notifications.
        bedrock_daily_cap: Daily Bedrock API call cap (default 100).
        lambda_function_names: List of Lambda function names for log retention.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        notification_email: str = "admin@hackops.ai",
        bedrock_daily_cap: int = DEFAULT_BEDROCK_DAILY_CAP,
        lambda_function_names: list[str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        if lambda_function_names is None:
            lambda_function_names = LAMBDA_FUNCTION_NAMES

        # --- SNS Topic for Notifications ---
        self.alarm_topic = sns.Topic(
            self,
            "MonitoringAlarmTopic",
            display_name="HackOps AI Monitoring Alerts",
        )
        self.alarm_topic.add_subscription(
            subs.EmailSubscription(notification_email)
        )

        # --- AWS Budget Alarm: $200 Monthly Threshold ---
        self.budget = budgets.CfnBudget(
            self,
            "MonthlyBudget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(
                    amount=200,
                    unit="USD",
                ),
                budget_name="HackOpsAI-Monthly-200USD",
            ),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        comparison_operator="GREATER_THAN",
                        notification_type="FORECASTED",
                        threshold=80,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[
                        budgets.CfnBudget.SubscriberProperty(
                            address=notification_email,
                            subscription_type="EMAIL",
                        ),
                    ],
                ),
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        comparison_operator="GREATER_THAN",
                        notification_type="ACTUAL",
                        threshold=100,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[
                        budgets.CfnBudget.SubscriberProperty(
                            address=notification_email,
                            subscription_type="EMAIL",
                        ),
                    ],
                ),
            ],
        )

        # --- CloudWatch Alarm: Bedrock Daily Call Count > 80% of Cap ---
        # The Cost Guardian publishes a custom metric to the
        # "HackOpsAI/CostGuardian" namespace with metric name "DailyBedrockCalls".
        bedrock_alarm_threshold = int(
            bedrock_daily_cap * BEDROCK_ALARM_THRESHOLD_PERCENT
        )

        bedrock_calls_metric = cloudwatch.Metric(
            namespace="HackOpsAI/CostGuardian",
            metric_name="DailyBedrockCalls",
            statistic="Maximum",
            period=Duration.minutes(5),
        )

        self.bedrock_alarm = cloudwatch.Alarm(
            self,
            "BedrockDailyCapAlarm",
            alarm_name="HackOpsAI-Bedrock-DailyCap-80Percent",
            alarm_description=(
                f"Bedrock daily call count exceeded 80% of cap "
                f"({bedrock_alarm_threshold}/{bedrock_daily_cap})"
            ),
            metric=bedrock_calls_metric,
            threshold=bedrock_alarm_threshold,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        self.bedrock_alarm.add_alarm_action(
            cw_actions.SnsAction(self.alarm_topic)
        )

        # --- CloudWatch Logs Retention: 14 days for all Lambda log groups ---
        for fn_name in lambda_function_names:
            logs.LogRetention(
                self,
                f"LogRetention-{fn_name}",
                log_group_name=f"/aws/lambda/{fn_name}",
                retention=logs.RetentionDays.TWO_WEEKS,
            )
