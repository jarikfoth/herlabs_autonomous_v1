"""Recording API endpoints."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks

from src.dependencies import (
    get_extraction_service,
    get_knowledge_graph_service,
    get_agentability_service,
)
from src.middleware.auth import get_current_user, CurrentUser
from src.models.schemas import (
    Recording,
    RecordingCreate,
    RecordingUpdate,
    RecordingListItem,
    DaySummary,
    RecordingStatus,
)
from src.models.database import SupabaseClient
from src.config import get_settings
from src.services.extraction import ExtractionService
from src.services.knowledge_graph import KnowledgeGraphService
from src.services.agentability import AgentabilityService

router = APIRouter()


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


@router.post("", response_model=dict[str, Any])
async def create_recording(
    data: RecordingCreate,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict[str, Any]:
    """Start a new recording."""
    recording = await supabase.create_recording(
        user_id=current_user.user_id,
        origin=data.origin,
        location=data.location,
        recorded_by_name=current_user.display_name,
        org_id=current_user.org_id,
    )

    return recording


@router.patch("/{recording_id}", response_model=dict[str, Any])
async def update_recording(
    recording_id: str,
    data: RecordingUpdate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
    extraction_service: ExtractionService = Depends(get_extraction_service),
    knowledge_graph: KnowledgeGraphService = Depends(get_knowledge_graph_service),
    agentability_service: AgentabilityService = Depends(get_agentability_service),
) -> dict[str, Any]:
    """Update a recording (e.g., mark as complete)."""
    # Verify org isolation first
    existing = await supabase.get_recording(recording_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Recording not found")
    if existing.get("org_id") != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    print(f"[Recording] PATCH {recording_id} with data: {data}", flush=True)
    updates = data.model_dump(exclude_none=True)

    # If marking as complete, trigger extraction
    if data.status == RecordingStatus.COMPLETE:
        print(f"[Recording] Status is COMPLETE, setting to processing and triggering extraction", flush=True)
        updates["status"] = "processing"

    recording = await supabase.update_recording(recording_id, **updates)

    # Run extraction in background if recording is complete
    if data.status == RecordingStatus.COMPLETE:
        print(f"[Recording] Adding extraction background task", flush=True)
        background_tasks.add_task(
            _run_extraction,
            recording_id,
            supabase,
            extraction_service,
            knowledge_graph,
            agentability_service,
        )

    return recording


async def _run_extraction(
    recording_id: str,
    supabase: SupabaseClient,
    extraction_service: ExtractionService,
    knowledge_graph: KnowledgeGraphService,
    agentability_service: AgentabilityService | None = None,
) -> None:
    """Run extraction pipeline in background.

    This function is designed to be resilient:
    - Transcript segments are already saved during recording
    - Duration is calculated and saved even if extraction fails
    - Each step is wrapped to prevent cascading failures
    """
    print(f"[Extraction] Starting extraction for recording {recording_id}", flush=True)

    try:
        # Get transcript segments - these are safe since they were saved during recording
        segments = await supabase.get_transcript_segments(recording_id)
        print(f"[Extraction] Got {len(segments) if segments else 0} segments", flush=True)

        if not segments:
            await supabase.update_recording(recording_id, status="complete")
            print(f"[Extraction] No segments, marking complete", flush=True)
            return

        # Calculate and save duration (do this first - most important)
        duration_seconds = 0
        for seg in segments:
            end_time = seg.get("end_time") or seg.get("start_time", 0)
            if end_time and end_time > duration_seconds:
                duration_seconds = int(end_time)
        print(f"[Extraction] Calculated duration: {duration_seconds} seconds", flush=True)

        if duration_seconds > 0:
            try:
                await supabase.update_recording(recording_id, duration_seconds=duration_seconds)
            except Exception as e:
                print(f"[Extraction] WARNING: Failed to update duration: {e}", flush=True)
                # Continue - duration is nice to have but not critical

        # Run extraction (this can fail without losing transcript data)
        extraction_error = None
        try:
            print(f"[Extraction] Running Claude Haiku extraction...", flush=True)
            result = await extraction_service.extract_from_transcript(
                recording_id=recording_id,
                segments=segments,
            )
            print(f"[Extraction] Extraction complete: {len(result.decisions)} decisions, {len(result.insights)} insights, {len(result.tasks)} tasks", flush=True)

            # Save insights to Supabase
            for decision in result.decisions:
                try:
                    await supabase.create_insight(
                        recording_id=recording_id,
                        insight_type="decision",
                        title=decision.title,
                        summary=decision.summary,
                        confidence=decision.confidence.value,
                        transcript_segment_ids=decision.segment_ids,
                        timestamp="",
                    )
                except Exception as e:
                    print(f"[Extraction] WARNING: Failed to save decision: {e}", flush=True)

            for insight in result.insights:
                try:
                    await supabase.create_insight(
                        recording_id=recording_id,
                        insight_type=insight.type.value,
                        title=insight.title,
                        summary=insight.summary,
                        confidence=insight.confidence.value,
                        transcript_segment_ids=insight.segment_ids,
                        timestamp="",
                    )
                except Exception as e:
                    print(f"[Extraction] WARNING: Failed to save insight: {e}", flush=True)

            # Save tasks
            for task in result.tasks:
                try:
                    await supabase.create_agent_task(
                        recording_id=recording_id,
                        title=task.title,
                        description=task.description,
                        suggested_prompt=task.suggested_prompt,
                        transcript_segment_ids=task.segment_ids,
                    )
                except Exception as e:
                    print(f"[Extraction] WARNING: Failed to save task: {e}", flush=True)

            print(f"[Extraction] Saved all insights and tasks to Supabase", flush=True)

            # Update recording title with first extracted topic
            if result.topics:
                new_title = result.topics[0].label
                try:
                    await supabase.update_recording(recording_id, origin=new_title)
                    print(f"[Extraction] Updated recording title to: {new_title}", flush=True)
                except Exception as e:
                    print(f"[Extraction] WARNING: Failed to update title: {e}", flush=True)
            else:
                print(f"[Extraction] No topics extracted, keeping original title", flush=True)

            # Score agentability for extracted tasks
            if agentability_service and result.tasks:
                print(f"[Extraction] Scoring agentability for {len(result.tasks)} tasks", flush=True)
                try:
                    await agentability_service.connect(supabase)
                    # Get saved tasks from database
                    saved_tasks = await supabase.list_agent_tasks(recording_id=recording_id)
                    for task in saved_tasks:
                        try:
                            score = await agentability_service.score_task(task)
                            await supabase.update_agent_task(
                                task["id"],
                                agentability_score=score.score,
                                agentability_category=score.category.value,
                            )
                            print(f"[Extraction] Task '{task['title']}' scored: {score.score:.2f} ({score.category.value})", flush=True)
                        except Exception as e:
                            print(f"[Extraction] WARNING: Failed to score task '{task.get('title')}': {e}", flush=True)
                except Exception as e:
                    print(f"[Extraction] WARNING: Agentability scoring failed: {e}", flush=True)

        except Exception as e:
            extraction_error = e
            print(f"[Extraction] ERROR during extraction: {e}", flush=True)
            import traceback
            traceback.print_exc()

        # Mark recording status based on extraction result
        if extraction_error:
            # Mark as failed but transcript is still available
            await supabase.update_recording(recording_id, status="failed")
            print(f"[Extraction] Recording {recording_id} marked as FAILED (transcript saved, extraction failed)", flush=True)
        else:
            await supabase.update_recording(recording_id, status="complete")
            print(f"[Extraction] Recording {recording_id} marked as complete", flush=True)

    except Exception as e:
        # Critical error - could not even get segments
        print(f"[Extraction] CRITICAL ERROR: {e}", flush=True)
        import traceback
        traceback.print_exc()
        try:
            await supabase.update_recording(recording_id, status="failed")
        except Exception:
            pass
        raise


@router.post("/{recording_id}/retry-extraction")
async def retry_extraction(
    recording_id: str,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
    extraction_service: ExtractionService = Depends(get_extraction_service),
    knowledge_graph: KnowledgeGraphService = Depends(get_knowledge_graph_service),
) -> dict[str, str]:
    """Retry extraction for a failed recording.

    This allows users to retry the extraction pipeline if it failed,
    without losing the transcript data that was already saved.
    """
    recording = await supabase.get_recording(recording_id)

    if not recording:
        raise HTTPException(status_code=404, detail="Recording not found")

    # Verify org isolation
    if recording.get("org_id") != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    # Only allow retry for failed or complete recordings
    if recording["status"] not in ["failed", "complete"]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot retry extraction for recording with status: {recording['status']}"
        )

    # Set status to processing
    await supabase.update_recording(recording_id, status="processing")

    # Run extraction in background
    background_tasks.add_task(
        _run_extraction,
        recording_id,
        supabase,
        extraction_service,
        knowledge_graph,
    )

    return {"status": "retry_started", "recording_id": recording_id}


@router.get("", response_model=list[RecordingListItem])
async def list_recordings(
    limit: int = 50,
    offset: int = 0,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[RecordingListItem]:
    """List recordings for the current user's organization (shared team brain)."""
    # Filter by org_id for multi-tenant isolation
    # All users in the org see the same recordings
    recordings = await supabase.list_recordings(
        org_id=current_user.org_id,
        limit=limit,
        offset=offset,
    )

    return [
        RecordingListItem(
            id=r["id"],
            created_at=r["created_at"],
            duration_seconds=r.get("duration_seconds"),
            origin=r["origin"],
            location=r.get("location"),
            status=RecordingStatus(r["status"]),
            insight_count=0,  # TODO: Add count queries
            task_count=0,
        )
        for r in recordings
    ]


