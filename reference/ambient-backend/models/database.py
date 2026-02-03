"""Database models and Supabase client."""

from datetime import datetime
from typing import Any

from supabase import AsyncClient, acreate_client

from src.config import Settings
from src.context.org_context import OrgContext

# Tables that should be filtered by org_id when context is set
ORG_SCOPED_TABLES = {
    "recordings",
    "topics",
    "insights",
    "agent_tasks",
    "agent_task_runs",
    "speakers",
    "conversations",
    "news_feed_items",
    "feedback",
    "gardener_events",
}


class SupabaseClient:
    """Wrapper for Supabase async client with helper methods."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncClient | None = None

    async def connect(self) -> None:
        """Initialize the Supabase client."""
        self._client = await acreate_client(
            self.settings.supabase_url,
            self.settings.supabase_service_key,
        )

    @property
    def client(self) -> AsyncClient:
        """Get the Supabase client."""
        if self._client is None:
            raise RuntimeError("Supabase client not initialized")
        return self._client

    def _get_org_id(self) -> str | None:
        """Get the current org_id from context if set."""
        return OrgContext.get_optional()

    def _org_filter(self, query: Any, table_name: str) -> Any:
        """Apply org_id filter if context is set and table supports it.

        This is the core multi-tenant isolation mechanism. All read/update/delete
        operations should use this method to automatically scope queries to the
        current organization.

        Args:
            query: The Supabase query builder
            table_name: The table being queried

        Returns:
            The query with org_id filter applied if applicable
        """
        org_id = self._get_org_id()
        if org_id and table_name in ORG_SCOPED_TABLES:
            return query.eq("org_id", org_id)
        return query

    # Recording operations
    async def create_recording(
        self,
        user_id: str,
        origin: str,
        location: str | None = None,
        recorded_by_name: str | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new recording."""
        data = {
            "user_id": user_id,
            "origin": origin,
            "location": location,
            "status": "recording",
            "created_at": datetime.utcnow().isoformat(),
        }
        if recorded_by_name:
            data["recorded_by_name"] = recorded_by_name
        if org_id:
            data["org_id"] = org_id
        result = await self.client.table("recordings").insert(data).execute()
        return result.data[0]

    async def update_recording(
        self,
        recording_id: str,
        **updates: Any,
    ) -> dict[str, Any]:
        """Update a recording (org-scoped)."""
        query = (
            self.client.table("recordings")
            .update(updates)
            .eq("id", recording_id)
        )
        query = self._org_filter(query, "recordings")
        result = await query.execute()
        return result.data[0]

    async def get_recording(self, recording_id: str) -> dict[str, Any] | None:
        """Get a recording by ID with related data (org-scoped)."""
        query = (
            self.client.table("recordings")
            .select("*, transcript_segments(*), insights(*), agent_tasks(*)")
            .eq("id", recording_id)
        )
        query = self._org_filter(query, "recordings")
        result = await query.single().execute()
        return result.data

    async def list_recordings(
        self,
        user_id: str | None = None,
        org_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List recordings filtered by org_id (multi-tenant) or user_id."""
        query = self.client.table("recordings").select("*")
        if org_id is not None:
            query = query.eq("org_id", org_id)
        elif user_id is not None:
            query = query.eq("user_id", user_id)
        result = (
            await query
            .order("created_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )
        return result.data

    async def delete_recording(self, recording_id: str) -> None:
        """Delete a recording and related data (org-scoped)."""
        query = self.client.table("recordings").delete().eq("id", recording_id)
        query = self._org_filter(query, "recordings")
        await query.execute()

    async def delete_recording_cascade(self, recording_id: str) -> dict[str, Any] | None:
        """Delete a recording and all related rows, returning the recording before deletion (org-scoped)."""
        # Fetch recording first (need origin/location for event summary)
        query = (
            self.client.table("recordings")
            .select("*")
            .eq("id", recording_id)
        )
        query = self._org_filter(query, "recordings")
        result = await query.single().execute()
        recording = result.data
        if not recording:
            return None

        # Delete child rows in order (these don't have org_id, but are linked via recording_id)
        await self.client.table("decision_follow_ups").delete().eq(
            "recording_id", recording_id
        ).execute()
        await self.client.table("topic_occurrences").delete().eq(
            "recording_id", recording_id
        ).execute()
        await self.client.table("insights").delete().eq(
            "recording_id", recording_id
        ).execute()
        await self.client.table("agent_tasks").delete().eq(
            "recording_id", recording_id
        ).execute()
        await self.client.table("transcript_segments").delete().eq(
            "recording_id", recording_id
        ).execute()

        # Delete the recording itself (org-scoped)
        delete_query = self.client.table("recordings").delete().eq("id", recording_id)
        delete_query = self._org_filter(delete_query, "recordings")
        await delete_query.execute()

        return recording

    async def insert_gardener_event(
        self,
        event_type: str,
        summary: str,
        recording_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert a gardener event row."""
        data: dict[str, Any] = {
            "event_type": event_type,
            "summary": summary,
            "metadata": metadata or {},
        }
        if recording_id:
            data["recording_id"] = recording_id
            # If org_id not provided, get it from the recording
            if not org_id:
                recording = await self.get_recording(recording_id)
                if recording and recording.get("org_id"):
                    org_id = recording["org_id"]

        if org_id:
            data["org_id"] = org_id

        result = await self.client.table("gardener_events").insert(data).execute()
        return result.data[0]

    async def get_pending_gardener_events(self, org_id: str | None = None) -> list[dict[str, Any]]:
        """Get unprocessed gardener events (org-scoped)."""
        # Use provided org_id or get from context
        effective_org_id = org_id or self._get_org_id()
        query = (
            self.client.table("gardener_events")
            .select("id, event_type, summary, created_at")
            .eq("processed", False)
        )
        if effective_org_id:
            query = query.eq("org_id", effective_org_id)
        result = await query.order("created_at", desc=True).execute()
        return result.data

    async def mark_gardener_events_processed(self, event_ids: list[str]) -> None:
        """Mark gardener events as processed."""
        if not event_ids:
            return
        await (
            self.client.table("gardener_events")
            .update({"processed": True})
            .in_("id", event_ids)
            .execute()
        )

    # Transcript segment operations
    async def create_transcript_segment(
        self,
        recording_id: str,
        speaker_id: str | None,
        text: str,
        start_time: float,
        end_time: float,
    ) -> dict[str, Any]:
        """Create a transcript segment."""
        data = {
            "recording_id": recording_id,
            "speaker_id": speaker_id,
            "text": text,
            "start_time": start_time,
            "end_time": end_time,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("transcript_segments").insert(data).execute()
        return result.data[0]

    async def get_transcript_segments(
        self,
        recording_id: str,
    ) -> list[dict[str, Any]]:
        """Get all transcript segments for a recording.

        Org isolation is enforced by first verifying the recording belongs
        to the current org, then fetching segments.
        """
        # Verify recording belongs to current org (segments don't have org_id directly)
        recording = await self.get_recording(recording_id)
        if not recording:
            return []
        result = (
            await self.client.table("transcript_segments")
            .select("*")
            .eq("recording_id", recording_id)
            .order("start_time")
            .execute()
        )
        return result.data

    # Speaker operations
    async def get_or_create_speaker(
        self,
        user_id: str,
        name: str,
        role: str | None = None,
    ) -> dict[str, Any]:
        """Get or create a speaker."""
        # Try to find existing speaker
        result = (
            await self.client.table("speakers")
            .select("*")
            .eq("user_id", user_id)
            .eq("name", name)
            .execute()
        )
        if result.data:
            return result.data[0]

        # Create new speaker
        data = {
            "user_id": user_id,
            "name": name,
            "role": role,
        }
        result = await self.client.table("speakers").insert(data).execute()
        return result.data[0]

    # Insight operations
    async def create_insight(
        self,
        recording_id: str,
        insight_type: str,
        title: str,
        summary: str,
        confidence: str,
        transcript_segment_ids: list[str],
        timestamp: str,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create an insight."""
        data: dict[str, Any] = {
            "recording_id": recording_id,
            "type": insight_type,
            "title": title,
            "summary": summary,
            "confidence": confidence,
            "transcript_segment_ids": transcript_segment_ids,
            "timestamp": timestamp,
        }
        # If org_id not provided, get it from the recording
        if org_id:
            data["org_id"] = org_id
        else:
            recording = await self.get_recording(recording_id)
            if recording and recording.get("org_id"):
                data["org_id"] = recording["org_id"]

        result = await self.client.table("insights").insert(data).execute()
        return result.data[0]

    # Agent task operations
    async def create_agent_task(
        self,
        recording_id: str | None,
        title: str,
        description: str,
        suggested_prompt: str,
        transcript_segment_ids: list[str],
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create an agent task."""
        data: dict[str, Any] = {
            "title": title,
            "description": description,
            "suggested_prompt": suggested_prompt,
            "transcript_segment_ids": transcript_segment_ids,
            "status": "pending",
        }
        if recording_id is not None:
            data["recording_id"] = recording_id
            # If org_id not provided, get it from the recording
            if not org_id:
                recording = await self.get_recording(recording_id)
                if recording and recording.get("org_id"):
                    org_id = recording["org_id"]

        if org_id:
            data["org_id"] = org_id

        result = await self.client.table("agent_tasks").insert(data).execute()
        return result.data[0]

    async def get_agent_task(self, task_id: str) -> dict[str, Any] | None:
        """Get an agent task by ID (org-scoped)."""
        query = (
            self.client.table("agent_tasks")
            .select("*")
            .eq("id", task_id)
        )
        query = self._org_filter(query, "agent_tasks")
        result = await query.single().execute()
        return result.data

    async def update_agent_task(
        self,
        task_id: str,
        **updates: Any,
    ) -> dict[str, Any]:
        """Update an agent task (org-scoped)."""
        query = (
            self.client.table("agent_tasks")
            .update(updates)
            .eq("id", task_id)
        )
        query = self._org_filter(query, "agent_tasks")
        result = await query.execute()
        return result.data[0]

    async def list_agent_tasks(
        self,
        recording_id: str | None = None,
        status: str | None = None,
        min_agentability: float | None = None,
    ) -> list[dict[str, Any]]:
        """List agent tasks with optional filters (org-scoped)."""
        query = self.client.table("agent_tasks").select("*")
        query = self._org_filter(query, "agent_tasks")
        if recording_id:
            query = query.eq("recording_id", recording_id)
        if status:
            query = query.eq("status", status)
        if min_agentability is not None:
            query = query.gte("agentability_score", min_agentability)
        result = await query.order("created_at", desc=True).execute()
        return result.data

    # Agent task run operations
    async def create_agent_task_run(
        self,
        task_id: str,
        agentability_score: float,
        agentability_category: str,
        tool_plan: list[str] | None = None,
        blockers: list[str] | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Create an agent task run."""
        data: dict[str, Any] = {
            "task_id": task_id,
            "agentability_score": agentability_score,
            "agentability_category": agentability_category,
            "tool_plan": tool_plan or [],
            "blockers": blockers or [],
            "approval_status": "pending",
            "status": "pending",
        }
        # If org_id not provided, get it from the task
        if not org_id:
            task = await self.get_agent_task(task_id)
            if task and task.get("org_id"):
                org_id = task["org_id"]

        if org_id:
            data["org_id"] = org_id

        result = await self.client.table("agent_task_runs").insert(data).execute()
        return result.data[0]

    async def get_agent_task_run(self, run_id: str) -> dict[str, Any] | None:
        """Get an agent task run by ID (org-scoped)."""
        query = (
            self.client.table("agent_task_runs")
            .select("*")
            .eq("id", run_id)
        )
        query = self._org_filter(query, "agent_task_runs")
        result = await query.single().execute()
        return result.data

    async def update_agent_task_run(
        self,
        run_id: str,
        **updates: Any,
    ) -> dict[str, Any]:
        """Update an agent task run (org-scoped)."""
        query = (
            self.client.table("agent_task_runs")
            .update(updates)
            .eq("id", run_id)
        )
        query = self._org_filter(query, "agent_task_runs")
        result = await query.execute()
        return result.data[0]

    async def list_agent_task_runs(
        self,
        task_id: str | None = None,
        status: str | None = None,
        approval_status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List agent task runs with optional filters (org-scoped)."""
        query = self.client.table("agent_task_runs").select("*")
        query = self._org_filter(query, "agent_task_runs")
        if task_id:
            query = query.eq("task_id", task_id)
        if status:
            query = query.eq("status", status)
        if approval_status:
            query = query.eq("approval_status", approval_status)
        result = await query.order("created_at", desc=True).execute()
        return result.data

    # Embedding operations
    async def store_embedding(
        self,
        segment_id: str,
        embedding: list[float],
        chunk_text: str,
        topic_label: str | None = None,
    ) -> dict[str, Any]:
        """Store an embedding."""
        data = {
            "segment_id": segment_id,
            "embedding": embedding,
            "chunk_text": chunk_text,
            "topic_label": topic_label,
        }
        result = await self.client.table("embeddings").insert(data).execute()
        return result.data[0]

    async def count_embeddings(self) -> int:
        """Count total embeddings in the database."""
        result = await self.client.table("embeddings").select("id", count="exact").execute()
        return result.count or 0

    async def vector_search(
        self,
        query_embedding: list[float],
        limit: int = 20,
        threshold: float = 0.7,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search for similar embeddings using pgvector (org-scoped).

        Note: The RPC function match_embeddings_by_org must be created in Supabase
        to support org filtering. Falls back to match_embeddings if no org context.
        """
        # Use provided org_id or get from context
        effective_org_id = org_id or self._get_org_id()

        # Debug: Check how many embeddings exist
        count = await self.count_embeddings()
        print(f"[VectorSearch] Total embeddings in DB: {count}", flush=True)

        # Convert embedding list to string format for pgvector RPC
        embedding_str = "[" + ",".join(str(x) for x in query_embedding) + "]"
        print(f"[VectorSearch] Embedding string length: {len(embedding_str)}", flush=True)

        # Use org-scoped RPC if org_id is available
        if effective_org_id:
            print(f"[VectorSearch] Using org-scoped search for org: {effective_org_id}", flush=True)
            try:
                result = await self.client.rpc(
                    "match_embeddings_by_org",
                    {
                        "query_embedding": embedding_str,
                        "p_org_id": effective_org_id,
                        "match_threshold": threshold,
                        "match_count": limit,
                    },
                ).execute()
                print(f"[VectorSearch] RPC result count: {len(result.data)}", flush=True)
                return result.data
            except Exception as e:
                # Fall back to non-org-scoped search if RPC doesn't exist
                print(f"[VectorSearch] Org-scoped RPC failed, falling back: {e}", flush=True)

        # Fallback: non-org-scoped search
        result = await self.client.rpc(
            "match_embeddings",
            {
                "query_embedding": embedding_str,
                "match_threshold": threshold,
                "match_count": limit,
            },
        ).execute()
        print(f"[VectorSearch] RPC result count: {len(result.data)}", flush=True)
        return result.data

    # Chat/conversation operations
    async def create_conversation(self, user_id: str, org_id: str | None = None) -> dict[str, Any]:
        """Create a new conversation (org-scoped)."""
        # Use provided org_id or get from context
        effective_org_id = org_id or self._get_org_id()
        data: dict[str, Any] = {
            "user_id": user_id,
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat(),
        }
        if effective_org_id:
            data["org_id"] = effective_org_id
        result = await self.client.table("conversations").insert(data).execute()
        return result.data[0]

    async def add_chat_message(
        self,
        conversation_id: str,
        message_type: str,
        content: str,
        sources: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Add a message to a conversation."""
        data = {
            "conversation_id": conversation_id,
            "type": message_type,
            "content": content,
            "sources": sources,
            "timestamp": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("chat_messages").insert(data).execute()

        # Update conversation timestamp
        await self.client.table("conversations").update(
            {"updated_at": datetime.utcnow().isoformat()}
        ).eq("id", conversation_id).execute()

        return result.data[0]

    async def get_conversation_messages(
        self,
        conversation_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Get messages for a conversation.

        Org isolation is enforced by verifying the conversation belongs
        to the current org first.
        """
        # Verify conversation exists and belongs to current org
        conv_query = (
            self.client.table("conversations")
            .select("id")
            .eq("id", conversation_id)
        )
        conv_query = self._org_filter(conv_query, "conversations")
        conv_result = await conv_query.execute()
        if not conv_result.data:
            return []

        result = (
            await self.client.table("chat_messages")
            .select("*")
            .eq("conversation_id", conversation_id)
            .order("timestamp")
            .limit(limit)
            .execute()
        )
        return result.data

    async def list_conversations(
        self,
        user_id: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List conversations for a user (org-scoped)."""
        query = (
            self.client.table("conversations")
            .select("*")
            .eq("user_id", user_id)
        )
        query = self._org_filter(query, "conversations")
        result = (
            await query
            .order("updated_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data
