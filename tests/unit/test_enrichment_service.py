"""Unit tests for the Enrichment Service."""

import json
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from backend.enrichment.service import (
    BudgetExhaustedError,
    EnrichmentService,
    clamp,
    ENRICHMENT_PROMPT_TEMPLATE,
    MODEL_ID,
)
from backend.shared.models import Difficulty, HackathonRecord


@pytest.fixture
def mock_cost_guardian():
    """Create a mock CostGuardian that allows budget."""
    guardian = MagicMock()
    guardian.check_budget.return_value = True
    return guardian


@pytest.fixture
def mock_bedrock_client():
    """Create a mock Bedrock Runtime client."""
    return MagicMock()


@pytest.fixture
def enrichment_service(mock_cost_guardian, mock_bedrock_client):
    """Create an EnrichmentService with mocked dependencies."""
    return EnrichmentService(
        cost_guardian=mock_cost_guardian,
        bedrock_client=mock_bedrock_client,
    )


@pytest.fixture
def sample_record():
    """Create a sample HackathonRecord for testing."""
    return HackathonRecord(
        id="test-123",
        title="AI Hackathon 2024",
        organizer="TechCorp",
        description="Build AI-powered solutions for social good",
        themes=["AI", "Social Impact"],
        prizes="$10,000 grand prize",
        eligibility="Open to all",
        deadline=datetime(2024, 12, 31, 23, 59, 59),
        source_platforms=["devpost"],
        source_urls=["https://devpost.com/ai-hackathon-2024"],
    )


def _make_bedrock_response(result_json: dict) -> dict:
    """Helper to create a mock Bedrock response body."""
    body_content = json.dumps({
        "results": [{"outputText": json.dumps(result_json)}]
    }).encode()
    body = BytesIO(body_content)
    return {"body": body}


def _valid_enrichment_result():
    """Return a valid enrichment result dict."""
    return {
        "summary": "An exciting AI hackathon focused on social good applications.",
        "difficulty": "medium",
        "tech_stack": ["Python", "TensorFlow", "React"],
        "priority_score": 75,
    }


class TestClamp:
    """Tests for the clamp utility function."""

    def test_value_within_range(self):
        """Value within range is returned unchanged."""
        assert clamp(50, 0, 100) == 50

    def test_value_below_min(self):
        """Value below min is clamped to min."""
        assert clamp(-10, 0, 100) == 0

    def test_value_above_max(self):
        """Value above max is clamped to max."""
        assert clamp(150, 0, 100) == 100

    def test_value_at_min_boundary(self):
        """Value at min boundary is returned unchanged."""
        assert clamp(0, 0, 100) == 0

    def test_value_at_max_boundary(self):
        """Value at max boundary is returned unchanged."""
        assert clamp(100, 0, 100) == 100


class TestBudgetExhaustedError:
    """Tests for BudgetExhaustedError."""

    def test_is_exception(self):
        """BudgetExhaustedError inherits from Exception."""
        assert issubclass(BudgetExhaustedError, Exception)

    def test_message(self):
        """Error message is preserved."""
        err = BudgetExhaustedError("cap reached")
        assert str(err) == "cap reached"


class TestEnrichmentServiceBudgetCheck:
    """Tests for budget enforcement in EnrichmentService."""

    def test_raises_budget_exhausted_when_no_budget(
        self, enrichment_service, mock_cost_guardian, sample_record
    ):
        """Raises BudgetExhaustedError when CostGuardian denies budget."""
        mock_cost_guardian.check_budget.return_value = False

        with pytest.raises(BudgetExhaustedError):
            enrichment_service.enrich(sample_record)

    def test_does_not_call_bedrock_when_budget_exhausted(
        self, enrichment_service, mock_cost_guardian, mock_bedrock_client, sample_record
    ):
        """Does not invoke Bedrock if budget check fails."""
        mock_cost_guardian.check_budget.return_value = False

        with pytest.raises(BudgetExhaustedError):
            enrichment_service.enrich(sample_record)

        mock_bedrock_client.invoke_model.assert_not_called()

    def test_does_not_increment_counter_when_budget_exhausted(
        self, enrichment_service, mock_cost_guardian, sample_record
    ):
        """Does not increment counter if budget is exhausted."""
        mock_cost_guardian.check_budget.return_value = False

        with pytest.raises(BudgetExhaustedError):
            enrichment_service.enrich(sample_record)

        mock_cost_guardian.increment_counter.assert_not_called()


