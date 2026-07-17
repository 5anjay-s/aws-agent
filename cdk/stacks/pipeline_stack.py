"""Pipeline orchestration stack: Step Functions state machine.

Defines the discovery pipeline orchestrator using AWS Step Functions with:
- Parallel state for 5 platform scrapers
- Error handling with Catch blocks routing to DLQ
- Sequential post-processing: Deduplication → Enrichment → Notion Sync
- Execution status computation (success / partial_failure / failure)
- CloudWatch metrics at each state transition
- EventBridge scheduler integration

Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 1.1
"""

from aws_cdk import (
    Duration,
    Stack,
    aws_dynamodb as dynamodb,
    aws_events as events,
    aws_events_targets as events_targets,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_sqs as sqs,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
)
from constructs import Construct

PLATFORMS = ["devpost", "devfolio", "mlh", "unstop", "hackerearth"]


class PipelineStack(Stack):
    """Step Functions orchestration pipeline for HackOps AI discovery.

    Props (via kwargs):
        scraper_lambdas: dict[str, lambda_.IFunction] — map of platform name to Lambda
        table: dynamodb.ITable — DynamoDB hackathons table
        dlq: sqs.IQueue — Dead Letter Queue for failed messages
        scheduler_rule: events.Rule | None — (optional) external EventBridge rule.
            If provided, the state machine ARN is exposed for external wiring.
            The stack also creates its own 6-hour schedule rule internally.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        scraper_lambdas: dict[str, lambda_.IFunction],
        table: dynamodb.ITable,
        dlq: sqs.IQueue,
        scheduler_rule: events.Rule | None = None,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- Placeholder Lambdas for post-processing stages ---
        # These will be replaced with real implementations in later tasks.

        dedup_lambda = lambda_.Function(
            self,
            "DeduplicationFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="index.handler",
            code=lambda_.Code.from_inline(
                'def handler(event, context):\n'
                '    """Placeholder: Deduplication engine."""\n'
                '    return {"statusCode": 200, "body": "dedup placeholder"}\n'
            ),
            timeout=Duration.minutes(5),
            description="Deduplication engine - merges duplicate hackathon records",
        )
        table.grant_read_write_data(dedup_lambda)

        enrichment_lambda = lambda_.Function(
            self,
            "EnrichmentFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="index.handler",
            code=lambda_.Code.from_inline(
                'def handler(event, context):\n'
                '    """Placeholder: Enrichment service."""\n'
                '    return {"statusCode": 200, "body": "enrichment placeholder"}\n'
            ),
            timeout=Duration.minutes(5),
            description="Enrichment service - AI insights via Bedrock Nova Micro",
        )
        table.grant_read_write_data(enrichment_lambda)

        notion_sync_lambda = lambda_.Function(
            self,
            "NotionSyncFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="index.handler",
            code=lambda_.Code.from_inline(
                'def handler(event, context):\n'
                '    """Placeholder: Notion sync service."""\n'
                '    return {"statusCode": 200, "body": "notion sync placeholder"}\n'
            ),
            timeout=Duration.minutes(5),
            description="Notion sync service - pushes records to Notion database",
        )
        table.grant_read_data(notion_sync_lambda)

        # --- Build Parallel Scraping State with per-branch error handling ---
        parallel_scrape = sfn.Parallel(
            self,
            "ScrapeAllPlatforms",
            comment="Invoke all 5 platform scrapers in parallel",
            result_path="$.scrape_results",
        )

        for platform in PLATFORMS:
            scraper_fn = scraper_lambdas[platform]

            # Per-branch error handler: record failure and send to DLQ
            branch_dlq_send = tasks.SqsSendMessage(
                self,
                f"SendToDLQ_{platform}",
                queue=dlq,
                message_body=sfn.TaskInput.from_object(
                    {
                        "source": "scraper",
                        "platform": platform,
                        "error.$": "$.error",
                        "cause.$": "$.cause",
                        "timestamp.$": "$$.State.EnteredTime",
                    }
                ),
                comment=f"Route {platform} scraper failure to DLQ",
            )

            # Record the branch as failed after DLQ send
            branch_failure_pass = sfn.Pass(
                self,
                f"RecordFailure_{platform}",
                comment=f"Record {platform} branch failure",
                result=sfn.Result.from_object(
                    {"platform": platform, "status": "failure"}
                ),
            )
            branch_dlq_send.next(branch_failure_pass)

            # Invoke scraper with retry and catch
            invoke_scraper = tasks.LambdaInvoke(
                self,
                f"Scrape_{platform}",
                lambda_function=scraper_fn,
                payload=sfn.TaskInput.from_object({"platform": platform}),
                result_selector={
                    "platform": platform,
                    "status": "success",
                    "payload.$": "$.Payload",
                },
                comment=f"Invoke {platform} scraper",
            )
            invoke_scraper.add_retry(
                errors=[
                    "Lambda.ServiceException",
                    "Lambda.TooManyRequestsException",
                    "Lambda.AWSLambdaException",
                ],
                interval=Duration.seconds(2),
                max_attempts=2,
                backoff_rate=2.0,
            )
            invoke_scraper.add_catch(
                handler=branch_dlq_send,
                errors=["States.ALL"],
                result_path="$",
            )

            parallel_scrape.branch(invoke_scraper)

        # --- Sequential Post-Processing States ---

        # Deduplication
        dedup_metric = sfn.Pass(
            self,
            "Metric_DeduplicationStart",
            comment="Emit metric: DeduplicationStarted",
            result=sfn.Result.from_object({"metric": "DeduplicationStarted"}),
            result_path="$.metrics.deduplication_start",
        )

        invoke_dedup = tasks.LambdaInvoke(
            self,
            "RunDeduplication",
            lambda_function=dedup_lambda,
            payload=sfn.TaskInput.from_json_path_at("$"),
            result_path="$.dedup_result",
            comment="Run deduplication engine on scraped records",
        )
        invoke_dedup.add_retry(
            errors=["Lambda.ServiceException", "Lambda.AWSLambdaException"],
            interval=Duration.seconds(2),
            max_attempts=2,
            backoff_rate=2.0,
        )

        # DLQ handler for dedup failures
        dedup_dlq_send = tasks.SqsSendMessage(
            self,
            "SendToDLQ_dedup",
            queue=dlq,
            message_body=sfn.TaskInput.from_object(
                {
                    "source": "deduplication",
                    "error.$": "$.error",
                    "cause.$": "$.cause",
                    "timestamp.$": "$$.State.EnteredTime",
                }
            ),
            comment="Route deduplication failure to DLQ",
        )
        invoke_dedup.add_catch(
            handler=dedup_dlq_send,
            errors=["States.ALL"],
            result_path="$.errors.deduplication",
        )

        # Enrichment
        enrichment_metric = sfn.Pass(
            self,
            "Metric_EnrichmentStart",
            comment="Emit metric: EnrichmentStarted",
            result=sfn.Result.from_object({"metric": "EnrichmentStarted"}),
            result_path="$.metrics.enrichment_start",
        )

        invoke_enrichment = tasks.LambdaInvoke(
            self,
            "RunEnrichment",
            lambda_function=enrichment_lambda,
            payload=sfn.TaskInput.from_json_path_at("$"),
            result_path="$.enrichment_result",
            comment="Run AI enrichment via Bedrock Nova Micro",
        )
        invoke_enrichment.add_retry(
            errors=["Lambda.ServiceException", "Lambda.AWSLambdaException"],
            interval=Duration.seconds(2),
            max_attempts=2,
            backoff_rate=2.0,
        )

        # DLQ handler for enrichment failures
        enrichment_dlq_send = tasks.SqsSendMessage(
            self,
            "SendToDLQ_enrichment",
            queue=dlq,
            message_body=sfn.TaskInput.from_object(
                {
                    "source": "enrichment",
                    "error.$": "$.error",
                    "cause.$": "$.cause",
                    "timestamp.$": "$$.State.EnteredTime",
                }
            ),
            comment="Route enrichment failure to DLQ",
        )
        invoke_enrichment.add_catch(
            handler=enrichment_dlq_send,
            errors=["States.ALL"],
            result_path="$.errors.enrichment",
        )

        # Notion Sync
        notion_metric = sfn.Pass(
            self,
            "Metric_NotionSyncStart",
            comment="Emit metric: NotionSyncStarted",
            result=sfn.Result.from_object({"metric": "NotionSyncStarted"}),
            result_path="$.metrics.notion_sync_start",
        )

        invoke_notion_sync = tasks.LambdaInvoke(
            self,
            "RunNotionSync",
            lambda_function=notion_sync_lambda,
            payload=sfn.TaskInput.from_json_path_at("$"),
            result_path="$.notion_sync_result",
            comment="Sync enriched records to Notion database",
        )
        invoke_notion_sync.add_retry(
            errors=["Lambda.ServiceException", "Lambda.AWSLambdaException"],
            interval=Duration.seconds(2),
            max_attempts=2,
            backoff_rate=2.0,
        )

        # DLQ handler for notion sync failures
        notion_dlq_send = tasks.SqsSendMessage(
            self,
            "SendToDLQ_notion_sync",
            queue=dlq,
            message_body=sfn.TaskInput.from_object(
                {
                    "source": "notion_sync",
                    "error.$": "$.error",
                    "cause.$": "$.cause",
                    "timestamp.$": "$$.State.EnteredTime",
                }
            ),
            comment="Route Notion sync failure to DLQ",
        )
        invoke_notion_sync.add_catch(
            handler=notion_dlq_send,
            errors=["States.ALL"],
            result_path="$.errors.notion_sync",
        )

        # --- Execution Status Computation ---
        # Choice state determines overall pipeline status based on scrape results.
        # The Parallel state outputs an array; branches that caught errors will have
        # status: "failure", successful ones will have status: "success".

        status_choice = sfn.Choice(
            self,
            "DetermineOverallStatus",
            comment="Compute execution status: success / partial_failure / failure",
        )

        # Terminal states for each outcome
        success_state = sfn.Pass(
            self,
            "PipelineSuccess",
            comment="All platforms scraped successfully",
            result=sfn.Result.from_object({"status": "success"}),
            result_path="$.execution_status",
        )

        partial_failure_state = sfn.Pass(
            self,
            "PipelinePartialFailure",
            comment="Some platforms failed, others succeeded",
            result=sfn.Result.from_object({"status": "partial_failure"}),
            result_path="$.execution_status",
        )

        failure_state = sfn.Pass(
            self,
            "PipelineFailure",
            comment="All platforms failed",
            result=sfn.Result.from_object({"status": "failure"}),
            result_path="$.execution_status",
        )

        # Final metric emission
        final_metric = sfn.Pass(
            self,
            "Metric_PipelineComplete",
            comment="Emit metric: PipelineCompleted",
            result=sfn.Result.from_object({"metric": "PipelineCompleted"}),
            result_path="$.metrics.pipeline_complete",
        )

        # Wire status determination:
        # Check scrape_results array entries for failures.
        # scrape_results[i].status == "failure" indicates that branch failed.
        # We check for any presence of failure in the results.
        # All failed = failure, some failed = partial_failure, none = success.
        status_choice.when(
            sfn.Condition.and_(
                sfn.Condition.string_equals("$.scrape_results[0].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[1].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[2].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[3].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[4].status", "failure"),
            ),
            failure_state.next(final_metric),
        )
        status_choice.when(
            sfn.Condition.or_(
                sfn.Condition.string_equals("$.scrape_results[0].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[1].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[2].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[3].status", "failure"),
                sfn.Condition.string_equals("$.scrape_results[4].status", "failure"),
            ),
            partial_failure_state.next(final_metric),
        )
        status_choice.otherwise(success_state.next(final_metric))

        # --- Assemble the State Machine Chain ---
        scrape_metric = sfn.Pass(
            self,
            "Metric_ScrapeStart",
            comment="Emit metric: ScrapeStarted",
            result=sfn.Result.from_object({"metric": "ScrapeStarted"}),
            result_path="$.metrics.scrape_start",
        )

        definition = (
            scrape_metric
            .next(parallel_scrape)
            .next(dedup_metric)
            .next(invoke_dedup)
            .next(enrichment_metric)
            .next(invoke_enrichment)
            .next(notion_metric)
            .next(invoke_notion_sync)
            .next(status_choice)
        )

        # --- State Machine ---
        self.state_machine = sfn.StateMachine(
            self,
            "DiscoveryPipeline",
            definition_body=sfn.DefinitionBody.from_chainable(definition),
            timeout=Duration.minutes(30),
            tracing_enabled=True,
            logs=sfn.LogOptions(
                destination=logs.LogGroup(
                    self,
                    "PipelineLogGroup",
                    retention=logs.RetentionDays.TWO_WEEKS,
                ),
                level=sfn.LogLevel.ALL,
                include_execution_data=True,
            ),
            state_machine_name="HackOpsDiscoveryPipeline",
            comment="HackOps AI discovery pipeline: scrape → dedup → enrich → sync",
        )

        # Grant DLQ send permissions to the state machine role
        dlq.grant_send_messages(self.state_machine)

        # --- EventBridge Scheduler: create internal rule to trigger state machine ---
        # This avoids cross-stack dependency cycles. The CoreStack's rule is
        # available for external wiring via app.py if needed.
        self.pipeline_schedule_rule = events.Rule(
            self,
            "PipelineScheduleRule",
            schedule=events.Schedule.rate(Duration.hours(6)),
            description="Triggers the HackOps discovery pipeline every 6 hours",
        )
        self.pipeline_schedule_rule.add_target(
            events_targets.SfnStateMachine(
                self.state_machine,
                input=events.RuleTargetInput.from_object(
                    {"trigger": "scheduled", "source": "eventbridge-scheduler"}
                ),
            )
        )

        # --- CloudWatch Metrics (built-in Step Functions metrics) ---
        # Expose metrics for use by monitoring stack or alarms.
        self.metric_executions_started = self.state_machine.metric_started()
        self.metric_executions_succeeded = self.state_machine.metric_succeeded()
        self.metric_executions_failed = self.state_machine.metric_failed()
        self.metric_executions_timed_out = self.state_machine.metric_timed_out()
