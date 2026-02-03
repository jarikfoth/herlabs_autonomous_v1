"""API routes for org dashboard synthesis."""

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from src.config import get_settings
from src.middleware.auth import get_current_user, CurrentUser
from src.models.company_state import DashboardContent
from src.models.database import SupabaseClient

router = APIRouter()


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


def get_synthesis_service():
    """Get synthesis service from dependencies."""
    from src.dependencies import get_synthesis_service as _get_synthesis_service
    return _get_synthesis_service()


# Legacy response models (kept for backward compatibility)
class TopicSummary(BaseModel):
    """Topic summary for dashboard."""
    label: str
    mentions: int
    importance: float
    trend: str


class DecisionSummary(BaseModel):
    """Decision summary for dashboard."""
    title: str
    recording_origin: str | None
    date: str


class TaskSummary(BaseModel):
    """Task summary for dashboard."""
    title: str
    status: str
    from_recording: str | None


class DashboardStats(BaseModel):
    """Aggregate stats for dashboard."""
    total_recordings: int
    total_topics: int
    total_decisions: int
    pending_tasks: int


class DashboardSynthesis(BaseModel):
    """Complete dashboard synthesis response (legacy format)."""
    generated_at: str
    top_topics: list[TopicSummary]
    recent_decisions: list[DecisionSummary]
    active_tasks: list[TaskSummary]
    stats: DashboardStats


# New brain-powered response models
class BrainDashboardResponse(BaseModel):
    """Brain-powered dashboard response with dynamic sections."""
    generated_at: str
    sections: list[dict[str, Any]]
    meta_narrative: str
    state_confidence: float
    stats: dict[str, int]

    # Include legacy fields for gradual migration
    top_topics: list[TopicSummary] = []
    recent_decisions: list[DecisionSummary] = []
    active_tasks: list[TaskSummary] = []


@router.get("/synthesis", response_model=BrainDashboardResponse)
async def get_dashboard_synthesis(
    use_brain: bool = True,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
    synthesis_service=Depends(get_synthesis_service),
) -> BrainDashboardResponse:
    """Get org-level knowledge synthesis for the dashboard.

    By default uses the Sovereign Brain for intelligent synthesis.
    Set use_brain=false to fall back to legacy SQL aggregation.
    """
    if use_brain:
        try:
            dashboard = await synthesis_service.generate_dashboard(org_id=current_user.org_id)
            return await _convert_brain_to_response(dashboard, supabase, current_user.org_id)
        except Exception as e:
            print(f"[Dashboard] Brain generation failed, falling back to legacy: {e}", flush=True)
            # Fall through to legacy

    # Legacy SQL-based aggregation
    return await _legacy_dashboard_synthesis(supabase, current_user.org_id)


@router.get("/synthesis/legacy", response_model=DashboardSynthesis)
async def get_legacy_dashboard_synthesis(
    supabase: SupabaseClient = Depends(get_supabase),
) -> DashboardSynthesis:
    """Get legacy SQL-based dashboard synthesis (no AI)."""
    return await _legacy_dashboard_synthesis(supabase)


async def _convert_brain_to_response(
    dashboard: DashboardContent,
    supabase: SupabaseClient,
    org_id: str | None = None,
) -> BrainDashboardResponse:
    """Convert brain dashboard to response format with legacy compatibility."""
    # Extract legacy-compatible data from brain sections
    top_topics = []
    recent_decisions = []
    active_tasks = []

    for section in dashboard.sections:
        if section.type.value == "list":
            # Try to extract topics/decisions/tasks from list sections
            content = section.content
            if isinstance(content, list):
                if "topic" in section.title.lower() or "focus" in section.title.lower():
                    for item in content[:5]:
                        if isinstance(item, dict):
                            top_topics.append(TopicSummary(
                                label=item.get("label", item.get("name", "")),
                                mentions=item.get("mentions", 1),
                                importance=item.get("importance", 0.5),
                                trend=item.get("trend", item.get("status", "stable")),
                            ))
                elif "decision" in section.title.lower():
                    for item in content[:5]:
                        if isinstance(item, dict):
                            recent_decisions.append(DecisionSummary(
                                title=item.get("label", item.get("title", "")),
                                recording_origin=item.get("source"),
                                date=item.get("date", ""),
                            ))
                elif "task" in section.title.lower():
                    for item in content[:5]:
                        if isinstance(item, dict):
                            active_tasks.append(TaskSummary(
                                title=item.get("label", item.get("title", "")),
                                status=item.get("status", "pending"),
                                from_recording=item.get("source"),
                            ))

    # If brain didn't provide structured data, fetch from DB with org filter
    if not top_topics:
        top_topics = await _fetch_top_topics(supabase, org_id)
    if not recent_decisions:
        recent_decisions = await _fetch_recent_decisions(supabase, org_id)
    if not active_tasks:
        active_tasks = await _fetch_active_tasks(supabase, org_id)

    return BrainDashboardResponse(
        generated_at=dashboard.generated_at.isoformat(),
        sections=[s.model_dump() for s in dashboard.sections],
        meta_narrative=dashboard.meta_narrative,
        state_confidence=dashboard.state_confidence,
        stats=dashboard.stats,
        top_topics=top_topics,
        recent_decisions=recent_decisions,
        active_tasks=active_tasks,
    )


