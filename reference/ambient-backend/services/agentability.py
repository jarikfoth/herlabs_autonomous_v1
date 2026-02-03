"""Agentability scoring and task enrichment service.

This service evaluates whether tasks can be executed by AI agents and
enriches them with company context for autonomous execution.
"""

import json
from typing import Any, TYPE_CHECKING

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.schemas import (
    AgentabilityScore,
    AgentabilityCategory,
    TaskEnrichment,
    ContextSource,
    AgentTask,
)
from src.utils.prompts import AGENTABILITY_SCORING_PROMPT, TASK_ENRICHMENT_PROMPT

if TYPE_CHECKING:
    from src.services.gardener import KnowledgeGardener
    from src.services.retrieval import RetrievalService
    from src.models.database import SupabaseClient


class AgentabilityService:
    """Service for evaluating task agentability and enriching tasks for execution."""

    def __init__(
        self,
        settings: Settings,
        gardener_service: "KnowledgeGardener | None" = None,
        retrieval_service: "RetrievalService | None" = None,
    ) -> None:
        self.settings = settings
        self.gardener_service = gardener_service
        self.retrieval_service = retrieval_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-sonnet-4-20250514"  # Use Sonnet for scoring efficiency
        self._supabase: "SupabaseClient | None" = None

    async def connect(self, supabase: "SupabaseClient") -> None:
        """Connect to Supabase client."""
        self._supabase = supabase

    async def score_task(
        self,
        task: AgentTask | dict[str, Any],
        task_context: str = "",
    ) -> AgentabilityScore:
        """Score a task's agentability using Claude.

        Args:
            task: The task to evaluate (AgentTask or dict from database)
            task_context: Additional context from the recording transcript

        Returns:
            AgentabilityScore with score, category, tool_plan, blockers, and hints
        """
        # Normalize task to dict
        if isinstance(task, AgentTask):
            task_dict = task.model_dump()
        else:
            task_dict = task

        # Get company context if available
        company_context = await self._get_company_context()

        # Build prompt
        prompt = AGENTABILITY_SCORING_PROMPT.format(
            task_title=task_dict.get("title", ""),
            task_description=task_dict.get("description", ""),
            suggested_prompt=task_dict.get("suggested_prompt", ""),
            task_context=task_context,
            company_context=company_context,
        )

        # Call Claude
        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text

        # Parse JSON response
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            data = json.loads(content.strip())
        except json.JSONDecodeError:
            # Return low score on parse failure
            return AgentabilityScore(
                score=0.0,
                category=AgentabilityCategory.HUMAN_REQUIRED,
                tool_plan=[],
                blockers=["Failed to evaluate task"],
                enrichment_hints=[],
            )

        # Parse category
        category_str = data.get("category", "human_required").lower()
        try:
            category = AgentabilityCategory(category_str)
        except ValueError:
            category = AgentabilityCategory.HUMAN_REQUIRED

        return AgentabilityScore(
            score=float(data.get("score", 0.0)),
            category=category,
            tool_plan=data.get("tool_plan", []),
            blockers=data.get("blockers", []),
            enrichment_hints=data.get("enrichment_hints", []),
        )

    async def enrich_task(
        self,
        task: AgentTask | dict[str, Any],
        score: AgentabilityScore,
    ) -> TaskEnrichment:
        """Enrich a task with company context for agent execution.

        Args:
            task: The task to enrich
            score: The agentability score with hints

        Returns:
            TaskEnrichment with enriched prompt, context sources, and success criteria
        """
        # Normalize task to dict
        if isinstance(task, AgentTask):
            task_dict = task.model_dump()
        else:
            task_dict = task

        # Get company context
        company_context = await self._get_company_context()

        # Get relevant Brain content using retrieval
        brain_content = await self._get_brain_content(
            task_dict.get("title", "") + " " + task_dict.get("description", ""),
            score.enrichment_hints,
        )

        # Build prompt
        prompt = TASK_ENRICHMENT_PROMPT.format(
            task_title=task_dict.get("title", ""),
            task_description=task_dict.get("description", ""),
            suggested_prompt=task_dict.get("suggested_prompt", ""),
            company_context=company_context,
            brain_content=brain_content,
            category=score.category.value,
            tool_plan=", ".join(score.tool_plan),
            enrichment_hints=", ".join(score.enrichment_hints),
        )

        # Call Claude
        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text

        # Parse JSON response
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            data = json.loads(content.strip())
        except json.JSONDecodeError:
            # Return basic enrichment on parse failure
            return TaskEnrichment(
                enriched_prompt=task_dict.get("suggested_prompt", ""),
                context_sources=[],
                success_criteria=["Complete the task as described"],
                estimated_turns=5,
            )

        # Parse context sources
        context_sources = []
        for source in data.get("context_used", []):
            context_sources.append(ContextSource(
                type=source.get("type", "unknown"),
                path=source.get("path", ""),
                snippet=source.get("snippet", ""),
            ))

        return TaskEnrichment(
            enriched_prompt=data.get("enriched_prompt", task_dict.get("suggested_prompt", "")),
            context_sources=context_sources,
            success_criteria=data.get("success_criteria", []),
            estimated_turns=data.get("estimated_turns", 5),
        )

    async def _get_company_context(self) -> str:
        """Get company context from the Gardener service."""
        if not self.gardener_service:
            return "No company context available."

        try:
            state = await self.gardener_service.get_company_state()

            parts = []
            if state.meta_narrative:
                parts.append(f"Company Overview: {state.meta_narrative}")

            if state.active_themes:
                themes = [f"- {t.label}: {t.summary}" for t in state.active_themes[:5]]
                parts.append("Active Themes:\n" + "\n".join(themes))

            if state.open_tensions:
                tensions = [f"- {t.description} (severity: {t.severity})" for t in state.open_tensions[:3]]
                parts.append("Open Tensions:\n" + "\n".join(tensions))

            if state.trajectory:
                parts.append(f"Trajectory: {state.trajectory.direction} - {state.trajectory.summary}")

            return "\n\n".join(parts) if parts else "No company context available."
        except Exception as e:
            print(f"[Agentability] Error getting company context: {e}", flush=True)
            return "Unable to retrieve company context."

    async def _get_brain_content(
        self,
        query: str,
        enrichment_hints: list[str],
    ) -> str:
        """Get relevant Brain content using retrieval service."""
        if not self.retrieval_service:
            return "No Brain content available."

        try:
            # Combine query with enrichment hints
            search_query = query
            if enrichment_hints:
                search_query += " " + " ".join(enrichment_hints)

            # Retrieve relevant chunks
            chunks = await self.retrieval_service.retrieve(
                query=search_query,
                limit=5,
            )

            if not chunks:
                return "No relevant Brain content found."

            # Format chunks
            parts = []
            for i, chunk in enumerate(chunks):
                text = chunk.get("chunk_text", chunk.get("text", ""))
                topic = chunk.get("topic_label", "")
                if text:
                    if topic:
                        parts.append(f"[{topic}] {text[:500]}")
                    else:
                        parts.append(text[:500])

            return "\n\n".join(parts) if parts else "No relevant Brain content found."
        except Exception as e:
            print(f"[Agentability] Error getting Brain content: {e}", flush=True)
            return "Unable to retrieve Brain content."

    async def score_and_update_task(
        self,
        task_id: str,
        task_context: str = "",
    ) -> AgentabilityScore:
        """Score a task and update it in the database.

        Args:
            task_id: The task ID to score
            task_context: Additional context from the recording transcript

        Returns:
            AgentabilityScore
        """
        if not self._supabase:
            raise RuntimeError("Supabase client not connected")

        # Get task from database
        task = await self._supabase.get_agent_task(task_id)
        if not task:
            raise ValueError(f"Task not found: {task_id}")

        # Score the task
        score = await self.score_task(task, task_context)

        # Update task with score
        await self._supabase.update_agent_task(
            task_id,
            agentability_score=score.score,
            agentability_category=score.category.value,
        )

        return score
