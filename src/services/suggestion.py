"""Suggestion Service - Generates holistic implementation suggestions from meeting context."""

import json
from typing import Any

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.database import SupabaseClient
from src.models.schemas import ExtractionResult, ChangeType
from src.services.extraction import ExtractionService
from src.services.embeddings import EmbeddingService
from src.services.indexer import IndexerService


SUGGESTION_SYSTEM_PROMPT = """You are an expert software architect. Your task is to generate a holistic implementation plan based on a meeting transcript and codebase context.

You will receive:
1. A meeting transcript or extraction results
2. Previous decisions from the organization (org context)
3. Information about the target codebase (project context)

Your job is to synthesize all this information into a clear, actionable implementation plan that can be executed by an AI coding assistant.

The plan should:
- Address ALL relevant tasks from the meeting holistically
- Consider existing architecture and patterns in the codebase
- Reference previous decisions when relevant
- Be specific enough to implement but high-level enough to allow flexibility
- Include acceptance criteria

Return a JSON object with this structure:
{
    "title": "Brief title for the suggestion (e.g., 'Add user authentication')",
    "summary": "2-3 sentence summary of what will be implemented",
    "change_type": "feature|bug_fix|refactor|documentation|test|other",
    "plan": "Detailed implementation plan in markdown format",
    "affected_areas": ["list of files/components that will be changed"],
    "considerations": ["important things to keep in mind"],
    "acceptance_criteria": ["list of criteria to verify the implementation"]
}

Important:
- Be holistic: consider how different tasks relate to each other
- Be practical: focus on what can actually be implemented
- Be aware: respect existing patterns and architecture
- Be specific: provide enough detail for implementation"""


SUGGESTION_USER_PROMPT = """Based on the following meeting context and codebase information, generate an implementation suggestion.

## Meeting Extraction
{extraction}

## Organization Context
{org_context}

## Project Context
{project_context}

Generate a holistic implementation plan that addresses the tasks from this meeting."""