async def _fetch_top_topics(supabase: SupabaseClient, org_id: str | None = None) -> list[TopicSummary]:
    """Fetch top topics from database, filtered by org."""
    client = supabase.client
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)

    query = client.table("topics").select("label, total_mentions, importance_score, last_seen_at")
    if org_id:
        query = query.eq("org_id", org_id)

    topics_result = (
        await query
        .order("importance_score", desc=True)
        .limit(5)
        .execute()
    )

    top_topics = []
    for topic in topics_result.data:
        last_seen = datetime.fromisoformat(topic["last_seen_at"].replace("Z", "+00:00"))
        if last_seen > week_ago:
            trend = "rising"
        elif last_seen > now - timedelta(days=14):
            trend = "stable"
        else:
            trend = "declining"

        top_topics.append(
            TopicSummary(
                label=topic["label"],
                mentions=topic["total_mentions"],
                importance=round(topic["importance_score"], 2),
                trend=trend,
            )
        )

    return top_topics


async def _fetch_recent_decisions(supabase: SupabaseClient, org_id: str | None = None) -> list[DecisionSummary]:
    """Fetch recent decisions from database, filtered by org."""
    client = supabase.client
    now = datetime.now(timezone.utc)
    seven_days_ago = (now - timedelta(days=7)).isoformat()

    query = (
        client.table("insights")
        .select("title, timestamp, recording_id, recordings(origin)")
        .eq("type", "decision")
        .gte("timestamp", seven_days_ago)
    )
    if org_id:
        query = query.eq("org_id", org_id)

    decisions_result = (
        await query
        .order("timestamp", desc=True)
        .limit(5)
        .execute()
    )

    recent_decisions = []
    for decision in decisions_result.data:
        recording_origin = None
        if decision.get("recordings"):
            recording_origin = decision["recordings"].get("origin")
        decision_date = decision["timestamp"][:10]
        recent_decisions.append(
            DecisionSummary(
                title=decision["title"],
                recording_origin=recording_origin,
                date=decision_date,
            )
        )

    return recent_decisions


async def _fetch_active_tasks(supabase: SupabaseClient, org_id: str | None = None) -> list[TaskSummary]:
    """Fetch active tasks from database, filtered by org."""
    client = supabase.client

    query = (
        client.table("agent_tasks")
        .select("title, status, recording_id, recordings(origin)")
        .eq("status", "pending")
    )
    if org_id:
        query = query.eq("org_id", org_id)

    tasks_result = (
        await query
        .order("created_at", desc=True)
        .limit(5)
        .execute()
    )

    active_tasks = []
    for task in tasks_result.data:
        from_recording = None
        if task.get("recordings"):
            from_recording = task["recordings"].get("origin")
        active_tasks.append(
            TaskSummary(
                title=task["title"],
                status=task["status"],
                from_recording=from_recording,
            )
        )

    return active_tasks


async def _legacy_dashboard_synthesis(supabase: SupabaseClient, org_id: str | None = None) -> BrainDashboardResponse:
    """Legacy SQL-based dashboard synthesis, filtered by org."""
    client = supabase.client
    now = datetime.now(timezone.utc)

    top_topics = await _fetch_top_topics(supabase, org_id)
    recent_decisions = await _fetch_recent_decisions(supabase, org_id)
    active_tasks = await _fetch_active_tasks(supabase, org_id)

    # Get aggregate counts filtered by org
    recordings_query = client.table("recordings").select("id", count="exact")
    if org_id:
        recordings_query = recordings_query.eq("org_id", org_id)
    recordings_count = await recordings_query.execute()

    topics_query = client.table("topics").select("id", count="exact")
    if org_id:
        topics_query = topics_query.eq("org_id", org_id)
    topics_count = await topics_query.execute()

    decisions_query = client.table("insights").select("id", count="exact").eq("type", "decision")
    if org_id:
        decisions_query = decisions_query.eq("org_id", org_id)
    decisions_count = await decisions_query.execute()

    pending_tasks_query = client.table("agent_tasks").select("id", count="exact").eq("status", "pending")
    if org_id:
        pending_tasks_query = pending_tasks_query.eq("org_id", org_id)
    pending_tasks_count = await pending_tasks_query.execute()

    stats = {
        "total_recordings": recordings_count.count or 0,
        "total_topics": topics_count.count or 0,
        "total_decisions": decisions_count.count or 0,
        "pending_tasks": pending_tasks_count.count or 0,
    }

    # Build legacy-style sections
    sections = []

    if top_topics:
        sections.append({
            "id": "section_topics",
            "title": "Top Topics",
            "type": "list",
            "content": [{"label": t.label, "mentions": t.mentions, "trend": t.trend} for t in top_topics],
            "priority": 8,
        })

    if recent_decisions:
        sections.append({
            "id": "section_decisions",
            "title": "Recent Decisions",
            "type": "list",
            "content": [{"label": d.title, "date": d.date} for d in recent_decisions],
            "priority": 7,
        })

    if active_tasks:
        sections.append({
            "id": "section_tasks",
            "title": "Pending Tasks",
            "type": "list",
            "content": [{"label": t.title, "status": t.status} for t in active_tasks],
            "priority": 6,
        })

    meta = f"{stats['total_recordings']} recordings / {stats['total_topics']} topics / {stats['total_decisions']} decisions"

    return BrainDashboardResponse(
        generated_at=now.isoformat(),
        sections=sections,
        meta_narrative=meta,
        state_confidence=0.5,
        stats=stats,
        top_topics=top_topics,
        recent_decisions=recent_decisions,
        active_tasks=active_tasks,
    )
