# Design Document

## Introduction

This document describes the architecture and design of HackOps AI — an autonomous hackathon intelligence platform built on AWS serverless infrastructure. The system discovers hackathons from five platforms, enriches them with AI insights, deduplicates across sources, and exposes them through a React dashboard, Notion sync, and Telegram bot.

## Overview

HackOps AI automates hackathon discovery, AI enrichment, deduplication, and multi-channel delivery (Dashboard, Notion, Telegram) using AWS serverless components orchestrated by Step Functions.

## Architecture

The platform follows an event-driven serverless architecture on AWS, orchestrated by Step Functions with the following high-level flow:

```
EventBridge Scheduler (6h) ──► Step Functions Orchestrator
                                    │
                     ┌──────────────┼──────────────┐
                     ▼              ▼              ▼
              Scraper Lambdas (5 parallel branches)
                     │              │              │
                     └──────────────┼──────────────┘
                                    ▼
                          Deduplication Engine
                                    ▼
                          Enrichment Service (Bedrock Nova Micro)
                                    ▼
                          DynamoDB (single-table)
                                    ▼
                     ┌──────────────┼──────────────┐
                     ▼              ▼              ▼
              Notion Sync     Backend API     Telegram Bot
                                    ▼
                            React Dashboard
                         (S3 + CloudFront)
```

All infrastructure is defined in AWS CDK (Python). The system serves a single authenticated user via Cognito.

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Infrastructure | AWS CDK (Python) |
| Backend | Python 3.12 Lambda functions |
| Frontend | React + Vite + TypeScript SPA |
| Storage | DynamoDB (single-table design) |
| Orchestration | AWS Step Functions |
| AI/ML | Amazon Bedrock (Nova Micro, Nova Lite) |
| Auth | Amazon Cognito |
| Hosting | S3 + CloudFront |
| Messaging | SQS (DLQ), EventBridge |
| Bot | Telegram Bot API (webhook) |
| Scraping | requests + BeautifulSoup, Playwright (container Lambda) |
| Secrets | SSM Parameter Store |

## Components and Interfaces

### 1. Discovery Pipeline & Orchestrator

**Responsibility:** Coordinate scheduled and manual discovery runs across all platforms.

**Implementation:**
- EventBridge Scheduler triggers the Step Functions state machine every 6 hours
- State machine uses a `Parallel` state with 5 branches (one per platform)
- Each branch invokes the platform-specific Scraper Lambda
- After parallel completion, sequential states run: Deduplication → Enrichment → Notion Sync
- `ResultPath` captures per-branch success/failure; a `Choice` state computes overall status
- Failed messages route to an SQS Dead Letter Queue
- CloudWatch metrics emitted at each state transition

```python
# Step Functions definition (CDK)
from aws_cdk import aws_stepfunctions as sfn
from aws_cdk import aws_stepfunctions_tasks as tasks

parallel_scrape = sfn.Parallel(self, "ScrapeAllPlatforms")
for platform in ["devpost", "devfolio", "mlh", "unstop", "hackerearth"]:
    branch = tasks.LambdaInvoke(
        self, f"Scrape_{platform}",
        lambda_function=scraper_lambdas[platform],
        result_path=f"$.results.{platform}",
    ).add_catch(
        handler=record_failure_state,
        result_path=f"$.errors.{platform}"
    )
    parallel_scrape.branch(branch)
```

### 2. Scraper Lambdas

**Responsibility:** Extract hackathon data from a single platform using the optimal strategy.

**Implementation:**
- One Lambda function per platform, independently deployable
- Strategy cascade: API → BeautifulSoup → Playwright
- Each scraper checks `robots.txt` before making requests
- On unrecoverable error: logs raw HTML to S3, emits structured error, returns gracefully

