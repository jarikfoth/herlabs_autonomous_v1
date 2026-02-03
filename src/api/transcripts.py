"""API routes for manual transcript input and engine processing."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header, BackgroundTasks
from pydantic import BaseModel

from src.dependencies import (
    get_db,
    get_suggestion_service,
    get_engine,
)
from src.models.database import SupabaseClient
from src.models.schemas import TranscriptInput
from src.services.suggestion import SuggestionService
from src.services.engine import Engine

router = APIRouter()

# Default org for development
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class TranscriptResponse(BaseModel):
    message: str
    suggestion_id: str | None = None
    decisions_extracted: int = 0
    tasks_extracted: int = 0


class EngineStatusResponse(BaseModel):
    org_id: str
    last_run: str | None
    last_run_chunks_processed: int
    pending_chunks: int
    is_running: bool


class EngineProcessResponse(BaseModel):
    status: str
    org_id: str
    chunks_processed: int = 0
    conversations_detected: int = 0
    suggestions_created: list[str] = []
    duration_ms: int | None = None
    error: str | None = None


async def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    return x_org_id or DEFAULT_ORG_ID


@router.post("/paste", response_model=TranscriptResponse)
async def paste_transcript(
    transcript: TranscriptInput,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    suggestion_service: SuggestionService = Depends(get_suggestion_service),
) -> TranscriptResponse:
    """Paste a meeting transcript and generate a suggestion.

    This is the MVP input method - paste a transcript, get a suggestion.

    The transcript will be:
    1. Analyzed for decisions and tasks
    2. Cross-referenced with the target project
    3. Used to generate an implementation suggestion

    If no project_id is provided, returns extraction results without creating a suggestion.
    """
    if not transcript.project_id:
        # Just extract, don't create suggestion
        from src.dependencies import get_extraction_service
        extraction_service = get_extraction_service()

        result = await extraction_service.extract(transcript.text)

        # Store decisions in org brain
        for decision in result.decisions:
            await db.create_decision(
                org_id=org_id,
                title=decision.title,
                summary=decision.summary,
                confidence=decision.confidence.value,
                meeting_context=transcript.text[:500],
            )

        return TranscriptResponse(
            message="Transcript analyzed. Provide project_id to generate a suggestion.",
            decisions_extracted=len(result.decisions),
            tasks_extracted=len(result.tasks),
        )

    # Generate suggestion
    suggestion = await suggestion_service.generate_from_transcript(
        org_id=org_id,
        project_id=str(transcript.project_id),
        transcript=transcript.text,
    )

    if suggestion:
        return TranscriptResponse(
            message="Suggestion created successfully",
            suggestion_id=suggestion["id"],
            decisions_extracted=0,  # Included in suggestion
            tasks_extracted=0,
        )
    else:
        return TranscriptResponse(
            message="No actionable content found in transcript",
        )


@router.get("/engine/status", response_model=EngineStatusResponse)
async def get_engine_status(
    org_id: str = Depends(get_org_id),
    engine: Engine = Depends(get_engine),
) -> EngineStatusResponse:
    """Get the status of the Red Box Engine for the organization."""
    status = await engine.get_status(org_id)

    return EngineStatusResponse(
        org_id=str(status.org_id),
        last_run=status.last_run.isoformat() if status.last_run else None,
        last_run_chunks_processed=status.last_run_chunks_processed,
        pending_chunks=status.pending_chunks,
        is_running=status.is_running,
    )


@router.post("/engine/process", response_model=EngineProcessResponse)
async def process_engine(
    project_id: str | None = None,
    window_minutes: int = 5,
    org_id: str = Depends(get_org_id),
    engine: Engine = Depends(get_engine),
) -> EngineProcessResponse:
    """Manually trigger the Red Box Engine to process pending chunks.

    This processes all unprocessed chunks, detects conversations,
    extracts decisions/tasks, and generates suggestions.

    Args:
        project_id: Target project for generated suggestions (optional)
        window_minutes: Time window to look back for chunks (default: 5)
    """
    result = await engine.process_window(
        org_id=org_id,
        window_minutes=window_minutes,
        project_id=project_id,
    )

    return EngineProcessResponse(
        status=result.get("status", "unknown"),
        org_id=result.get("org_id", org_id),
        chunks_processed=result.get("chunks_processed", 0),
        conversations_detected=result.get("conversations_detected", 0),
        suggestions_created=result.get("suggestions_created", []),
        duration_ms=result.get("duration_ms"),
        error=result.get("error"),
    )
