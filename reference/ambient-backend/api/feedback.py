"""API routes for user feedback (votes and comments)."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from pydantic import BaseModel

from src.config import get_settings
from src.context.org_context import OrgContext
from src.middleware.auth import get_current_user, CurrentUser
from src.models.database import SupabaseClient
from src.models.company_state import SourceType
from src.models.schemas import (
    Feedback,
    FeedbackCreate,
    FeedbackUpdate,
    FeedbackAggregation,
    FeedbackTargetType,
)

router = APIRouter()


class FeedbackCreateResponse(BaseModel):
    id: str


class FeedbackUpdateResponse(BaseModel):
    success: bool


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


def get_gardener_service():
    """Get gardener service from dependencies."""
    from src.dependencies import get_gardener_service as _get_gardener_service
    return _get_gardener_service()


async def update_source_quality_from_feedback(
    supabase: SupabaseClient,
    target_type: FeedbackTargetType,
    target_id: str,
    vote: int,
    org_id: str | None,
) -> None:
    """Update source quality profile based on feedback.

    Traces feedback back to the source recording and updates
    the reliability profile for that source type.
    """
    from src.dependencies import get_gardener_service
    gardener = get_gardener_service()

    recording_id = None
    category = None

    # Trace target back to recording based on type
    if target_type == FeedbackTargetType.DECISION:
        # Decisions link to recordings via recording_id
        result = await supabase.client.table("insights").select("recording_id").eq("id", target_id).execute()
        if result.data:
            recording_id = result.data[0].get("recording_id")
            category = "decision"
    elif target_type == FeedbackTargetType.INSIGHT:
        result = await supabase.client.table("insights").select("recording_id").eq("id", target_id).execute()
        if result.data:
            recording_id = result.data[0].get("recording_id")
            category = "insight"
    elif target_type == FeedbackTargetType.TOPIC:
        # Topics can have multiple recordings, get the most recent
        result = await supabase.client.table("topic_occurrences").select("recording_id").eq("topic_id", target_id).order("created_at", desc=True).limit(1).execute()
        if result.data:
            recording_id = result.data[0].get("recording_id")
            category = "topic"

    if not recording_id:
        return

    # Get the recording's source type
    recording_result = await supabase.client.table("recordings").select("source_type").eq("id", recording_id).execute()
    if not recording_result.data:
        return

    source_type_str = recording_result.data[0].get("source_type", "transcript")
    try:
        source_type = SourceType(source_type_str)
    except ValueError:
        source_type = SourceType.TRANSCRIPT

    # Update quality: positive vote = positive signal
    positive = vote > 0
    await gardener.update_source_quality(
        source_type=source_type,
        signal_type="user_feedback",
        category=category,
        positive=positive,
    )


@router.post("", response_model=FeedbackCreateResponse)
async def submit_feedback(
    request: FeedbackCreate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
) -> FeedbackCreateResponse:
    """Submit feedback (vote/comment) on a topic, insight, or decision.

    Feedback votes also update source quality profiles to help the brain
    learn which sources are reliable over time.
    """
    supabase = await get_supabase()
    org_id = OrgContext.get_optional()

    # Check if feedback already exists for this user and target
    existing = (
        await supabase.client.table("feedback")
        .select("id, vote")
        .eq("user_id", current_user.user_id)
        .eq("target_type", request.target_type.value)
        .eq("target_id", request.target_id)
        .execute()
    )

    now = datetime.utcnow().isoformat()
    should_update_quality = False
    old_vote = None

    if existing.data:
        # Update existing feedback
        feedback_id = existing.data[0]["id"]
        old_vote = existing.data[0].get("vote")
        update_data: dict[str, Any] = {"updated_at": now}
        if request.vote is not None:
            update_data["vote"] = request.vote
            # Only update quality if vote changed
            if old_vote != request.vote:
                should_update_quality = True
        if request.comment is not None:
            update_data["comment"] = request.comment

        await supabase.client.table("feedback").update(update_data).eq("id", feedback_id).execute()
    else:
        # Create new feedback (org-scoped)
        feedback_id = str(uuid4())
        data: dict[str, Any] = {
            "id": feedback_id,
            "user_id": current_user.user_id,
            "target_type": request.target_type.value,
            "target_id": request.target_id,
            "vote": request.vote,
            "comment": request.comment,
            "created_at": now,
            "updated_at": now,
        }
        if org_id:
            data["org_id"] = org_id

        await supabase.client.table("feedback").insert(data).execute()
        if request.vote is not None:
            should_update_quality = True

    # Update source quality in background if vote was provided
    if should_update_quality and request.vote is not None:
        background_tasks.add_task(
            update_source_quality_from_feedback,
            supabase,
            request.target_type,
            request.target_id,
            request.vote,
            org_id,
        )

    return FeedbackCreateResponse(id=feedback_id)


@router.get("/{target_type}/{target_id}", response_model=FeedbackAggregation)
async def get_feedback(
    target_type: FeedbackTargetType,
    target_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> FeedbackAggregation:
    """Get aggregated feedback for a target (org-scoped)."""
    supabase = await get_supabase()
    org_id = OrgContext.get_optional()

    # Get all feedback for this target (org-scoped)
    query = (
        supabase.client.table("feedback")
        .select("*")
        .eq("target_type", target_type.value)
        .eq("target_id", target_id)
    )
    if org_id:
        query = query.eq("org_id", org_id)
    result = await query.execute()

    upvotes = 0
    downvotes = 0
    comment_count = 0
    user_vote = None
    user_comment = None

    for row in result.data:
        if row["vote"] == 1:
            upvotes += 1
        elif row["vote"] == -1:
            downvotes += 1

        if row["comment"]:
            comment_count += 1

        if row["user_id"] == current_user.user_id:
            user_vote = row["vote"]
            user_comment = row["comment"]

    return FeedbackAggregation(
        target_type=target_type,
        target_id=target_id,
        upvotes=upvotes,
        downvotes=downvotes,
        comment_count=comment_count,
        user_vote=user_vote,
        user_comment=user_comment,
    )


@router.patch("/{target_type}/{target_id}", response_model=FeedbackUpdateResponse)
async def update_feedback(
    target_type: FeedbackTargetType,
    target_id: str,
    request: FeedbackUpdate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
) -> FeedbackUpdateResponse:
    """Update user's feedback on a target."""
    supabase = await get_supabase()
    org_id = OrgContext.get_optional()

    # Find existing feedback with current vote
    existing = (
        await supabase.client.table("feedback")
        .select("id, vote")
        .eq("user_id", current_user.user_id)
        .eq("target_type", target_type.value)
        .eq("target_id", target_id)
        .execute()
    )

    if not existing.data:
        raise HTTPException(status_code=404, detail="Feedback not found")

    feedback_id = existing.data[0]["id"]
    old_vote = existing.data[0].get("vote")
    now = datetime.utcnow().isoformat()

    update_data: dict[str, Any] = {"updated_at": now}
    should_update_quality = False
    if request.vote is not None:
        update_data["vote"] = request.vote
        # Only update quality if vote changed
        if old_vote != request.vote:
            should_update_quality = True
    if request.comment is not None:
        update_data["comment"] = request.comment

    await supabase.client.table("feedback").update(update_data).eq("id", feedback_id).execute()

    # Update source quality in background if vote changed
    if should_update_quality and request.vote is not None:
        background_tasks.add_task(
            update_source_quality_from_feedback,
            supabase,
            target_type,
            target_id,
            request.vote,
            org_id,
        )

    return FeedbackUpdateResponse(success=True)


@router.delete("/{target_type}/{target_id}", response_model=FeedbackUpdateResponse)
async def delete_feedback(
    target_type: FeedbackTargetType,
    target_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> FeedbackUpdateResponse:
    """Delete user's feedback on a target."""
    supabase = await get_supabase()

    result = (
        await supabase.client.table("feedback")
        .delete()
        .eq("user_id", current_user.user_id)
        .eq("target_type", target_type.value)
        .eq("target_id", target_id)
        .execute()
    )

    if not result.data:
        raise HTTPException(status_code=404, detail="Feedback not found")

    return FeedbackUpdateResponse(success=True)
