# Implementation Plan: HackOps AI — Autonomous Hackathon Intelligence Platform

## Overview

Phased implementation following a 7-phase build plan where each phase is independently demoable. Backend is Python (Lambda + CDK), frontend is React + Vite + TypeScript. Property-based tests use `hypothesis` (Python) and validate the 24 correctness properties defined in the design.

## Tasks

- [ ] 1. Phase 1 — Core Pipeline (DynamoDB + Devpost Discovery + Enrichment)
  - [x] 1.1 Initialize project structure and shared models
    - Create directory layout per design (`cdk/`, `backend/`, `frontend/`, `tests/`)
    - Implement `backend/shared/models.py` with `HackathonRecord`, `PipelineExecution`, `CostCounter` dataclasses and enums
    - Implement `backend/shared/schema.py` with validation functions for canonical schema
    - Implement `backend/shared/dynamo.py` with DynamoDB CRUD helpers (put, get, query GSI1/GSI2, scan)
    - Add `backend/requirements.txt` with core dependencies (`boto3`, `thefuzz`, `hypothesis`, `pytest`)
    - _Requirements: 5.1, 5.2, 5.3_

  - [ ]* 1.2 Write property tests for data models and schema
    - **Property 8: DynamoDB key structure** — verify PK matches `HACKATHON#<id>` and SK equals `METADATA` for any generated record
    - **Property 17: Telegram schema validation** — verify validation accepts iff required fields (title, organizer, deadline) present with correct types
    - **Validates: Requirements 5.1, 9.4**

  - [x] 1.3 Implement CDK core stack (DynamoDB + SQS + EventBridge)
    - Create `cdk/app.py` entry point and `cdk/stacks/core_stack.py`
    - Define DynamoDB table with PK/SK, GSI1 (platform+deadline), GSI2 (status+priority_score)
    - Define SQS Dead Letter Queue with 14-day retention
    - Define EventBridge Scheduler rule (6-hour rate)
    - Add `cdk/requirements.txt` with CDK dependencies
    - _Requirements: 5.1, 5.2, 5.3, 10.3, 1.1, 12.1, 12.2_

  - [x] 1.4 Implement Devpost scraper
    - Create `backend/scrapers/base.py` with `BaseScraper` ABC and strategy cascade logic
    - Create `backend/scrapers/devpost.py` implementing Devpost-specific extraction
    - Implement `robots.txt` checking utility in `backend/shared/robots.py`
    - Implement raw HTML S3 logging on unrecoverable errors
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 1.3_

  - [ ]* 1.5 Write property tests for scraper logic
    - **Property 1: Scraper output schema conformance** — any successful scrape returns records with non-empty title, organizer, source_platforms, source_urls, valid deadline
    - **Property 2: Scraper strategy cascade** — strategy selection follows API → BS → Playwright cascade based on platform config
    - **Property 3: Robots.txt compliance** — disallowed paths are never requested
    - **Property 4: Scraper error resilience** — unrecoverable errors result in S3 log + empty list return without exception
    - **Validates: Requirements 1.3, 2.1, 2.2, 2.3, 2.4, 2.5**

  - [x] 1.6 Implement Enrichment Service
    - Create `backend/enrichment/service.py` with Bedrock Nova Micro invocation
    - Implement structured prompt builder and JSON response parser
    - Implement `priority_score` clamping to [0, 100]
    - Integrate Cost_Guardian budget check before each Bedrock call
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

  - [ ]* 1.7 Write property tests for enrichment
    - **Property 5: Enrichment field validity** — enriched records have non-empty ai_summary, difficulty ∈ {easy, medium, hard}, non-empty tech_stack, priority_score ∈ [0, 100]
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4**

  - [x] 1.8 Implement Cost Guardian
    - Create `backend/cost_guardian/guardian.py` with `CostGuardian` class
    - Implement daily counter check, increment, and reset logic
    - Implement `get_usage_ratio` method for alarm threshold checks
    - _Requirements: 11.2, 11.3_

  - [ ]* 1.9 Write property tests for Cost Guardian
    - **Property 22: Bedrock daily cap enforcement** — once counter reaches cap, all subsequent requests on same day are rejected; counter resets next day
    - **Property 23: Cost alarm threshold** — alarm triggers iff count exceeds 80% of cap
    - **Validates: Requirements 11.2, 11.3, 11.5**

