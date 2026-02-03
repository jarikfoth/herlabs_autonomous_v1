"""Extraction pipeline service using Claude Haiku."""

import json
from difflib import SequenceMatcher
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.schemas import (
    ExtractionResult,
    ExtractedDecision,
    ExtractedInsight,
    ExtractedTask,
    ExtractedEntities,
    ExtractedImplication,
    ImplicationRelationship,
    TopicBoundary,
    TopicOccurrenceCreate,
    ConfidenceLevel,
    InsightType,
)
from src.context.org_context import OrgContext
from src.services.knowledge_graph import KnowledgeGraphService
from src.services.embeddings import EmbeddingService, TopicChunker
from src.utils.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    EXTRACTION_USER_PROMPT,
    EXTRACTION_CHUNK_SYSTEM_PROMPT,
    EXTRACTION_CHUNK_USER_PROMPT,
)

if TYPE_CHECKING:
    from src.services.topic_service import TopicService
    from src.services.news_feed_service import NewsFeedService
    from src.services.gardener import KnowledgeGardener

# Default user ID for single-user mode
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000000"
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"

# Chunked extraction configuration for long recordings
EXTRACTION_CHUNK_SIZE = 200      # segments per chunk
EXTRACTION_OVERLAP = 20          # overlap segments for context continuity
MAX_TRANSCRIPT_CHARS = 50000     # ~12K tokens with formatting
DEDUP_SIMILARITY_THRESHOLD = 0.85  # Title similarity threshold for deduplication


