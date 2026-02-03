"""Gardener Agent Tools - Tool implementations for event-driven knowledge gardening.

These tools allow the gardener agent to:
- Read and search transcripts
- Get current brain state
- Update themes, tensions, and facts
- Create connections between concepts
- Assess understanding confidence
"""

from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from src.models.database import SupabaseClient
    from src.services.knowledge_graph import KnowledgeGraphService
    from src.models.company_state import CompanyState, SourceQualityProfile, SourceType


class TranscriptSnippet(BaseModel):
    """A snippet from a transcript search result."""
    recording_id: str
    recording_origin: str
    text: str
    start_time: float
    speaker_id: str | None = None
    relevance_score: float = 0.0


class ConfidenceAssessment(BaseModel):
    """Assessment of understanding confidence for a topic."""
    topic: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_count: int
    last_mentioned: datetime | None = None
    gaps: list[str] = Field(default_factory=list)
    reasoning: str = ""


class GardenerToolResult(BaseModel):
    """Result from a gardener tool execution."""
    success: bool
    data: Any = None
    error: str | None = None


class GardenerAgentTools:
    """Tool implementations for the gardener agent.

    These tools provide the gardener with the ability to:
    - Read transcripts and search for patterns
    - Query and update the company brain state
    - Crystallize facts from evidence
    - Create connections between concepts
    """

    def __init__(
        self,
        supabase: "SupabaseClient",
        knowledge_graph: "KnowledgeGraphService",
        get_state_fn: Any,  # async callable to get CompanyState
        save_state_fn: Any,  # async callable to save CompanyState
        source_type: "SourceType | None" = None,  # Current source type for modulation
        source_profile: "SourceQualityProfile | None" = None,  # Quality profile for modulation
    ) -> None:
        self.supabase = supabase
        self.knowledge_graph = knowledge_graph
        self._get_state = get_state_fn
        self._save_state = save_state_fn
        self.source_type = source_type
        self.source_profile = source_profile

    def _modulate_confidence(self, raw_confidence: float) -> float:
        """Apply source reliability modulation to confidence if profile available."""
        if not self.source_profile:
            return raw_confidence

        # Geometric mean balances extraction confidence with source reliability
        modulated = (raw_confidence * self.source_profile.base_reliability) ** 0.5

        # Cold start penalty for unknown sources
        if self.source_profile.signal_count < 10:
            cold_start_factor = 0.7 + 0.3 * (self.source_profile.signal_count / 10)
            modulated *= cold_start_factor

        return max(0.1, min(0.95, modulated))

    # -------------------------------------------------------------------------
    # Reading Tools
    # -------------------------------------------------------------------------

    async def read_transcripts(self, recording_ids: list[str]) -> GardenerToolResult:
        """Read full transcript content from specific recordings.

        Args:
            recording_ids: List of recording IDs to read

        Returns:
            List of transcripts with full text content
        """
        try:
            transcripts = []
            for recording_id in recording_ids:
                # Get recording metadata
                recording_result = await self.supabase.client.table("recordings").select(
                    "id, origin, created_at"
                ).eq("id", recording_id).single().execute()

                if not recording_result.data:
                    continue

                recording = recording_result.data

                # Get transcript segments
                segments_result = await self.supabase.client.table("transcript_segments").select(
                    "id, text, start_time, end_time, speaker_id"
                ).eq("recording_id", recording_id).order("start_time").execute()

                segments = segments_result.data or []
                full_text = " ".join(s.get("text", "") for s in segments)

                transcripts.append({
                    "recording_id": recording_id,
                    "origin": recording.get("origin", "Unknown"),
                    "created_at": recording.get("created_at"),
                    "segments": segments,
                    "full_text": full_text,
                })

            return GardenerToolResult(success=True, data=transcripts)
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def search_transcripts(self, query: str, limit: int = 10) -> GardenerToolResult:
        """Search across all transcripts for relevant content.

        Args:
            query: Search query
            limit: Maximum number of results

        Returns:
            List of transcript snippets matching the query
        """
        try:
            # Use text search on transcript_segments
            result = await self.supabase.client.table("transcript_segments").select(
                "id, recording_id, text, start_time, speaker_id"
            ).ilike("text", f"%{query}%").limit(limit).execute()

            segments = result.data or []

            # Get recording origins for context
            recording_ids = list(set(s.get("recording_id") for s in segments if s.get("recording_id")))
            recording_map = {}

            if recording_ids:
                recordings_result = await self.supabase.client.table("recordings").select(
                    "id, origin"
                ).in_("id", recording_ids).execute()
                recording_map = {r["id"]: r.get("origin", "Unknown") for r in (recordings_result.data or [])}

            snippets = [
                TranscriptSnippet(
                    recording_id=s.get("recording_id", ""),
                    recording_origin=recording_map.get(s.get("recording_id", ""), "Unknown"),
                    text=s.get("text", ""),
                    start_time=s.get("start_time", 0.0),
                    speaker_id=s.get("speaker_id"),
                ).model_dump()
                for s in segments
            ]

            return GardenerToolResult(success=True, data=snippets)
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def get_brain_state(self) -> GardenerToolResult:
        """Get current company brain state including themes, tensions, facts.

        Returns:
            Current CompanyState as a dict
        """
        try:
            state = await self._get_state()
            return GardenerToolResult(success=True, data={
                "active_themes": [t.model_dump() for t in state.active_themes],
                "open_tensions": [t.model_dump() for t in state.open_tensions],
                "facts": [f.model_dump() for f in state.facts],
                "predictions": [p.model_dump() for p in state.predictions],
                "trajectory": state.trajectory.model_dump(),
                "meta_narrative": state.meta_narrative,
                "confidence": state.confidence,
            })
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    # -------------------------------------------------------------------------
    # Theme Tools
    # -------------------------------------------------------------------------

    async def update_theme(self, theme_id: str, updates: dict[str, Any]) -> GardenerToolResult:
        """Update an existing theme with new evidence or status.

        Args:
            theme_id: ID of the theme to update
            updates: Dictionary of fields to update (confidence, status, evidence, summary)

        Returns:
            Updated theme
        """
        try:
            state = await self._get_state()
            now = datetime.now(timezone.utc)

            for theme in state.active_themes:
                if theme.id == theme_id:
                    if "confidence" in updates:
                        theme.confidence = updates["confidence"]
                    if "status" in updates:
                        theme.status = updates["status"]
                    if "summary" in updates:
                        theme.summary = updates["summary"]
                    if "evidence" in updates:
                        for e in updates["evidence"]:
                            if e not in theme.evidence:
                                theme.evidence.append(e)
                        theme.evidence = theme.evidence[-20:]  # Keep last 20
                    theme.last_reinforced = now

                    await self._save_state(state)
                    return GardenerToolResult(success=True, data=theme.model_dump())

            return GardenerToolResult(success=False, error=f"Theme {theme_id} not found")
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def add_theme(
        self,
        label: str,
        summary: str,
        evidence: list[str],
        confidence: float = 0.5,
    ) -> GardenerToolResult:
        """Add a new theme that's emerging from the data.

        Args:
            label: Short theme label
            summary: What this theme represents
            evidence: Recording IDs supporting this theme
            confidence: Initial confidence (0.0-1.0)

        Returns:
            Created theme
        """
        try:
            from src.models.company_state import Theme

            state = await self._get_state()
            now = datetime.now(timezone.utc)

            theme = Theme(
                id=f"theme_{uuid4().hex[:8]}",
                label=label,
                summary=summary,
                evidence=evidence,
                first_detected=now,
                last_reinforced=now,
                confidence=confidence,
                status="emerging",
            )

            state.active_themes.append(theme)
            await self._save_state(state)

            # Sync to graph
            await self.knowledge_graph.create_or_update_theme(
                theme_id=theme.id,
                label=theme.label,
                summary=theme.summary,
                confidence=theme.confidence,
                status=theme.status,
            )

            return GardenerToolResult(success=True, data=theme.model_dump())
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def resolve_theme(self, theme_id: str, reason: str) -> GardenerToolResult:
        """Mark a theme as resolved/faded.

        Args:
            theme_id: ID of the theme to resolve
            reason: Why the theme is being resolved

        Returns:
            Updated theme
        """
        try:
            state = await self._get_state()

            for theme in state.active_themes:
                if theme.id == theme_id:
                    theme.status = "resolved"
                    await self._save_state(state)
                    return GardenerToolResult(success=True, data={
                        "theme_id": theme_id,
                        "status": "resolved",
                        "reason": reason,
                    })

            return GardenerToolResult(success=False, error=f"Theme {theme_id} not found")
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    # -------------------------------------------------------------------------
    # Tension Tools
    # -------------------------------------------------------------------------

    async def add_tension(
        self,
        description: str,
        signals: list[str],
        severity: str = "medium",
        related_themes: list[str] | None = None,
    ) -> GardenerToolResult:
        """Add a detected tension between competing priorities.

        Args:
            description: Brief description of the tension
            signals: Evidence signals (recording IDs or descriptions)
            severity: low, medium, high, critical
            related_themes: Theme IDs related to this tension

        Returns:
            Created tension
        """
        try:
            from src.models.company_state import Tension, TensionSignal, TensionSeverity, TensionStatus

            state = await self._get_state()
            now = datetime.now(timezone.utc)

            tension_signals = [
                TensionSignal(source=s, signal=s, timestamp=now)
                for s in signals
            ]

            tension = Tension(
                id=f"tension_{uuid4().hex[:8]}",
                description=description,
                signals=tension_signals,
                severity=TensionSeverity(severity),
                status=TensionStatus.ACTIVE,
                first_detected=now,
                last_updated=now,
                related_themes=related_themes or [],
            )

            state.open_tensions.append(tension)
            await self._save_state(state)

            # Sync to graph
            await self.knowledge_graph.create_or_update_tension(
                tension_id=tension.id,
                description=tension.description,
                severity=tension.severity.value,
                status=tension.status.value,
            )

            return GardenerToolResult(success=True, data=tension.model_dump())
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def resolve_tension(self, tension_id: str, resolution: str) -> GardenerToolResult:
        """Mark a tension as resolved.

        Args:
            tension_id: ID of the tension to resolve
            resolution: How/why the tension was resolved

        Returns:
            Updated tension
        """
        try:
            from src.models.company_state import TensionStatus

            state = await self._get_state()

            for tension in state.open_tensions:
                if tension.id == tension_id:
                    tension.status = TensionStatus.RESOLVED
                    tension.potential_resolution = resolution
                    tension.last_updated = datetime.now(timezone.utc)
                    await self._save_state(state)
                    return GardenerToolResult(success=True, data={
                        "tension_id": tension_id,
                        "status": "resolved",
                        "resolution": resolution,
                    })

            return GardenerToolResult(success=False, error=f"Tension {tension_id} not found")
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    # -------------------------------------------------------------------------
    # Fact Tools
    # -------------------------------------------------------------------------

    async def crystallize_fact(
        self,
        category: str,
        key: str,
        value: str | list[str],
        evidence: list[str],
        confidence: float = 0.7,
    ) -> GardenerToolResult:
        """Save a concrete fact discovered from transcripts.

        Only crystallize facts with confidence > 0.7. The category is LLM-determined
        based on content (tech_stack, team, process, product, domain, etc).

        If source_profile is set, confidence is modulated by source reliability.

        Args:
            category: LLM-determined category
            key: Fact identifier (e.g., 'frontend_framework')
            value: Fact value (e.g., 'React' or ['React', 'TypeScript'])
            evidence: Recording IDs where this was mentioned
            confidence: Confidence level (should be > 0.7)

        Returns:
            Created or updated fact
        """
        try:
            # Apply source-aware confidence modulation if profile is available
            modulated_confidence = self._modulate_confidence(confidence)

            # Check category-specific reliability if available
            if self.source_profile and category in self.source_profile.reliability_by_category:
                category_reliability = self.source_profile.reliability_by_category[category]
                # Further modulate by category-specific reliability
                modulated_confidence = (modulated_confidence * category_reliability) ** 0.5

            # Use the modulated confidence for threshold check
            effective_threshold = 0.7
            if self.source_profile and self.source_profile.signal_count < 10:
                # Stricter threshold for cold start sources
                effective_threshold = 0.75

            if modulated_confidence < effective_threshold:
                return GardenerToolResult(
                    success=False,
                    error=f"Modulated confidence {modulated_confidence:.2f} (raw: {confidence:.2f}) "
                          f"below threshold {effective_threshold:.2f}. "
                          f"Requires more evidence or corroboration from other sources."
                )

            from src.models.company_state import CompanyFact

            state = await self._get_state()
            now = datetime.now(timezone.utc)

            # Check if fact already exists (same category + key)
            existing_fact = None
            for fact in state.facts:
                if fact.category == category and fact.key == key:
                    existing_fact = fact
                    break

            if existing_fact:
                # Update existing fact
                existing_fact.value = value
                # Use modulated confidence for storage
                existing_fact.confidence = max(existing_fact.confidence, modulated_confidence)
                existing_fact.last_seen = now
                existing_fact.mention_count += 1
                for e in evidence:
                    if e not in existing_fact.evidence:
                        existing_fact.evidence.append(e)
                existing_fact.evidence = existing_fact.evidence[-20:]  # Keep last 20

                await self._save_state(state)
                return GardenerToolResult(success=True, data={
                    "action": "updated",
                    "fact": existing_fact.model_dump(),
                    "raw_confidence": confidence,
                    "modulated_confidence": modulated_confidence,
                })
            else:
                # Create new fact with modulated confidence
                new_fact = CompanyFact(
                    id=f"fact_{uuid4().hex[:8]}",
                    category=category,
                    key=key,
                    value=value,
                    confidence=modulated_confidence,
                    evidence=evidence,
                    first_seen=now,
                    last_seen=now,
                    mention_count=1,
                )

                state.facts.append(new_fact)
                await self._save_state(state)
                return GardenerToolResult(success=True, data={
                    "action": "created",
                    "fact": new_fact.model_dump(),
                    "raw_confidence": confidence,
                    "modulated_confidence": modulated_confidence,
                })
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    async def create_connection(
        self,
        source_id: str,
        target_id: str,
        relationship: str,
        reasoning: str,
    ) -> GardenerToolResult:
        """Create a relationship between concepts in the graph.

        Args:
            source_id: Source node ID
            target_id: Target node ID
            relationship: Relationship type (RELATES_TO, IMPACTS, DEPENDS_ON, etc.)
            reasoning: Why this connection exists (evidence-based)

        Returns:
            Created connection
        """
        try:
            await self.knowledge_graph.create_cross_connection(
                source_id=source_id,
                target_id=target_id,
                relationship=relationship,
            )

            return GardenerToolResult(success=True, data={
                "source_id": source_id,
                "target_id": target_id,
                "relationship": relationship,
                "reasoning": reasoning,
            })
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    # -------------------------------------------------------------------------
    # Assessment Tools
    # -------------------------------------------------------------------------

    async def assess_understanding(self, topic: str) -> GardenerToolResult:
        """Evaluate confidence in understanding a topic.

        Searches for evidence about the topic and returns a confidence assessment.

        Args:
            topic: Topic to assess understanding of

        Returns:
            ConfidenceAssessment with confidence score and gaps
        """
        try:
            # Search transcripts for topic mentions
            search_result = await self.search_transcripts(topic, limit=20)

            if not search_result.success:
                return GardenerToolResult(success=False, error=search_result.error)

            snippets = search_result.data or []
            evidence_count = len(snippets)

            # Get related facts
            state = await self._get_state()
            related_facts = [
                f for f in state.facts
                if topic.lower() in f.key.lower() or topic.lower() in str(f.value).lower()
            ]

            # Calculate confidence based on evidence
            if evidence_count == 0:
                confidence = 0.0
                gaps = [f"No transcript mentions of '{topic}'"]
            elif evidence_count < 3:
                confidence = 0.3
                gaps = [f"Only {evidence_count} mentions - need more evidence"]
            elif evidence_count < 7:
                confidence = 0.5
                gaps = []
            else:
                confidence = 0.7 + min(0.3, evidence_count * 0.02)
                confidence = min(confidence, 1.0)
                gaps = []

            # Boost confidence if we have crystallized facts
            if related_facts:
                confidence = min(confidence + 0.1, 1.0)

            last_mentioned = None
            if snippets:
                # Get most recent recording date
                recording_ids = list(set(s.get("recording_id") for s in snippets))
                if recording_ids:
                    recordings = await self.supabase.client.table("recordings").select(
                        "created_at"
                    ).in_("id", recording_ids).order("created_at", desc=True).limit(1).execute()
                    if recordings.data:
                        last_mentioned = datetime.fromisoformat(
                            recordings.data[0]["created_at"].replace("Z", "+00:00")
                        )

            assessment = ConfidenceAssessment(
                topic=topic,
                confidence=confidence,
                evidence_count=evidence_count,
                last_mentioned=last_mentioned,
                gaps=gaps,
                reasoning=f"Found {evidence_count} transcript mentions and {len(related_facts)} related facts",
            )

            return GardenerToolResult(success=True, data=assessment.model_dump())
        except Exception as e:
            return GardenerToolResult(success=False, error=str(e))

    # -------------------------------------------------------------------------
    # Tool Definitions for LLM
    # -------------------------------------------------------------------------

    @staticmethod
    def get_tool_definitions() -> list[dict[str, Any]]:
        """Get tool definitions for the LLM."""
        return [
            {
                "name": "read_transcripts",
                "description": "Read full transcript content from specific recordings. Use when you need the complete text from known recordings.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "recording_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of recording IDs to read"
                        }
                    },
                    "required": ["recording_ids"]
                }
            },
            {
                "name": "search_transcripts",
                "description": "Search across all transcripts for relevant content. Use when looking for mentions of topics, concepts, or patterns.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query to find in transcripts"
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of results (default: 10)",
                            "default": 10
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "get_brain_state",
                "description": "Get current company brain state including themes, tensions, facts, and predictions.",
                "input_schema": {
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            },
            {
                "name": "update_theme",
                "description": "Update an existing theme with new evidence or status.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "theme_id": {
                            "type": "string",
                            "description": "ID of the theme to update"
                        },
                        "updates": {
                            "type": "object",
                            "description": "Fields to update: confidence (0-1), status (active/emerging/fading/resolved), summary, evidence (list of recording IDs)"
                        }
                    },
                    "required": ["theme_id", "updates"]
                }
            },
            {
                "name": "add_theme",
                "description": "Add a new theme that's emerging from the data. Only add themes with clear evidence.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "label": {
                            "type": "string",
                            "description": "Short theme label"
                        },
                        "summary": {
                            "type": "string",
                            "description": "What this theme represents"
                        },
                        "evidence": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Recording IDs supporting this theme"
                        },
                        "confidence": {
                            "type": "number",
                            "description": "Initial confidence (0.0-1.0)",
                            "default": 0.5
                        }
                    },
                    "required": ["label", "summary", "evidence"]
                }
            },
            {
                "name": "resolve_theme",
                "description": "Mark a theme as resolved/faded when it's no longer active.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "theme_id": {
                            "type": "string",
                            "description": "ID of the theme to resolve"
                        },
                        "reason": {
                            "type": "string",
                            "description": "Why the theme is being resolved"
                        }
                    },
                    "required": ["theme_id", "reason"]
                }
            },
            {
                "name": "add_tension",
                "description": "Add a detected tension between competing priorities.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "description": {
                            "type": "string",
                            "description": "Brief description of the tension"
                        },
                        "signals": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Evidence signals (recording IDs or descriptions)"
                        },
                        "severity": {
                            "type": "string",
                            "enum": ["low", "medium", "high", "critical"],
                            "description": "Tension severity",
                            "default": "medium"
                        },
                        "related_themes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Theme IDs related to this tension"
                        }
                    },
                    "required": ["description", "signals"]
                }
            },
            {
                "name": "resolve_tension",
                "description": "Mark a tension as resolved.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "tension_id": {
                            "type": "string",
                            "description": "ID of the tension to resolve"
                        },
                        "resolution": {
                            "type": "string",
                            "description": "How/why the tension was resolved"
                        }
                    },
                    "required": ["tension_id", "resolution"]
                }
            },
            {
                "name": "crystallize_fact",
                "description": "Save a concrete fact discovered from transcripts. Only crystallize facts with confidence > 0.7. The category is determined by you based on the content (tech_stack, team, process, product, domain, etc).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": "Category you determine: tech_stack, team, process, product, domain, etc."
                        },
                        "key": {
                            "type": "string",
                            "description": "Fact identifier (e.g., 'frontend_framework', 'team_size')"
                        },
                        "value": {
                            "oneOf": [
                                {"type": "string"},
                                {"type": "array", "items": {"type": "string"}}
                            ],
                            "description": "Fact value (e.g., 'React' or ['React', 'TypeScript'])"
                        },
                        "evidence": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Recording IDs where this was mentioned"
                        },
                        "confidence": {
                            "type": "number",
                            "description": "Confidence level (must be > 0.7)",
                            "minimum": 0.7,
                            "maximum": 1.0
                        }
                    },
                    "required": ["category", "key", "value", "evidence", "confidence"]
                }
            },
            {
                "name": "create_connection",
                "description": "Create a relationship between concepts in the graph. Use sparingly and only with clear evidence.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "source_id": {
                            "type": "string",
                            "description": "Source node ID"
                        },
                        "target_id": {
                            "type": "string",
                            "description": "Target node ID"
                        },
                        "relationship": {
                            "type": "string",
                            "description": "Relationship type (RELATES_TO, IMPACTS, DEPENDS_ON, etc.)"
                        },
                        "reasoning": {
                            "type": "string",
                            "description": "Why this connection exists (evidence-based)"
                        }
                    },
                    "required": ["source_id", "target_id", "relationship", "reasoning"]
                }
            },
            {
                "name": "assess_understanding",
                "description": "Evaluate confidence in understanding a topic. Use to identify gaps in knowledge.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "topic": {
                            "type": "string",
                            "description": "Topic to assess understanding of"
                        }
                    },
                    "required": ["topic"]
                }
            },
            {
                "name": "stop_exploration",
                "description": "Stop exploration when you've gathered enough information or are experiencing diminishing returns.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": "Why you're stopping (e.g., 'gathered sufficient evidence', 'diminishing returns', 'scope complete')"
                        },
                        "summary": {
                            "type": "string",
                            "description": "Brief summary of what was learned"
                        }
                    },
                    "required": ["reason", "summary"]
                }
            }
        ]
