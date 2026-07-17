"""Scraper infrastructure stack: Lambda functions for all 5 platform scrapers + Playwright fallback.

Requirements: 12.1, 12.2, 2.3

Each scraper Lambda has its own IAM role with least-privilege permissions:
  - S3 PutObject on the error log bucket (for raw HTML logging on unrecoverable errors)
  - DynamoDB read access (for cross-referencing existing records)

The Playwright container Lambda provides headless browser rendering as a fallback
when BeautifulSoup HTML parsing cannot extract required fields.
"""

from aws_cdk import (
    Duration,
    RemovalPolicy,
    Stack,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_s3 as s3,
    aws_sqs as sqs,
)
from constructs import Construct

# Platform scraper configurations
SCRAPER_PLATFORMS = ["devpost", "devfolio", "mlh", "unstop", "hackerearth"]


class ScraperStack(Stack):
    """Scraper stack providing Lambda functions for all 5 platform scrapers.

    Resources:
    - S3 bucket for error logging (raw HTML on unrecoverable errors)
    - 5 scraper Lambda functions (one per platform) with individual IAM roles
    - 1 Playwright container Lambda for headless browser fallback

    Props (from CoreStack):
    - table: DynamoDB table for cross-referencing existing records
    - dlq: SQS Dead Letter Queue for failed messages
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        table: dynamodb.ITable,
        dlq: sqs.IQueue,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- S3 Bucket for Error Logging ---
        self.error_log_bucket = s3.Bucket(
            self,
            "ScraperErrorLogBucket",
            bucket_name=None,  # Auto-generated
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
        )

        # --- Scraper Lambda Functions ---
        self.scraper_lambdas: dict[str, lambda_.Function] = {}

        for platform in SCRAPER_PLATFORMS:
            scraper_fn = self._create_scraper_lambda(
                platform=platform,
                table=table,
                dlq=dlq,
            )
            self.scraper_lambdas[platform] = scraper_fn

        # --- Playwright Container Lambda ---
        self.playwright_lambda = self._create_playwright_lambda(
            table=table,
        )

    def _create_scraper_lambda(
        self,
        platform: str,
        table: dynamodb.ITable,
        dlq: sqs.IQueue,
    ) -> lambda_.Function:
        """Create a scraper Lambda function with least-privilege IAM role.

        Args:
            platform: Platform name (e.g., "devpost").
            table: DynamoDB table for read access.
            dlq: Dead Letter Queue for failed invocations.

        Returns:
            The created Lambda function.
        """
        # Create a dedicated IAM role for this scraper
        role = iam.Role(
            self,
            f"Scraper{platform.capitalize()}Role",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description=f"Execution role for the {platform} scraper Lambda",
        )

        # Basic Lambda execution (CloudWatch Logs)
        role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AWSLambdaBasicExecutionRole"
            )
        )

        # S3 PutObject — only on the error log bucket, scoped to errors/<platform>/ prefix
        role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:PutObject"],
                resources=[
                    self.error_log_bucket.arn_for_objects(f"errors/{platform}/*")
                ],
            )
        )

        # DynamoDB read-only access — GetItem, Query, Scan on main table and indexes
        role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:Query",
                    "dynamodb:Scan",
                ],
                resources=[
                    table.table_arn,
                    f"{table.table_arn}/index/*",
                ],
            )
        )

        # Create the Lambda function
        scraper_fn = lambda_.Function(
            self,
            f"Scraper{platform.capitalize()}Fn",
            function_name=f"hackops-scraper-{platform}",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler=f"backend.scrapers.handlers.{platform}_handler.lambda_handler",
            code=lambda_.Code.from_asset(
                path=".",
                exclude=[
                    "cdk",
                    "frontend",
                    "tests",
                    ".git",
                    ".kiro",
                    "__pycache__",
                    "*.pyc",
                    "node_modules",
                ],
            ),
            role=role,
            timeout=Duration.minutes(5),
            memory_size=256,
            environment={
                "ERROR_LOG_BUCKET": self.error_log_bucket.bucket_name,
                "DYNAMODB_TABLE_NAME": table.table_name,
                "PLATFORM": platform,
            },
            dead_letter_queue=dlq,
            description=f"HackOps AI {platform} platform scraper",
        )

        return scraper_fn

    def _create_playwright_lambda(
        self,
        table: dynamodb.ITable,
    ) -> lambda_.DockerImageFunction:
        """Create the Playwright container Lambda for headless browser fallback.

        Uses a Docker image with Playwright and Chromium pre-installed.
        Has higher memory (1024MB) and timeout (10min) for browser rendering.

        Args:
            table: DynamoDB table for read access.

        Returns:
            The created Docker-based Lambda function.
        """
        # Create a dedicated IAM role for Playwright Lambda
        role = iam.Role(
            self,
            "PlaywrightLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Execution role for the Playwright headless browser Lambda",
        )

        # Basic Lambda execution (CloudWatch Logs)
        role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "service-role/AWSLambdaBasicExecutionRole"
            )
        )

        # S3 PutObject — for error logging from any platform via Playwright
        role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:PutObject"],
                resources=[
                    self.error_log_bucket.arn_for_objects("errors/*")
                ],
            )
        )

        # DynamoDB read-only access
        role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:Query",
                    "dynamodb:Scan",
                ],
                resources=[
                    table.table_arn,
                    f"{table.table_arn}/index/*",
                ],
            )
        )

        # Create Docker-based Lambda function
        playwright_fn = lambda_.DockerImageFunction(
            self,
            "PlaywrightFn",
            function_name="hackops-scraper-playwright",
            code=lambda_.DockerImageCode.from_image_asset(
                directory=".",
                file="Dockerfile.playwright",
            ),
            role=role,
            timeout=Duration.minutes(10),
            memory_size=1024,
            environment={
                "ERROR_LOG_BUCKET": self.error_log_bucket.bucket_name,
                "DYNAMODB_TABLE_NAME": table.table_name,
            },
            description="HackOps AI Playwright headless browser Lambda for scraper fallback",
        )

        return playwright_fn