```python
# Scraper strategy cascade
class ScraperStrategy(Enum):
    API = "api"
    BEAUTIFULSOUP = "beautifulsoup"
    PLAYWRIGHT = "playwright"

def select_strategy(platform_config: PlatformConfig, html_result: Optional[dict]) -> ScraperStrategy:
    """Select scraping strategy based on platform capabilities and prior results."""
    if platform_config.has_api:
        return ScraperStrategy.API
    if html_result is None:
        return ScraperStrategy.BEAUTIFULSOUP
    if html_result.get("missing_fields"):
        return ScraperStrategy.PLAYWRIGHT
    return ScraperStrategy.BEAUTIFULSOUP

def scrape_platform(platform: str, config: PlatformConfig) -> list[HackathonRecord]:
    """Execute scraping with strategy cascade and error handling."""
    check_robots_txt(config.base_url)
    try:
        strategy = select_strategy(config, None)
        records = execute_strategy(strategy, config)
        validate_records(records)
        return records
    except UnrecoverableError as e:
        log_raw_html_to_s3(platform, e.raw_html)
        emit_error_event(platform, e)
        return []
```

### 3. Deduplication Engine

**Responsibility:** Identify and merge duplicate hackathons across platforms.

**Implementation:**
- Uses `thefuzz` library for token-set ratio fuzzy matching
- Normalizes titles and organizer names (lowercase, strip whitespace, remove special chars)
- Classification rule: `token_set_ratio >= 0.85 AND abs(deadline_diff) <= 3 days`
- Merge strategy: for each field, retain the most complete (non-null, longest) value

```python
from thefuzz import fuzz
from datetime import timedelta

SIMILARITY_THRESHOLD = 0.85
DEADLINE_WINDOW = timedelta(days=3)

def is_duplicate(record_a: HackathonRecord, record_b: HackathonRecord) -> bool:
    """Determine if two records represent the same hackathon."""
    title_ratio = fuzz.token_set_ratio(
        normalize(record_a.title), normalize(record_b.title)
    ) / 100.0
    deadline_diff = abs(record_a.deadline - record_b.deadline)
    return title_ratio >= SIMILARITY_THRESHOLD and deadline_diff <= DEADLINE_WINDOW

def merge_records(primary: HackathonRecord, duplicate: HackathonRecord) -> HackathonRecord:
    """Merge two duplicate records, retaining most complete data."""
    merged = {}
    for field in HackathonRecord.fields():
        val_a = getattr(primary, field)
        val_b = getattr(duplicate, field)
        merged[field] = select_most_complete(val_a, val_b)
    merged["source_platforms"] = list(set(primary.source_platforms + duplicate.source_platforms))
    return HackathonRecord(**merged)
```

### 4. Enrichment Service

**Responsibility:** Generate AI insights for each hackathon record.

**Implementation:**
- Invokes Amazon Nova Micro via Bedrock Runtime API
- Checks Cost_Guardian daily counter before each call
- Produces: summary (string), difficulty (enum), tech_stack (list), priority_score (int 0–100)
- Structured prompt with JSON output format for deterministic parsing

```python
import boto3
import json

bedrock = boto3.client("bedrock-runtime")

def enrich_record(record: HackathonRecord) -> EnrichedHackathonRecord:
    """Enrich a hackathon record with AI-generated insights."""
    if not cost_guardian.check_budget():
        raise BudgetExhaustedError("Daily Bedrock cap reached")

    prompt = build_enrichment_prompt(record)
    response = bedrock.invoke_model(
        modelId="amazon.nova-micro-v1:0",
        body=json.dumps({"inputText": prompt, "textGenerationConfig": {"maxTokenCount": 512}}),
    )
    result = parse_enrichment_response(response)
    cost_guardian.increment_counter()

    return EnrichedHackathonRecord(
        **record.dict(),
        ai_summary=result["summary"],
        difficulty=Difficulty(result["difficulty"]),
        tech_stack=result["tech_stack"],
        priority_score=clamp(result["priority_score"], 0, 100),
    )
```

