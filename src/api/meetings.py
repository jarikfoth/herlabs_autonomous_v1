"""API routes for meetings (processed transcripts/conversations)."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.middleware.auth import get_current_user, require_org, CurrentUser
from src.dependencies import get_db
from src.models.database import SupabaseClient

router = APIRouter()


class MeetingResponse(BaseModel):
    id: str
    title: str | None
    transcript: str
    source_type: str
    processed: bool
    created_at: str


class MeetingCreateRequest(BaseModel):
    text: str
    title: str | None = None


class TaskResponse(BaseModel):
    id: str
    title: str
    description: str
    suggested_prompt: str | None
    status: str
    suggested_project_id: str | None
    created_at: str


@router.get("", response_model=list[MeetingResponse])
async def list_meetings(
    user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> list[MeetingResponse]:
    """List all meetings/transcripts for the organization.

    Meetings are sourced from:
    - Pasted transcripts
    - Detected conversations from real-time recording chunks
    """
    org_id = require_org(user)

    # Get conversations (grouped chunks that have been processed)
    meetings = await db.list_meetings(org_id)

    return [
        MeetingResponse(
            id=m["id"],
            title=m.get("title"),
            transcript=m.get("transcript", ""),
            source_type=m.get("source_type", "paste"),
            processed=m.get("processed", False),
            created_at=m.get("created_at", datetime.now().isoformat()),
        )
        for m in meetings
    ]


@router.get("/{meeting_id}", response_model=MeetingResponse)
async def get_meeting(
    meeting_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> MeetingResponse:
    """Get a specific meeting by ID."""
    org_id = require_org(user)

    meeting = await db.get_meeting(meeting_id, org_id)

    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    return MeetingResponse(
        id=meeting["id"],
        title=meeting.get("title"),
        transcript=meeting.get("transcript", ""),
        source_type=meeting.get("source_type", "paste"),
        processed=meeting.get("processed", False),
        created_at=meeting.get("created_at", datetime.now().isoformat()),
    )


@router.get("/{meeting_id}/tasks", response_model=list[TaskResponse])
async def get_meeting_tasks(
    meeting_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> list[TaskResponse]:
    """Get tasks extracted from a meeting."""
    org_id = require_org(user)

    # Verify meeting exists and belongs to org
    meeting = await db.get_meeting(meeting_id, org_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    tasks = await db.get_meeting_tasks(meeting_id, org_id)

    return [
        TaskResponse(
            id=t["id"],
            title=t["title"],
            description=t.get("description", ""),
            suggested_prompt=t.get("suggested_prompt"),
            status=t.get("status", "pending"),
            suggested_project_id=t.get("suggested_project_id"),
            created_at=t.get("created_at", datetime.now().isoformat()),
        )
        for t in tasks
    ]


@router.post("", response_model=MeetingResponse)
async def create_meeting(
    request: MeetingCreateRequest,
    user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> MeetingResponse:
    """Create a new meeting from pasted transcript.

    This creates a meeting record and queues it for processing
    by the Engine to extract tasks and decisions.
    """
    org_id = require_org(user)

    # Create meeting record
    meeting = await db.create_meeting(
        org_id=org_id,
        transcript=request.text,
        title=request.title,
        source_type="paste",
    )

    return MeetingResponse(
        id=meeting["id"],
        title=meeting.get("title"),
        transcript=meeting.get("transcript", ""),
        source_type=meeting.get("source_type", "paste"),
        processed=meeting.get("processed", False),
        created_at=meeting.get("created_at", datetime.now().isoformat()),
    )
