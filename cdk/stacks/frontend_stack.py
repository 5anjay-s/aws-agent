"""Frontend hosting stack: S3 bucket + CloudFront distribution for the React SPA.

Requirements: 7.1, 12.2
"""

from aws_cdk import (
    CfnOutput,
    RemovalPolicy,
    Stack,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_s3 as s3,
)
from constructs import Construct


class FrontendStack(Stack):
    """Frontend stack hosting the React SPA via S3 + CloudFront.

    Resources:
    - S3 bucket (private, SSE-S3 encryption, block all public access)
    - CloudFront distribution with OAI for S3 access
    - HTTPS only (redirect HTTP to HTTPS), TLS 1.2 minimum
    - SPA routing: 403/404 error responses redirect to /index.html
    - CfnOutputs for distribution URL, bucket name, and distribution ID
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # --- S3 Bucket for static assets ---
        self.bucket = s3.Bucket(
            self,
            "FrontendBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # --- CloudFront Origin Access Identity ---
        oai = cloudfront.OriginAccessIdentity(
            self,
            "FrontendOAI",
            comment="OAI for HackOps AI frontend bucket",
        )

        # Grant CloudFront OAI read access to the bucket
        self.bucket.grant_read(oai)

        # --- CloudFront Distribution ---
        self.distribution = cloudfront.Distribution(
            self,
            "FrontendDistribution",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3Origin(
                    self.bucket,
                    origin_access_identity=oai,
                ),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            ),
            default_root_object="index.html",
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
            error_responses=[
                cloudfront.ErrorResponse(
                    http_status=403,
                    response_http_status=200,
                    response_page_path="/index.html",
                ),
                cloudfront.ErrorResponse(
                    http_status=404,
                    response_http_status=200,
                    response_page_path="/index.html",
                ),
            ],
        )

        # --- CDK Outputs ---
        CfnOutput(
            self,
            "DistributionUrl",
            value=f"https://{self.distribution.distribution_domain_name}",
            description="CloudFront distribution URL for the frontend",
        )

        CfnOutput(
            self,
            "BucketName",
            value=self.bucket.bucket_name,
            description="S3 bucket name for frontend static assets",
        )

        CfnOutput(
            self,
            "DistributionId",
            value=self.distribution.distribution_id,
            description="CloudFront distribution ID for cache invalidation on deploy",
        )
