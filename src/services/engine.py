"""Unified Engine Service - Processes all chunks from all devices.

This is the Red Box Engine that:
1. Aggregates unprocessed chunks from all devices
2. Detects conversations via similarity grouping
3. Deduplicates overlapping content
4. Runs extraction
5. Generates suggestions
6. Triggers execution
"""

from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any
from uuid import UUID

from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.models.schemas import Chunk, Conversation, EngineStatus

# Configuration
SIMILARITY_THRESHOLD = 0.85
TIME_PROXIMITY_MINUTES = 5
DEFAULT_WINDOW_MINUTES = 5
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class Engine:
    """Unified Engine that processes all chunks for an organization.

    Key features:
    - Multiple devices recording same conversation = ONE extraction
    - No race conditions from parallel extractions
    - Deduplication at ingestion, not retrieval
    """

    def __init__(
        self,
        db: SupabaseClient,
        extraction_service: "ExtractionService",
        suggestion_service: "SuggestionService",
        embedding_service: "EmbeddingService",
    ) -> None:
        self.db = db
        self.extraction_service = extraction_service
        self.suggestion_service = suggestion_service
        self.embedding_service = embedding_service

        # Per-org tracking
        self._last_run: dict[str, datetime] = {}
        self._last_run_chunks: dict[str, int] = {}
        self._is_running: dict[str, bool] = {}

    def _get_org_id(self) -> str:
        """Get current org_id from context or fall back to default."""
        return OrgContext.get_optional() or DEFAULT_ORG_ID

    async def process_window(
        self,
        org_id: str | None = None,
        window_minutes: int = DEFAULT_WINDOW_MINUTES,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Main entry point: process unprocessed chunks for an organization.

        Steps:
        1. Fetch unprocessed chunks within time window
        2. Detect conversations (similarity grouping)
        3. For each conversation: merge chunks, extract, create suggestion
        4. Mark chunks as processed

        Args:
            org_id: Organization ID (uses context if not provided)
            window_minutes: How far back to look for chunks
            project_id: Target project for suggestions (required for suggestion generation)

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
            suggestions_created = []

            for i, convo in enumerate(conversations):
                print(f"[Engine] Processing conversation {i+1}/{len(conversations)} "
                      f"({len(convo.chunks)} chunks, {len(convo.device_ids)} devices)", flush=True)

                # Merge chunks into single text
                merged_text = self.merge_chunks(convo)
                convo.merged_text = merged_text

                # Extract decisions, tasks, etc.
                extraction_result = await self.extraction_service.extract(merged_text)

                # Store decisions in Org Brain
                for decision in extraction_result.decisions:
                    await self.db.create_decision(
                        org_id=effective_org_id,
                        title=decision.title,
                        summary=decision.summary,
                        confidence=decision.confidence.value,
                        meeting_context=merged_text[:500],  # First 500 chars for context
                    )

                # Create suggestion if we have a target project
                suggestion = None
                if project_id and extraction_result.tasks:
                    suggestion = await self.suggestion_service.generate_suggestion(
                        org_id=effective_org_id,
                        project_id=project_id,
                        extraction_result=extraction_result,
                        meeting_transcript=merged_text,
                    )
                    if suggestion:
                        suggestions_created.append(suggestion["id"])

                results.append({
                    "chunks": len(convo.chunks),
                    "devices": len(convo.device_ids),
                    "decisions": len(extraction_result.decisions),
                    "tasks": len(extraction_result.tasks),
                    "suggestion_id": suggestion["id"] if suggestion else None,
                })

            # Step 4: Mark chunks as processed
            chunk_ids = [str(c.id) for c in chunks]
            await self.db.mark_chunks_processed(chunk_ids)

            # Update tracking
            self._last_run[effective_org_id] = datetime.now(timezone.utc)
            self._last_run_chunks[effective_org_id] = len(chunks)

            duration_ms = int((datetime.now(timezone.utc) - start_time).total_seconds() * 1000)

            return {
                "status": "success",
                "org_id": effective_org_id,
                "chunks_processed": len(chunks),
                "conversations_detected": len(conversations),
                "suggestions_created": suggestions_created,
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
        result = await self.db.get_unprocessed_chunks(org_id, limit=1000)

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
            for row in result
        ]

    async def detect_conversations(self, chunks: list[Chunk]) -> list[Conversation]:
        """Group chunks that belong to the same conversation.

        Strategy:
        - Chunks from SAME device within time window = same conversation
        - Chunks from DIFFERENT devices with high similarity = same conversation
        """
        if not chunks:
            return []

        # Sort by timestamp
        sorted_chunks = sorted(chunks, key=lambda c: c.timestamp)

        # Group by device first
        device_groups: dict[UUID, list[Chunk]] = {}
        for chunk in sorted_chunks:
            if chunk.device_id not in device_groups:
                device_groups[chunk.device_id] = []
            device_groups[chunk.device_id].append(chunk)

        # Create conversations from each device's chunks
        conversations: list[Conversation] = []

        for device_id, device_chunks in device_groups.items():
            current_group: list[Chunk] = []

            for chunk in device_chunks:
                if not current_group:
                    current_group = [chunk]
                else:
                    time_diff = (chunk.timestamp - current_group[-1].timestamp).total_seconds()
                    if time_diff <= TIME_PROXIMITY_MINUTES * 60:
                        current_group.append(chunk)
                    else:
                        conversations.append(Conversation(
                            chunks=current_group,
                            device_ids={device_id},
                            start_time=current_group[0].timestamp,
                            end_time=current_group[-1].timestamp,
                        ))
                        current_group = [chunk]

            if current_group:
                conversations.append(Conversation(
                    chunks=current_group,
                    device_ids={device_id},
                    start_time=current_group[0].timestamp,
                    end_time=current_group[-1].timestamp,
                ))

        # Merge cross-device conversations with overlapping time and similar content
        conversations = self._merge_cross_device_conversations(conversations)

        print(f"[Engine] Grouped {len(sorted_chunks)} chunks into {len(conversations)} conversations", flush=True)
        return conversations

    def _merge_cross_device_conversations(
        self,
        conversations: list[Conversation],
    ) -> list[Conversation]:
        """Merge conversations from different devices that overlap in time and content."""
        if len(conversations) <= 1:
            return conversations

        merged: list[Conversation] = []
        used: set[int] = set()

        for i, conv1 in enumerate(conversations):
            if i in used:
                continue

            # Start with this conversation
            current = Conversation(
                chunks=list(conv1.chunks),
                device_ids=set(conv1.device_ids),
                start_time=conv1.start_time,
                end_time=conv1.end_time,
            )

            # Look for overlapping conversations
            for j, conv2 in enumerate(conversations):
                if j <= i or j in used:
                    continue

                # Check time overlap
                if not self._time_overlaps(current, conv2):
                    continue

                # Check content similarity
                text1 = " ".join(c.text for c in current.chunks[:3])
                text2 = " ".join(c.text for c in conv2.chunks[:3])
                similarity = self._text_similarity(text1, text2)

                if similarity >= SIMILARITY_THRESHOLD:
                    # Merge
                    current.chunks.extend(conv2.chunks)
                    current.device_ids.update(conv2.device_ids)
                    current.start_time = min(current.start_time, conv2.start_time)
                    current.end_time = max(current.end_time, conv2.end_time)
                    used.add(j)

            merged.append(current)
            used.add(i)

        return merged

    def _time_overlaps(self, conv1: Conversation, conv2: Conversation) -> bool:
        """Check if two conversations overlap in time."""
        buffer = timedelta(minutes=TIME_PROXIMITY_MINUTES)
        return (conv1.start_time - buffer <= conv2.end_time and
                conv2.start_time - buffer <= conv1.end_time)

    def _text_similarity(self, text1: str, text2: str) -> float:
        """Calculate text similarity using sequence matching."""
        return SequenceMatcher(None, text1.lower(), text2.lower()).ratio()

    def merge_chunks(self, conversation: Conversation) -> str:
        """Merge overlapping chunks into single coherent text."""
        if len(conversation.chunks) == 1:
            return conversation.chunks[0].text

        # Sort by timestamp
        sorted_chunks = sorted(conversation.chunks, key=lambda c: c.timestamp)

        # Simple merge with deduplication
        merged_parts: list[str] = []
        last_text = ""

        for chunk in sorted_chunks:
            if last_text:
                similarity = self._text_similarity(chunk.text, last_text)
                if similarity >= SIMILARITY_THRESHOLD:
                    continue

                overlap = self._find_overlap(last_text, chunk.text)
                if overlap:
                    merged_parts.append(chunk.text[len(overlap):])
                else:
                    merged_parts.append(chunk.text)
            else:
                merged_parts.append(chunk.text)

            last_text = chunk.text

        return " ".join(merged_parts)

    def _find_overlap(self, text1: str, text2: str, min_overlap: int = 20) -> str | None:
        """Find overlapping text at the boundary of two strings."""
        max_overlap = min(len(text1), len(text2), 100)

        for i in range(max_overlap, min_overlap - 1, -1):
            if text1[-i:].lower() == text2[:i].lower():
                return text2[:i]

        return None

    async def get_status(self, org_id: str | None = None) -> EngineStatus:
        """Get Engine status for an organization."""
        effective_org_id = org_id or self._get_org_id()

        pending = await self.db.count_pending_chunks(effective_org_id)

        return EngineStatus(
            org_id=UUID(effective_org_id),
            last_run=self._last_run.get(effective_org_id),
            last_run_chunks_processed=self._last_run_chunks.get(effective_org_id, 0),
            pending_chunks=pending,
            is_running=self._is_running.get(effective_org_id, False),
        )
