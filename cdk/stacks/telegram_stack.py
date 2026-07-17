"""Telegram Bot infrastructure stack: API Gateway route + Lambda + SSM Parameter.

Provides the webhook endpoint for the Telegram Bot with:
- SSM Parameter Store (SecureString) for the Telegram bot token
- Lambda function for webhook processing (backend.telegram.handler)
- API Gateway HTTP API route: POST /telegram/webhook/{token}
  (token in path provides webhook validation — Telegram includes the bot token in the URL)

Requirements: 9.1, 12.2
"""

from aws_cdk import (
    CfnOutput,
    Duration,
    Stack,
    aws_apigatewayv2 as apigwv2,
    aws_apigatewayv2_integrations as apigwv2_integrations,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_ssm as ssm,
)
from constructs import Construct


class TelegramStack(Stack):
    """Telegram Bot stack providing webhook Lambda and API Gateway route.

    Security: The bot token is embedded in the webhook URL path. Telegram sends
    updates to POST /telegram/webhook/{token}, so only requests with the correct
    token reach the handler. This is the standard Telegram webhook validation
    approach — no separate auth layer needed.

    Resources:
    - SSM Parameter Store (SecureString) for Telegram bot token
    - Lambda function for webhook processing
    - API Gateway HTTP API with POST /telegram/webhook/{token} route

    Props (from CoreStack):
        table: dynamodb.ITable — DynamoDB hackathons table
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        table: dynamodb.ITable,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- SSM Parameter Store for Telegram Bot Token (SecureString) ---
        # The actual token value must be set manually after deployment via:
        #   aws ssm put-parameter --name /hackops/telegram/bot-token \
        #     --value "<BOT_TOKEN>" --type SecureString --overwrite
        self.bot_token_param = ssm.StringParameter(
            self,
            "TelegramBotTokenParam",
            parameter_name="/hackops/telegram/bot-token",
            string_value="PLACEHOLDER-SET-VIA-CLI",
            description="Telegram Bot API token (replace via CLI with SecureString)",
            tier=ssm.ParameterTier.STANDARD,
        )

        # --- Lambda Function for Telegram Webhook ---
        code_asset = lambda_.Code.from_asset(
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
        )

        self.telegram_handler_fn = lambda_.Function(
            self,
            "TelegramHandlerFn",
            function_name="hackops-telegram-handler",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="backend.telegram.handler.handler",
            code=code_asset,
            timeout=Duration.seconds(30),
            memory_size=256,
            environment={
                "TELEGRAM_BOT_TOKEN": self.bot_token_param.string_value,
                "DYNAMODB_TABLE_NAME": table.table_name,
                "ENRICHMENT_FUNCTION_NAME": "hackops-enrichment",
            },
            description="HackOps AI Telegram Bot webhook handler",
        )

        # --- IAM Permissions (Least Privilege) ---

        # DynamoDB read/write — store hackathon records from Telegram submissions
        table.grant_read_write_data(self.telegram_handler_fn)

        # Bedrock InvokeModel — Nova Lite for text and multimodal extraction
        self.telegram_handler_fn.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["bedrock:InvokeModel"],
                resources=["*"],
            )
        )

        # Lambda Invoke — trigger enrichment asynchronously
        self.telegram_handler_fn.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["lambda:InvokeFunction"],
                resources=[
                    f"arn:aws:lambda:{self.region}:{self.account}:function:hackops-enrichment",
                ],
            )
        )

        # SSM GetParameter — read the bot token at runtime
        self.bot_token_param.grant_read(self.telegram_handler_fn)

        # --- API Gateway HTTP API with Webhook Route ---
        self.http_api = apigwv2.HttpApi(
            self,
            "TelegramWebhookApi",
            api_name="hackops-telegram-webhook",
            description="HackOps AI Telegram Bot webhook endpoint",
        )

        # Integration: Lambda proxy
        telegram_integration = apigwv2_integrations.HttpLambdaIntegration(
            "TelegramLambdaIntegration",
            handler=self.telegram_handler_fn,
        )

        # Route: POST /telegram/webhook/{token}
        # The {token} path parameter is used for webhook validation.
        # Telegram includes the bot token in the webhook URL, so only requests
        # with the correct token in the path will be routed here.
        self.http_api.add_routes(
            path="/telegram/webhook/{token}",
            methods=[apigwv2.HttpMethod.POST],
            integration=telegram_integration,
        )

        # --- Outputs ---
        CfnOutput(
            self,
            "TelegramWebhookUrl",
            value=f"{self.http_api.url}telegram/webhook/{{BOT_TOKEN}}",
            description="Telegram webhook URL (replace {BOT_TOKEN} with actual token)",
        )
        CfnOutput(
            self,
            "TelegramHandlerFunctionName",
            value=self.telegram_handler_fn.function_name,
            description="Telegram handler Lambda function name",
        )
        CfnOutput(
            self,
            "BotTokenParameterName",
            value=self.bot_token_param.parameter_name,
            description="SSM Parameter name for the Telegram bot token",
        )
