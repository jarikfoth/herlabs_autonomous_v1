"""Database models and Supabase client for Autonomous Codebase Engine."""

from datetime import datetime
from typing import Any
from uuid import UUID

from supabase import AsyncClient, acreate_client

from src.config import Settings
from src.context.org_context import OrgContext

# Tables that should be filtered by org_id when context is set
ORG_SCOPED_TABLES = {
    "projects",
    "chunks",
    "suggestions",
    "executions",
    "decisions",
    "embeddings",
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
            self.settings.supabase_service_role_key,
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
        """Apply org_id filter if context is set and table supports it."""
        org_id = self._get_org_id()
        if org_id and table_name in ORG_SCOPED_TABLES:
            return query.eq("org_id", org_id)
        return query

    # Organization operations
    async def create_org(self, name: str) -> dict[str, Any]:
        """Create a new organization."""
        data = {
            "name": name,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("orgs").insert(data).execute()
        return result.data[0]

    async def get_org(self, org_id: str) -> dict[str, Any] | None:
        """Get an organization by ID."""
        result = await self.client.table("orgs").select("*").eq("id", org_id).single().execute()
        return result.data

    async def list_orgs(self) -> list[dict[str, Any]]:
        """List all organizations."""
        result = await self.client.table("orgs").select("*").order("created_at", desc=True).execute()
        return result.data

    # Project operations
    async def create_project(
        self,
        org_id: str,
        name: str,
        path: str,
        repo_url: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Create a new project."""
        data = {
            "org_id": org_id,
            "name": name,
            "path": path,
            "repo_url": repo_url,
            "description": description,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("projects").insert(data).execute()
        return result.data[0]

    async def get_project(self, project_id: str) -> dict[str, Any] | None:
        """Get a project by ID (org-scoped)."""
        query = self.client.table("projects").select("*").eq("id", project_id)
        query = self._org_filter(query, "projects")
        result = await query.single().execute()
        return result.data

    async def list_projects(self, org_id: str | None = None) -> list[dict[str, Any]]:
        """List projects (org-scoped)."""
        query = self.client.table("projects").select("*")
        if org_id:
            query = query.eq("org_id", org_id)
        else:
            query = self._org_filter(query, "projects")
        result = await query.order("created_at", desc=True).execute()
        return result.data

    async def update_project(self, project_id: str, **updates: Any) -> dict[str, Any]:
        """Update a project (org-scoped)."""
        query = self.client.table("projects").update(updates).eq("id", project_id)
        query = self._org_filter(query, "projects")
        result = await query.execute()
        return result.data[0]

    async def delete_project(self, project_id: str) -> None:
        """Delete a project (org-scoped)."""
        query = self.client.table("projects").delete().eq("id", project_id)
        query = self._org_filter(query, "projects")
        await query.execute()

    # Chunk operations
    async def create_chunk(
        self,
        org_id: str,
        device_id: str,
        timestamp: datetime,
        text: str,
    ) -> dict[str, Any]:
        """Create a new transcript chunk."""
        data = {
            "org_id": org_id,
            "device_id": device_id,
            "timestamp": timestamp.isoformat(),
            "text": text,
            "processed": False,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("chunks").insert(data).execute()
        return result.data[0]

    async def create_chunks_batch(
        self,
        org_id: str,
        chunks: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Create multiple transcript chunks at once."""
        data = [
            {
                "org_id": org_id,
                "device_id": str(chunk["device_id"]),
                "timestamp": chunk["timestamp"].isoformat() if isinstance(chunk["timestamp"], datetime) else chunk["timestamp"],
                "text": chunk["text"],
                "processed": False,
                "created_at": datetime.utcnow().isoformat(),
            }
            for chunk in chunks
        ]
        result = await self.client.table("chunks").insert(data).execute()
        return result.data

    async def get_unprocessed_chunks(
        self,
        org_id: str,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Get unprocessed chunks for an organization."""
        result = (
            await self.client.table("chunks")
            .select("*")
            .eq("org_id", org_id)
            .eq("processed", False)
            .order("timestamp")
            .limit(limit)
            .execute()
        )
        return result.data

    async def mark_chunks_processed(self, chunk_ids: list[str]) -> None:
        """Mark chunks as processed."""
        if not chunk_ids:
            return
        await (
            self.client.table("chunks")
            .update({"processed": True})
            .in_("id", chunk_ids)
            .execute()
        )

    async def count_pending_chunks(self, org_id: str) -> int:
        """Count pending chunks for an organization."""
        result = (
            await self.client.table("chunks")
            .select("id", count="exact")
            .eq("org_id", org_id)
            .eq("processed", False)
            .execute()
        )
        return result.count or 0

    # Suggestion operations
    async def create_suggestion(
        self,
        org_id: str,
        project_id: str,
        title: str,
        summary: str,
        plan: str,
        meeting_context: str | None = None,
        org_context: str | None = None,
        change_type: str = "feature",
    ) -> dict[str, Any]:
        """Create a new suggestion."""
        now = datetime.utcnow().isoformat()
        data = {
            "org_id": org_id,
            "project_id": project_id,
            "title": title,
            "summary": summary,
            "plan": plan,
            "meeting_context": meeting_context,
            "org_context": org_context,
            "change_type": change_type,
            "status": "pending",
            "created_at": now,
            "updated_at": now,
        }
        result = await self.client.table("suggestions").insert(data).execute()
        return result.data[0]

    async def get_suggestion(self, suggestion_id: str) -> dict[str, Any] | None:
        """Get a suggestion by ID (org-scoped)."""
        query = self.client.table("suggestions").select("*").eq("id", suggestion_id)
        query = self._org_filter(query, "suggestions")
        result = await query.single().execute()
        return result.data

    async def get_suggestion_with_project(self, suggestion_id: str) -> dict[str, Any] | None:
        """Get a suggestion with its project (org-scoped)."""
        query = (
            self.client.table("suggestions")
            .select("*, projects(*)")
            .eq("id", suggestion_id)
        )
        query = self._org_filter(query, "suggestions")
        result = await query.single().execute()
        return result.data

    async def list_suggestions(
        self,
        org_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List suggestions with optional filters (org-scoped)."""
        query = self.client.table("suggestions").select("*")
        if org_id:
            query = query.eq("org_id", org_id)
        else:
            query = self._org_filter(query, "suggestions")
        if project_id:
            query = query.eq("project_id", project_id)
        if status:
            query = query.eq("status", status)
        result = await query.order("created_at", desc=True).execute()
        return result.data

    async def update_suggestion(
        self,
        suggestion_id: str,
        **updates: Any,
    ) -> dict[str, Any]:
        """Update a suggestion (org-scoped)."""
        updates["updated_at"] = datetime.utcnow().isoformat()
        query = self.client.table("suggestions").update(updates).eq("id", suggestion_id)
        query = self._org_filter(query, "suggestions")
        result = await query.execute()
        return result.data[0]

    async def delete_suggestion(self, suggestion_id: str) -> None:
        """Delete a suggestion (org-scoped)."""
        query = self.client.table("suggestions").delete().eq("id", suggestion_id)
        query = self._org_filter(query, "suggestions")
        await query.execute()

    # Execution operations
    async def create_execution(
        self,
        suggestion_id: str,
    ) -> dict[str, Any]:
        """Create a new execution for a suggestion."""
        data = {
            "suggestion_id": suggestion_id,
            "status": "pending",
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("executions").insert(data).execute()
        return result.data[0]

    async def get_execution(self, execution_id: str) -> dict[str, Any] | None:
        """Get an execution by ID."""
        result = (
            await self.client.table("executions")
            .select("*")
            .eq("id", execution_id)
            .single()
            .execute()
        )
        return result.data

    async def get_execution_by_suggestion(self, suggestion_id: str) -> dict[str, Any] | None:
        """Get the latest execution for a suggestion."""
        result = (
            await self.client.table("executions")
            .select("*")
            .eq("suggestion_id", suggestion_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    async def update_execution(
        self,
        execution_id: str,
        **updates: Any,
    ) -> dict[str, Any]:
        """Update an execution."""
        result = (
            await self.client.table("executions")
            .update(updates)
            .eq("id", execution_id)
            .execute()
        )
        return result.data[0]

    async def list_executions(
        self,
        suggestion_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List executions with optional filters."""
        query = self.client.table("executions").select("*")
        if suggestion_id:
            query = query.eq("suggestion_id", suggestion_id)
        if status:
            query = query.eq("status", status)
        result = await query.order("created_at", desc=True).execute()
        return result.data

    # Decision operations (Org Brain)
    async def create_decision(
        self,
        org_id: str,
        title: str,
        summary: str,
        context: str | None = None,
        confidence: str = "medium",
        meeting_context: str | None = None,
    ) -> dict[str, Any]:
        """Create a new decision."""
        data = {
            "org_id": org_id,
            "title": title,
            "summary": summary,
            "context": context,
            "confidence": confidence,
            "meeting_context": meeting_context,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("decisions").insert(data).execute()
        return result.data[0]

    async def list_decisions(
        self,
        org_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List decisions (org-scoped)."""
        query = self.client.table("decisions").select("*")
        if org_id:
            query = query.eq("org_id", org_id)
        else:
            query = self._org_filter(query, "decisions")
        result = await query.order("created_at", desc=True).limit(limit).execute()
        return result.data

    # Embedding operations
    async def store_embedding(
        self,
        org_id: str,
        source_type: str,
        source_id: str,
        content: str,
        embedding: list[float],
    ) -> dict[str, Any]:
        """Store an embedding."""
        data = {
            "org_id": org_id,
            "source_type": source_type,
            "source_id": source_id,
            "content": content,
            "embedding": embedding,
            "created_at": datetime.utcnow().isoformat(),
        }
        result = await self.client.table("embeddings").insert(data).execute()
        return result.data[0]

    async def vector_search(
        self,
        query_embedding: list[float],
        org_id: str | None = None,
        limit: int = 20,
        threshold: float = 0.7,
    ) -> list[dict[str, Any]]:
        """Search for similar embeddings using pgvector (org-scoped)."""
        effective_org_id = org_id or self._get_org_id()
        embedding_str = "[" + ",".join(str(x) for x in query_embedding) + "]"

        if effective_org_id:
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
                return result.data
            except Exception:
                pass

        result = await self.client.rpc(
            "match_embeddings",
            {
                "query_embedding": embedding_str,
                "match_threshold": threshold,
                "match_count": limit,
            },
        ).execute()
        return result.data
