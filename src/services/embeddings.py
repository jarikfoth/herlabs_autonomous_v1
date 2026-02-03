"""Embedding service using OpenAI and Supabase pgvector."""

from typing import Any

from openai import AsyncOpenAI

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.database import SupabaseClient


class EmbeddingService:
    """Service for generating and storing embeddings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.openai_client = AsyncOpenAI(api_key=settings.openai_api_key)
        self.model = "text-embedding-3-small"
        self.dimensions = 1536

    async def generate_embedding(self, text: str) -> list[float]:
        """Generate an embedding for a single text."""
        response = await self.openai_client.embeddings.create(
            model=self.model,
            input=text,
        )
        return response.data[0].embedding

    async def generate_embeddings(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for multiple texts in batch."""
        if not texts:
            return []

        response = await self.openai_client.embeddings.create(
            model=self.model,
            input=texts,
        )
        return [item.embedding for item in response.data]

    async def search_similar(
        self,
        db: SupabaseClient,
        query: str,
        org_id: str | None = None,
        limit: int = 20,
        threshold: float = 0.7,
    ) -> list[dict[str, Any]]:
        """Search for similar embeddings using vector similarity."""
        effective_org_id = org_id or OrgContext.get_optional()

        query_embedding = await self.generate_embedding(query)
        results = await db.vector_search(
            query_embedding=query_embedding,
            org_id=effective_org_id,
            limit=limit,
            threshold=threshold,
        )
        return results