class TestEnrichmentServiceEnrich:
    """Tests for the enrich method happy path."""

    def test_enriches_record_with_valid_response(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Successfully enriches a record with all fields populated."""
        result = _valid_enrichment_result()
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(result)

        enriched = enrichment_service.enrich(sample_record)

        assert enriched.ai_summary == result["summary"]
        assert enriched.difficulty == Difficulty.MEDIUM
        assert enriched.tech_stack == ["Python", "TensorFlow", "React"]
        assert enriched.priority_score == 75

    def test_returns_same_record_instance(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Enrich modifies and returns the same record instance."""
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(
            _valid_enrichment_result()
        )

        enriched = enrichment_service.enrich(sample_record)
        assert enriched is sample_record

    def test_increments_counter_after_successful_call(
        self, enrichment_service, mock_cost_guardian, mock_bedrock_client, sample_record
    ):
        """Increments the CostGuardian counter after successful enrichment."""
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(
            _valid_enrichment_result()
        )

        enrichment_service.enrich(sample_record)
        mock_cost_guardian.increment_counter.assert_called_once()

    def test_calls_bedrock_with_correct_model_id(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Invokes Bedrock with the correct Nova Micro model ID."""
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(
            _valid_enrichment_result()
        )

        enrichment_service.enrich(sample_record)

        call_kwargs = mock_bedrock_client.invoke_model.call_args[1]
        assert call_kwargs["modelId"] == MODEL_ID


class TestPriorityScoreClamping:
    """Tests for priority_score clamping to [0, 100]."""

    def test_clamps_score_above_100(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Priority score above 100 is clamped to 100."""
        result = _valid_enrichment_result()
        result["priority_score"] = 150
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(result)

        enriched = enrichment_service.enrich(sample_record)
        assert enriched.priority_score == 100

    def test_clamps_score_below_0(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Priority score below 0 is clamped to 0."""
        result = _valid_enrichment_result()
        result["priority_score"] = -20
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(result)

        enriched = enrichment_service.enrich(sample_record)
        assert enriched.priority_score == 0

    def test_score_within_range_unchanged(
        self, enrichment_service, mock_bedrock_client, sample_record
    ):
        """Priority score within [0, 100] is kept as-is."""
        result = _valid_enrichment_result()
        result["priority_score"] = 42
        mock_bedrock_client.invoke_model.return_value = _make_bedrock_response(result)

        enriched = enrichment_service.enrich(sample_record)
        assert enriched.priority_score == 42


class TestPromptBuilder:
    """Tests for the prompt building logic."""

    def test_prompt_includes_record_fields(self, enrichment_service, sample_record):
        """Prompt contains the record's title, organizer, description, etc."""
        prompt = enrichment_service._build_prompt(sample_record)

        assert "AI Hackathon 2024" in prompt
        assert "TechCorp" in prompt
        assert "Build AI-powered solutions for social good" in prompt
        assert "AI, Social Impact" in prompt
        assert "$10,000 grand prize" in prompt
        assert "Open to all" in prompt

    def test_prompt_handles_missing_optional_fields(self, enrichment_service):
        """Prompt uses 'Not specified' for missing optional fields."""
        record = HackathonRecord(
            id="test-456",
            title="Minimal Hack",
            organizer="Org",
        )
        prompt = enrichment_service._build_prompt(record)

        assert "Minimal Hack" in prompt
        assert "Not provided" in prompt  # description
        assert "Not specified" in prompt  # themes, prizes, eligibility, deadline


class TestResponseParser:
    """Tests for Bedrock response parsing."""

    def test_parses_valid_response(self, enrichment_service):
        """Parses a standard valid Bedrock response."""
        result = _valid_enrichment_result()
        response = {"results": [{"outputText": json.dumps(result)}]}

        parsed = enrichment_service._parse_response(response)
        assert parsed["summary"] == result["summary"]
        assert parsed["difficulty"] == "medium"
        assert parsed["tech_stack"] == ["Python", "TensorFlow", "React"]
        assert parsed["priority_score"] == 75

    def test_strips_markdown_fencing(self, enrichment_service):
        """Handles responses wrapped in markdown code fences."""
        result = _valid_enrichment_result()
        fenced_output = f"```json\n{json.dumps(result)}\n```"
        response = {"results": [{"outputText": fenced_output}]}

        parsed = enrichment_service._parse_response(response)
        assert parsed["summary"] == result["summary"]

    def test_raises_on_missing_results_key(self, enrichment_service):
        """Raises ValueError for unexpected response structure."""
        with pytest.raises(ValueError, match="Unexpected Bedrock response structure"):
            enrichment_service._parse_response({"output": "bad"})

    def test_raises_on_invalid_json(self, enrichment_service):
        """Raises ValueError when output is not valid JSON."""
        response = {"results": [{"outputText": "not json at all"}]}
        with pytest.raises(ValueError, match="Failed to parse JSON"):
            enrichment_service._parse_response(response)

    def test_raises_on_missing_fields(self, enrichment_service):
        """Raises ValueError when required fields are missing."""
        incomplete = {"summary": "Hello", "difficulty": "easy"}
        response = {"results": [{"outputText": json.dumps(incomplete)}]}
        with pytest.raises(ValueError, match="Missing required fields"):
            enrichment_service._parse_response(response)

    def test_raises_on_invalid_difficulty(self, enrichment_service):
        """Raises ValueError for invalid difficulty value."""
        result = _valid_enrichment_result()
        result["difficulty"] = "extreme"
        response = {"results": [{"outputText": json.dumps(result)}]}
        with pytest.raises(ValueError, match="Invalid difficulty"):
            enrichment_service._parse_response(response)

    def test_raises_on_non_list_tech_stack(self, enrichment_service):
        """Raises ValueError when tech_stack is not a list."""
        result = _valid_enrichment_result()
        result["tech_stack"] = "Python, React"
        response = {"results": [{"outputText": json.dumps(result)}]}
        with pytest.raises(ValueError, match="tech_stack must be a list"):
            enrichment_service._parse_response(response)

    def test_raises_on_non_numeric_priority_score(self, enrichment_service):
        """Raises ValueError when priority_score is not numeric."""
        result = _valid_enrichment_result()
        result["priority_score"] = "high"
        response = {"results": [{"outputText": json.dumps(result)}]}
        with pytest.raises(ValueError, match="priority_score must be numeric"):
            enrichment_service._parse_response(response)