### 5. DynamoDB Storage Layer

**Responsibility:** Single-table storage for all hackathon data.

**Table Design:**

| Access Pattern | Key Schema | Index |
|---------------|-----------|-------|
| Get hackathon by ID | PK: `HACKATHON#<id>`, SK: `METADATA` | Table |
| Filter by platform + deadline | GSI1 PK: `platform`, GSI1 SK: `deadline` | GSI1 |
| Filter by status + priority | GSI2 PK: `status`, GSI2 SK: `priority_score` | GSI2 |

```python
# CDK table definition
table = dynamodb.Table(
    self, "HackathonsTable",
    partition_key=dynamodb.Attribute(name="PK", type=dynamodb.AttributeType.STRING),
    sort_key=dynamodb.Attribute(name="SK", type=dynamodb.AttributeType.STRING),
    billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
)
table.add_global_secondary_index(
    index_name="GSI1-platform-deadline",
    partition_key=dynamodb.Attribute(name="platform", type=dynamodb.AttributeType.STRING),
    sort_key=dynamodb.Attribute(name="deadline", type=dynamodb.AttributeType.STRING),
)
table.add_global_secondary_index(
    index_name="GSI2-status-priority",
    partition_key=dynamodb.Attribute(name="status", type=dynamodb.AttributeType.STRING),
    sort_key=dynamodb.Attribute(name="priority_score", type=dynamodb.AttributeType.NUMBER),
)
```

### 6. Notion Sync Service

**Responsibility:** Synchronize hackathon data to a Notion database.

**Implementation:**
- Triggered after enrichment completes in the pipeline
- Batch writes with rate limiting (max 3 req/s via token bucket)
- Stores `notion_page_id` on each record for upsert behavior
- Exponential backoff on failure (base 1s, max 3 retries) before DLQ routing

```python
import time
from collections import deque

class NotionRateLimiter:
    """Token-bucket rate limiter: max 3 requests per second."""
    def __init__(self, max_rps: int = 3):
        self.max_rps = max_rps
        self.timestamps: deque = deque()

    def acquire(self):
        now = time.monotonic()
        # Remove timestamps older than 1 second
        while self.timestamps and now - self.timestamps[0] > 1.0:
            self.timestamps.popleft()
        if len(self.timestamps) >= self.max_rps:
            sleep_time = 1.0 - (now - self.timestamps[0])
            time.sleep(max(0, sleep_time))
        self.timestamps.append(time.monotonic())

def sync_to_notion(records: list[HackathonRecord], rate_limiter: NotionRateLimiter):
    """Sync records to Notion with rate limiting and retry."""
    for record in records:
        for attempt in range(4):  # 1 initial + 3 retries
            try:
                rate_limiter.acquire()
                if record.notion_page_id:
                    notion_client.update_page(record.notion_page_id, record.to_notion_props())
                else:
                    page = notion_client.create_page(record.to_notion_props())
                    record.notion_page_id = page["id"]
                    save_notion_page_id(record)
                break
            except NotionAPIError as e:
                if attempt == 3:
                    route_to_dlq(record, e)
                else:
                    time.sleep(2 ** attempt)  # Exponential backoff: 1s, 2s, 4s
```

### 7. Backend API

**Responsibility:** Serve the Dashboard with authenticated endpoints for data access and pipeline control.

**Implementation:**
- API Gateway HTTP API with Cognito JWT authorizer
- Python Lambda handlers using a shared utility layer
- Endpoints:
  - `GET /hackathons` — list with filter params (platform, status, date_from, date_to)
  - `GET /hackathons/search` — text search (title/description substring)
  - `POST /hackathons/nl-search` — natural language search
  - `POST /pipeline/trigger` — manual discovery trigger
  - `GET /pipeline/status` — execution statuses
  - `GET /analytics` — totals, platform breakdown, trends

