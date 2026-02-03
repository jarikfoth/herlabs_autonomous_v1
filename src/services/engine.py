"""Unified Engine Service - Processes all chunks from all devices.

This is the Red Box Engine that:
1. Aggregates unprocessed chunks from all devices
2. Detects conversations via similarity grouping
3. Deduplicates overlapping content
4. Runs extraction
5. Syncs to Brain (decisions, insights, tasks)
6. Triggers Gardener synthesis
7. Auto-generates suggestions for matched projects
"""

from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, TYPE_CHECKING
from uuid import UUID

from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.models.schemas import Chunk, Conversation, EngineStatus

if TYPE_CHECKING:
    from src.services.gardener import KnowledgeGardener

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
    - Brain sync via Gardener on cycle complete
    """

    def __init__(
        self,
        db: SupabaseClient,
        extraction_service: "ExtractionService",
        suggestion_service: "SuggestionService",
        embedding_service: "EmbeddingService",
        gardener: "KnowledgeGardener | None" = None,
    ) -> None:
        self.db = db
        self.extraction_service = extraction_service
        self.suggestion_service = suggestion_service
        self.embedding_service = embedding_service
        self.gardener = gardener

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

                # Get attention manifest if gardener is available
                attention_manifest = None
                if self.gardener:
                    try:
                        state = await self.gardener.get_company_state(effective_org_id)
                        attention_manifest = self.gardener.get_attention_manifest(state)
                    except Exception as e:
                        print(f"[Engine] Failed to get attention manifest: {e}", flush=True)

                # Extract decisions, tasks, etc.
                extraction_result = await self.extraction_service.extract(
                    merged_text,
                    attention_manifest=attention_manifest,
                )

                # Create a meeting record from this conversation
                meeting = await self.db.create_meeting(
                    org_id=effective_org_id,
                    transcript=merged_text,
                    title=f"Meeting {convo.start_time.strftime('%Y-%m-%d %H:%M')}",
                    source_type="real_time",
                )
                meeting_id = meeting["id"]

                # Mark the meeting as processed since we're extracting now
                await self.db.update_meeting(meeting_id, processed=True)

                # Sync to Brain - Store decisions and insights, link tasks to meeting
                await self._sync_to_brain(
                    effective_org_id,
                    extraction_result,
                    merged_text,
                    meeting_id=meeting_id,
                )

                # Create suggestion if we have a target project
                suggestion = None
                if project_id and extraction_result.tasks:
                    # Get brain context if gardener is available
                    brain_context = None
                    if self.gardener:
                        try:
                            brain_context = await self.gardener.get_brain_context_for_suggestion()
                        except Exception as e:
                            print(f"[Engine] Failed to get brain context: {e}", flush=True)

                    suggestion = await self.suggestion_service.generate_suggestion_with_brain_context(
                        org_id=effective_org_id,
                        project_id=project_id,
                        task_id=None,  # No specific task
                        extraction_result=extraction_result,
                        meeting_transcript=merged_text,
                        brain_context=brain_context,
                    )
                    if suggestion:
                        suggestions_created.append(suggestion["id"])
                elif extraction_result.tasks:
                    # No explicit project_id - try to auto-match tasks to projects
                    auto_suggestions = await self._auto_match_and_suggest(
                        effective_org_id,
                        extraction_result,
                        merged_text,
                    )
                    suggestions_created.extend(auto_suggestions)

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

            # Trigger Gardener synthesis after processing
            if self.gardener:
                try:
                    await self.gardener.on_engine_cycle_complete(effective_org_id)
                except Exception as e:
                    print(f"[Engine] Gardener sync error: {e}", flush=True)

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

    async def _sync_to_brain(
        self,
        org_id: str,
        extraction_result: Any,
        meeting_context: str,
        meeting_id: str | None = None,
    ) -> None:
        """Sync extraction results to the org brain.

        Args:
            org_id: Organization ID
            extraction_result: Extraction result with decisions and tasks
            meeting_context: Full transcript text
            meeting_id: Optional meeting ID to link tasks to
        """
        # Store decisions
        for decision in extraction_result.decisions:
            await self.db.create_decision(
                org_id=org_id,
                title=decision.title,
                summary=decision.summary,
                confidence=decision.confidence.value,
                meeting_context=meeting_context[:500],
            )

            # Also store as insight for unified brain queries
            await self.db.create_insight(
                org_id=org_id,
                insight_type="decision",
                title=decision.title,
                summary=decision.summary,
                confidence=decision.confidence.value,
            )

        # Store tasks as agent tasks, linked to meeting
        for task in extraction_result.tasks:
            await self.db.create_agent_task(
                org_id=org_id,
                title=task.title,
                description=task.description,
                suggested_prompt=None,  # Will be generated when user selects
                meeting_id=meeting_id,
            )

        print(f"[Engine] Synced to brain: {len(extraction_result.decisions)} decisions, "
              f"{len(extraction_result.tasks)} tasks"
              f"{f' (linked to meeting {meeting_id})' if meeting_id else ''}", flush=True)

    async def _auto_match_and_suggest(
        self,
        org_id: str,
        extraction_result: Any,
        meeting_context: str,
    ) -> list[str]:
        """Auto-match tasks to projects and generate suggestions.

        Returns list of created suggestion IDs.
        """
        created_suggestions = []

        for task in extraction_result.tasks:
            # Find matching projects
            matches = await self.suggestion_service.match_task_to_projects(
                org_id=org_id,
                task_title=task.title,
                task_description=task.description,
            )

            # Generate suggestion for high-confidence matches
            for match in matches:
                if match["confidence"] >= 0.7:
                    print(f"[Engine] Auto-matched task '{task.title}' to project '{match['project_name']}' "
                          f"(confidence: {match['confidence']:.2f})", flush=True)

                    # Get brain context if available
                    brain_context = None
                    if self.gardener:
                        try:
                            brain_context = await self.gardener.get_brain_context_for_suggestion()
                        except Exception:
                            pass

                    # Create a minimal extraction result for this specific task
                    from src.models.schemas import ExtractionResult
                    single_task_result = ExtractionResult(
                        decisions=[],
                        tasks=[task],
                        entities=extraction_result.entities,
                        summary=f"Task: {task.title}",
                        key_points=[task.description],
                    )

                    suggestion = await self.suggestion_service.generate_suggestion_with_brain_context(
                        org_id=org_id,
                        project_id=match["project_id"],
                        task_id=None,
                        extraction_result=single_task_result,
                        meeting_transcript=meeting_context,
                        brain_context=brain_context,
                    )

                    if suggestion:
                        created_suggestions.append(suggestion["id"])
                        # Only create one suggestion per task
                        break

        return created_suggestions