- [x] 2. Checkpoint — Phase 1 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 3. Phase 2 — Orchestration (Step Functions + Remaining Platforms + EventBridge + DLQ)
  - [x] 3.1 Implement remaining platform scrapers
    - Create `backend/scrapers/devfolio.py`, `mlh.py`, `unstop.py`, `hackerearth.py`
    - Each scraper extends `BaseScraper` and implements platform-specific extraction
    - Ensure independent deployability per requirement 2.6
    - _Requirements: 1.2, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6_

  - [x] 3.2 Implement CDK scraper stack
    - Create `cdk/stacks/scraper_stack.py` with Lambda functions for all 5 scrapers
    - Configure IAM roles with least privilege (S3 write for error logging, DynamoDB read)
    - Set up Playwright container Lambda for headless browser fallback
    - _Requirements: 12.1, 12.2, 2.3_

  - [x] 3.3 Implement CDK pipeline stack (Step Functions)
    - Create `cdk/stacks/pipeline_stack.py` with Step Functions state machine
    - Define `Parallel` state with 5 branches (one per platform scraper)
    - Add error handling: `Catch` on each branch routing to DLQ
    - Add sequential states: Deduplication → Enrichment → Notion Sync
    - Record execution status (success / partial_failure / failure)
    - Emit CloudWatch metrics at each state transition
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 1.1_

  - [ ]* 3.4 Write property tests for orchestration logic
    - **Property 19: Orchestrator fault tolerance** — any subset of branches failing does not prevent remaining branches from completing
    - **Property 20: DLQ routing** — exhausted retries route message to DLQ with original payload + error details
    - **Property 21: Pipeline status computation** — status is `success` if all pass, `failure` if all fail, `partial_failure` otherwise
    - **Validates: Requirements 10.2, 10.3, 10.5**

- [x] 4. Checkpoint — Phase 2 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 5. Phase 3 — Deduplication + Ranking
  - [x] 5.1 Implement Deduplication Engine
    - Create `backend/dedup/engine.py` with `DeduplicationEngine` class
    - Implement title/organizer normalization (lowercase, strip, remove special chars)
    - Implement `thefuzz` token-set ratio comparison with 0.85 threshold
    - Implement deadline proximity check (≤ 3 days)
    - Implement merge strategy (most complete value per field, union of source_platforms)
    - _Requirements: 4.1, 4.2, 4.3_

  - [ ]* 5.2 Write property tests for deduplication
    - **Property 6: Deduplication classification boundary** — duplicates iff token_set_ratio >= 0.85 AND deadline_diff <= 3 days
    - **Property 7: Deduplication merge completeness** — merged record retains most complete value per field, source_platforms is union
    - **Validates: Requirements 4.1, 4.2, 4.3**

  - [x] 5.3 Implement priority ranking logic
    - Add sorting/filtering by `priority_score` using GSI2 in dynamo helpers
    - Ensure enriched records' priority_score is persisted and queryable
    - _Requirements: 5.3, 3.4_

- [x] 6. Checkpoint — Phase 3 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 7. Phase 4 — Notion Sync
  - [x] 7.1 Implement Notion Sync Service
    - Create `backend/notion_sync/service.py` with `NotionSyncService` class
    - Implement token-bucket rate limiter (max 3 req/s)
    - Implement upsert logic using stored `notion_page_id`
    - Implement exponential backoff retry (1s, 2s, 4s) with DLQ fallback
    - Store `notion_page_id` on successful sync
    - _Requirements: 6.1, 6.2, 6.3, 6.4_

  - [ ]* 7.2 Write property tests for Notion sync
    - **Property 9: Notion sync batch coverage** — every changed record produces a write operation, none silently dropped
    - **Property 10: Notion rate limiting** — N requests take >= (N-1)/3 seconds elapsed time
    - **Property 11: Notion page ID persistence** — after successful sync, notion_page_id is non-null
    - **Property 12: Notion retry with exponential backoff** — failures retry at 1s, 2s, 4s intervals; exhausted retries route to DLQ
    - **Validates: Requirements 6.1, 6.2, 6.3, 6.4**