```python
# API handler example: list hackathons with filters
def list_hackathons_handler(event, context):
    """List hackathons with optional filters."""
    params = event.get("queryStringParameters") or {}
    platform = params.get("platform")
    status = params.get("status")
    date_from = params.get("date_from")
    date_to = params.get("date_to")

    if platform and (date_from or date_to):
        # Use GSI1: platform + deadline range
        items = query_gsi1(platform, date_from, date_to)
    elif status:
        # Use GSI2: status + priority_score
        items = query_gsi2(status)
    else:
        items = scan_table(filters=params)

    return {"statusCode": 200, "body": json.dumps(items)}
```

### 8. NL Search Service

**Responsibility:** Translate free-text queries into structured DynamoDB filters.

**Implementation:**
- Receives natural language query from user
- Sends to Nova Micro with a structured prompt requesting JSON filter output
- Parses Bedrock response into DynamoDB filter expression
- Executes query and returns results
- Returns informative error if query cannot be parsed

```python
NL_SEARCH_PROMPT = """
Parse the following search query into a DynamoDB filter expression.
Return a JSON object with fields: platform, status, date_from, date_to, min_priority, difficulty.
Only include fields that are explicitly or implicitly referenced in the query.
If the query cannot be parsed, return {"error": "unparseable", "reason": "..."}.

Query: {query}
"""

def nl_search(query: str) -> dict:
    """Convert natural language to structured filter and execute."""
    response = invoke_bedrock(NL_SEARCH_PROMPT.format(query=query))
    filter_expr = json.loads(response)

    if "error" in filter_expr:
        return {"statusCode": 400, "body": json.dumps({
            "message": f"Could not interpret query: {filter_expr['reason']}"
        })}

    results = execute_dynamodb_filter(filter_expr)
    return {"statusCode": 200, "body": json.dumps(results)}
```

### 9. Telegram Bot

**Responsibility:** Accept ad-hoc hackathon submissions via Telegram messages.

**Implementation:**
- Webhook registered with Telegram Bot API, routed through API Gateway → Lambda
- Text messages: extract details via Nova Lite
- Image/PDF messages: download file, send to Nova Lite multimodal endpoint
- Validate extracted data against canonical schema
- On success: store in DynamoDB, trigger enrichment
- On failure: reply with specific missing/invalid fields

```python
def handle_telegram_webhook(event, context):
    """Process incoming Telegram message."""
    message = parse_telegram_update(event)

    if message.has_document or message.has_photo:
        file_bytes = download_telegram_file(message.file_id)
        extracted = invoke_nova_lite_multimodal(file_bytes, message.caption)
    else:
        extracted = invoke_nova_lite_text(message.text)

    validation_result = validate_hackathon_schema(extracted)

    if not validation_result.is_valid:
        reply_telegram(message.chat_id, format_validation_errors(validation_result.errors))
        return

    record = HackathonRecord(**extracted, source="telegram")
    store_record(record)
    trigger_enrichment(record.id)
    reply_telegram(message.chat_id, f"✅ Added: {record.title}")
```

### 10. Cost Guardian

**Responsibility:** Enforce spending limits on AWS resources and Bedrock API usage.

**Implementation:**
- AWS Budget alarm at $200 threshold (CDK)
- Daily Bedrock call counter in DynamoDB (PK: `COST#bedrock`, SK: `DATE#<YYYY-MM-DD>`)
- Counter check before each Bedrock invocation
- CloudWatch alarm when counter exceeds 80% of daily cap
- CloudWatch Logs retention: 14 days for all Lambda log groups

