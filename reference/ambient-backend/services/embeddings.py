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
        self.supabase = SupabaseClient(settings)
        self.model = "text-embedding-3-small"
        self.dimensions = 1536

    async def connect(self) -> None:
        """Initialize Supabase connection."""
        await self.supabase.connect()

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

    async def store_embedding(
        self,
        segment_id: str,
        text: str,
        topic_label: str | None = None,
    ) -> dict[str, Any]:
        """Generate and store an embedding for a text segment."""
        embedding = await self.generate_embedding(text)
        return await self.supabase.store_embedding(
            segment_id=segment_id,
            embedding=embedding,
            chunk_text=text,
            topic_label=topic_label,
        )

    async def store_embeddings_batch(
        self,
        segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Generate and store embeddings for multiple segments.

        Args:
            segments: List of dicts with keys: segment_id, text, topic_label (optional)
        """
        if not segments:
            return []

        # Generate embeddings in batch
        texts = [s["text"] for s in segments]
        embeddings = await self.generate_embeddings(texts)

        # Store each embedding
        results = []
        for segment, embedding in zip(segments, embeddings):
            result = await self.supabase.store_embedding(
                segment_id=segment["segment_id"],
                embedding=embedding,
                chunk_text=segment["text"],
                topic_label=segment.get("topic_label"),
            )
            results.append(result)

        return results

    async def search_similar(
        self,
        query: str,
        limit: int = 20,
        threshold: float = 0.7,
        org_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search for similar embeddings using vector similarity (org-scoped)."""
        # Use provided org_id or get from context
        effective_org_id = org_id or OrgContext.get_optional()

        print(f"[VectorSearch] Generating embedding for query: {query[:50]}...", flush=True)
        query_embedding = await self.generate_embedding(query)
        print(f"[VectorSearch] Embedding generated, length: {len(query_embedding)}", flush=True)
        print(f"[VectorSearch] Calling Supabase RPC with threshold={threshold}, limit={limit}, org={effective_org_id}", flush=True)
        try:
            results = await self.supabase.vector_search(
                query_embedding=query_embedding,
                limit=limit,
                threshold=threshold,
                org_id=effective_org_id,
            )
            print(f"[VectorSearch] RPC returned {len(results)} results", flush=True)
            return results
        except Exception as e:
            print(f"[VectorSearch] ERROR: {e}", flush=True)
            raise

    async def search_similar_with_embedding(
        self,
        query_embedding: list[float],
        limit: int = 20,
        threshold: float = 0.7,
    ) -> list[dict[str, Any]]:
        """Search for similar embeddings using a pre-computed embedding."""
        return await self.supabase.vector_search(
            query_embedding=query_embedding,
            limit=limit,
            threshold=threshold,
        )


class TopicChunker:
    """Utility for chunking transcript segments by topic."""

    @staticmethod
    def chunk_by_topics(
        segments: list[dict[str, Any]],
        topic_boundaries: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Chunk segments based on topic boundaries.

        Args:
            segments: List of transcript segments with id, text, start_time
            topic_boundaries: List of {start_segment_id, end_segment_id, label}

        Returns:
            List of chunks with combined text and topic label
        """
        if not topic_boundaries:
            # No topics defined, treat entire transcript as one chunk
            combined_text = " ".join(s["text"] for s in segments)
            return [{
                "segment_id": segments[0]["id"] if segments else "unknown",
                "text": combined_text,
                "topic_label": None,
                "segment_ids": [s["id"] for s in segments],
            }]

        # Create segment ID to index mapping
        segment_map = {s["id"]: i for i, s in enumerate(segments)}
        chunks = []

        for boundary in topic_boundaries:
            start_idx = segment_map.get(boundary["start_segment_id"], 0)
            end_idx = segment_map.get(boundary["end_segment_id"], len(segments) - 1)

            # Get segments in this topic range
            topic_segments = segments[start_idx:end_idx + 1]

            if topic_segments:
                combined_text = " ".join(s["text"] for s in topic_segments)
                chunks.append({
                    "segment_id": topic_segments[0]["id"],
                    "text": combined_text,
                    "topic_label": boundary["label"],
                    "segment_ids": [s["id"] for s in topic_segments],
                })

        return chunks
