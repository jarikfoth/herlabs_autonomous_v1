"""Extraction service - Extracts decisions, tasks, and entities from meeting transcripts.

Focused on code-related extraction for the Autonomous Codebase Engine.
"""

import json
from typing import Any

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.schemas import (
    ExtractionResult,
    ExtractedDecision,
    ExtractedTask,
    ExtractedEntities,
    ConfidenceLevel,
    ChangeType,
)


# Code-focused extraction prompt
EXTRACTION_SYSTEM_PROMPT = """You are an expert at analyzing developer meeting transcripts and extracting actionable information for code implementation.

Extract the following from the transcript:

1. **DECISIONS**: Technical and architectural decisions made during the meeting.
   - Focus on decisions that affect code: technology choices, patterns, architecture, APIs
   - Include the rationale when mentioned
   - Rate confidence: high (explicit agreement), medium (general consensus), low (tentative/uncertain)

2. **TASKS**: Features to build, bugs to fix, or refactors to perform.
   - Classify as: feature, bug_fix, refactor, documentation, test, other
   - Identify affected areas (components, modules, files if mentioned)
   - Note priority if mentioned (high, medium, low)

3. **ENTITIES**: People, projects, and technologies mentioned.
   - People: Names of developers, stakeholders, users
   - Projects: Codebases, repositories, services mentioned
   - Technologies: Languages, frameworks, libraries, tools mentioned

4. **SUMMARY**: A brief summary of what was discussed.

5. **KEY_POINTS**: The most important points from the meeting (3-5 bullets).

Return a valid JSON object with this structure:
{
    "decisions": [
        {
            "title": "short title",
            "summary": "what was decided and why",
            "confidence": "high|medium|low",
            "rationale": "optional: why this decision was made"
        }
    ],
    "tasks": [
        {
            "title": "short title",
            "description": "what needs to be done",
            "change_type": "feature|bug_fix|refactor|documentation|test|other",
            "affected_areas": ["list", "of", "affected", "areas"],
            "priority": "high|medium|low"
        }
    ],
    "entities": {
        "people": ["list of names"],
        "projects": ["list of project names"],
        "technologies": ["list of tech mentioned"]
    },
    "summary": "brief summary of the meeting",
    "key_points": ["important point 1", "important point 2"]
}

Important:
- Only extract information that is explicitly stated or clearly implied
- Do not invent or assume information
- If something is unclear, note the uncertainty in the summary
- Focus on information relevant to code changes"""


EXTRACTION_USER_PROMPT = """Analyze this meeting transcript and extract decisions, tasks, and entities.

TRANSCRIPT:
{transcript}

Return a JSON object with the extraction results."""


class ExtractionService:
    """Service for extracting structured data from meeting transcripts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-3-5-haiku-20241022"

    async def extract(self, transcript: str) -> ExtractionResult:
        """Extract decisions, tasks, and entities from a transcript.

        Args:
            transcript: The meeting transcript text

        Returns:
            ExtractionResult with structured data
        """
        print(f"[Extraction] Processing transcript ({len(transcript)} chars)", flush=True)

        try:
            extraction_data = await self._call_llm(transcript)
            result = self._parse_result(extraction_data)
            print(f"[Extraction] Found {len(result.decisions)} decisions, "
                  f"{len(result.tasks)} tasks", flush=True)
            return result
        except Exception as e:
            print(f"[Extraction] ERROR: {e}", flush=True)
            return ExtractionResult()

    async def _call_llm(self, transcript: str) -> dict[str, Any]:
        """Call Claude to extract information from transcript."""
        # Truncate if too long
        max_chars = 50000
        if len(transcript) > max_chars:
            transcript = transcript[:max_chars] + "\n\n[...transcript truncated...]"

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=4096,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=[
                {"role": "user", "content": EXTRACTION_USER_PROMPT.format(transcript=transcript)}
            ],
        )

        content = response.content[0].text

        # Handle markdown code blocks
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            print(f"[Extraction] JSON parse error: {e}", flush=True)
            return {}

    def _parse_result(self, data: dict[str, Any]) -> ExtractionResult:
        """Parse extraction data into ExtractionResult model."""
        decisions = []
        for d in data.get("decisions", []):
            try:
                decisions.append(ExtractedDecision(
                    title=d.get("title", ""),
                    summary=d.get("summary", ""),
                    confidence=ConfidenceLevel(d.get("confidence", "medium")),
                    rationale=d.get("rationale"),
                ))
            except Exception:
                pass

        tasks = []
        for t in data.get("tasks", []):
            try:
                tasks.append(ExtractedTask(
                    title=t.get("title", ""),
                    description=t.get("description", ""),
                    change_type=ChangeType(t.get("change_type", "other")),
                    affected_areas=t.get("affected_areas", []),
                    priority=t.get("priority", "medium"),
                ))
            except Exception:
                pass

        entities_data = data.get("entities", {})
        entities = ExtractedEntities(
            people=entities_data.get("people", []),
            projects=entities_data.get("projects", []),
            technologies=entities_data.get("technologies", []),
        )

        return ExtractionResult(
            decisions=decisions,
            tasks=tasks,
            entities=entities,
            summary=data.get("summary", ""),
            key_points=data.get("key_points", []),
        )