```python
class CostGuardian:
    """Manage Bedrock API call budget."""
    def __init__(self, table, daily_cap: int):
        self.table = table
        self.daily_cap = daily_cap

    def check_budget(self) -> bool:
        """Return True if budget is available."""
        today = date.today().isoformat()
        response = self.table.get_item(Key={"PK": "COST#bedrock", "SK": f"DATE#{today}"})
        count = response.get("Item", {}).get("call_count", 0)
        return count < self.daily_cap

    def increment_counter(self):
        """Increment today's call counter."""
        today = date.today().isoformat()
        self.table.update_item(
            Key={"PK": "COST#bedrock", "SK": f"DATE#{today}"},
            UpdateExpression="ADD call_count :inc",
            ExpressionAttributeValues={":inc": 1},
        )

    def get_usage_ratio(self) -> float:
        """Return current usage as fraction of daily cap."""
        today = date.today().isoformat()
        response = self.table.get_item(Key={"PK": "COST#bedrock", "SK": f"DATE#{today}"})
        count = response.get("Item", {}).get("call_count", 0)
        return count / self.daily_cap
```

### 11. Dashboard (React SPA)

**Responsibility:** Provide web UI for viewing, filtering, and managing hackathons.

**Implementation:**
- React 18 + Vite + TypeScript
- Hosted on S3 with CloudFront (HTTPS, cache invalidation on deploy)
- Cognito-hosted UI for authentication flow
- Key views: Hackathon List, Analytics, Pipeline Status
- State management: React Query for server state, local state for filters
- API calls via fetch with Cognito JWT in Authorization header

### 12. Interfaces

#### Backend API Endpoints

| Method | Path | Description | Auth |
|--------|------|-------------|------|
| GET | `/hackathons` | List/filter hackathons | Cognito JWT |
| GET | `/hackathons/search?q={term}` | Text search titles/descriptions | Cognito JWT |
| POST | `/hackathons/nl-search` | Natural language search | Cognito JWT |
| POST | `/pipeline/trigger` | Manual discovery trigger | Cognito JWT |
| GET | `/pipeline/status` | Pipeline execution statuses | Cognito JWT |
| GET | `/analytics` | Dashboard analytics | Cognito JWT |

#### Telegram Webhook

| Method | Path | Description | Auth |
|--------|------|-------------|------|
| POST | `/telegram/webhook` | Telegram Bot API webhook | Telegram token validation |

#### Internal Interfaces

```python
# Scraper interface (each platform implements this)
class BaseScraper(ABC):
    @abstractmethod
    def scrape(self) -> list[HackathonRecord]:
        """Scrape platform and return canonical records."""
        ...

# Enrichment interface
class EnrichmentService:
    def enrich(self, record: HackathonRecord) -> EnrichedHackathonRecord: ...

# Dedup interface
class DeduplicationEngine:
    def deduplicate(self, new_records: list[HackathonRecord],
                    existing_records: list[HackathonRecord]) -> list[HackathonRecord]: ...

# Notion sync interface
class NotionSyncService:
    def sync(self, records: list[HackathonRecord]) -> SyncResult: ...

# Cost guardian interface
class CostGuardian:
    def check_budget(self) -> bool: ...
    def increment_counter(self) -> None: ...
    def get_usage_ratio(self) -> float: ...
```

## Data Models

### Hackathon Record (Canonical Schema)

```python
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

class Difficulty(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"

class HackathonStatus(str, Enum):
    UPCOMING = "upcoming"
    ACTIVE = "active"
    ENDED = "ended"

@dataclass
class HackathonRecord:
    # Identity
    id: str                          # UUID
    title: str
    organizer: str
    # Source
    source_platforms: list[str]      # ["devpost", "devfolio"]
    source_urls: list[str]
    # Dates
    deadline: datetime
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    # Content
    description: str = ""
    prizes: Optional[str] = None
    eligibility: Optional[str] = None
    themes: list[str] = field(default_factory=list)
    # AI Enrichment
    ai_summary: Optional[str] = None
    difficulty: Optional[Difficulty] = None
    tech_stack: list[str] = field(default_factory=list)
    priority_score: Optional[int] = None  # 0-100
    # Status
    status: HackathonStatus = HackathonStatus.UPCOMING
    # Sync
    notion_page_id: Optional[str] = None
    # DynamoDB keys
    PK: str = ""                     # HACKATHON#<id>
    SK: str = "METADATA"
    # Metadata
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
```

