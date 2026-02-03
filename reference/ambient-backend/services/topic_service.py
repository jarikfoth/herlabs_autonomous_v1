"""Topic service for managing first-class topics with semantic deduplication."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.models.schemas import (
    Topic,
    TopicCreate,
    TopicOccurrence,
    TopicOccurrenceCreate,
    TopicWithOccurrences,
    TopicListItem,
)
from src.services.embeddings import EmbeddingService


class TopicService:
    """Service for managing topics with semantic deduplication."""

    SIMILARITY_THRESHOLD = 0.85

    def __init__(
        self,
        settings: Settings,
        embedding_service: EmbeddingService,
    ) -> None:
        self.settings = settings
        self.embedding_service = embedding_service
        self.supabase = SupabaseClient(settings)

    async def connect(self) -> None:
        """Initialize Supabase connection."""
        await self.supabase.connect()

    async def find_or_create_topic(
        self,
        user_id: str,
        label: str,
        description: str | None = None,
        context_text: str | None = None,
        org_id: str | None = None,
    ) -> tuple[Topic, bool]:
        """Find existing topic by semantic similarity or create new one.

        Returns:
            Tuple of (topic, is_new) where is_new indicates if topic was created
        """
        # Generate embedding for the topic
        embedding_text = f"{label}: {context_text}" if context_text else label
        embedding = await self.embedding_service.generate_embedding(embedding_text)

        # Search for semantically similar existing topics (by org if provided)
        if org_id:
            similar_topics = await self._search_similar_topics_by_org(org_id, embedding)
        else:
            similar_topics = await self._search_similar_topics(user_id, embedding)

        if similar_topics:
            # Found existing topic - update it
            existing = similar_topics[0]
            topic = await self._increment_topic_mentions(existing["id"])
            return topic, False

        # No match found - create new topic
        topic = await self._create_topic(
            user_id=user_id,
            label=label,
            description=description,
            embedding=embedding,
            org_id=org_id,
        )
        return topic, True

    async def _search_similar_topics(
        self,
        user_id: str,
        embedding: list[float],
    ) -> list[dict[str, Any]]:
        """Search for semantically similar topics using pgvector (by user)."""
        embedding_str = "[" + ",".join(str(x) for x in embedding) + "]"

        result = await self.supabase.client.rpc(
            "match_topic_embeddings",
            {
                "query_embedding": embedding_str,
                "p_user_id": user_id,
                "match_threshold": self.SIMILARITY_THRESHOLD,
                "match_count": 5,
            },
        ).execute()

        return result.data

    async def _search_similar_topics_by_org(
        self,
        org_id: str,
        embedding: list[float],
    ) -> list[dict[str, Any]]:
        """Search for semantically similar topics using pgvector (by org)."""
        embedding_str = "[" + ",".join(str(x) for x in embedding) + "]"

        result = await self.supabase.client.rpc(
            "match_topic_embeddings_by_org",
            {
                "query_embedding": embedding_str,
                "p_org_id": org_id,
                "match_threshold": self.SIMILARITY_THRESHOLD,
                "match_count": 5,
            },
        ).execute()

        return result.data

    async def _create_topic(
        self,
        user_id: str,
        label: str,
        description: str | None,
        embedding: list[float],
        org_id: str | None = None,
    ) -> Topic:
        """Create a new topic."""
        now = datetime.utcnow().isoformat()
        data: dict[str, Any] = {
            "id": str(uuid4()),
            "user_id": user_id,
            "label": label,
            "description": description,
            "embedding": embedding,
            "total_mentions": 1,
            "importance_score": 0.5,
            "first_seen_at": now,
            "last_seen_at": now,
            "created_at": now,
            "updated_at": now,
        }
        if org_id:
            data["org_id"] = org_id

        result = await self.supabase.client.table("topics").insert(data).execute()
        row = result.data[0]

        return Topic(
            id=row["id"],
            user_id=row["user_id"],
            label=row["label"],
            description=row["description"],
            total_mentions=row["total_mentions"],
            importance_score=row["importance_score"],
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
        )

    async def _increment_topic_mentions(self, topic_id: str) -> Topic:
        """Increment topic mentions and update last_seen_at."""
        # Get current topic
        result = await self.supabase.client.table("topics").select("*").eq("id", topic_id).single().execute()
        current = result.data

        # Update with incremented mentions
        now = datetime.utcnow().isoformat()
        update_data = {
            "total_mentions": current["total_mentions"] + 1,
            "last_seen_at": now,
            "updated_at": now,
        }

        result = (
            await self.supabase.client.table("topics")
            .update(update_data)
            .eq("id", topic_id)
            .execute()
        )
        row = result.data[0]

        # Recalculate importance score
        await self._recalculate_importance(topic_id)

        return Topic(
            id=row["id"],
            user_id=row["user_id"],
            label=row["label"],
            description=row["description"],
            total_mentions=row["total_mentions"],
            importance_score=row["importance_score"],
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
        )

    async def _recalculate_importance(self, topic_id: str) -> float:
        """Recalculate and update topic importance score."""
        result = await self.supabase.client.rpc(
            "calculate_topic_importance",
            {"p_topic_id": topic_id},
        ).execute()

        importance = result.data

        await self.supabase.client.table("topics").update(
            {"importance_score": importance, "updated_at": datetime.utcnow().isoformat()}
        ).eq("id", topic_id).execute()

        return importance

    async def create_occurrence(
        self,
        occurrence: TopicOccurrenceCreate,
    ) -> TopicOccurrence:
        """Create a topic occurrence linking topic to recording."""
        now = datetime.utcnow().isoformat()
        data = {
            "id": str(uuid4()),
            "topic_id": occurrence.topic_id,
            "recording_id": occurrence.recording_id,
            "context_summary": occurrence.context_summary,
            "start_time": occurrence.start_time,
            "end_time": occurrence.end_time,
            "segment_ids": occurrence.segment_ids,
            "created_at": now,
        }

        try:
            result = await self.supabase.client.table("topic_occurrences").insert(data).execute()
            row = result.data[0]
        except Exception as e:
            # Handle unique constraint violation - occurrence already exists
            if "duplicate key" in str(e).lower() or "unique constraint" in str(e).lower():
                result = (
                    await self.supabase.client.table("topic_occurrences")
                    .select("*")
                    .eq("topic_id", occurrence.topic_id)
                    .eq("recording_id", occurrence.recording_id)
                    .single()
                    .execute()
                )
                row = result.data
            else:
                raise

        return TopicOccurrence(
            id=row["id"],
            topic_id=row["topic_id"],
            recording_id=row["recording_id"],
            context_summary=row.get("context_summary"),
            start_time=row.get("start_time"),
            end_time=row.get("end_time"),
            segment_ids=row.get("segment_ids", []),
            created_at=row["created_at"],
        )

    async def get_topic(self, topic_id: str) -> Topic | None:
        """Get a topic by ID (org-scoped)."""
        # Get org_id from context for multi-tenant isolation
        org_id = OrgContext.get_optional()

        query = (
            self.supabase.client.table("topics")
            .select("*")
            .eq("id", topic_id)
        )
        # Apply org filter if context is set
        if org_id:
            query = query.eq("org_id", org_id)

        result = await query.single().execute()

        if not result.data:
            return None

        row = result.data
        return Topic(
            id=row["id"],
            user_id=row["user_id"],
            label=row["label"],
            description=row["description"],
            total_mentions=row["total_mentions"],
            importance_score=row["importance_score"],
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
        )

    async def get_topic_with_occurrences(self, topic_id: str) -> TopicWithOccurrences | None:
        """Get a topic with all its occurrences and recording details."""
        topic = await self.get_topic(topic_id)
        if not topic:
            return None

        # Get occurrences with recording info
        result = (
            await self.supabase.client.table("topic_occurrences")
            .select("*, recordings(origin, created_at)")
            .eq("topic_id", topic_id)
            .order("created_at", desc=True)
            .execute()
        )

        occurrences = []
        recording_origins = []

        for row in result.data:
            occurrences.append(TopicOccurrence(
                id=row["id"],
                topic_id=row["topic_id"],
                recording_id=row["recording_id"],
                context_summary=row.get("context_summary"),
                start_time=row.get("start_time"),
                end_time=row.get("end_time"),
                segment_ids=row.get("segment_ids", []),
                created_at=row["created_at"],
            ))

            if row.get("recordings"):
                recording_origins.append(row["recordings"]["origin"])

        return TopicWithOccurrences(
            id=topic.id,
            user_id=topic.user_id,
            label=topic.label,
            description=topic.description,
            total_mentions=topic.total_mentions,
            importance_score=topic.importance_score,
            first_seen_at=topic.first_seen_at,
            last_seen_at=topic.last_seen_at,
            created_at=topic.created_at,
            occurrences=occurrences,
            recording_origins=list(set(recording_origins)),
        )

    async def list_topics(
        self,
        user_id: str | None = None,
        org_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        sort_by: str = "importance",  # "importance", "recency", "mentions"
    ) -> list[TopicListItem]:
        """List topics for an org (or user for backward compat) sorted by specified criteria."""
        order_column = {
            "importance": "importance_score",
            "recency": "last_seen_at",
            "mentions": "total_mentions",
        }.get(sort_by, "importance_score")

        # Get topics filtered by org_id (preferred) or user_id (backward compat)
        query = self.supabase.client.table("topics").select("*")
        if org_id:
            query = query.eq("org_id", org_id)
        elif user_id:
            query = query.eq("user_id", user_id)

        result = (
            await query
            .order(order_column, desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )

        topics = []
        for row in result.data:
            # Get most recent recording origin for this topic
            occurrence_result = (
                await self.supabase.client.table("topic_occurrences")
                .select("recordings(origin)")
                .eq("topic_id", row["id"])
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )

            recent_origin = None
            if occurrence_result.data and occurrence_result.data[0].get("recordings"):
                recent_origin = occurrence_result.data[0]["recordings"]["origin"]

            topics.append(TopicListItem(
                id=row["id"],
                label=row["label"],
                description=row["description"],
                total_mentions=row["total_mentions"],
                importance_score=row["importance_score"],
                last_seen_at=row["last_seen_at"],
                recent_recording_origin=recent_origin,
            ))

        return topics

    async def search_topics(
        self,
        user_id: str | None = None,
        org_id: str | None = None,
        query: str = "",
        limit: int = 20,
    ) -> list[TopicListItem]:
        """Search topics by text query (semantic search), filtered by org."""
        if not query:
            return []

        embedding = await self.embedding_service.generate_embedding(query)

        # Use lower threshold for search
        embedding_str = "[" + ",".join(str(x) for x in embedding) + "]"

        # Use org_id if available, otherwise fall back to user_id
        if org_id:
            result = await self.supabase.client.rpc(
                "match_topic_embeddings_by_org",
                {
                    "query_embedding": embedding_str,
                    "p_org_id": org_id,
                    "match_threshold": 0.5,
                    "match_count": limit,
                },
            ).execute()
        else:
            result = await self.supabase.client.rpc(
                "match_topic_embeddings",
                {
                    "query_embedding": embedding_str,
                    "p_user_id": user_id or "",
                    "match_threshold": 0.5,
                    "match_count": limit,
                },
            ).execute()

        return [
            TopicListItem(
                id=row["id"],
                label=row["label"],
                description=row["description"],
                total_mentions=row["total_mentions"],
                importance_score=row["importance_score"],
                last_seen_at=row.get("last_seen_at", datetime.utcnow().isoformat()),
                recent_recording_origin=None,
            )
            for row in result.data
        ]
