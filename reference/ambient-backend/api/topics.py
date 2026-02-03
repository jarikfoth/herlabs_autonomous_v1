"""API routes for topic management."""

from fastapi import APIRouter, Depends, HTTPException, Query

from src.dependencies import get_topic_service
from src.middleware.auth import get_current_user, CurrentUser
from src.models.schemas import TopicListItem, TopicWithOccurrences

router = APIRouter()


@router.get("", response_model=list[TopicListItem])
async def list_topics(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort_by: str = Query("importance", pattern="^(importance|recency|mentions)$"),
    current_user: CurrentUser = Depends(get_current_user),
) -> list[TopicListItem]:
    """List topics sorted by importance, recency, or mention count (org-scoped)."""
    topic_service = get_topic_service()
    # Filter by org_id for multi-tenant isolation
    return await topic_service.list_topics(
        org_id=current_user.org_id,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
    )


@router.get("/search", response_model=list[TopicListItem])
async def search_topics(
    q: str = Query(..., min_length=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
) -> list[TopicListItem]:
    """Search topics by semantic similarity (org-scoped)."""
    topic_service = get_topic_service()
    # Filter by org_id for multi-tenant isolation
    return await topic_service.search_topics(
        org_id=current_user.org_id,
        query=q,
        limit=limit,
    )


@router.get("/{topic_id}", response_model=TopicWithOccurrences)
async def get_topic(
    topic_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> TopicWithOccurrences:
    """Get a topic with all its occurrences across recordings (org-scoped)."""
    topic_service = get_topic_service()
    # OrgContext is automatically set by auth middleware
    topic = await topic_service.get_topic_with_occurrences(topic_id)

    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found")

    return topic
