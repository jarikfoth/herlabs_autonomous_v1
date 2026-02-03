"""Task execution API endpoints.

Provides endpoints for:
- Scoring task agentability
- Enriching tasks with company context
- Executing tasks in the background
- Streaming execution progress
"""

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse

from src.dependencies import (
    get_agentability_service,
    get_task_executor_service,
)
from src.models.schemas import (
    AgentabilityScore,
    TaskEnrichment,
    AgentTaskRun,
    AgentTaskRunCreate,
    ApprovalStatus,
    ContextSource,
    OutputArtifact,
    TokenUsage,
    AgentabilityCategory,
    TaskRunStatus,
)
from src.models.database import SupabaseClient
from src.config import get_settings
from src.services.agentability import AgentabilityService
from src.services.task_executor import TaskExecutorService

router = APIRouter()


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


@router.get("/{task_id}/agentability", response_model=AgentabilityScore)
async def get_task_agentability(
    task_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
    agentability_service: AgentabilityService = Depends(get_agentability_service),
) -> AgentabilityScore:
    """Score a task's agentability.

    Returns the agentability score, category, tool plan, and any blockers.
    Also updates the task in the database with the score.
    """
    # Get task
    task = await supabase.get_agent_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Check if already scored
    if task.get("agentability_score") is not None:
        # Return cached score
        category_str = task.get("agentability_category", "human_required")
        try:
            category = AgentabilityCategory(category_str)
        except ValueError:
            category = AgentabilityCategory.HUMAN_REQUIRED

        return AgentabilityScore(
            score=task["agentability_score"],
            category=category,
            tool_plan=[],
            blockers=[],
            enrichment_hints=[],
        )

    # Score the task
    await agentability_service.connect(supabase)
    score = await agentability_service.score_and_update_task(task_id)

    return score


@router.post("/{task_id}/enrich", response_model=TaskEnrichment)
async def enrich_task(
    task_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
    agentability_service: AgentabilityService = Depends(get_agentability_service),
) -> TaskEnrichment:
    """Enrich a task with company context for agent execution.

    Returns the enriched prompt, context sources used, and success criteria.
    Creates a new agent_task_run record with the enrichment.
    """
    # Get task
    task = await supabase.get_agent_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Get or calculate agentability score
    await agentability_service.connect(supabase)

    if task.get("agentability_score") is None:
        score = await agentability_service.score_and_update_task(task_id)
    else:
        category_str = task.get("agentability_category", "human_required")
        try:
            category = AgentabilityCategory(category_str)
        except ValueError:
            category = AgentabilityCategory.HUMAN_REQUIRED

        score = AgentabilityScore(
            score=task["agentability_score"],
            category=category,
            tool_plan=[],
            blockers=[],
            enrichment_hints=[],
        )

    # Check if task is agentable
    if score.score < 0.4:
        raise HTTPException(
            status_code=400,
            detail=f"Task is not suitable for agent execution (score: {score.score})"
        )

    # Enrich the task
    enrichment = await agentability_service.enrich_task(task, score)

    # Create agent_task_run record
    run = await supabase.create_agent_task_run(
        task_id=task_id,
        agentability_score=score.score,
        agentability_category=score.category.value,
        tool_plan=score.tool_plan,
        blockers=score.blockers,
    )

    # Update run with enrichment
    await supabase.update_agent_task_run(
        run["id"],
        enriched_prompt=enrichment.enriched_prompt,
        context_sources=[s.model_dump() for s in enrichment.context_sources],
        success_criteria=enrichment.success_criteria,
    )

    return enrichment


@router.post("/{task_id}/execute", response_model=dict[str, Any])
async def execute_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    run_id: str | None = None,
    supabase: SupabaseClient = Depends(get_supabase),
    agentability_service: AgentabilityService = Depends(get_agentability_service),
    executor_service: TaskExecutorService = Depends(get_task_executor_service),
) -> dict[str, Any]:
    """Queue a task for background execution.

    If run_id is provided, uses that existing run. Otherwise creates a new one.
    The task must be enriched first (or will be enriched automatically).

    Returns the run_id and status.
    """
    # Get task
    task = await supabase.get_agent_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    await agentability_service.connect(supabase)
    await executor_service.connect(supabase)

    if run_id:
        # Use existing run
        run = await supabase.get_agent_task_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        if run["task_id"] != task_id:
            raise HTTPException(status_code=400, detail="Run does not belong to this task")
    else:
        # Create new run with enrichment
        if task.get("agentability_score") is None:
            score = await agentability_service.score_and_update_task(task_id)
        else:
            category_str = task.get("agentability_category", "human_required")
            try:
                category = AgentabilityCategory(category_str)
            except ValueError:
                category = AgentabilityCategory.HUMAN_REQUIRED

            score = AgentabilityScore(
                score=task["agentability_score"],
                category=category,
                tool_plan=[],
                blockers=[],
                enrichment_hints=[],
            )

        if score.score < 0.4:
            raise HTTPException(
                status_code=400,
                detail=f"Task is not suitable for agent execution (score: {score.score})"
            )

        enrichment = await agentability_service.enrich_task(task, score)

        run = await supabase.create_agent_task_run(
            task_id=task_id,
            agentability_score=score.score,
            agentability_category=score.category.value,
            tool_plan=score.tool_plan,
            blockers=score.blockers,
        )

        await supabase.update_agent_task_run(
            run["id"],
            enriched_prompt=enrichment.enriched_prompt,
            context_sources=[s.model_dump() for s in enrichment.context_sources],
            success_criteria=enrichment.success_criteria,
        )

    # Approve and execute
    await executor_service.approve_and_execute(run["id"], approved_by="user")

    return {
        "run_id": run["id"],
        "task_id": task_id,
        "status": "running",
        "message": "Task execution started"
    }


