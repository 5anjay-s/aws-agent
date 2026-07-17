# Requirements Document

## Introduction

HackOps AI is an autonomous hackathon intelligence platform that discovers hackathon events from multiple platforms, enriches them with AI-generated insights, deduplicates across sources, and provides a unified dashboard and Notion integration for a single user. The system runs on AWS serverless infrastructure managed by CDK (Python), with a React SPA frontend and Telegram bot for ad-hoc ingestion.

## Glossary

- **Discovery_Pipeline**: The automated workflow that scrapes hackathon data from external platforms on a recurring schedule
- **Scraper**: A Python Lambda function responsible for extracting hackathon data from a single external platform
- **Enrichment_Service**: The Lambda function that uses Amazon Nova Micro via Bedrock to generate AI summaries, difficulty estimates, tech stack recommendations, and priority scores for hackathon events
- **Deduplication_Engine**: The component that identifies and merges duplicate hackathon entries across platforms using fuzzy matching
- **Orchestrator**: The AWS Step Functions state machine that coordinates parallel scraping, enrichment, deduplication, and sync stages
- **Dashboard**: The React (Vite + TypeScript) single-page application served via S3 and CloudFront
- **Backend_API**: The API Gateway HTTP API backed by Python Lambda functions that serves the Dashboard
- **Notion_Sync_Service**: The component that synchronizes hackathon data to a Notion database
- **Telegram_Bot**: The webhook-based bot that accepts ad-hoc hackathon submissions via Telegram messages including text, images, and PDFs
- **NL_Search_Service**: The natural language search component that translates free-text queries into structured DynamoDB filters using Nova Micro
- **Cost_Guardian**: The set of mechanisms that enforce spending limits on AWS resources and Bedrock API calls
- **Hackathon_Record**: The canonical data structure representing a single hackathon event stored in DynamoDB
- **DLQ**: Dead Letter Queue (SQS) that captures failed processing messages for retry or inspection
- **Platform**: One of the external hackathon listing sites: Devpost, Devfolio, MLH, Unstop, HackerEarth

## Requirements

### Requirement 1: Scheduled Hackathon Discovery

**User Story:** As a user, I want hackathons to be automatically discovered from multiple platforms on a regular schedule, so that I have an up-to-date view of available events without manual effort.

#### Acceptance Criteria

1. THE Discovery_Pipeline SHALL execute on a 6-hour recurring schedule triggered by EventBridge Scheduler.
2. WHEN the Discovery_Pipeline executes, THE Orchestrator SHALL invoke Scrapers for Devpost, Devfolio, MLH, Unstop, and HackerEarth in parallel branches.
3. WHEN a Scraper completes successfully, THE Scraper SHALL return structured Hackathon_Records conforming to the canonical schema.
4. THE Discovery_Pipeline SHALL support manual triggering via the Dashboard "run discovery now" control in addition to the scheduled cadence.

---

### Requirement 2: Per-Platform Scraping Strategy

**User Story:** As a user, I want each platform scraped using the most reliable method available, so that data extraction is accurate and resilient.

#### Acceptance Criteria

1. WHEN a Platform provides a JSON API, THE Scraper SHALL use the API as the primary data source.
2. WHEN a Platform does not provide a JSON API, THE Scraper SHALL fall back to structured HTML scraping using BeautifulSoup.
3. WHEN structured HTML scraping fails to extract required fields, THE Scraper SHALL fall back to headless browser rendering using a Playwright container Lambda.
4. THE Scraper SHALL check and respect the robots.txt directives of each Platform before initiating requests.
5. IF a Scraper encounters an unrecoverable extraction error, THEN THE Scraper SHALL log the raw HTML response to an S3 bucket, emit a structured error event, and continue without crashing.
6. THE Scraper for each Platform SHALL be independently deployable and testable in isolation.

---

### Requirement 3: AI Enrichment

**User Story:** As a user, I want each hackathon enriched with AI-generated insights, so that I can quickly assess relevance and difficulty.

#### Acceptance Criteria