- [x] 8. Checkpoint — Phase 4 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 9. Phase 5 — Dashboard (Cognito + API Gateway + React SPA)
  - [x] 9.1 Implement CDK API stack (API Gateway + Cognito + Lambda handlers)
    - Create `cdk/stacks/api_stack.py` with HTTP API and Cognito JWT authorizer
    - Define Lambda handlers for: list, search, nl-search, pipeline/trigger, pipeline/status, analytics
    - Configure Cognito user pool with single-user setup
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 12.2_

  - [x] 9.2 Implement Backend API Lambda handlers
    - Create `backend/api/list_hackathons.py` — list/filter via GSI1 and GSI2
    - Create `backend/api/search_hackathons.py` — text search (title/description substring)
    - Create `backend/api/trigger_pipeline.py` — start Step Functions execution
    - Create `backend/api/pipeline_status.py` — query execution records
    - Create `backend/api/analytics.py` — compute totals, platform breakdown, trends
    - _Requirements: 13.3, 13.4, 13.5, 13.6, 7.5_

  - [ ]* 9.3 Write property tests for API logic
    - **Property 13: API filter correctness** — every returned record satisfies all applied filter conditions, no matching record omitted
    - **Property 14: Text search correctness** — every returned record contains search term (case-insensitive) in title or description
    - **Property 15: Analytics computation correctness** — total equals record count, by_platform sums to total, trends consistent with created_at
    - **Property 24: API authentication enforcement** — 401 if no valid JWT, normal processing if valid token present
    - **Validates: Requirements 7.3, 7.4, 7.7, 13.2, 13.3, 13.6**

  - [x] 9.4 Implement NL Search Service
    - Create `backend/nl_search/service.py` with Bedrock prompt and DynamoDB filter execution
    - Implement structured prompt for filter extraction (NL_SEARCH_PROMPT)
    - Implement response parsing and error handling for unparseable queries
    - _Requirements: 8.1, 8.2, 8.3_

  - [ ]* 9.5 Write property tests for NL search
    - **Property 16: NL search filter execution** — all returned records satisfy the structured filter conditions produced by Bedrock
    - **Validates: Requirements 8.2**

  - [x] 9.6 Implement CDK frontend stack (S3 + CloudFront)
    - Create `cdk/stacks/frontend_stack.py` with S3 bucket and CloudFront distribution
    - Configure HTTPS-only, TLS 1.2 minimum, cache invalidation on deploy
    - _Requirements: 7.1, 12.2_

  - [x] 9.7 Scaffold React SPA with Vite + TypeScript
    - Initialize `frontend/` with Vite React-TS template
    - Set up project structure: `src/components/`, `src/pages/`, `src/api/`, `src/auth/`
    - Configure Cognito auth integration (hosted UI flow, JWT handling)
    - _Requirements: 7.1, 7.2_

  - [x] 9.8 Implement Dashboard pages
    - Build Hackathon List page with filters (platform, status, date range) and text search
    - Build Analytics page (totals, platform breakdown, trend chart)
    - Build Pipeline Status page (execution history with per-platform success/failure)
    - Add "Run Discovery Now" button wiring to `/pipeline/trigger`
    - Implement NL search input wiring to `/hackathons/nl-search`
    - _Requirements: 7.3, 7.4, 7.5, 7.6, 7.7, 8.1_

