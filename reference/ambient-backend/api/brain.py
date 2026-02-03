"""API routes for the Knowledge Gardener (Intelligence Layer)."""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, BackgroundTasks, HTTPException, UploadFile, File
from pydantic import BaseModel

from src.middleware.auth import get_current_user, CurrentUser
from src.models.company_state import (
    CompanyState,
    DashboardContent,
    EnrichedDecision,
    Signal,
    SynthesisRequest,
    SynthesisResponse,
    WeeklyDigest,
)

router = APIRouter()


def get_gardener_service():
    """Get gardener service from dependencies."""
    from src.dependencies import get_gardener_service as _get_gardener_service
    return _get_gardener_service()


def get_extraction_service():
    """Get extraction service from dependencies."""
    from src.dependencies import get_extraction_service as _get_extraction_service
    return _get_extraction_service()


def get_transcription_service():
    """Get transcription service from dependencies."""
    from src.dependencies import get_transcription_service as _get_transcription_service
    return _get_transcription_service()


def get_knowledge_graph_service():
    """Get knowledge graph service from dependencies."""
    from src.dependencies import get_knowledge_graph_service as _get_knowledge_graph_service
    return _get_knowledge_graph_service()


def get_engine_service():
    """Get engine service from dependencies."""
    from src.dependencies import get_engine_service as _get_engine_service
    return _get_engine_service()


async def get_supabase():
    """Get Supabase client."""
    from src.models.database import SupabaseClient
    from src.config import get_settings
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


class StateResponse(BaseModel):
    """Response containing the current company state."""
    state: CompanyState
    message: str = "Current company state"