1. WHEN a new Hackathon_Record is ingested, THE Enrichment_Service SHALL generate an AI summary using Amazon Nova Micro via Bedrock.
2. WHEN a new Hackathon_Record is ingested, THE Enrichment_Service SHALL produce a difficulty estimate (easy, medium, hard) using Amazon Nova Micro via Bedrock.
3. WHEN a new Hackathon_Record is ingested, THE Enrichment_Service SHALL recommend a tech stack using Amazon Nova Micro via Bedrock.
4. WHEN a new Hackathon_Record is ingested, THE Enrichment_Service SHALL assign a numeric priority score (0–100) using Amazon Nova Micro via Bedrock.

---

### Requirement 4: Cross-Platform Deduplication

**User Story:** As a user, I want duplicate hackathon listings across platforms to be automatically merged, so that I see each unique event only once.

#### Acceptance Criteria

1. WHEN new Hackathon_Records are ingested, THE Deduplication_Engine SHALL compare them against existing records using normalized title and organizer fields with token-set ratio fuzzy matching.
2. WHEN the token-set ratio between two records is greater than or equal to 0.85 and the submission deadlines are within 3 days of each other, THE Deduplication_Engine SHALL classify the records as duplicates.
3. WHEN duplicates are detected, THE Deduplication_Engine SHALL merge the records into a single canonical Hackathon_Record retaining the most complete data from each source.

---

### Requirement 5: DynamoDB Storage

**User Story:** As a user, I want hackathon data stored in a single-table DynamoDB design, so that queries are efficient and costs remain low.

#### Acceptance Criteria

1. THE Backend_API SHALL store each Hackathon_Record with partition key `HACKATHON#<id>` and sort key `METADATA` in a single DynamoDB table.
2. THE Backend_API SHALL maintain a Global Secondary Index on platform and deadline fields to support filtering by platform and date range.
3. THE Backend_API SHALL maintain a Global Secondary Index on status and priority_score fields to support filtering by status and sorting by priority.

---

### Requirement 6: Notion Database Synchronization

**User Story:** As a user, I want hackathon data synced to my Notion database, so that I can manage and annotate events in my existing workflow.

#### Acceptance Criteria

1. WHEN hackathon data changes, THE Notion_Sync_Service SHALL write updates to the configured Notion database using batch operations.
2. THE Notion_Sync_Service SHALL limit Notion API requests to a maximum of 3 requests per second.
3. THE Notion_Sync_Service SHALL store the notion_page_id for each synced Hackathon_Record to enable subsequent updates rather than duplicate page creation.
4. IF a Notion API request fails, THEN THE Notion_Sync_Service SHALL retry the request with exponential backoff before routing to the DLQ.

---

### Requirement 7: Dashboard Frontend

**User Story:** As a user, I want a web dashboard to view, filter, and search hackathons, so that I can quickly find relevant events.

#### Acceptance Criteria

1. THE Dashboard SHALL be a static React single-page application built with Vite and TypeScript, hosted on S3 with CloudFront distribution.
2. THE Dashboard SHALL require authentication via Amazon Cognito before granting access.
3. THE Dashboard SHALL display a list of hackathons with filtering by platform, status, and date range.
4. THE Dashboard SHALL provide a text search input for hackathon titles and descriptions.
5. THE Dashboard SHALL provide a "run discovery now" button that triggers the Discovery_Pipeline manually.
6. THE Dashboard SHALL display pipeline execution statuses showing success, failure, and in-progress states for each platform Scraper.
7. THE Dashboard SHALL display basic analytics including total hackathons discovered, breakdown by platform, and discovery trends over time.

---

### Requirement 8: Natural Language Search

**User Story:** As a user, I want to search hackathons using free-text natural language queries, so that I can find events without knowing the exact filter parameters.

#### Acceptance Criteria

1. WHEN a user submits a free-text search query, THE NL_Search_Service SHALL send the query to Amazon Nova Micro via Bedrock to parse it into a structured DynamoDB filter expression.
2. WHEN the NL_Search_Service receives a structured filter from Bedrock, THE NL_Search_Service SHALL execute the filter against DynamoDB and return matching Hackathon_Records.
3. IF the NL_Search_Service cannot parse a query into a valid filter, THEN THE NL_Search_Service SHALL return an informative error message to the user indicating the query could not be interpreted.

---

### Requirement 9: Telegram Bot Ingestion

**User Story:** As a user, I want to submit hackathon information via Telegram (text, images, or PDFs), so that I can quickly add events I discover outside the automated pipeline.

#### Acceptance Criteria