class SuggestionService:
    """Service for generating implementation suggestions from meeting context."""

    def __init__(
        self,
        settings: Settings,
        db: SupabaseClient,
        extraction_service: ExtractionService,
        embedding_service: EmbeddingService,
        indexer_service: IndexerService,
    ) -> None:
        self.settings = settings
        self.db = db
        self.extraction_service = extraction_service
        self.embedding_service = embedding_service
        self.indexer_service = indexer_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-sonnet-4-20250514"  # Use more powerful model for planning

    async def generate_suggestion(
        self,
        org_id: str,
        project_id: str,
        extraction_result: ExtractionResult | None = None,
        meeting_transcript: str | None = None,
    ) -> dict[str, Any] | None:
        """Generate a suggestion from meeting context.

        Args:
            org_id: Organization ID
            project_id: Target project ID
            extraction_result: Pre-extracted meeting data (optional)
            meeting_transcript: Raw meeting transcript (used if extraction_result not provided)

        Returns:
            Created suggestion record, or None if no actionable content
        """
        # Get project info
        project = await self.db.get_project(project_id)
        if not project:
            print(f"[Suggestion] Project not found: {project_id}", flush=True)
            return None

        # Extract if needed
        if extraction_result is None and meeting_transcript:
            extraction_result = await self.extraction_service.extract(meeting_transcript)

        if not extraction_result or not extraction_result.tasks:
            print("[Suggestion] No actionable tasks found", flush=True)
            return None

        # Build context
        org_context = await self._get_org_context(org_id)
        project_context = await self._get_project_context(project)

        # Generate suggestion
        extraction_json = json.dumps({
            "decisions": [
                {"title": d.title, "summary": d.summary, "confidence": d.confidence.value}
                for d in extraction_result.decisions
            ],
            "tasks": [
                {"title": t.title, "description": t.description, "change_type": t.change_type.value}
                for t in extraction_result.tasks
            ],
            "summary": extraction_result.summary,
            "key_points": extraction_result.key_points,
        }, indent=2)

        suggestion_data = await self._generate_plan(
            extraction_json=extraction_json,
            org_context=org_context,
            project_context=project_context,
        )

        if not suggestion_data:
            return None

        # Store in database
        suggestion = await self.db.create_suggestion(
            org_id=org_id,
            project_id=project_id,
            title=suggestion_data.get("title", "Untitled Suggestion"),
            summary=suggestion_data.get("summary", ""),
            plan=suggestion_data.get("plan", ""),
            meeting_context=meeting_transcript[:2000] if meeting_transcript else None,
            org_context=org_context[:2000] if org_context else None,
            change_type=suggestion_data.get("change_type", "feature"),
        )

        print(f"[Suggestion] Created suggestion: {suggestion['id']}", flush=True)
        return suggestion

    async def _get_org_context(self, org_id: str) -> str:
        """Get relevant organization context (previous decisions)."""
        decisions = await self.db.list_decisions(org_id=org_id, limit=20)

        if not decisions:
            return "No previous decisions recorded."

        context_parts = ["## Previous Decisions\n"]
        for d in decisions[:10]:  # Limit to most recent 10
            context_parts.append(f"- **{d['title']}**: {d['summary']}")

        return "\n".join(context_parts)

    async def _get_project_context(self, project: dict[str, Any]) -> str:
        """Get codebase context for the project."""
        try:
            index = await self.indexer_service.index_project(project["path"])
            return await self.indexer_service.get_context_for_suggestion(
                project["path"],
                index,
            )
        except Exception as e:
            print(f"[Suggestion] Failed to get project context: {e}", flush=True)
            return f"Project: {project['name']}\nPath: {project['path']}"

    async def _generate_plan(
        self,
        extraction_json: str,
        org_context: str,
        project_context: str,
    ) -> dict[str, Any] | None:
        """Generate implementation plan using Claude."""
        try:
            response = await self.anthropic.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SUGGESTION_SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": SUGGESTION_USER_PROMPT.format(
                            extraction=extraction_json,
                            org_context=org_context,
                            project_context=project_context[:10000],  # Limit context size
                        ),
                    }
                ],
            )

            content = response.content[0].text

            # Parse JSON response
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            return json.loads(content.strip())

        except Exception as e:
            print(f"[Suggestion] ERROR generating plan: {e}", flush=True)
            return None

    async def generate_from_transcript(
        self,
        org_id: str,
        project_id: str,
        transcript: str,
    ) -> dict[str, Any] | None:
        """Convenience method to generate suggestion directly from transcript."""
        extraction_result = await self.extraction_service.extract(transcript)
        return await self.generate_suggestion(
            org_id=org_id,
            project_id=project_id,
            extraction_result=extraction_result,
            meeting_transcript=transcript,
        )

    async def match_task_to_projects(
        self,
        org_id: str,
        task_title: str,
        task_description: str,
    ) -> list[dict[str, Any]]:
        """Find projects that match a task using embeddings and keywords.

        Args:
            org_id: Organization ID
            task_title: Task title
            task_description: Task description

        Returns:
            List of matching projects with confidence scores
        """
        matches = []

        # Get linked projects for this org
        project_links = await self.db.get_project_links(org_id=org_id)

        if not project_links:
            return matches

        # Check keyword matches first (fast)
        task_text = f"{task_title} {task_description}".lower()

        for link in project_links:
            if not link.get("auto_suggest", True):
                continue

            project = link.get("projects", {})
            keywords = link.get("keywords", [])

            # Keyword matching
            keyword_score = 0
            matched_keywords = []
            for keyword in keywords:
                if keyword.lower() in task_text:
                    keyword_score += 1
                    matched_keywords.append(keyword)

            if keyword_score > 0:
                confidence = min(0.5 + (keyword_score * 0.2), 0.9)
                matches.append({
                    "project_id": link["project_id"],
                    "project_name": project.get("name", "Unknown"),
                    "project_path": project.get("path", ""),
                    "confidence": confidence,
                    "match_type": "keyword",
                    "matched_keywords": matched_keywords,
                })

        # Try embedding similarity for tasks without keyword matches
        if not matches:
            try:
                task_embedding = await self.embedding_service.create_embedding(
                    f"{task_title}: {task_description}"
                )

                similar = await self.db.vector_search(
                    query_embedding=task_embedding,
                    org_id=org_id,
                    limit=5,
                    threshold=0.7,
                )

                # Group by project
                project_scores: dict[str, float] = {}
                for result in similar:
                    if result.get("source_type") == "codebase":
                        project_id = result.get("source_id")
                        similarity = result.get("similarity", 0)
                        if project_id:
                            current = project_scores.get(project_id, 0)
                            project_scores[project_id] = max(current, similarity)

                # Add to matches
                for project_id, score in project_scores.items():
                    project = await self.db.get_project(project_id)
                    if project:
                        matches.append({
                            "project_id": project_id,
                            "project_name": project.get("name", "Unknown"),
                            "project_path": project.get("path", ""),
                            "confidence": score,
                            "match_type": "embedding",
                        })

            except Exception as e:
                print(f"[Suggestion] Embedding match failed: {e}", flush=True)

        # Sort by confidence
        matches.sort(key=lambda m: m["confidence"], reverse=True)
        return matches

    async def generate_suggestion_with_brain_context(
        self,
        org_id: str,
        project_id: str,
        task_id: str | None,
        extraction_result: ExtractionResult | None = None,
        meeting_transcript: str | None = None,
        brain_context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Generate a suggestion enriched with brain context.

        This method includes themes, tensions, and related decisions
        from the organization brain to provide better context.
        """
        # Get project info
        project = await self.db.get_project(project_id)
        if not project:
            print(f"[Suggestion] Project not found: {project_id}", flush=True)
            return None

        # Extract if needed
        if extraction_result is None and meeting_transcript:
            extraction_result = await self.extraction_service.extract(meeting_transcript)

        if not extraction_result or not extraction_result.tasks:
            print("[Suggestion] No actionable tasks found", flush=True)
            return None

        # Build enhanced context with brain data
        org_context = await self._get_org_context(org_id)

        # Add brain context if provided
        if brain_context:
            brain_context_str = self._format_brain_context(brain_context)
            org_context = f"{org_context}\n\n{brain_context_str}"

        project_context = await self._get_project_context(project)

        # Generate suggestion
        extraction_json = json.dumps({
            "decisions": [
                {"title": d.title, "summary": d.summary, "confidence": d.confidence.value}
                for d in extraction_result.decisions
            ],
            "tasks": [
                {"title": t.title, "description": t.description, "change_type": t.change_type.value}
                for t in extraction_result.tasks
            ],
            "summary": extraction_result.summary,
            "key_points": extraction_result.key_points,
        }, indent=2)

        suggestion_data = await self._generate_plan(
            extraction_json=extraction_json,
            org_context=org_context,
            project_context=project_context,
        )

        if not suggestion_data:
            return None

        # Store in database with brain context
        suggestion = await self.db.create_suggestion(
            org_id=org_id,
            project_id=project_id,
            title=suggestion_data.get("title", "Untitled Suggestion"),
            summary=suggestion_data.get("summary", ""),
            plan=suggestion_data.get("plan", ""),
            meeting_context=meeting_transcript[:2000] if meeting_transcript else None,
            org_context=org_context[:2000] if org_context else None,
            change_type=suggestion_data.get("change_type", "feature"),
        )

        # Update with task_id and brain_context if provided
        if task_id or brain_context:
            updates = {}
            if task_id:
                updates["task_id"] = task_id
            if brain_context:
                updates["brain_context"] = brain_context
            if suggestion_data.get("affected_areas"):
                updates["affected_areas"] = suggestion_data["affected_areas"]
            if updates:
                suggestion = await self.db.update_suggestion(suggestion["id"], **updates)

        print(f"[Suggestion] Created suggestion with brain context: {suggestion['id']}", flush=True)
        return suggestion

    def _format_brain_context(self, brain_context: dict[str, Any]) -> str:
        """Format brain context for inclusion in prompts."""
        parts = ["## Brain Context (Organization Knowledge)\n"]

        if brain_context.get("active_themes"):
            parts.append("### Active Themes")
            for theme in brain_context["active_themes"]:
                parts.append(f"- **{theme.get('label', 'Unknown')}**: {theme.get('summary', '')}")

        if brain_context.get("active_tensions"):
            parts.append("\n### Active Tensions")
            for tension in brain_context["active_tensions"]:
                parts.append(f"- [{tension.get('severity', 'unknown')}] {tension.get('description', '')}")

        if brain_context.get("trajectory"):
            traj = brain_context["trajectory"]
            parts.append(f"\n### Company Direction: {traj.get('direction', 'uncertain')}")
            if traj.get("summary"):
                parts.append(f"   {traj['summary']}")

        if brain_context.get("meta_narrative"):
            parts.append(f"\n### Overall Context\n{brain_context['meta_narrative']}")

        return "\n".join(parts)