### Pipeline Execution Record

```python
@dataclass
class PipelineExecution:
    execution_id: str
    started_at: datetime
    completed_at: Optional[datetime]
    status: str                      # "success" | "partial_failure" | "failure"
    platform_results: dict[str, PlatformResult]
    trigger: str                     # "scheduled" | "manual"

@dataclass
class PlatformResult:
    platform: str
    status: str                      # "success" | "failure"
    records_found: int
    error_message: Optional[str] = None
```

### Cost Counter Record

```python
# DynamoDB item: PK=COST#bedrock, SK=DATE#2024-01-15
@dataclass
class CostCounter:
    PK: str                          # "COST#bedrock"
    SK: str                          # "DATE#YYYY-MM-DD"
    call_count: int
    daily_cap: int
    last_updated: datetime
```

## Error Handling

### Strategy by Component

| Component | Error Type | Handling |
|-----------|-----------|----------|
| Scraper | Network timeout | Retry 2x with backoff, then mark platform as failed |
| Scraper | Parse failure | Log raw HTML to S3, emit error event, continue |
| Scraper | robots.txt disallowed | Skip platform, log warning |
| Enrichment | Bedrock throttle | Retry with exponential backoff |
| Enrichment | Budget exceeded | Skip enrichment, mark record as `unenriched` |
| Dedup | Processing error | Route to DLQ, continue with remaining records |
| Notion Sync | API rate limit (429) | Exponential backoff (1s, 2s, 4s) |
| Notion Sync | API error (5xx) | Retry 3x then route to DLQ |
| Telegram | Schema validation fail | Reply with missing fields list |
| NL Search | Unparseable query | Return 400 with explanation message |
| Pipeline | Branch failure | Continue other branches, record partial_failure |

### Dead Letter Queue

- SQS standard queue with 14-day retention
- Messages include: original payload, error details, timestamp, source component
- Manual inspection via AWS Console or future admin endpoint

## Security

- All API endpoints authenticated via Cognito JWT
- Telegram webhook validated via Bot token in request path
- Secrets (Notion API key, Telegram bot token) stored in SSM Parameter Store (SecureString)
- S3 buckets: private, no public access, SSE-S3 encryption
- DynamoDB: encryption at rest (AWS-owned key)
- CloudFront: HTTPS only, TLS 1.2 minimum
- Lambda: minimal IAM permissions per function (least privilege)

## Deployment

```
hackops-ai-platform/
├── cdk/                          # CDK infrastructure (Python)
│   ├── app.py
│   ├── stacks/
│   │   ├── core_stack.py         # DynamoDB, SQS, EventBridge
│   │   ├── scraper_stack.py      # Scraper Lambdas
│   │   ├── pipeline_stack.py     # Step Functions
│   │   ├── api_stack.py          # API Gateway + Lambda handlers
│   │   ├── frontend_stack.py     # S3 + CloudFront
│   │   ├── telegram_stack.py     # Telegram webhook
│   │   └── monitoring_stack.py   # Budgets, alarms, log retention
│   └── requirements.txt
├── backend/
│   ├── scrapers/                 # Per-platform scraper modules
│   │   ├── base.py
│   │   ├── devpost.py
│   │   ├── devfolio.py
│   │   ├── mlh.py
│   │   ├── unstop.py
│   │   └── hackerearth.py
│   ├── enrichment/               # Bedrock enrichment logic
│   ├── dedup/                    # Deduplication engine
│   ├── notion_sync/              # Notion integration
│   ├── api/                      # API Lambda handlers
│   ├── telegram/                 # Telegram bot handler
│   ├── nl_search/                # NL search service
│   ├── cost_guardian/            # Budget enforcement
│   ├── shared/                   # Shared models, utils
│   │   ├── models.py
│   │   ├── schema.py
│   │   └── dynamo.py
│   └── requirements.txt
├── frontend/                     # React SPA
│   ├── src/
│   ├── package.json
│   └── vite.config.ts
└── tests/
    ├── unit/
    ├── integration/
    └── property/
```

