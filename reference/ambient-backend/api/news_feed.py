"""API routes for news feed management."""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from src.dependencies import get_news_feed_service
from src.middleware.auth import get_current_user, CurrentUser
from src.models.schemas import NewsFeedItem, MarkReadRequest

router = APIRouter()


class UnreadCountResponse(BaseModel):
    count: int


class MarkReadResponse(BaseModel):
    updated: int


class DismissResponse(BaseModel):
    success: bool


@router.get("", response_model=list[NewsFeedItem])
async def get_news_feed(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    include_read: bool = Query(False),
    include_dismissed: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
) -> list[NewsFeedItem]:
    """Get news feed items for the user (org-scoped via OrgContext)."""
    news_feed_service = get_news_feed_service()
    # OrgContext is automatically set by auth middleware
    # For shared brain, show all news feed items for the org (no user filter)
    return await news_feed_service.get_feed(
        user_id=None,  # Shared brain - all items for org
        limit=limit,
        offset=offset,
        include_read=include_read,
        include_dismissed=include_dismissed,
    )


@router.get("/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    current_user: CurrentUser = Depends(get_current_user),
) -> UnreadCountResponse:
    """Get count of unread news items (org-scoped via OrgContext)."""
    news_feed_service = get_news_feed_service()
    # OrgContext is automatically set by auth middleware
    count = await news_feed_service.get_unread_count(None)  # Shared brain for org
    return UnreadCountResponse(count=count)


@router.post("/mark-read", response_model=MarkReadResponse)
async def mark_items_read(
    request: MarkReadRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> MarkReadResponse:
    """Mark specific news feed items as read."""
    news_feed_service = get_news_feed_service()
    updated = await news_feed_service.mark_read(
        user_id=current_user.user_id,
        item_ids=request.item_ids,
    )
    return MarkReadResponse(updated=updated)


@router.post("/mark-all-read", response_model=MarkReadResponse)
async def mark_all_read(
    current_user: CurrentUser = Depends(get_current_user),
) -> MarkReadResponse:
    """Mark all news feed items as read."""
    news_feed_service = get_news_feed_service()
    updated = await news_feed_service.mark_all_read(current_user.user_id)
    return MarkReadResponse(updated=updated)


@router.post("/{item_id}/dismiss", response_model=DismissResponse)
async def dismiss_item(
    item_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> DismissResponse:
    """Dismiss a news feed item."""
    news_feed_service = get_news_feed_service()
    success = await news_feed_service.dismiss(
        user_id=current_user.user_id,
        item_id=item_id,
    )

    if not success:
        raise HTTPException(status_code=404, detail="News item not found")

    return DismissResponse(success=True)


@router.get("/{item_id}", response_model=NewsFeedItem)
async def get_item(
    item_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> NewsFeedItem:
    """Get a specific news feed item (org-scoped via OrgContext)."""
    news_feed_service = get_news_feed_service()
    # OrgContext is automatically set by auth middleware
    item = await news_feed_service.get_item(item_id)

    if not item:
        raise HTTPException(status_code=404, detail="News item not found")

    return item