- [x] 10. Checkpoint — Phase 5 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 11. Phase 6 — Telegram Ingestion
  - [x] 11.1 Implement Telegram Bot handler
    - Create `backend/telegram/handler.py` with webhook processing
    - Implement text message extraction via Nova Lite
    - Implement image/PDF multimodal extraction via Nova Lite
    - Implement schema validation and error response formatting
    - On success: store record + trigger enrichment
    - On failure: reply with missing/invalid field list
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6_

  - [ ]* 11.2 Write property tests for Telegram bot
    - **Property 17: Telegram schema validation** — accepts iff required fields present with correct types (shared with 1.2 but Telegram-specific context)
    - **Property 18: Telegram validation error reporting** — error response lists every missing/invalid field, no valid fields incorrectly reported
    - **Validates: Requirements 9.4, 9.6**

  - [~] 11.3 Implement CDK Telegram stack
    - Create `cdk/stacks/telegram_stack.py` with API Gateway route and Lambda
    - Store Telegram bot token in SSM Parameter Store (SecureString)
    - Configure webhook validation via token in request path
    - _Requirements: 9.1, 12.2_

- [~] 12. Checkpoint — Phase 6 complete
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 13. Phase 7 — Cost Guardrails + Polish
  - [~] 13.1 Implement CDK monitoring stack
    - Create `cdk/stacks/monitoring_stack.py`
    - Define AWS Budget alarm at $200 threshold
    - Define CloudWatch alarm for Bedrock counter > 80% of cap
    - Set CloudWatch Logs retention to 14 days for all Lambda log groups
    - _Requirements: 11.1, 11.4, 11.5, 12.2_

  - [~] 13.2 Wire all stacks together in CDK app
    - Update `cdk/app.py` to instantiate all stacks with proper cross-stack references
    - Ensure single `cdk deploy --all` deploys entire infrastructure
    - Add SSM parameters for Notion API key and other secrets
    - _Requirements: 12.1, 12.2, 12.3_

  - [ ]* 13.3 Write CDK snapshot/assertion tests
    - Verify resource existence: DynamoDB, GSIs, Lambdas, Step Functions, API Gateway, S3, CloudFront, Cognito, EventBridge, SQS, CloudWatch alarms
    - Verify EventBridge 6-hour schedule, log retention 14 days, budget alarm $200
    - Verify parallel branch count (5) in state machine definition
    - _Requirements: 12.1, 12.2_

  - [~] 13.4 End-to-end integration wiring
    - Ensure Devpost scraper → dedup → enrichment → DynamoDB → Notion sync pipeline is connected
    - Verify manual trigger from Dashboard flows through Step Functions
    - Confirm Telegram ingestion → DynamoDB → enrichment path works
    - _Requirements: 1.1, 1.4, 9.5_

- [~] 14. Final Checkpoint — All phases complete
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional property-based test sub-tasks and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints after each phase ensure incremental validation
- Property tests use `hypothesis` library (Python) with minimum 100 iterations
- The 7 phases are designed so each is independently demoable
- CDK stacks are split for independent deployability but wired together in Phase 7
- Bedrock calls in tests should use mocked responses to avoid cost and rate limits

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3", "1.8"] },
    { "id": 2, "tasks": ["1.4", "1.9"] },
    { "id": 3, "tasks": ["1.5", "1.6"] },
    { "id": 4, "tasks": ["1.7", "3.1"] },
    { "id": 5, "tasks": ["3.2", "3.3", "5.1"] },
    { "id": 6, "tasks": ["3.4", "5.2", "5.3"] },
    { "id": 7, "tasks": ["7.1"] },
    { "id": 8, "tasks": ["7.2", "9.1"] },
    { "id": 9, "tasks": ["9.2", "9.4", "9.6"] },
    { "id": 10, "tasks": ["9.3", "9.5", "9.7"] },
    { "id": 11, "tasks": ["9.8", "11.1"] },
    { "id": 12, "tasks": ["11.2", "11.3"] },
    { "id": 13, "tasks": ["13.1", "13.2"] },
    { "id": 14, "tasks": ["13.3", "13.4"] }
  ]
}
```