## Testing Strategy

### Unit Tests
- **Deduplication logic**: Specific examples of title normalization, threshold boundary cases
- **Schema validation**: Concrete valid/invalid record examples
- **Cost Guardian counter**: Reset behavior at day boundary
- **Strategy selection**: Explicit platform configs mapped to expected strategies

### Property-Based Tests
- All 24 correctness properties below, minimum 100 iterations each
- Generators for: HackathonRecord (random valid/invalid), platform configs, filter expressions, Notion API error sequences
- Mocked Bedrock responses for enrichment and NL search properties
- Mocked Notion API for sync and rate-limiting properties

### Integration Tests
- NL Search end-to-end with mocked Bedrock (1-2 examples)
- Telegram multimodal extraction with mocked Nova Lite (1-2 examples)
- Step Functions state machine execution with LocalStack or mocked branches
- CloudWatch metrics emission verification

### CDK Snapshot / Assertion Tests
- Resource existence: all DynamoDB tables, GSIs, Lambda functions, Step Functions, API Gateway, S3, CloudFront, Cognito, EventBridge, SQS, CloudWatch alarms
- Configuration: EventBridge 6-hour schedule, log retention 14 days, budget alarm at $200
- Parallel branch count in state machine definition

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Scraper output schema conformance

*For any* platform Scraper that completes successfully, every returned record SHALL conform to the canonical HackathonRecord schema — containing non-empty `title`, `organizer`, `source_platforms`, `source_urls`, and a valid `deadline` datetime.

**Validates: Requirements 1.3**

### Property 2: Scraper strategy cascade

*For any* platform configuration, the Scraper SHALL select the strategy following the cascade: if `has_api` is true, use API; if API is unavailable and HTML parsing returns all required fields, use BeautifulSoup; if HTML parsing has missing required fields, use Playwright.

**Validates: Requirements 2.1, 2.2, 2.3**

### Property 3: Robots.txt compliance

*For any* platform with a `robots.txt` that disallows a given path, the Scraper SHALL not make HTTP requests to that path.

**Validates: Requirements 2.4**

### Property 4: Scraper error resilience

*For any* unrecoverable extraction error encountered by a Scraper, the Scraper SHALL log the raw HTML to S3, emit a structured error event, and return an empty list without raising an exception.

**Validates: Requirements 2.5**

### Property 5: Enrichment field validity

*For any* valid HackathonRecord processed by the Enrichment Service (with available Bedrock budget), the resulting enriched record SHALL have: a non-empty `ai_summary`, a `difficulty` value in {easy, medium, hard}, a non-empty `tech_stack` list, and a `priority_score` integer in the range [0, 100].

**Validates: Requirements 3.1, 3.2, 3.3, 3.4**

### Property 6: Deduplication classification boundary

*For any* two HackathonRecords, they SHALL be classified as duplicates if and only if the token-set ratio of their normalized titles is >= 0.85 AND the absolute difference between their deadlines is <= 3 days.

**Validates: Requirements 4.1, 4.2**

### Property 7: Deduplication merge completeness

*For any* pair of records classified as duplicates, the merged canonical record SHALL contain for each field the most complete (non-null, longest string, union of lists) value from either source, and `source_platforms` SHALL be the union of both records' platforms.

**Validates: Requirements 4.3**

### Property 8: DynamoDB key structure

*For any* HackathonRecord stored in DynamoDB, the partition key SHALL match the pattern `HACKATHON#<id>` where `<id>` equals the record's `id` field, and the sort key SHALL be exactly `METADATA`.

**Validates: Requirements 5.1**