class ExtractionService:
    """Service for extracting structured data from transcripts."""

    def __init__(
        self,
        settings: Settings,
        knowledge_graph: KnowledgeGraphService,
        embedding_service: EmbeddingService,
        topic_service: "TopicService | None" = None,
        news_feed_service: "NewsFeedService | None" = None,
        gardener_service: "KnowledgeGardener | None" = None,
    ) -> None:
        self.settings = settings
        self.knowledge_graph = knowledge_graph
        self.embedding_service = embedding_service
        self.topic_service = topic_service
        self.news_feed_service = news_feed_service
        self.gardener_service = gardener_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-3-5-haiku-20241022"

    async def extract_from_transcript(
        self,
        recording_id: str,
        segments: list[dict[str, Any]],
        source_type: str = "transcript",
        source_characteristics: dict[str, Any] | None = None,
    ) -> ExtractionResult:
        """Extract structured data from transcript segments.

        This is the main extraction pipeline that runs after a recording ends.
        Uses chunked extraction for long transcripts to avoid token limits.

        Args:
            recording_id: ID of the recording being processed
            segments: List of transcript segments
            source_type: Type of source (transcript, import_structured, import_freeform, manual)
            source_characteristics: Additional characteristics about the source
        """
        # Store source info for use in extraction context
        self._current_source_type = source_type
        self._current_source_characteristics = source_characteristics or {}
        # Decide extraction strategy based on segment count
        if len(segments) <= EXTRACTION_CHUNK_SIZE:
            # Single-pass extraction for short transcripts
            print(f"[Extraction] Single-pass extraction for {len(segments)} segments", flush=True)
            transcript_text = self._format_transcript(segments)
            extraction_data = await self._call_extraction_llm(transcript_text)
            result = self._parse_extraction_result(extraction_data)
        else:
            # Chunked extraction for long transcripts
            print(f"[Extraction] Chunked extraction for {len(segments)} segments", flush=True)
            result = await self._chunked_extract(segments)

        # Sync to knowledge graph
        await self._sync_to_knowledge_graph(recording_id, segments, result)

        # Generate and store embeddings
        await self._generate_embeddings(segments, result)

        # Persist topics to Supabase and create news feed events
        await self._persist_topics_and_news(recording_id, segments, result)

        # Note: Title update moved to recordings.py _run_extraction() to use the same
        # Supabase client that handles other recording operations

        # Report completion to the Brain (Gardener orchestrates from here)
        await self._report_extraction_complete(recording_id)

        return result

    def _format_transcript(self, segments: list[dict[str, Any]]) -> str:
        """Format transcript segments for LLM input."""
        lines = []
        for segment in segments:
            speaker = segment.get("speaker_id", "Unknown")
            text = segment.get("text", "")
            segment_id = segment.get("id", "")
            timestamp = segment.get("start_time", 0)

            # Format: [segment_id] [timestamp] Speaker: Text
            mins = int(timestamp // 60)
            secs = int(timestamp % 60)
            time_str = f"{mins:02d}:{secs:02d}"
            lines.append(f"[{segment_id}] [{time_str}] {speaker}: {text}")

        return "\n".join(lines)

    def _chunk_segments(
        self,
        segments: list[dict[str, Any]],
    ) -> list[tuple[list[dict[str, Any]], int, int]]:
        """Split segments into overlapping chunks for extraction.

        Returns list of (chunk_segments, chunk_index, total_chunks).
        """
        total = len(segments)
        if total <= EXTRACTION_CHUNK_SIZE:
            return [(segments, 0, 1)]

        chunks = []
        start = 0
        chunk_index = 0

        while start < total:
            end = min(start + EXTRACTION_CHUNK_SIZE, total)
            chunk_segments = segments[start:end]

            # Calculate total chunks (estimate)
            step = EXTRACTION_CHUNK_SIZE - EXTRACTION_OVERLAP
            total_chunks = (total + step - 1) // step

            chunks.append((chunk_segments, chunk_index, total_chunks))

            # Move start with overlap (except for last chunk)
            if end >= total:
                break
            start = end - EXTRACTION_OVERLAP
            chunk_index += 1

        return chunks

    async def _extract_chunk(
        self,
        chunk_segments: list[dict[str, Any]],
        chunk_number: int,
        total_chunks: int,
        prev_chunk_context: str | None = None,
    ) -> dict[str, Any]:
        """Extract from a single chunk with context awareness."""
        transcript_text = self._format_transcript(chunk_segments)

        # Truncate if still too long
        if len(transcript_text) > MAX_TRANSCRIPT_CHARS:
            transcript_text = transcript_text[:MAX_TRANSCRIPT_CHARS] + "\n[...truncated...]"

        # Build context note
        context_note = ""
        if prev_chunk_context:
            context_note = f"(Previous chunk ended discussing: {prev_chunk_context})"

        system_prompt = EXTRACTION_CHUNK_SYSTEM_PROMPT.format(
            chunk_number=chunk_number + 1,
            total_chunks=total_chunks,
        )

        # Augment with attention manifest (Phase 5)
        attention_context = await self._get_attention_context()
        if attention_context:
            system_prompt = system_prompt + attention_context

        user_prompt = EXTRACTION_CHUNK_USER_PROMPT.format(
            chunk_number=chunk_number + 1,
            total_chunks=total_chunks,
            context_note=context_note,
            transcript=transcript_text,
        )

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        content = response.content[0].text

        # Handle potential markdown code blocks
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            return json.loads(content.strip())
        except json.JSONDecodeError:
            return {
                "topics": [],
                "decisions": [],
                "insights": [],
                "tasks": [],
                "entities": {"people": [], "projects": [], "dates": []},
                "implications": [],
                "cross_topic_tags": [],
            }

    def _similarity(self, a: str, b: str) -> float:
        """Calculate string similarity ratio."""
        return SequenceMatcher(None, a.lower(), b.lower()).ratio()

    def _merge_extraction_results(
        self,
        chunk_results: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Merge and deduplicate extraction results from multiple chunks."""
        merged = {
            "topics": [],
            "decisions": [],
            "insights": [],
            "tasks": [],
            "entities": {"people": [], "projects": [], "dates": []},
            "implications": [],
            "cross_topic_tags": [],
        }

        seen_decision_titles: list[str] = []
        seen_insight_titles: list[str] = []
        seen_task_titles: list[str] = []
        seen_people: set[str] = set()
        seen_projects: set[str] = set()
        seen_dates: set[str] = set()
        seen_implication_sources: list[str] = []
        seen_cross_topic_tags: set[str] = set()

        for result in chunk_results:
            # Merge topics (keep all, they represent temporal boundaries)
            merged["topics"].extend(result.get("topics", []))

            # Deduplicate decisions by title similarity
            for decision in result.get("decisions", []):
                title = decision.get("title", "")
                is_dup = any(
                    self._similarity(title, seen) >= DEDUP_SIMILARITY_THRESHOLD
                    for seen in seen_decision_titles
                )
                if not is_dup and title:
                    merged["decisions"].append(decision)
                    seen_decision_titles.append(title)

            # Deduplicate insights by title similarity
            for insight in result.get("insights", []):
                title = insight.get("title", "")
                is_dup = any(
                    self._similarity(title, seen) >= DEDUP_SIMILARITY_THRESHOLD
                    for seen in seen_insight_titles
                )
                if not is_dup and title:
                    merged["insights"].append(insight)
                    seen_insight_titles.append(title)

            # Deduplicate tasks by title similarity
            for task in result.get("tasks", []):
                title = task.get("title", "")
                is_dup = any(
                    self._similarity(title, seen) >= DEDUP_SIMILARITY_THRESHOLD
                    for seen in seen_task_titles
                )
                if not is_dup and title:
                    merged["tasks"].append(task)
                    seen_task_titles.append(title)

            # Merge entities (exact dedup)
            entities = result.get("entities", {})
            for person in entities.get("people", []):
                if person.lower() not in seen_people:
                    merged["entities"]["people"].append(person)
                    seen_people.add(person.lower())
            for project in entities.get("projects", []):
                if project.lower() not in seen_projects:
                    merged["entities"]["projects"].append(project)
                    seen_projects.add(project.lower())
            for date in entities.get("dates", []):
                if date.lower() not in seen_dates:
                    merged["entities"]["dates"].append(date)
                    seen_dates.add(date.lower())

            # Merge implications (dedupe by source similarity)
            for implication in result.get("implications", []):
                source = implication.get("source", "")
                is_dup = any(
                    self._similarity(source, seen) >= DEDUP_SIMILARITY_THRESHOLD
                    for seen in seen_implication_sources
                )
                if not is_dup and source:
                    merged["implications"].append(implication)
                    seen_implication_sources.append(source)

            # Merge cross_topic_tags (exact dedup, case-insensitive)
            for tag in result.get("cross_topic_tags", []):
                if tag.lower() not in seen_cross_topic_tags:
                    merged["cross_topic_tags"].append(tag)
                    seen_cross_topic_tags.add(tag.lower())

        # Consolidate adjacent topics with same label
        merged["topics"] = self._consolidate_topics(merged["topics"])

        return merged

    def _consolidate_topics(
        self,
        topics: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Consolidate adjacent topics with similar labels."""
        if not topics:
            return []

        consolidated = []
        current = topics[0].copy() if topics else None

        for topic in topics[1:]:
            label = topic.get("label", "")
            current_label = current.get("label", "") if current else ""

            # Check if same topic continues
            if self._similarity(label, current_label) >= DEDUP_SIMILARITY_THRESHOLD:
                # Extend current topic boundary
                current["end_segment_id"] = topic.get("end_segment_id", current.get("end_segment_id"))
            else:
                # New topic, save current and start new
                if current:
                    consolidated.append(current)
                current = topic.copy()

        if current:
            consolidated.append(current)

        return consolidated

    async def _chunked_extract(
        self,
        segments: list[dict[str, Any]],
    ) -> ExtractionResult:
        """Perform chunked extraction for long transcripts."""
        chunks = self._chunk_segments(segments)
        print(f"[Extraction] Split into {len(chunks)} chunks", flush=True)

        chunk_results = []
        prev_context = None

        for chunk_segments, chunk_idx, total_chunks in chunks:
            print(f"[Extraction] Processing chunk {chunk_idx + 1}/{total_chunks} ({len(chunk_segments)} segments)", flush=True)

            result = await self._extract_chunk(
                chunk_segments,
                chunk_idx,
                total_chunks,
                prev_context,
            )
            chunk_results.append(result)

            # Extract context for next chunk (last topic label)
            topics = result.get("topics", [])
            if topics:
                prev_context = topics[-1].get("label", None)
            else:
                prev_context = None

        # Merge all chunk results
        print(f"[Extraction] Merging {len(chunk_results)} chunk results", flush=True)
        merged = self._merge_extraction_results(chunk_results)

        return self._parse_extraction_result(merged)

    async def _get_attention_context(self) -> str:
        """Get attention manifest context to augment extraction prompt."""
        if not self.gardener_service:
            return ""

        try:
            state = await self.gardener_service.get_company_state()
            if not state.attention_manifest:
                return ""

            manifest = state.attention_manifest
            parts = ["\nCURRENT FOCUS (from company intelligence):"]

            if manifest.watch_for:
                parts.append("- Watch for: " + "; ".join(manifest.watch_for[:5]))
            if manifest.tracking_tensions:
                parts.append("- Actively tracking: " + "; ".join(manifest.tracking_tensions[:3]))
            if manifest.entities_of_interest:
                parts.append("- Pay special attention to: " + "; ".join(manifest.entities_of_interest[:5]))
            if manifest.deprioritize:
                parts.append("- De-prioritize: " + "; ".join(manifest.deprioritize[:3]))

            # Add source-specific guidance if available
            source_type = getattr(self, "_current_source_type", "transcript")
            if source_type in manifest.source_guidance:
                guidance = manifest.source_guidance[source_type]
                parts.append(f"\nSOURCE-SPECIFIC GUIDANCE (for {source_type}):")
                if guidance.priority_categories:
                    parts.append(f"- This source excels at: {', '.join(guidance.priority_categories)}")
                if guidance.skeptical_categories:
                    parts.append(f"- Be skeptical about: {', '.join(guidance.skeptical_categories)}")
                if guidance.special_instructions:
                    for instruction in guidance.special_instructions:
                        parts.append(f"- {instruction}")

            return "\n".join(parts)
        except Exception:
            return ""

    async def _call_extraction_llm(self, transcript: str) -> dict[str, Any]:
        """Call Claude to extract structured data, augmented with attention context."""
        user_prompt = EXTRACTION_USER_PROMPT.format(transcript=transcript)

        # Augment system prompt with attention manifest (Phase 5)
        system_prompt = EXTRACTION_SYSTEM_PROMPT
        attention_context = await self._get_attention_context()
        if attention_context:
            system_prompt = system_prompt + attention_context

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        # Parse JSON response
        content = response.content[0].text

        # Handle potential markdown code blocks
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            # Return empty result on parse failure
            return {
                "topics": [],
                "decisions": [],
                "insights": [],
                "tasks": [],
                "entities": {"people": [], "projects": [], "dates": []},
                "implications": [],
                "cross_topic_tags": [],
            }

    def _parse_extraction_result(self, data: dict[str, Any]) -> ExtractionResult:
        """Parse and validate extraction result."""
        topics = [
            TopicBoundary(
                start_segment_id=t.get("start_segment_id", ""),
                end_segment_id=t.get("end_segment_id", ""),
                label=t.get("label", ""),
            )
            for t in data.get("topics", [])
        ]

        decisions = [
            ExtractedDecision(
                title=d.get("title", ""),
                summary=d.get("summary", ""),
                confidence=ConfidenceLevel(d.get("confidence", "medium")),
                segment_ids=d.get("segment_ids", []),
            )
            for d in data.get("decisions", [])
        ]

        insights = [
            ExtractedInsight(
                title=i.get("title", ""),
                summary=i.get("summary", ""),
                type=InsightType(i.get("type", "insight")),
                confidence=ConfidenceLevel(i.get("confidence", "medium")),
                segment_ids=i.get("segment_ids", []),
            )
            for i in data.get("insights", [])
        ]

        tasks = [
            ExtractedTask(
                title=t.get("title", ""),
                description=t.get("description", ""),
                suggested_prompt=t.get("suggested_prompt", ""),
                segment_ids=t.get("segment_ids", []),
                assignee=t.get("assignee"),
            )
            for t in data.get("tasks", [])
        ]

        entities_data = data.get("entities", {})
        entities = ExtractedEntities(
            people=entities_data.get("people", []),
            projects=entities_data.get("projects", []),
            dates=entities_data.get("dates", []),
        )

        # Parse implications
        implications = []
        for imp in data.get("implications", []):
            try:
                relationship = ImplicationRelationship(imp.get("relationship", "informs"))
            except ValueError:
                relationship = ImplicationRelationship.INFORMS
            implications.append(
                ExtractedImplication(
                    source=imp.get("source", ""),
                    affects=imp.get("affects", []),
                    relationship=relationship,
                    segment_ids=imp.get("segment_ids", []),
                )
            )

        # Parse cross_topic_tags (simple list of strings)
        cross_topic_tags = data.get("cross_topic_tags", [])
        if not isinstance(cross_topic_tags, list):
            cross_topic_tags = []

        return ExtractionResult(
            topics=topics,
            decisions=decisions,
            insights=insights,
            tasks=tasks,
            entities=entities,
            implications=implications,
            cross_topic_tags=cross_topic_tags,
        )

    async def _sync_to_knowledge_graph(
        self,
        recording_id: str,
        segments: list[dict[str, Any]],
        result: ExtractionResult,
    ) -> None:
        """Sync extracted data to Neo4j knowledge graph."""
        print(f"[KnowledgeGraph] Starting sync for recording {recording_id}", flush=True)

        # First, create the Recording node in Neo4j (it only exists in Supabase)
        from datetime import datetime
        await self.knowledge_graph.create_recording(
            recording_id=recording_id,
            date=datetime.now().isoformat(),
            origin="recording",
        )
        print(f"[KnowledgeGraph] Created Recording node", flush=True)

        # Create transcript segments in graph
        print(f"[KnowledgeGraph] Creating {len(segments)} transcript segments", flush=True)
        for segment in segments:
            await self.knowledge_graph.create_transcript_segment(
                segment_id=segment["id"],
                text=segment["text"],
                start_time=segment.get("start_time", 0),
                recording_id=recording_id,
                speaker_id=segment.get("speaker_id"),
            )
        print(f"[KnowledgeGraph] Created transcript segments", flush=True)

        # Link segments to topics
        for topic in result.topics:
            # Get all segment IDs in this topic range
            topic_name = topic.label
            for segment in segments:
                # Simple check - in production, use proper range logic
                await self.knowledge_graph.link_segment_to_topic(
                    segment_id=segment["id"],
                    topic_name=topic_name,
                )

        # Create decisions (track IDs for implication linking)
        print(f"[KnowledgeGraph] Creating {len(result.decisions)} decisions", flush=True)
        decision_id_map: dict[tuple[str, ...], str] = {}  # segment_ids -> decision_id
        for decision in result.decisions:
            decision_id = str(uuid4())
            decision_id_map[tuple(sorted(decision.segment_ids))] = decision_id
            await self.knowledge_graph.create_decision(
                decision_id=decision_id,
                title=decision.title,
                summary=decision.summary,
                confidence=decision.confidence.value,
                recording_id=recording_id,
                segment_ids=decision.segment_ids,
            )

            # Link decision to relevant topics
            for topic in result.topics:
                if any(sid in decision.segment_ids for sid in self._get_segment_ids_in_topic(segments, topic)):
                    await self.knowledge_graph.link_decision_to_topic(
                        decision_id=decision_id,
                        topic_name=topic.label,
                    )

        # Create insights (track IDs for implication linking)
        print(f"[KnowledgeGraph] Creating {len(result.insights)} insights", flush=True)
        insight_id_map: dict[tuple[str, ...], str] = {}  # segment_ids -> insight_id
        for insight in result.insights:
            insight_id = str(uuid4())
            insight_id_map[tuple(sorted(insight.segment_ids))] = insight_id
            await self.knowledge_graph.create_insight(
                insight_id=insight_id,
                title=insight.title,
                summary=insight.summary,
                segment_ids=insight.segment_ids,
            )

        # Create tasks
        print(f"[KnowledgeGraph] Creating {len(result.tasks)} tasks", flush=True)
        for task in result.tasks:
            task_id = str(uuid4())
            # Try to resolve assignee to a person
            assignee_id = None
            if task.assignee:
                person = await self.knowledge_graph.find_person_by_name(task.assignee)
                if person:
                    assignee_id = person.get("id")

            await self.knowledge_graph.create_task(
                task_id=task_id,
                title=task.title,
                status="pending",
                recording_id=recording_id,
                assignee_id=assignee_id,
            )

        # Create or update people mentioned
        print(f"[KnowledgeGraph] Creating/updating {len(result.entities.people)} people entities", flush=True)
        for person_name in result.entities.people:
            existing = await self.knowledge_graph.find_person_by_name(person_name)
            if not existing:
                await self.knowledge_graph.create_or_update_person(
                    person_id=str(uuid4()),
                    name=person_name,
                )

        # Create IMPACTS relationships from implications
        # This enables finding content through indirect relationships
        print(f"[KnowledgeGraph] Creating {len(result.implications)} implication relationships", flush=True)
        for implication in result.implications:
            # For each affected concept, create an IMPACTS relationship
            for concept_name in implication.affects:
                # Find which decision or insight this implication is about
                source_id = None
                source_type = None

                # Check if any decision matches the implication segments
                for decision in result.decisions:
                    if any(sid in decision.segment_ids for sid in implication.segment_ids):
                        key = tuple(sorted(decision.segment_ids))
                        if key in decision_id_map:
                            source_id = decision_id_map[key]
                            source_type = "decision"
                            break

                # If no decision matched, check insights
                if not source_id:
                    for insight in result.insights:
                        if any(sid in insight.segment_ids for sid in implication.segment_ids):
                            key = tuple(sorted(insight.segment_ids))
                            if key in insight_id_map:
                                source_id = insight_id_map[key]
                                source_type = "insight"
                                break

                # Create the IMPACTS relationship if we found a source
                if source_id and source_type:
                    await self.knowledge_graph.create_impacts_relationship(
                        source_id=source_id,
                        source_type=source_type,
                        concept_name=concept_name,
                        relationship_type=implication.relationship.value,
                        recording_id=recording_id,
                    )
                else:
                    # If no source found, at least create the concept for discovery
                    await self.knowledge_graph.create_or_get_concept(concept_name)

        # Link recording to cross-topic tags for conceptual discovery
        if result.cross_topic_tags:
            print(f"[KnowledgeGraph] Linking recording to {len(result.cross_topic_tags)} cross-topic concepts", flush=True)
            await self.knowledge_graph.link_recording_to_concepts(
                recording_id=recording_id,
                concept_names=result.cross_topic_tags,
            )

        print(f"[KnowledgeGraph] Sync complete for recording {recording_id}", flush=True)

    def _get_segment_ids_in_topic(
        self,
        segments: list[dict[str, Any]],
        topic: TopicBoundary,
    ) -> list[str]:
        """Get segment IDs that fall within a topic boundary."""
        segment_map = {s["id"]: i for i, s in enumerate(segments)}
        start_idx = segment_map.get(topic.start_segment_id, 0)
        end_idx = segment_map.get(topic.end_segment_id, len(segments) - 1)
        return [s["id"] for s in segments[start_idx:end_idx + 1]]

    async def _update_recording_title(
        self,
        recording_id: str,
        result: ExtractionResult,
    ) -> None:
        """Update the recording's origin/title with the first extracted topic.

        This gives recordings meaningful AI-generated names based on content
        rather than the generic placeholder set at recording start.
        """
        if not result.topics:
            print(f"[Extraction] No topics extracted, keeping original recording title", flush=True)
            return

        # Use the first topic label as the recording title
        new_title = result.topics[0].label

        try:
            await self.embedding_service.supabase.update_recording(
                recording_id=recording_id,
                origin=new_title,
            )
            print(f"[Extraction] Updated recording title to: {new_title}", flush=True)
        except Exception as e:
            print(f"[Extraction] Failed to update recording title: {e}", flush=True)

    async def _generate_embeddings(
        self,
        segments: list[dict[str, Any]],
        result: ExtractionResult,
    ) -> None:
        """Generate and store embeddings for topic-based chunks.

        Includes cross-topic tags and implications in the embedded text to
        enable finding content through indirect/conceptual relationships.
        """
        print(f"[Embeddings] Generating embeddings for {len(segments)} segments, {len(result.topics)} topics", flush=True)

        # Chunk segments by topic
        topic_boundaries = [
            {
                "start_segment_id": t.start_segment_id,
                "end_segment_id": t.end_segment_id,
                "label": t.label,
            }
            for t in result.topics
        ]

        chunks = TopicChunker.chunk_by_topics(segments, topic_boundaries)
        print(f"[Embeddings] Created {len(chunks)} chunks from topic boundaries", flush=True)

        if not chunks:
            print("[Embeddings] No chunks to embed, skipping", flush=True)
            return

        # Build cross-topic tags string to append to embeddings
        cross_topic_context = ""
        if result.cross_topic_tags:
            cross_topic_context += f" Related concepts: {', '.join(result.cross_topic_tags)}."

        # Build implications summary to append to embeddings
        if result.implications:
            implication_summaries = []
            for imp in result.implications:
                affects_str = ", ".join(imp.affects)
                implication_summaries.append(f"{imp.source} {imp.relationship.value} {affects_str}")
            if implication_summaries:
                cross_topic_context += f" Implications: {'; '.join(implication_summaries)}."

        # Enrich each chunk with cross-topic context
        if cross_topic_context:
            print(f"[Embeddings] Enriching chunks with cross-topic context: {cross_topic_context[:100]}...", flush=True)
            for chunk in chunks:
                chunk["text"] = chunk["text"] + cross_topic_context

        # Store embeddings in batch
        try:
            await self.embedding_service.store_embeddings_batch(chunks)
            print(f"[Embeddings] Successfully stored {len(chunks)} embeddings", flush=True)
        except Exception as e:
            print(f"[Embeddings] ERROR storing embeddings: {e}", flush=True)
            raise

    async def _persist_topics_and_news(
        self,
        recording_id: str,
        segments: list[dict[str, Any]],
        result: ExtractionResult,
    ) -> None:
        """Persist topics to Supabase and create news feed events."""
        if not self.topic_service or not self.news_feed_service:
            print("[Topics] Topic/NewsFeed services not available, skipping persistence", flush=True)
            return

        # Get org_id from context for multi-tenant isolation
        org_id = OrgContext.get_optional() or DEFAULT_ORG_ID

        print(f"[Topics] Persisting {len(result.topics)} topics to Supabase for org {org_id}", flush=True)

        for topic_boundary in result.topics:
            # Get context text from segments in this topic
            segment_ids = self._get_segment_ids_in_topic(segments, topic_boundary)
            context_segments = [s for s in segments if s["id"] in segment_ids]
            context_text = " ".join(s["text"] for s in context_segments[:5])  # First 5 segments

            # Find or create topic with semantic deduplication (org-scoped)
            topic, is_new = await self.topic_service.find_or_create_topic(
                user_id=DEFAULT_USER_ID,
                label=topic_boundary.label,
                description=None,
                context_text=context_text,
                org_id=org_id,
            )

            print(f"[Topics] {'Created new' if is_new else 'Found existing'} topic: {topic.label}", flush=True)

            # Create topic occurrence
            start_time = None
            end_time = None
            if context_segments:
                start_time = context_segments[0].get("start_time")
                end_time = context_segments[-1].get("end_time") or context_segments[-1].get("start_time")

            await self.topic_service.create_occurrence(
                TopicOccurrenceCreate(
                    topic_id=topic.id,
                    recording_id=recording_id,
                    context_summary=context_text[:500] if context_text else None,
                    start_time=start_time,
                    end_time=end_time,
                    segment_ids=segment_ids,
                )
            )

            # Create news feed event
            if is_new:
                await self.news_feed_service.create_new_topic_event(
                    user_id=DEFAULT_USER_ID,
                    topic_id=topic.id,
                    topic_label=topic.label,
                    recording_id=recording_id,
                )
            else:
                await self.news_feed_service.create_topic_revisited_event(
                    user_id=DEFAULT_USER_ID,
                    topic_id=topic.id,
                    topic_label=topic.label,
                    recording_id=recording_id,
                    mention_count=topic.total_mentions,
                )

        # Create news events for decisions
        print(f"[NewsFeed] Creating {len(result.decisions)} decision events", flush=True)
        for decision in result.decisions:
            await self.news_feed_service.create_decision_event(
                user_id=DEFAULT_USER_ID,
                decision_title=decision.title,
                decision_summary=decision.summary,
                recording_id=recording_id,
            )

        # Create news events for high-confidence insights
        high_confidence_insights = [i for i in result.insights if i.confidence == ConfidenceLevel.HIGH]
        print(f"[NewsFeed] Creating {len(high_confidence_insights)} insight events", flush=True)
        for insight in high_confidence_insights:
            await self.news_feed_service.create_insight_event(
                user_id=DEFAULT_USER_ID,
                insight_title=insight.title,
                insight_summary=insight.summary,
                recording_id=recording_id,
            )

        print(f"[Topics] Topic persistence complete", flush=True)

    async def _report_extraction_complete(self, recording_id: str) -> None:
        """Report extraction completion to the Gardener (the Brain).

        The Gardener decides what happens next: synthesis, enrichment, proactive checks.
        Extraction is a pure worker -- it no longer orchestrates downstream processing.
        """
        if not self.gardener_service:
            print("[Extraction] Gardener service not available, skipping post-extraction", flush=True)
            return

        try:
            print(f"[Extraction] Reporting extraction complete to Gardener for {recording_id}", flush=True)
            await self.gardener_service.on_extraction_complete(recording_id)
        except Exception as e:
            import traceback
            print(f"[Extraction] ERROR - on_extraction_complete failed: {e}", flush=True)
            print(f"[Extraction] Traceback: {traceback.format_exc()}", flush=True)