@router.get("/by-day", response_model=list[DaySummary])
async def get_recordings_by_day(
    days: int = 14,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[DaySummary]:
    """Get recordings grouped by day for sidebar (shared team brain)."""
    # Filter by org_id for multi-tenant isolation
    recordings = await supabase.list_recordings(
        org_id=current_user.org_id,
        limit=100,
    )

    # Group by date
    by_date: dict[str, list[dict[str, Any]]] = {}
    for r in recordings:
        date_str = r["created_at"][:10]  # YYYY-MM-DD
        if date_str not in by_date:
            by_date[date_str] = []
        by_date[date_str].append(r)

    # Format as DaySummary
    today = datetime.now().date()
    summaries = []

    for date_str, day_recordings in sorted(by_date.items(), reverse=True):
        date = datetime.fromisoformat(date_str).date()
        days_ago = (today - date).days

        if days_ago == 0:
            display_date = "Today"
        elif days_ago == 1:
            display_date = "Yesterday"
        else:
            display_date = date.strftime("%b %d")

        recording_items = [
            RecordingListItem(
                id=r["id"],
                created_at=r["created_at"],
                duration_seconds=r.get("duration_seconds"),
                origin=r["origin"],
                location=r.get("location"),
                status=RecordingStatus(r["status"]),
            )
            for r in day_recordings
        ]

        summaries.append(DaySummary(
            date=date_str,
            display_date=display_date,
            recordings=recording_items,
            total_decisions=0,  # TODO: Aggregate from insights
            total_topics=0,
            total_insights=0,
            pending_agent_tasks=0,
        ))

    return summaries[:days]


@router.get("/{recording_id}", response_model=dict[str, Any])
async def get_recording(
    recording_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict[str, Any]:
    """Get a single recording with all details."""
    recording = await supabase.get_recording(recording_id)

    if not recording:
        raise HTTPException(status_code=404, detail="Recording not found")

    # Verify org isolation - user can only access recordings in their org
    if recording.get("org_id") != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    return recording


@router.delete("/{recording_id}")
async def delete_recording(
    recording_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
    knowledge_graph: KnowledgeGraphService = Depends(get_knowledge_graph_service),
) -> dict[str, str]:
    """Delete a recording with full cascade: child rows, Neo4j nodes, gardener event."""
    # Verify org isolation first
    existing = await supabase.get_recording(recording_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Recording not found")
    if existing.get("org_id") != current_user.org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    recording = await supabase.delete_recording_cascade(recording_id)
    if not recording:
        raise HTTPException(status_code=404, detail="Recording not found")

    # Clean up Neo4j
    try:
        await knowledge_graph.delete_recording_nodes(recording_id)
    except Exception as e:
        print(f"[Recording] WARNING: Neo4j cleanup failed: {e}", flush=True)

    # Insert gardener event so the dashboard knows to refresh
    origin = recording.get("origin", "Unknown")
    location = recording.get("location")
    await supabase.insert_gardener_event(
        event_type="recording_deleted",
        summary=f"Deleted: {origin}",
        recording_id=recording_id,
        metadata={"was_manual": location == "manual_input"},
    )

    return {"status": "deleted"}