@router.get("/{task_id}/run/{run_id}", response_model=AgentTaskRun)
async def get_task_run(
    task_id: str,
    run_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
) -> AgentTaskRun:
    """Get execution status and results for a task run."""
    run = await supabase.get_agent_task_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if run["task_id"] != task_id:
        raise HTTPException(status_code=400, detail="Run does not belong to this task")

    # Parse enums and nested objects
    try:
        category = AgentabilityCategory(run.get("agentability_category", "human_required"))
    except ValueError:
        category = AgentabilityCategory.HUMAN_REQUIRED

    try:
        approval_status = ApprovalStatus(run.get("approval_status", "pending"))
    except ValueError:
        approval_status = ApprovalStatus.PENDING

    try:
        status = TaskRunStatus(run.get("status", "pending"))
    except ValueError:
        status = TaskRunStatus.PENDING

    # Parse context sources
    context_sources = []
    for src in run.get("context_sources", []) or []:
        context_sources.append(ContextSource(
            type=src.get("type", "unknown"),
            path=src.get("path", ""),
            snippet=src.get("snippet", ""),
        ))

    # Parse output artifacts
    output_artifacts = []
    for art in run.get("output_artifacts", []) or []:
        output_artifacts.append(OutputArtifact(
            type=art.get("type", "document"),
            title=art.get("title", ""),
            content=art.get("content", ""),
        ))

    # Parse token usage
    token_usage = None
    if run.get("token_usage"):
        token_usage = TokenUsage(
            input_tokens=run["token_usage"].get("input", 0),
            output_tokens=run["token_usage"].get("output", 0),
        )

    return AgentTaskRun(
        id=run["id"],
        task_id=run["task_id"],
        agentability_score=run["agentability_score"],
        agentability_category=category,
        tool_plan=run.get("tool_plan", []) or [],
        blockers=run.get("blockers", []) or [],
        enriched_prompt=run.get("enriched_prompt"),
        context_sources=context_sources,
        success_criteria=run.get("success_criteria", []) or [],
        approval_status=approval_status,
        approved_by=run.get("approved_by"),
        approved_at=run.get("approved_at"),
        status=status,
        started_at=run.get("started_at"),
        completed_at=run.get("completed_at"),
        current_turn=run.get("current_turn", 0),
        max_turns=run.get("max_turns", 10),
        output_content=run.get("output_content"),
        output_artifacts=output_artifacts,
        error_message=run.get("error_message"),
        token_usage=token_usage,
        created_at=run["created_at"],
    )


@router.get("/{task_id}/run/{run_id}/stream")
async def stream_task_run(
    task_id: str,
    run_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
    executor_service: TaskExecutorService = Depends(get_task_executor_service),
) -> StreamingResponse:
    """SSE stream of execution progress."""
    run = await supabase.get_agent_task_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if run["task_id"] != task_id:
        raise HTTPException(status_code=400, detail="Run does not belong to this task")

    await executor_service.connect(supabase)

    async def event_generator():
        async for event in executor_service.stream_progress(run_id):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@router.post("/{task_id}/run/{run_id}/cancel")
async def cancel_task_run(
    task_id: str,
    run_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
    executor_service: TaskExecutorService = Depends(get_task_executor_service),
) -> dict[str, Any]:
    """Cancel a running execution."""
    run = await supabase.get_agent_task_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if run["task_id"] != task_id:
        raise HTTPException(status_code=400, detail="Run does not belong to this task")

    await executor_service.connect(supabase)
    cancelled = await executor_service.cancel_task(run_id)

    if not cancelled:
        raise HTTPException(
            status_code=400,
            detail="Cannot cancel task - it may not be running"
        )

    return {"status": "cancellation_requested", "run_id": run_id}


@router.get("/{task_id}/runs", response_model=list[dict[str, Any]])
async def list_task_runs(
    task_id: str,
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[dict[str, Any]]:
    """List all runs for a task."""
    runs = await supabase.list_agent_task_runs(task_id=task_id)
    return runs
