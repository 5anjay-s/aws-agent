"""Enrichment Service — AI insights generation via Amazon Nova Micro.

Uses Amazon Bedrock Runtime API to generate summaries, difficulty estimates,
tech stack recommendations, and priority scores for hackathon records.
Integrates with CostGuardian to enforce daily API call budget.
"""

import json
import logging
from typing import Any

import boto3

from backend.cost_guardian.guardian import CostGuardian
from backend.shared.models import Difficulty, HackathonRecord

logger = logging.getLogger(__name__)


class BudgetExhaustedError(Exception):
    """Raised when the daily Bedrock API call budget has been exhausted."""

    pass


def clamp(value: int, min_value: int, max_value: int) -> int:
    """Clamp an integer value to the range [min_value, max_value]."""
    return max(min_value, min(max_value, value))


ENRICHMENT_PROMPT_TEMPLATE = """\
You are an AI assistant that analyzes hackathon events and produces structured insights.

Given the following hackathon information, produce a JSON object with exactly these fields:
- "summary": A concise 2-3 sentence summary of the hackathon highlighting its purpose and appeal.
- "difficulty": One of "easy", "medium", or "hard" based on the expected skill level required.
- "tech_stack": A list of relevant programming languages, frameworks, or tools participants might use.
- "priority_score": An integer from 0 to 100 indicating how relevant and valuable this hackathon is (higher = more valuable).

Hackathon Details:
- Title: {title}
- Organizer: {organizer}
- Description: {description}
- Themes: {themes}
- Prizes: {prizes}
- Eligibility: {eligibility}
- Deadline: {deadline}

Respond ONLY with a valid JSON object. Do not include any other text or markdown formatting.
"""

MODEL_ID = "amazon.nova-micro-v1:0"


class EnrichmentService:
    """Generate AI insights for hackathon records using Amazon Nova Micro.

    Checks the CostGuardian budget before each Bedrock call and increments
    the counter after a successful invocation.

    Args:
        cost_guardian: CostGuardian instance for budget enforcement.
        bedrock_client: Optional boto3 bedrock-runtime client (created if not provided).
    """

    def __init__(self, cost_guardian: CostGuardian, bedrock_client=None):
        self.cost_guardian = cost_guardian
        self.bedrock_client = bedrock_client or boto3.client("bedrock-runtime")

    def enrich(self, record: HackathonRecord) -> HackathonRecord:
        """Enrich a hackathon record with AI-generated insights.

        Populates the record's ai_summary, difficulty, tech_stack, and
        priority_score fields using Amazon Nova Micro via Bedrock.

        Args:
            record: The HackathonRecord to enrich.

        Returns:
            The same HackathonRecord with enrichment fields populated.

        Raises:
            BudgetExhaustedError: If the daily Bedrock call budget is exhausted.
        """
        if not self.cost_guardian.check_budget():
            raise BudgetExhaustedError("Daily Bedrock API call cap reached")

        prompt = self._build_prompt(record)
        response = self._invoke_bedrock(prompt)
        result = self._parse_response(response)

        self.cost_guardian.increment_counter()

        record.ai_summary = result["summary"]
        record.difficulty = Difficulty(result["difficulty"])
        record.tech_stack = result["tech_stack"]
        record.priority_score = clamp(result["priority_score"], 0, 100)

        return record

    def _build_prompt(self, record: HackathonRecord) -> str:
        """Build the structured enrichment prompt from a hackathon record.

        Args:
            record: The HackathonRecord to build the prompt for.

        Returns:
            A formatted prompt string ready for Bedrock invocation.
        """
        return ENRICHMENT_PROMPT_TEMPLATE.format(
            title=record.title,
            organizer=record.organizer,
            description=record.description or "Not provided",
            themes=", ".join(record.themes) if record.themes else "Not specified",
            prizes=record.prizes or "Not specified",
            eligibility=record.eligibility or "Not specified",
            deadline=record.deadline.isoformat() if record.deadline else "Not specified",
        )

    def _invoke_bedrock(self, prompt: str) -> dict[str, Any]:
        """Invoke Amazon Nova Micro via Bedrock Runtime API.

        Args:
            prompt: The formatted prompt to send to the model.

        Returns:
            The parsed JSON response body from Bedrock.
        """
        body = json.dumps({
            "inputText": prompt,
            "textGenerationConfig": {
                "maxTokenCount": 512,
                "temperature": 0.3,
                "topP": 0.9,
            },
        })

        response = self.bedrock_client.invoke_model(
            modelId=MODEL_ID,
            body=body,
        )

        response_body = json.loads(response["body"].read())
        return response_body

    def _parse_response(self, response: dict[str, Any]) -> dict[str, Any]:
        """Parse the Bedrock response and extract enrichment fields.

        Extracts the JSON object from the model's text output and validates
        the required fields.

        Args:
            response: The raw response body from Bedrock.

        Returns:
            A dict with keys: summary, difficulty, tech_stack, priority_score.

        Raises:
            ValueError: If the response cannot be parsed or is missing fields.
        """
        # Nova Micro returns results in the "results" array
        try:
            output_text = response["results"][0]["outputText"]
        except (KeyError, IndexError) as e:
            raise ValueError(f"Unexpected Bedrock response structure: {e}") from e

        # Strip any markdown fencing if present
        text = output_text.strip()
        if text.startswith("```"):
            # Remove opening fence (possibly ```json)
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        try:
            result = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse JSON from Bedrock response: {e}") from e

        # Validate required fields
        required_fields = ["summary", "difficulty", "tech_stack", "priority_score"]
        missing = [f for f in required_fields if f not in result]
        if missing:
            raise ValueError(f"Missing required fields in Bedrock response: {missing}")

        # Validate difficulty value
        valid_difficulties = {"easy", "medium", "hard"}
        if result["difficulty"] not in valid_difficulties:
            raise ValueError(
                f"Invalid difficulty '{result['difficulty']}'. "
                f"Must be one of: {valid_difficulties}"
            )

        # Validate tech_stack is a list
        if not isinstance(result["tech_stack"], list):
            raise ValueError("tech_stack must be a list of strings")

        # Ensure priority_score is an integer
        try:
            result["priority_score"] = int(result["priority_score"])
        except (TypeError, ValueError) as e:
            raise ValueError(f"priority_score must be numeric: {e}") from e

        return result
