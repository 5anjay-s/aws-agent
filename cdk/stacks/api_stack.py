"""API stack: API Gateway HTTP API + Cognito User Pool + Lambda handlers.

Provides the authenticated Backend API for the HackOps AI Dashboard with:
- Cognito User Pool (single-user, self-signup disabled)
- API Gateway HTTP API with JWT authorizer
- Lambda handlers for: list, search, nl-search, pipeline/trigger, pipeline/status, analytics

Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 12.2
"""

from aws_cdk import (
    CfnOutput,
    Duration,
    Stack,
    aws_apigatewayv2 as apigwv2,
    aws_apigatewayv2_authorizers as apigwv2_authorizers,
    aws_apigatewayv2_integrations as apigwv2_integrations,
    aws_cognito as cognito,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as lambda_,
)
from constructs import Construct


class ApiStack(Stack):
    """API stack providing HTTP API, Cognito auth, and Lambda handlers.

    Props (via kwargs):
        table: dynamodb.ITable — DynamoDB hackathons table (from CoreStack)
        state_machine_arn: str — Step Functions state machine ARN (from PipelineStack)
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        table: dynamodb.ITable,
        state_machine_arn: str,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- Cognito User Pool (single-user setup) ---
        self.user_pool = cognito.UserPool(
            self,
            "HackOpsUserPool",
            user_pool_name="hackops-user-pool",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            password_policy=cognito.PasswordPolicy(
                min_length=8,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=False,
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
        )

        # App client for the Dashboard SPA
        self.user_pool_client = self.user_pool.add_client(
            "HackOpsDashboardClient",
            user_pool_client_name="hackops-dashboard-client",
            auth_flows=cognito.AuthFlow(
                user_password=True,
                user_srp=True,
            ),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(
                    authorization_code_grant=True,
                    implicit_code_grant=True,
                ),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
                callback_urls=["http://localhost:5173/callback", "https://localhost/callback"],
                logout_urls=["http://localhost:5173/", "https://localhost/"],
            ),
            id_token_validity=Duration.hours(1),
            access_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(30),
        )

        # Cognito hosted UI domain
        self.user_pool_domain = self.user_pool.add_domain(
            "HackOpsCognitoDomain",
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix="hackops-ai",
            ),
        )

        # --- HTTP API with Cognito JWT Authorizer ---
        self.http_api = apigwv2.HttpApi(
            self,
            "HackOpsHttpApi",
            api_name="hackops-api",
            description="HackOps AI Backend API",
            cors_preflight=apigwv2.CorsPreflightOptions(
                allow_origins=["http://localhost:5173", "https://localhost"],
                allow_methods=[
                    apigwv2.CorsHttpMethod.GET,
                    apigwv2.CorsHttpMethod.POST,
                    apigwv2.CorsHttpMethod.OPTIONS,
                ],
                allow_headers=["Authorization", "Content-Type"],
                max_age=Duration.hours(1),
            ),
        )

        # JWT Authorizer backed by Cognito
        issuer = f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool.user_pool_id}"
        jwt_authorizer = apigwv2_authorizers.HttpJwtAuthorizer(
            "HackOpsJwtAuthorizer",
            jwt_issuer=issuer,
            jwt_audience=[self.user_pool_client.user_pool_client_id],
        )

        # --- Lambda Handlers ---

        # Common Lambda kwargs
        common_lambda_props = {
            "runtime": lambda_.Runtime.PYTHON_3_12,
            "timeout": Duration.seconds(30),
            "memory_size": 256,
            "environment": {
                "DYNAMODB_TABLE_NAME": table.table_name,
                "STATE_MACHINE_ARN": state_machine_arn,
            },
        }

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

        # GET /hackathons — list/filter hackathons
        self.list_hackathons_fn = lambda_.Function(
            self,
            "ListHackathonsFn",
            function_name="hackops-api-list-hackathons",
            handler="backend.api.list_hackathons.handler",
            code=code_asset,
            description="List and filter hackathons via GSI1/GSI2",
            **common_lambda_props,
        )
        table.grant_read_data(self.list_hackathons_fn)

        # GET /hackathons/search — text search
        self.search_hackathons_fn = lambda_.Function(
            self,
            "SearchHackathonsFn",
            function_name="hackops-api-search-hackathons",
            handler="backend.api.search_hackathons.handler",
            code=code_asset,
            description="Text search hackathons by title/description",
            **common_lambda_props,
        )
        table.grant_read_data(self.search_hackathons_fn)

        # POST /hackathons/nl-search — natural language search
        self.nl_search_fn = lambda_.Function(
            self,
            "NlSearchFn",
            function_name="hackops-api-nl-search",
            handler="backend.api.nl_search.handler",
            code=code_asset,
            description="Natural language search using Bedrock Nova Micro",
            **common_lambda_props,
        )
        table.grant_read_data(self.nl_search_fn)
        # NL search needs Bedrock invoke permission
        self.nl_search_fn.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["bedrock:InvokeModel"],
                resources=["*"],
            )
        )

        # POST /pipeline/trigger — manual pipeline trigger
        self.trigger_pipeline_fn = lambda_.Function(
            self,
            "TriggerPipelineFn",
            function_name="hackops-api-trigger-pipeline",
            handler="backend.api.trigger_pipeline.handler",
            code=code_asset,
            description="Trigger Step Functions discovery pipeline manually",
            **common_lambda_props,
        )
        # Grant permission to start Step Functions execution
        self.trigger_pipeline_fn.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["states:StartExecution"],
                resources=[state_machine_arn],
            )
        )

        # GET /pipeline/status — pipeline execution statuses
        self.pipeline_status_fn = lambda_.Function(
            self,
            "PipelineStatusFn",
            function_name="hackops-api-pipeline-status",
            handler="backend.api.pipeline_status.handler",
            code=code_asset,
            description="Get pipeline execution statuses from Step Functions",
            **common_lambda_props,
        )
        # Grant permission to list/describe executions
        self.pipeline_status_fn.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "states:ListExecutions",
                    "states:DescribeExecution",
                ],
                resources=[state_machine_arn],
            )
        )

        # GET /analytics — dashboard analytics
        self.analytics_fn = lambda_.Function(
            self,
            "AnalyticsFn",
            function_name="hackops-api-analytics",
            handler="backend.api.analytics.handler",
            code=code_asset,
            description="Compute dashboard analytics (totals, breakdown, trends)",
            **common_lambda_props,
        )
        table.grant_read_data(self.analytics_fn)

        # --- Route Definitions ---
        self._add_route("GET", "/hackathons", self.list_hackathons_fn, jwt_authorizer)
        self._add_route("GET", "/hackathons/search", self.search_hackathons_fn, jwt_authorizer)
        self._add_route("POST", "/hackathons/nl-search", self.nl_search_fn, jwt_authorizer)
        self._add_route("POST", "/pipeline/trigger", self.trigger_pipeline_fn, jwt_authorizer)
        self._add_route("GET", "/pipeline/status", self.pipeline_status_fn, jwt_authorizer)
        self._add_route("GET", "/analytics", self.analytics_fn, jwt_authorizer)

        # --- Outputs ---
        CfnOutput(self, "ApiUrl", value=self.http_api.url or "", description="HTTP API endpoint URL")
        CfnOutput(self, "UserPoolId", value=self.user_pool.user_pool_id, description="Cognito User Pool ID")
        CfnOutput(self, "UserPoolClientId", value=self.user_pool_client.user_pool_client_id, description="Cognito App Client ID")
        CfnOutput(self, "CognitoDomain", value=self.user_pool_domain.domain_name, description="Cognito hosted UI domain prefix")

    def _add_route(
        self,
        method: str,
        path: str,
        handler: lambda_.IFunction,
        authorizer: apigwv2_authorizers.HttpJwtAuthorizer,
    ) -> None:
        """Add a route to the HTTP API with Lambda integration and JWT authorizer."""
        integration = apigwv2_integrations.HttpLambdaIntegration(
            f"Integration{path.replace('/', '_')}_{method}",
            handler=handler,
        )
        self.http_api.add_routes(
            path=path,
            methods=[getattr(apigwv2.HttpMethod, method)],
            integration=integration,
            authorizer=authorizer,
        )
