"""Unified Engine Service - Processes all chunks from all devices.

This replaces the per-recording extraction model with a single Engine that:
1. Aggregates unprocessed chunks from all devices
2. Detects conversations via similarity grouping
3. Deduplicates overlapping content
4. Runs extraction (reusing existing prompts)
5. Writes to brain without recording_id
6. Triggers Gardener synthesis
"""

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from anthropic import AsyncAnthropic

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.chunk import Chunk, Conversation, EngineStatus
from src.models.database import SupabaseClient
from src.services.embeddings import EmbeddingService
from src.services.knowledge_graph import KnowledgeGraphService

# Similarity threshold for grouping chunks into conversations
SIMILARITY_THRESHOLD = 0.85

# Time window for chunk proximity (chunks within this window may be same conversation)
TIME_PROXIMITY_MINUTES = 5

# Default processing window
DEFAULT_WINDOW_MINUTES = 5

DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class Engine:
    """Unified Engine that processes all chunks for an organization.

    Replaces per-recording extraction with unified processing:
    - Multiple devices recording same conversation = ONE brain entry
    - No race conditions from parallel extractions
    - Deduplication at ingestion, not retrieval
    """

    def __init__(
        self,
        settings: Settings,
        knowledge_graph: KnowledgeGraphService,
        embedding_service: EmbeddingService,
    ) -> None:
        self.settings = settings
        self.knowledge_graph = knowledge_graph
        self.embedding_service = embedding_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-3-5-haiku-20241022"
        self.supabase: SupabaseClient | None = None

        # Per-org tracking
        self._last_run: dict[str, datetime] = {}
        self._last_run_chunks: dict[str, int] = {}
        self._is_running: dict[str, bool] = {}

        # Services injected after init
        self.extraction_service: Any = None
        self.gardener_service: Any = None

    def set_extraction_service(self, service: Any) -> None:
        """Set extraction service after initialization (avoids circular imports)."""
        self.extraction_service = service

    def set_gardener_service(self, service: Any) -> None:
        """Set gardener service after initialization (avoids circular imports)."""
        self.gardener_service = service

    async def connect(self) -> None:
        """Initialize database connections."""
        self.supabase = SupabaseClient(self.settings)
        await self.supabase.connect()

    def _get_org_id(self) -> str:
        """Get current org_id from context or fall back to default."""
        return OrgContext.get_optional() or DEFAULT_ORG_ID

    async def process_window(
        self,
        org_id: str | None = None,
        window_minutes: int = DEFAULT_WINDOW_MINUTES,
    ) -> dict[str, Any]:
        """Main entry point: process unprocessed chunks for an organization.

        Steps:
        1. Fetch unprocessed chunks within time window
        2. Detect conversations (similarity grouping)
        3. For each conversation: merge chunks, extract, write to brain
        4. Mark chunks as processed
        5. Trigger Gardener synthesis

        Returns:
            Processing result with stats
        """
        effective_org_id = org_id or self._get_org_id()

        # Check if already running
        if self._is_running.get(effective_org_id, False):
            print(f"[Engine] Already running for org {effective_org_id}, skipping", flush=True)
            return {"status": "already_running", "org_id": effective_org_id}

        self._is_running[effective_org_id] = True
        start_time = datetime.now(timezone.utc)

        try:
            print(f"[Engine] Processing window for org {effective_org_id}", flush=True)

            # Step 1: Fetch unprocessed chunks
            chunks = await self._fetch_unprocessed_chunks(effective_org_id, window_minutes)

            if not chunks:
                print(f"[Engine] No chunks to process for org {effective_org_id}", flush=True)
                return {
                    "status": "no_chunks",
                    "org_id": effective_org_id,
                    "chunks_processed": 0,
                }

            print(f"[Engine] Found {len(chunks)} unprocessed chunks", flush=True)

            # Step 2: Detect conversations
            conversations = await self.detect_conversations(chunks)
            print(f"[Engine] Detected {len(conversations)} conversations", flush=True)

            # Step 3: Process each conversation
            results = []
            for i, convo in enumerate(conversations):
                print(f"[Engine] Processing conversation {i+1}/{len(conversations)} "
                      f"({len(convo.chunks)} chunks, {len(convo.device_ids)} devices)", flush=True)

                # Merge chunks into single text
                merged_text = self.merge_chunks(convo)

                # Extract using existing extraction prompts
                extraction_result = await self._extract_from_text(
                    text=merged_text,
                    source_metadata={
                        "device_ids": [str(d) for d in convo.device_ids],
                        "time_range": (convo.start_time.isoformat(), convo.end_time.isoformat()),
                        "source_type": "ambient_capture",
                    },
                )

                # Write to brain (no recording_id)
                await self._sync_to_brain(effective_org_id, extraction_result, convo)

                results.append({
                    "chunks": len(convo.chunks),
                    "devices": len(convo.device_ids),
                    "topics": len(extraction_result.get("topics", [])),
                    "decisions": len(extraction_result.get("decisions", [])),
                })

            # Step 4: Mark chunks as processed
            chunk_ids = [str(c.id) for c in chunks]
            await self._mark_chunks_processed(chunk_ids)

            # Step 5: Trigger Gardener
            if self.gardener_service:
                await self.gardener_service.on_engine_cycle_complete(effective_org_id)

            # Update tracking
            self._last_run[effective_org_id] = datetime.now(timezone.utc)
            self._last_run_chunks[effective_org_id] = len(chunks)

            duration_ms = int((datetime.now(timezone.utc) - start_time).total_seconds() * 1000)

            return {
                "status": "success",
                "org_id": effective_org_id,
                "chunks_processed": len(chunks),
                "conversations_detected": len(conversations),
                "results": results,
                "duration_ms": duration_ms,
            }

        except Exception as e:
            print(f"[Engine] ERROR processing window: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return {
                "status": "error",
                "org_id": effective_org_id,
                "error": str(e),
            }

        finally:
            self._is_running[effective_org_id] = False

    async def _fetch_unprocessed_chunks(
        self,
        org_id: str,
        window_minutes: int,
    ) -> list[Chunk]:
        """Fetch unprocessed chunks for an organization."""
        if not self.supabase:
            raise RuntimeError("Engine not connected")

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)

        result = await self.supabase.client.table("chunks") \
            .select("*") \
            .eq("org_id", org_id) \
            .eq("processed", False) \
            .gte("timestamp", cutoff.isoformat()) \
            .order("timestamp") \
            .execute()

        return [
            Chunk(
                id=UUID(row["id"]),
                org_id=UUID(row["org_id"]),
                device_id=UUID(row["device_id"]),
                timestamp=datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")),
                text=row["text"],
                processed=row["processed"],
                created_at=datetime.fromisoformat(row["created_at"].replace("Z", "+00:00")),
            )
            for row in result.data
        ]

    async def detect_conversations(self, chunks: list[Chunk]) -> list[Conversation]:
        """Group chunks that belong to the same conversation.

        Strategy:
        - Chunks from SAME device within time window = same conversation (sequential audio)
        - Chunks from DIFFERENT devices with high similarity = same conversation (cross-device dedup)
        """
        if not chunks:
            return []

        # Sort by timestamp
        sorted_chunks = sorted(chunks, key=lambda c: c.timestamp)

        # Group by device first, then merge cross-device conversations
        device_groups: dict[UUID, list[Chunk]] = {}
        for chunk in sorted_chunks:
            if chunk.device_id not in device_groups:
                device_groups[chunk.device_id] = []
            device_groups[chunk.device_id].append(chunk)

        # Create conversations from each device's chunks (time-based grouping)
        conversations: list[Conversation] = []

        for device_id, device_chunks in device_groups.items():
            # Group chunks by time proximity
            current_group: list[Chunk] = []

            for chunk in device_chunks:
                if not current_group:
                    current_group = [chunk]
                else:
                    # Check time gap from last chunk
                    time_diff = (chunk.timestamp - current_group[-1].timestamp).total_seconds()
                    if time_diff <= TIME_PROXIMITY_MINUTES * 60:
                        # Same conversation - add to group
                        current_group.append(chunk)
                    else:
                        # New conversation - save current and start new
                        conversations.append(Conversation(
                            chunks=current_group,
                            device_ids={device_id},
                            start_time=current_group[0].timestamp,
                            end_time=current_group[-1].timestamp,
                        ))
                        current_group = [chunk]

            # Don't forget last group
            if current_group:
                conversations.append(Conversation(
                    chunks=current_group,
                    device_ids={device_id},
                    start_time=current_group[0].timestamp,
                    end_time=current_group[-1].timestamp,
                ))

        # TODO: Merge cross-device conversations with high similarity
        # For now, we handle single-device recordings correctly

        print(f"[Engine] Grouped {len(sorted_chunks)} chunks into {len(conversations)} conversations", flush=True)
        return conversations

    def _text_similarity(self, text1: str, text2: str) -> float:
        """Calculate text similarity using sequence matching.

        For MVP, using simple sequence matching.
        Future: Use embedding similarity for better accuracy.
        """
        from difflib import SequenceMatcher
        return SequenceMatcher(None, text1.lower(), text2.lower()).ratio()

    def merge_chunks(self, conversation: Conversation) -> str:
        """Merge overlapping chunks into single coherent text.

        For chunks from different devices recording the same conversation,
        we take the longest/most complete version and deduplicate overlaps.
        """
        if len(conversation.chunks) == 1:
            return conversation.chunks[0].text

        # Sort by timestamp
        sorted_chunks = sorted(conversation.chunks, key=lambda c: c.timestamp)

        # Simple merge: concatenate with deduplication of similar consecutive text
        merged_parts: list[str] = []
        last_text = ""

        for chunk in sorted_chunks:
            # Check if this chunk overlaps significantly with last
            if last_text:
                similarity = self._text_similarity(chunk.text, last_text)
                if similarity >= SIMILARITY_THRESHOLD:
                    # Skip duplicate
                    continue

                # Check for partial overlap at boundaries
                overlap = self._find_overlap(last_text, chunk.text)
                if overlap:
                    # Append only the non-overlapping part
                    merged_parts.append(chunk.text[len(overlap):])
                else:
                    merged_parts.append(chunk.text)
            else:
                merged_parts.append(chunk.text)

            last_text = chunk.text

        return " ".join(merged_parts)

    def _find_overlap(self, text1: str, text2: str, min_overlap: int = 20) -> str | None:
        """Find overlapping text at the boundary of two strings."""
        # Check if end of text1 matches start of text2
        max_overlap = min(len(text1), len(text2), 100)

        for i in range(max_overlap, min_overlap - 1, -1):
            if text1[-i:].lower() == text2[:i].lower():
                return text2[:i]

        return None

    async def _extract_from_text(
        self,
        text: str,
        source_metadata: dict[str, Any],
    ) -> dict[str, Any]:
        """Run extraction on merged text.

        Reuses existing extraction prompts from ExtractionService.
        """
        print(f"[Engine] Extracting from text ({len(text)} chars): {text[:200]}...", flush=True)

        if self.extraction_service:
            try:
                # Use existing extraction LLM call
                result = await self.extraction_service._call_extraction_llm(text)
                print(f"[Engine] Extraction result: {len(result.get('topics', []))} topics, "
                      f"{len(result.get('decisions', []))} decisions, "
                      f"{len(result.get('insights', []))} insights", flush=True)
                return result
            except Exception as e:
                print(f"[Engine] Extraction ERROR: {e}", flush=True)
                import traceback
                traceback.print_exc()
        else:
            print("[Engine] WARNING: extraction_service is None!", flush=True)

        # Fallback: simple extraction
        return {
            "topics": [],
            "decisions": [],
            "insights": [],
            "tasks": [],
            "entities": {"people": [], "projects": [], "dates": []},
            "implications": [],
            "cross_topic_tags": [],
        }

    async def _sync_to_brain(
        self,
        org_id: str,
        result: dict[str, Any],
        conversation: Conversation,
    ) -> None:
        """Write extraction results to brain WITHOUT recording_id.

        This is the key difference from the old model:
        - No Recording node in Neo4j
        - Decisions, topics, facts link directly to org_id + time_range
        """
        from src.models.schemas import (
            ConfidenceLevel,
            TopicBoundary,
        )

        print(f"[Engine] Syncing to brain for org {org_id}", flush=True)

        # Create pseudo-segments for compatibility with existing code
        pseudo_segments = [{
            "id": str(uuid4()),
            "text": chunk.text,
            "start_time": chunk.timestamp.timestamp(),
            "speaker_id": f"device:{chunk.device_id}",
        } for chunk in conversation.chunks]

        # Create topics in Neo4j (no Recording link)
        for topic_data in result.get("topics", []):
            topic_name = topic_data.get("label", "")
            if topic_name:
                await self.knowledge_graph.create_or_get_topic(topic_name, org_id=org_id)

        # Create decisions (without recording_id)
        for decision_data in result.get("decisions", []):
            decision_id = str(uuid4())
            confidence = decision_data.get("confidence", "medium")

            # Create decision node linked to topics, not recording
            async with self.knowledge_graph.driver.session() as session:
                await session.run(
                    """
                    MERGE (d:Decision {id: $id})
                    SET d.title = $title, d.summary = $summary, d.confidence = $confidence,
                        d.org_id = $org_id, d.time_start = $time_start, d.time_end = $time_end
                    """,
                    id=decision_id,
                    title=decision_data.get("title", ""),
                    summary=decision_data.get("summary", ""),
                    confidence=confidence,
                    org_id=org_id,
                    time_start=conversation.start_time.isoformat(),
                    time_end=conversation.end_time.isoformat(),
                )

        # Create insights (without recording_id)
        for insight_data in result.get("insights", []):
            insight_id = str(uuid4())
            await self.knowledge_graph.create_insight(
                insight_id=insight_id,
                title=insight_data.get("title", ""),
                summary=insight_data.get("summary", ""),
                segment_ids=[],  # No segments without recording
                org_id=org_id,
            )

        # Create people
        for person_name in result.get("entities", {}).get("people", []):
            existing = await self.knowledge_graph.find_person_by_name(person_name, org_id=org_id)
            if not existing:
                await self.knowledge_graph.create_or_update_person(
                    person_id=str(uuid4()),
                    name=person_name,
                    org_id=org_id,
                )

        # Create concepts for cross-topic tags
        for concept_name in result.get("cross_topic_tags", []):
            await self.knowledge_graph.create_or_get_concept(concept_name, org_id=org_id)

        print(f"[Engine] Brain sync complete: {len(result.get('topics', []))} topics, "
              f"{len(result.get('decisions', []))} decisions", flush=True)

    async def _mark_chunks_processed(self, chunk_ids: list[str]) -> None:
        """Mark chunks as processed in the database."""
        if not self.supabase or not chunk_ids:
            return

        await self.supabase.client.table("chunks") \
            .update({"processed": True}) \
            .in_("id", chunk_ids) \
            .execute()

        print(f"[Engine] Marked {len(chunk_ids)} chunks as processed", flush=True)

    async def get_status(self, org_id: str | None = None) -> EngineStatus:
        """Get Engine status for an organization."""
        effective_org_id = org_id or self._get_org_id()

        pending = 0
        if self.supabase:
            result = await self.supabase.client.table("chunks") \
                .select("id", count="exact") \
                .eq("org_id", effective_org_id) \
                .eq("processed", False) \
                .execute()
            pending = result.count or 0

        return EngineStatus(
            org_id=UUID(effective_org_id),
            last_run=self._last_run.get(effective_org_id),
            last_run_chunks_processed=self._last_run_chunks.get(effective_org_id, 0),
            pending_chunks=pending,
            is_running=self._is_running.get(effective_org_id, False),
        )
