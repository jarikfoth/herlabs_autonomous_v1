"""News feed service for managing synthesized knowledge events."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.models.schemas import (
    NewsFeedItem,
    NewsFeedItemCreate,
    NewsFeedItemType,
)


class NewsFeedService:
    """Service for managing news feed items."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.supabase = SupabaseClient(settings)

    async def connect(self) -> None:
        """Initialize Supabase connection."""
        await self.supabase.connect()

    async def create_item(
        self,
        user_id: str,
        item: NewsFeedItemCreate,
        org_id: str | None = None,
    ) -> NewsFeedItem:
        """Create a new news feed item (org-scoped)."""
        # Use provided org_id or get from context
        effective_org_id = org_id or OrgContext.get_optional()

        now = datetime.utcnow().isoformat()
        data: dict[str, Any] = {
            "id": str(uuid4()),
            "user_id": user_id,
            "type": item.type.value,
            "title": item.title,
            "summary": item.summary,
            "topic_id": item.topic_id,
            "recording_id": item.recording_id,
            "metadata": item.metadata,
            "is_read": False,
            "is_dismissed": False,
            "created_at": now,
        }
        if effective_org_id:
            data["org_id"] = effective_org_id

        result = await self.supabase.client.table("news_feed_items").insert(data).execute()
        row = result.data[0]

        return self._row_to_item(row)

    async def create_new_topic_event(
        self,
        user_id: str,
        topic_id: str,
        topic_label: str,
        recording_id: str,
    ) -> NewsFeedItem:
        """Create a news event for a new topic discovered."""
        return await self.create_item(
            user_id=user_id,
            item=NewsFeedItemCreate(
                type=NewsFeedItemType.NEW_TOPIC,
                title=f"New topic: {topic_label}",
                summary=f"A new topic '{topic_label}' was discussed.",
                topic_id=topic_id,
                recording_id=recording_id,
            ),
        )

    async def create_topic_revisited_event(
        self,
        user_id: str,
        topic_id: str,
        topic_label: str,
        recording_id: str,
        mention_count: int,
    ) -> NewsFeedItem:
        """Create a news event for a topic being revisited."""
        return await self.create_item(
            user_id=user_id,
            item=NewsFeedItemCreate(
                type=NewsFeedItemType.TOPIC_REVISITED,
                title=f"Topic revisited: {topic_label}",
                summary=f"'{topic_label}' has been mentioned {mention_count} times across recordings.",
                topic_id=topic_id,
                recording_id=recording_id,
                metadata={"mention_count": mention_count},
            ),
        )

    async def create_decision_event(
        self,
        user_id: str,
        decision_title: str,
        decision_summary: str,
        recording_id: str,
        topic_id: str | None = None,
    ) -> NewsFeedItem:
        """Create a news event for a decision made."""
        return await self.create_item(
            user_id=user_id,
            item=NewsFeedItemCreate(
                type=NewsFeedItemType.DECISION_MADE,
                title=f"Decision: {decision_title}",
                summary=decision_summary,
                topic_id=topic_id,
                recording_id=recording_id,
            ),
        )

    async def create_insight_event(
        self,
        user_id: str,
        insight_title: str,
        insight_summary: str,
        recording_id: str,
        topic_id: str | None = None,
    ) -> NewsFeedItem:
        """Create a news event for a key insight."""
        return await self.create_item(
            user_id=user_id,
            item=NewsFeedItemCreate(
                type=NewsFeedItemType.INSIGHT,
                title=insight_title,
                summary=insight_summary,
                topic_id=topic_id,
                recording_id=recording_id,
            ),
        )

    async def get_feed(
        self,
        user_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_read: bool = False,
        include_dismissed: bool = False,
        org_id: str | None = None,
    ) -> list[NewsFeedItem]:
        """Get news feed items (org-scoped).

        For shared brain mode, user_id can be None to get all items for the org.
        """
        # Use provided org_id or get from context
        effective_org_id = org_id or OrgContext.get_optional()

        query = self.supabase.client.table("news_feed_items").select("*")

        # Filter by org if available
        if effective_org_id:
            query = query.eq("org_id", effective_org_id)
        elif user_id:
            # Fall back to user filtering if no org context
            query = query.eq("user_id", user_id)

        if not include_read:
            query = query.eq("is_read", False)

        if not include_dismissed:
            query = query.eq("is_dismissed", False)

        result = (
            await query
            .order("created_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )

        return [self._row_to_item(row) for row in result.data]

    async def get_unread_count(self, user_id: str | None = None, org_id: str | None = None) -> int:
        """Get count of unread news items (org-scoped)."""
        # Use provided org_id or get from context
        effective_org_id = org_id or OrgContext.get_optional()

        query = (
            self.supabase.client.table("news_feed_items")
            .select("id", count="exact")
        )

        # Filter by org if available
        if effective_org_id:
            query = query.eq("org_id", effective_org_id)
        elif user_id:
            # Fall back to user filtering if no org context
            query = query.eq("user_id", user_id)

        result = (
            await query
            .eq("is_read", False)
            .eq("is_dismissed", False)
            .execute()
        )
        return result.count or 0

    async def mark_read(
        self,
        user_id: str,
        item_ids: list[str],
    ) -> int:
        """Mark news feed items as read. Returns count of items updated."""
        if not item_ids:
            return 0

        result = (
            await self.supabase.client.table("news_feed_items")
            .update({"is_read": True})
            .eq("user_id", user_id)
            .in_("id", item_ids)
            .execute()
        )

        return len(result.data)

    async def mark_all_read(self, user_id: str) -> int:
        """Mark all news feed items as read for a user."""
        result = (
            await self.supabase.client.table("news_feed_items")
            .update({"is_read": True})
            .eq("user_id", user_id)
            .eq("is_read", False)
            .execute()
        )

        return len(result.data)

    async def dismiss(
        self,
        user_id: str,
        item_id: str,
    ) -> bool:
        """Dismiss a news feed item."""
        result = (
            await self.supabase.client.table("news_feed_items")
            .update({"is_dismissed": True})
            .eq("user_id", user_id)
            .eq("id", item_id)
            .execute()
        )

        return len(result.data) > 0

    async def get_item(self, item_id: str) -> NewsFeedItem | None:
        """Get a single news feed item by ID."""
        result = (
            await self.supabase.client.table("news_feed_items")
            .select("*")
            .eq("id", item_id)
            .single()
            .execute()
        )

        if not result.data:
            return None

        return self._row_to_item(result.data)

    def _row_to_item(self, row: dict[str, Any]) -> NewsFeedItem:
        """Convert database row to NewsFeedItem model."""
        return NewsFeedItem(
            id=row["id"],
            user_id=row["user_id"],
            type=NewsFeedItemType(row["type"]),
            title=row["title"],
            summary=row.get("summary"),
            topic_id=row.get("topic_id"),
            recording_id=row.get("recording_id"),
            metadata=row.get("metadata", {}),
            is_read=row.get("is_read", False),
            is_dismissed=row.get("is_dismissed", False),
            created_at=row["created_at"],
        )