1. THE Telegram_Bot SHALL receive messages via a webhook integrated through API Gateway and Lambda.
2. WHEN the Telegram_Bot receives a text message, THE Telegram_Bot SHALL extract hackathon details using Amazon Nova Lite via Bedrock.
3. WHEN the Telegram_Bot receives an image or PDF attachment, THE Telegram_Bot SHALL use Amazon Nova Lite multimodal capabilities via Bedrock to parse hackathon details from the visual content.
4. WHEN the Telegram_Bot extracts hackathon details, THE Telegram_Bot SHALL validate the extracted data against the same canonical Hackathon_Record schema used by Scrapers.
5. WHEN validation succeeds, THE Telegram_Bot SHALL store the Hackathon_Record in DynamoDB and trigger Enrichment_Service processing.
6. IF validation fails, THEN THE Telegram_Bot SHALL reply to the user with a message indicating which fields are missing or invalid.

---

### Requirement 10: Step Functions Orchestration

**User Story:** As a user, I want the pipeline orchestrated reliably with error handling, so that failures in one platform do not block processing of others.

#### Acceptance Criteria

1. THE Orchestrator SHALL execute platform Scrapers as parallel branches within a Step Functions state machine.
2. WHEN a Scraper branch fails, THE Orchestrator SHALL continue executing remaining branches and record the failure.
3. THE Orchestrator SHALL route failed processing messages to an SQS Dead Letter Queue for inspection and retry.
4. THE Orchestrator SHALL emit CloudWatch metrics for each state transition to enable monitoring and alarming.
5. WHEN a pipeline execution completes, THE Orchestrator SHALL record the execution status (success, partial_failure, failure) with per-platform results.

---

### Requirement 11: Cost Guardrails

**User Story:** As a user, I want spending controls in place, so that the platform does not exceed my AWS credit budget.

#### Acceptance Criteria

1. THE Cost_Guardian SHALL configure an AWS Budget alarm that triggers when projected spending approaches the $200 credit ceiling.
2. THE Cost_Guardian SHALL maintain a daily Bedrock API call counter in DynamoDB and enforce a configurable daily cap.
3. WHEN the daily Bedrock API call cap is reached, THE Cost_Guardian SHALL reject further Bedrock requests for the remainder of the calendar day and log a warning.
4. THE Cost_Guardian SHALL set CloudWatch Logs retention to 14 days for all Lambda log groups.
5. THE Cost_Guardian SHALL trigger CloudWatch alarms when the Bedrock daily call count exceeds 80% of the configured cap.

---

### Requirement 12: Infrastructure as Code

**User Story:** As a user, I want all infrastructure defined in CDK (Python), so that the entire stack is reproducible and version-controlled.

#### Acceptance Criteria

1. THE Infrastructure SHALL be defined entirely using AWS CDK with Python as the programming language.
2. THE Infrastructure SHALL provision all AWS resources including DynamoDB tables, Lambda functions, Step Functions state machines, API Gateway HTTP APIs, S3 buckets, CloudFront distributions, Cognito user pools, EventBridge schedulers, SQS queues, and CloudWatch alarms.
3. THE Infrastructure SHALL be deployable with a single `cdk deploy` command from a clean environment with appropriate AWS credentials.

---

### Requirement 13: Backend API

**User Story:** As a user, I want a secure API backend, so that the Dashboard can access hackathon data and trigger operations.

#### Acceptance Criteria

1. THE Backend_API SHALL be implemented as an API Gateway HTTP API with Python Lambda function handlers.
2. THE Backend_API SHALL authenticate requests using Amazon Cognito JWT tokens.
3. THE Backend_API SHALL expose endpoints for listing, filtering, and searching Hackathon_Records.
4. THE Backend_API SHALL expose an endpoint to trigger the Discovery_Pipeline manually.
5. THE Backend_API SHALL expose an endpoint to retrieve pipeline execution statuses.
6. THE Backend_API SHALL expose an endpoint to retrieve analytics data.

## Non-Goals

- Multi-tenant support: the platform serves a single user
- Real-time updates: the 6-hour discovery cadence is sufficient
- General-purpose web crawling: scraping is limited to the five specified hackathon platforms
- Vector or semantic search: natural language search uses structured filter generation, not embeddings or OpenSearch