@router.get("/state", response_model=StateResponse)
async def get_company_state(
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> StateResponse:
    """Get the current company state (the gardener's understanding)."""
    state = await gardener_service.get_company_state(org_id=current_user.org_id)
    return StateResponse(state=state)


@router.post("/synthesize", response_model=SynthesisResponse)
async def trigger_synthesis(
    request: SynthesisRequest = SynthesisRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> SynthesisResponse:
    """Manually trigger a synthesis operation.

    This updates the gardener's understanding based on all available data.
    """
    import time
    start = time.time()

    try:
        state, changes_summary = await gardener_service.synthesize(
            trigger=request.trigger,
            recording_id=request.recording_id,
            force_full=request.force_full,
            org_id=current_user.org_id,
        )

        duration_ms = int((time.time() - start) * 1000)

        new_themes = len(state.active_themes)
        resolved_tensions = len([t for t in state.open_tensions if t.status.value == "resolved"])

        return SynthesisResponse(
            success=True,
            synthesis_id=state.synthesis_history[-1].id if state.synthesis_history else "unknown",
            changes_summary=changes_summary,
            new_themes=new_themes,
            resolved_tensions=resolved_tensions,
            duration_ms=duration_ms,
        )
    except Exception as e:
        return SynthesisResponse(
            success=False,
            synthesis_id="error",
            changes_summary=f"Synthesis failed: {str(e)}",
        )


class ReflectionResponse(BaseModel):
    """Response from a reflection operation."""
    status: str
    duration_ms: int = 0
    operations: dict = {}


@router.post("/reflect", response_model=ReflectionResponse)
async def trigger_reflection(
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> ReflectionResponse:
    """Trigger deep graph maintenance (reflection mode).

    The gardener analyzes the full graph for duplicates, stale nodes,
    orphans, and implicit connections, then performs cleanup.
    """
    try:
        result = await gardener_service.reflect()
        return ReflectionResponse(
            status=result.get("status", "unknown"),
            duration_ms=result.get("duration_ms", 0),
            operations=result.get("operations", {}),
        )
    except Exception as e:
        return ReflectionResponse(
            status="failed",
            operations={"error": str(e)},
        )


# -------------------------------------------------------------------------
# Gardener Agent Triggers
# -------------------------------------------------------------------------

class AgentTriggerRequest(BaseModel):
    """Request to trigger the gardener agent."""
    event_type: str = "manual_trigger"  # recording_extracted, blind_spot_detected, task_agent_gap, manual_trigger
    topic: str | None = None
    recording_id: str | None = None


class AgentTriggerResponse(BaseModel):
    """Response from agent trigger."""
    event_type: str
    turns: int
    total_actions: int
    changes_made: int
    summary: str
    error: str | None = None


@router.post("/agent/trigger", response_model=AgentTriggerResponse)
async def trigger_gardener_agent(
    request: AgentTriggerRequest,
    gardener_service=Depends(get_gardener_service),
) -> AgentTriggerResponse:
    """Manually trigger the gardener agent.

    This runs the event-driven agent loop to explore, analyze, and crystallize knowledge.

    Event types:
    - manual_trigger: Full exploration of current state
    - blind_spot_detected: Explore a specific topic that couldn't be answered
    - recording_extracted: Explore patterns from a specific recording
    - task_agent_gap: Crystallize information discovered by task agent
    """
    try:
        payload = {}
        if request.topic:
            payload["topic"] = request.topic
        if request.recording_id:
            payload["recording_id"] = request.recording_id

        result = await gardener_service.trigger_event(
            event_type=request.event_type,
            payload=payload,
            recording_id=request.recording_id,
        )

        return AgentTriggerResponse(
            event_type=result.get("event_type", request.event_type),
            turns=result.get("turns", 0),
            total_actions=result.get("total_actions", 0),
            changes_made=result.get("changes_made", 0),
            summary=result.get("summary", ""),
            error=result.get("error"),
        )
    except Exception as e:
        return AgentTriggerResponse(
            event_type=request.event_type,
            turns=0,
            total_actions=0,
            changes_made=0,
            summary="",
            error=str(e),
        )


@router.post("/agent/explore-topic")
async def explore_topic(
    topic: str,
    gardener_service=Depends(get_gardener_service),
) -> AgentTriggerResponse:
    """Trigger the gardener to explore a specific topic.

    This is a convenience endpoint for blind spot exploration.
    """
    result = await gardener_service.trigger_blind_spot(topic=topic, query=topic)
    return AgentTriggerResponse(
        event_type="blind_spot_detected",
        turns=result.get("turns", 0),
        total_actions=result.get("total_actions", 0),
        changes_made=result.get("changes_made", 0),
        summary=result.get("summary", ""),
        error=result.get("error"),
    )


@router.get("/dashboard", response_model=DashboardContent)
async def get_brain_dashboard(
    force_refresh: bool = False,
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> DashboardContent:
    """Get the AI-generated dashboard content.

    This returns the gardener's interpretation of the company state,
    formatted as dynamic sections for the UI to render.
    """
    return await gardener_service.generate_dashboard(
        force_refresh=force_refresh,
        org_id=current_user.org_id,
    )


@router.post("/dashboard/refresh", response_model=DashboardContent)
async def refresh_dashboard(
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> DashboardContent:
    """Force refresh the dashboard (invalidate cache and regenerate)."""
    gardener_service.invalidate_cache(org_id=current_user.org_id)
    return await gardener_service.generate_dashboard(
        force_refresh=True,
        org_id=current_user.org_id,
    )


class CacheStatusResponse(BaseModel):
    """Response for cache status."""
    dashboard_cached: bool
    cache_age_seconds: float | None


@router.get("/cache/status", response_model=CacheStatusResponse)
async def get_cache_status(
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> CacheStatusResponse:
    """Get the current cache status."""
    from datetime import datetime, timezone

    cached = gardener_service._dashboard_cache is not None
    age = None

    if cached and gardener_service._dashboard_cache_time:
        age = (datetime.now(timezone.utc) - gardener_service._dashboard_cache_time).total_seconds()

    return CacheStatusResponse(
        dashboard_cached=cached,
        cache_age_seconds=age,
    )


@router.post("/cache/invalidate")
async def invalidate_cache(
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> dict:
    """Manually invalidate all caches."""
    gardener_service.invalidate_cache(org_id=current_user.org_id)
    return {"message": "Cache invalidated"}


# -------------------------------------------------------------------------
# Reindex Knowledge Graph
# -------------------------------------------------------------------------

class ReindexResponse(BaseModel):
    """Response from reindex operation."""
    reindexed: int
    recording_ids: list[str]
    errors: list[str] = []


@router.post("/reindex", response_model=ReindexResponse)
async def reindex_knowledge_graph(
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
    extraction_service=Depends(get_extraction_service),
    knowledge_graph=Depends(get_knowledge_graph_service),
) -> ReindexResponse:
    """Rebuild knowledge graph from org's Supabase recordings.

    This endpoint:
    1. Initializes Neo4j schema
    2. Gets all recordings with transcripts from Supabase for the org
    3. Runs extraction pipeline on each (syncs to Neo4j)
    4. Returns count of reindexed recordings

    Note: Call POST /brain/synthesize after this to create themes/tensions.
    """
    print("[Reindex] Starting knowledge graph reindex...", flush=True)

    # 1. Initialize Neo4j schema
    await knowledge_graph.init_schema()
    print("[Reindex] Neo4j schema initialized", flush=True)

    # 2. Get recordings for this org
    recordings = await supabase.list_recordings(org_id=current_user.org_id, limit=1000)
    print(f"[Reindex] Found {len(recordings)} recordings to reindex", flush=True)

    results = []
    errors = []

    for recording in recordings:
        recording_id = recording["id"]
        try:
            # 3. Get transcript segments
            segments = await supabase.get_transcript_segments(recording_id)
            if not segments:
                print(f"[Reindex] Skipping {recording_id} - no segments", flush=True)
                continue

            print(f"[Reindex] Processing {recording_id} ({len(segments)} segments)", flush=True)

            # 4. Run extraction (syncs to Neo4j)
            await extraction_service.extract_from_transcript(
                recording_id=recording_id,
                segments=segments,
            )
            results.append(recording_id)
            print(f"[Reindex] Completed {recording_id}", flush=True)

        except Exception as e:
            error_msg = f"{recording_id}: {str(e)}"
            errors.append(error_msg)
            print(f"[Reindex] ERROR processing {recording_id}: {e}", flush=True)

    print(f"[Reindex] Complete. Reindexed {len(results)} recordings, {len(errors)} errors", flush=True)

    return ReindexResponse(
        reindexed=len(results),
        recording_ids=results,
        errors=errors,
    )


# -------------------------------------------------------------------------
# Weekly Digest (Feature A)
# -------------------------------------------------------------------------

@router.get("/digest", response_model=WeeklyDigest)
async def get_weekly_digest(
    days: int = Query(default=7, ge=1, le=90),
    force: bool = Query(default=False),
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> WeeklyDigest:
    """Get a structured weekly briefing digest.

    Synthesizes recordings, decisions, tasks, and company state
    from the last N days into a structured briefing.
    Uses a 5-minute cache unless force=true.
    """
    return await gardener_service.generate_weekly_digest(days=days, force=force, org_id=current_user.org_id)


# -------------------------------------------------------------------------
# Decision Log (Feature B)
# -------------------------------------------------------------------------

class DecisionListResponse(BaseModel):
    """Response for decision list."""
    decisions: list[EnrichedDecision]
    total: int


@router.get("/decisions", response_model=DecisionListResponse)
async def list_decisions(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> DecisionListResponse:
    """Get enriched decisions with follow-up tracking.

    Filter by status: active, superseded, completed, at_risk.
    """
    decisions = await gardener_service.get_enriched_decisions(
        status=status,
        limit=limit,
        offset=offset,
        org_id=current_user.org_id,
    )
    return DecisionListResponse(decisions=decisions, total=len(decisions))


@router.get("/decisions/{decision_id}", response_model=EnrichedDecision)
async def get_decision(
    decision_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    gardener_service=Depends(get_gardener_service),
) -> EnrichedDecision:
    """Get a single enriched decision with full context and follow-ups."""
    from fastapi import HTTPException

    decision = await gardener_service.get_enriched_decision(decision_id, org_id=current_user.org_id)
    if not decision:
        raise HTTPException(status_code=404, detail="Decision not found")
    return decision


# -------------------------------------------------------------------------
# Brain Dump (Manual Input)
# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
# Gardener Event Queue (pending events + process)
# -------------------------------------------------------------------------

class PendingEventsResponse(BaseModel):
    """Response for pending gardener events."""
    pending: bool
    events: list[dict[str, Any]]


@router.get("/pending-events", response_model=PendingEventsResponse)
async def get_pending_events(
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
) -> PendingEventsResponse:
    """Check for unprocessed gardener events. Lightweight, no LLM."""
    events = await supabase.get_pending_gardener_events()
    return PendingEventsResponse(pending=len(events) > 0, events=events)


@router.post("/process-events")
async def process_events(
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
    gardener_service=Depends(get_gardener_service),
) -> dict[str, Any]:
    """Process pending gardener events: run incremental synthesis, mark processed, return digest."""
    events = await supabase.get_pending_gardener_events()
    if not events:
        return {"processed": 0}

    # Run incremental synthesis (deleted recordings naturally vanish from data)
    await gardener_service.synthesize(trigger="event_processing", org_id=current_user.org_id)

    # Mark events processed
    event_ids = [e["id"] for e in events]
    await supabase.mark_gardener_events_processed(event_ids)

    # Return fresh digest
    digest = await gardener_service.generate_weekly_digest(days=7, force=True, org_id=current_user.org_id)
    return {
        "processed": len(events),
        "digest": digest.model_dump(mode="json"),
    }


class BrainDumpRequest(BaseModel):
    """Request body for text brain dump."""
    text: str | None = None
    title: str | None = None


class BrainDumpResponse(BaseModel):
    """Response from brain dump submission."""
    recording_id: str
    status: str = "processing"


async def _process_brain_dump(
    recording_id: str,
    segments: list[dict[str, Any]],
    extraction_service,
    supabase,
) -> None:
    """Run extraction pipeline on a brain dump in the background."""
    try:
        result = await extraction_service.extract_from_transcript(
            recording_id=recording_id,
            segments=segments,
        )
        # Update title with first extracted topic (same as recordings pipeline)
        if result.topics:
            new_title = result.topics[0].label
            try:
                await supabase.update_recording(recording_id, origin=new_title)
                print(f"[BrainDump] Updated title to: {new_title}", flush=True)
            except Exception as e:
                print(f"[BrainDump] WARNING: Failed to update title: {e}", flush=True)
        await supabase.update_recording(recording_id, status="complete")
        print(f"[BrainDump] Extraction complete for {recording_id}", flush=True)
    except Exception as e:
        print(f"[BrainDump] Extraction failed for {recording_id}: {e}", flush=True)
        await supabase.update_recording(recording_id, status="failed")


@router.post("/dump", response_model=BrainDumpResponse)
async def submit_brain_dump(
    request: BrainDumpRequest,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
    extraction_service=Depends(get_extraction_service),
) -> BrainDumpResponse:
    """Submit a text brain dump for processing through the extraction pipeline."""
    if not request.text or not request.text.strip():
        raise HTTPException(status_code=400, detail="Text is required")

    text = request.text.strip()
    origin = request.title.strip() if request.title else "Brain Dump"

    # Create recording with manual_input source
    recording = await supabase.create_recording(
        user_id=current_user.user_id,
        origin=origin,
        location="manual_input",
        recorded_by_name=current_user.display_name,
        org_id=current_user.org_id,
    )
    recording_id = recording["id"]

    # Create segment and use DB-generated ID
    db_segment = await supabase.create_transcript_segment(
        recording_id=recording_id,
        speaker_id="User",
        text=text,
        start_time=0,
        end_time=0,
    )
    segment = {
        "id": db_segment["id"],
        "recording_id": recording_id,
        "text": text,
        "start_time": 0,
        "end_time": 0,
        "speaker_id": "User",
    }

    # Set to processing and run extraction in background
    await supabase.update_recording(recording_id, status="processing")
    segments = [segment]
    background_tasks.add_task(_process_brain_dump, recording_id, segments, extraction_service, supabase)

    return BrainDumpResponse(recording_id=recording_id)


@router.post("/dump/voice", response_model=BrainDumpResponse)
async def submit_voice_dump(
    audio: UploadFile = File(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
    extraction_service=Depends(get_extraction_service),
    transcription_service=Depends(get_transcription_service),
) -> BrainDumpResponse:
    """Submit a voice brain dump. Transcribes audio then processes through extraction pipeline."""
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty")

    # Transcribe using Deepgram HTTP API
    text = await transcription_service.transcribe_audio(audio_bytes)
    if not text.strip():
        raise HTTPException(status_code=400, detail="Could not transcribe audio")

    # Create recording
    recording = await supabase.create_recording(
        user_id=current_user.user_id,
        origin="Voice Memo",
        location="manual_input",
        recorded_by_name=current_user.display_name,
        org_id=current_user.org_id,
    )
    recording_id = recording["id"]

    # Create segment and use DB-generated ID
    db_segment = await supabase.create_transcript_segment(
        recording_id=recording_id,
        speaker_id="User",
        text=text,
        start_time=0,
        end_time=0,
    )
    segment = {
        "id": db_segment["id"],
        "recording_id": recording_id,
        "text": text,
        "start_time": 0,
        "end_time": 0,
        "speaker_id": "User",
    }

    await supabase.update_recording(recording_id, status="processing")
    segments = [segment]
    background_tasks.add_task(_process_brain_dump, recording_id, segments, extraction_service, supabase)

    return BrainDumpResponse(recording_id=recording_id)


# -------------------------------------------------------------------------
# Task CRUD
# -------------------------------------------------------------------------

class TaskCreateRequest(BaseModel):
    """Request to create a manual task."""
    title: str
    priority: str = "medium"


class TaskUpdateRequest(BaseModel):
    """Request to update a task."""
    status: str | None = None  # pending, done, dismissed
    title: str | None = None


def get_retrieval_service():
    """Get retrieval service from dependencies."""
    from src.dependencies import get_retrieval_service as _get_retrieval_service
    return _get_retrieval_service()


def get_agentability_service():
    """Get agentability service from dependencies."""
    from src.dependencies import get_agentability_service as _get_agentability_service
    return _get_agentability_service()


@router.post("/tasks")
async def create_task(
    request: TaskCreateRequest,
    supabase=Depends(get_supabase),
    gardener_service=Depends(get_gardener_service),
    retrieval_service=Depends(get_retrieval_service),
    agentability_service=Depends(get_agentability_service),
) -> dict[str, str]:
    """Manually create a task with brain enrichment.

    Unlike orphaned manual tasks, this endpoint:
    1. Queries the brain for relevant context
    2. Generates a suggested_prompt for execution
    3. Auto-scores agentability
    """
    # Query brain for relevant context
    context_results = await retrieval_service.retrieve(request.title, limit=3, expand_query=False)

    # Build suggested_prompt from title + retrieved context
    if context_results:
        context_snippets = [r.get("content", "")[:300] for r in context_results]
        suggested_prompt = f"Task: {request.title}\n\nRelevant context from brain:\n" + "\n---\n".join(context_snippets)
        description = f"Manually created task. Found {len(context_results)} relevant context items."
    else:
        suggested_prompt = request.title
        description = "Manually created task. No relevant context found in brain."

    # Create task with enriched data (recording_id=None for manual tasks)
    task = await supabase.create_agent_task(
        recording_id=None,
        title=request.title,
        description=description,
        suggested_prompt=suggested_prompt,
        transcript_segment_ids=[],
    )
    task_id = task["id"]

    # Auto-score agentability
    try:
        await agentability_service.connect(supabase)
        score = await agentability_service.score_task(task)
        await supabase.update_agent_task(
            task_id,
            agentability_score=score.score,
            agentability_category=score.category.value,
        )
        print(f"[ManualTask] Task '{request.title}' scored: {score.score:.2f} ({score.category.value})", flush=True)
    except Exception as e:
        print(f"[ManualTask] WARNING: Failed to score task: {e}", flush=True)

    # Signal gardener
    gardener_service.ingest_signal(Signal(
        id=str(uuid4()),
        source="manual_input",
        signal_type="task_created",
        payload={"action": "task_created", "title": request.title, "task_id": task_id},
        timestamp=datetime.now(timezone.utc),
    ))

    return {"task_id": task_id}


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: str,
    request: TaskUpdateRequest,
    gardener_service=Depends(get_gardener_service),
) -> dict[str, bool]:
    """Update a task's status or title."""
    action = "task_updated"
    if request.status == "done":
        action = "task_completed"
    elif request.status == "dismissed":
        action = "task_dismissed"

    gardener_service.ingest_signal(Signal(
        id=str(uuid4()),
        source="manual_input",
        signal_type="manual_edit",
        payload={
            "action": action,
            "task_id": task_id,
            "title": request.title,
            "status": request.status,
        },
        timestamp=datetime.now(timezone.utc),
    ))

    return {"success": True}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    gardener_service=Depends(get_gardener_service),
) -> dict[str, bool]:
    """Delete a task."""
    gardener_service.ingest_signal(Signal(
        id=str(uuid4()),
        source="manual_input",
        signal_type="manual_edit",
        payload={"action": "task_deleted", "task_id": task_id},
        timestamp=datetime.now(timezone.utc),
    ))

    return {"success": True}


# -------------------------------------------------------------------------
# Tension CRUD
# -------------------------------------------------------------------------

class TensionUpdateRequest(BaseModel):
    """Request to update a tension."""
    status: str | None = None  # active, monitoring, resolved
    severity: str | None = None  # low, medium, high, critical


@router.patch("/tensions/{tension_id}")
async def update_tension(
    tension_id: str,
    request: TensionUpdateRequest,
    gardener_service=Depends(get_gardener_service),
) -> dict[str, bool]:
    """Update a tension's status or severity."""
    action = "tension_updated"
    if request.status == "resolved":
        action = "tension_resolved"

    gardener_service.ingest_signal(Signal(
        id=str(uuid4()),
        source="manual_input",
        signal_type="manual_edit",
        payload={
            "action": action,
            "tension_id": tension_id,
            "status": request.status,
            "severity": request.severity,
        },
        timestamp=datetime.now(timezone.utc),
    ))

    return {"success": True}


# -------------------------------------------------------------------------
# Engine API (Unified Chunk Processing)
# -------------------------------------------------------------------------

class EngineTriggerRequest(BaseModel):
    """Request to manually trigger the Engine."""
    window_minutes: int = 5


class EngineTriggerResponse(BaseModel):
    """Response from Engine trigger."""
    status: str
    org_id: str
    chunks_processed: int = 0
    conversations_detected: int = 0
    duration_ms: int = 0
    error: str | None = None


class EngineStatusResponse(BaseModel):
    """Response for Engine status."""
    org_id: str
    last_run: str | None = None
    last_run_chunks_processed: int = 0
    pending_chunks: int = 0
    is_running: bool = False


@router.post("/engine/trigger", response_model=EngineTriggerResponse)
async def trigger_engine(
    request: EngineTriggerRequest = EngineTriggerRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    engine_service=Depends(get_engine_service),
) -> EngineTriggerResponse:
    """Manually trigger the Engine to process pending chunks.

    The Engine:
    1. Fetches unprocessed chunks within the time window
    2. Groups chunks into conversations (similarity detection)
    3. Deduplicates overlapping content
    4. Runs extraction on each conversation
    5. Writes results to brain (no recording_id)
    6. Triggers Gardener synthesis
    """
    result = await engine_service.process_window(
        org_id=current_user.org_id,
        window_minutes=request.window_minutes,
    )

    return EngineTriggerResponse(
        status=result.get("status", "unknown"),
        org_id=result.get("org_id", current_user.org_id),
        chunks_processed=result.get("chunks_processed", 0),
        conversations_detected=result.get("conversations_detected", 0),
        duration_ms=result.get("duration_ms", 0),
        error=result.get("error"),
    )


@router.get("/engine/status", response_model=EngineStatusResponse)
async def get_engine_status(
    current_user: CurrentUser = Depends(get_current_user),
    engine_service=Depends(get_engine_service),
) -> EngineStatusResponse:
    """Get the current Engine status for the organization."""
    status = await engine_service.get_status(org_id=current_user.org_id)

    return EngineStatusResponse(
        org_id=str(status.org_id),
        last_run=status.last_run.isoformat() if status.last_run else None,
        last_run_chunks_processed=status.last_run_chunks_processed,
        pending_chunks=status.pending_chunks,
        is_running=status.is_running,
    )