### Property 9: Notion sync batch coverage

*For any* set of changed HackathonRecords, the Notion Sync Service SHALL produce write operations covering every changed record — no record is silently dropped.

**Validates: Requirements 6.1**

### Property 10: Notion rate limiting

*For any* sequence of N Notion API requests issued by the Notion Sync Service, the elapsed wall-clock time SHALL be >= (N-1)/3 seconds, ensuring no more than 3 requests per second.

**Validates: Requirements 6.2**

### Property 11: Notion page ID persistence

*For any* HackathonRecord after a successful Notion sync operation, the `notion_page_id` field SHALL be non-null.

**Validates: Requirements 6.3**

### Property 12: Notion retry with exponential backoff

*For any* Notion API request that fails, the Sync Service SHALL retry with exponential backoff intervals (1s, 2s, 4s) before routing the message to the DLQ. If all retries fail, the message SHALL appear in the DLQ.

**Validates: Requirements 6.4**

### Property 13: API filter correctness

*For any* valid combination of filter parameters (platform, status, date_from, date_to), every HackathonRecord returned by the list endpoint SHALL satisfy all applied filter conditions, and no matching record SHALL be omitted.

**Validates: Requirements 7.3, 13.3**

### Property 14: Text search correctness

*For any* non-empty search term, every HackathonRecord returned by the text search endpoint SHALL contain the search term (case-insensitive) in its `title` or `description` field.

**Validates: Requirements 7.4**

### Property 15: Analytics computation correctness

*For any* set of HackathonRecords in the database, the analytics endpoint SHALL return a `total` equal to the record count, a `by_platform` breakdown whose values sum to `total`, and trend data consistent with record `created_at` timestamps.

**Validates: Requirements 7.7, 13.6**

### Property 16: NL search filter execution

*For any* valid structured filter expression produced by Bedrock parsing, all HackathonRecords returned by the NL Search Service SHALL satisfy the filter conditions.

**Validates: Requirements 8.2**

### Property 17: Telegram schema validation

*For any* data dictionary extracted from a Telegram message, the validation function SHALL accept it if and only if it contains all required fields (title, organizer, deadline) with correct types, and reject it otherwise.

**Validates: Requirements 9.4**

### Property 18: Telegram validation error reporting

*For any* invalid extracted data from a Telegram message, the error response SHALL list every missing or invalid field by name, with no valid fields incorrectly reported as invalid.

**Validates: Requirements 9.6**

### Property 19: Orchestrator fault tolerance

*For any* subset of Scraper branches that fail during a pipeline execution, all remaining branches SHALL complete execution and the failure SHALL be recorded in the execution results.

**Validates: Requirements 10.2**

### Property 20: DLQ routing

*For any* processing message that exhausts all retry attempts, the message SHALL be routed to the SQS Dead Letter Queue with the original payload and error details preserved.

**Validates: Requirements 10.3**

### Property 21: Pipeline status computation

*For any* pipeline execution with per-platform results, the overall status SHALL be: `success` if all platforms succeed, `failure` if all platforms fail, `partial_failure` if some succeed and some fail.

**Validates: Requirements 10.5**

### Property 22: Bedrock daily cap enforcement

*For any* day where the Bedrock API call counter reaches the configured daily cap, all subsequent Bedrock requests on that same calendar day SHALL be rejected, and a warning SHALL be logged. The counter SHALL reset on the next calendar day.

**Validates: Requirements 11.2, 11.3**

### Property 23: Cost alarm threshold

*For any* daily Bedrock call count and configured cap, a CloudWatch alarm SHALL trigger if and only if the count exceeds 80% of the cap.

**Validates: Requirements 11.5**

### Property 24: API authentication enforcement

*For any* API request to a protected endpoint, the Backend_API SHALL return HTTP 401 if the request lacks a valid Cognito JWT token, and SHALL process the request normally if a valid token is present.

**Validates: Requirements 13.2**
