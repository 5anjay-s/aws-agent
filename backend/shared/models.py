"""Shared data models for HackOps AI platform.

Defines canonical dataclasses and enums used across all backend components.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Difficulty(str, Enum):
    """AI-assessed difficulty level of a hackathon."""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class HackathonStatus(str, Enum):
    """Lifecycle status of a hackathon event."""

    UPCOMING = "upcoming"
    ACTIVE = "active"
    ENDED = "ended"


@dataclass
class HackathonRecord:
    """Canonical representation of a hackathon event stored in DynamoDB.

    Single-table design:
      PK: HACKATHON#<id>
      SK: METADATA
      GSI1: platform (partition) + deadline (sort)
      GSI2: status (partition) + priority_score (sort)
    """

    # Identity
    id: str
    title: str
    organizer: str

    # Source
    source_platforms: list[str] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)

    # Dates
    deadline: Optional[datetime] = None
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

    # Notion sync
    notion_page_id: Optional[str] = None

    # DynamoDB keys
    PK: str = ""
    SK: str = "METADATA"

    # Metadata
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    def __post_init__(self):
        """Auto-populate DynamoDB keys from id."""
        if self.id and not self.PK:
            self.PK = f"HACKATHON#{self.id}"

    def to_dynamo_item(self) -> dict:
        """Serialize record to a DynamoDB item dict."""
        item = {
            "PK": self.PK,
            "SK": self.SK,
            "id": self.id,
            "title": self.title,
            "organizer": self.organizer,
            "source_platforms": self.source_platforms,
            "source_urls": self.source_urls,
            "description": self.description,
            "themes": self.themes,
            "tech_stack": self.tech_stack,
            "status": self.status.value if isinstance(self.status, Enum) else self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

        # Optional fields
        if self.deadline:
            item["deadline"] = self.deadline.isoformat()
        if self.start_date:
            item["start_date"] = self.start_date.isoformat()
        if self.end_date:
            item["end_date"] = self.end_date.isoformat()
        if self.prizes:
            item["prizes"] = self.prizes
        if self.eligibility:
            item["eligibility"] = self.eligibility
        if self.ai_summary:
            item["ai_summary"] = self.ai_summary
        if self.difficulty:
            item["difficulty"] = self.difficulty.value
        if self.priority_score is not None:
            item["priority_score"] = self.priority_score
        if self.notion_page_id:
            item["notion_page_id"] = self.notion_page_id

        # GSI attributes (denormalized for index access patterns)
        if self.source_platforms:
            item["platform"] = self.source_platforms[0]

        return item

    @classmethod
    def from_dynamo_item(cls, item: dict) -> "HackathonRecord":
        """Deserialize a DynamoDB item dict to a HackathonRecord."""
        kwargs = {
            "id": item["id"],
            "title": item["title"],
            "organizer": item["organizer"],
            "source_platforms": item.get("source_platforms", []),
            "source_urls": item.get("source_urls", []),
            "description": item.get("description", ""),
            "themes": item.get("themes", []),
            "tech_stack": item.get("tech_stack", []),
            "status": HackathonStatus(item.get("status", "upcoming")),
            "PK": item.get("PK", ""),
            "SK": item.get("SK", "METADATA"),
        }

        # Parse datetime fields
        if item.get("deadline"):
            kwargs["deadline"] = datetime.fromisoformat(item["deadline"])
        if item.get("start_date"):
            kwargs["start_date"] = datetime.fromisoformat(item["start_date"])
        if item.get("end_date"):
            kwargs["end_date"] = datetime.fromisoformat(item["end_date"])
        if item.get("created_at"):
            kwargs["created_at"] = datetime.fromisoformat(item["created_at"])
        if item.get("updated_at"):
            kwargs["updated_at"] = datetime.fromisoformat(item["updated_at"])

        # Optional fields
        if item.get("prizes"):
            kwargs["prizes"] = item["prizes"]
        if item.get("eligibility"):
            kwargs["eligibility"] = item["eligibility"]
        if item.get("ai_summary"):
            kwargs["ai_summary"] = item["ai_summary"]
        if item.get("difficulty"):
            kwargs["difficulty"] = Difficulty(item["difficulty"])
        if item.get("priority_score") is not None:
            kwargs["priority_score"] = int(item["priority_score"])
        if item.get("notion_page_id"):
            kwargs["notion_page_id"] = item["notion_page_id"]

        return cls(**kwargs)


@dataclass
class PlatformResult:
    """Result of a single platform scraper execution."""

    platform: str
    status: str  # "success" | "failure"
    records_found: int
    error_message: Optional[str] = None


@dataclass
class PipelineExecution:
    """Record of a full pipeline execution run.

    Stored in DynamoDB with PK: PIPELINE#<execution_id>, SK: EXECUTION.
    """

    execution_id: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    status: str = "running"  # "success" | "partial_failure" | "failure" | "running"
    platform_results: dict[str, PlatformResult] = field(default_factory=dict)
    trigger: str = "scheduled"  # "scheduled" | "manual"


@dataclass
class CostCounter:
    """Daily Bedrock API call counter.

    Stored in DynamoDB with PK: COST#bedrock, SK: DATE#YYYY-MM-DD.
    """

    PK: str  # "COST#bedrock"
    SK: str  # "DATE#YYYY-MM-DD"
    call_count: int = 0
    daily_cap: int = 100
    last_updated: datetime = field(default_factory=datetime.utcnow)
