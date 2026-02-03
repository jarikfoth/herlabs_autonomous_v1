"""Knowledge Gardener - The Intelligence Layer.

This service maintains the living model of organizational knowledge.
It synthesizes raw extractions into a holistic understanding,
maintains the knowledge graph (themes, tensions, pruning),
and generates an attention manifest for extraction focus.
"""

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.company_state import (
    AttentionManifest,
    CompanyFact,
    CompanyState,
    DashboardContent,
    DashboardSection,
    DashboardSectionType,
    DecisionFollowUp,
    DigestActionItem,
    DigestDecision,
    DigestOpenItem,
    EnrichedDecision,
    GardenerEvent,
    Prediction,
    ProactiveEvent,
    Shift,
    Signal,
    SourceGuidance,
    SourceMetadata,
    SourceQualityProfile,
    SourceType,
    SynthesisEvent,
    Tension,
    TensionSeverity,
    TensionSignal,
    TensionStatus,
    Theme,
    Trajectory,
    TrajectoryDirection,
    WeeklyDigest,
)
from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.services.knowledge_graph import KnowledgeGraphService
from src.utils.prompts import (
    DECISION_ENRICHMENT_PROMPT,
    GARDENER_AGENT_EVENT_PROMPT,
    GARDENER_AGENT_SYSTEM_PROMPT,
    INCREMENTAL_SYNTHESIS_PROMPT,
    REFLECTION_PROMPT,
    SOURCE_AWARE_SYNTHESIS_CONTEXT,
    SOURCE_REASONING_COLD_START,
    SOURCE_REASONING_HIGH_RELIABILITY,
    SOURCE_REASONING_LOW_RELIABILITY,
    SOURCE_REASONING_MEDIUM_RELIABILITY,
    SOURCE_RELIABILITY_BY_CATEGORY,
    SYNTHESIS_SYSTEM_PROMPT,
    SYNTHESIS_UPDATE_PROMPT,
)


DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"

# Cache settings
DASHBOARD_CACHE_TTL_SECONDS = 60
STATE_TABLE = "company_state"

# Reflection trigger: after every N recordings
REFLECTION_RECORDING_INTERVAL = 5

# Signal processing threshold
SIGNAL_BUFFER_THRESHOLD = 10

# Agent loop limits
MAX_AGENT_TURNS = 10
DIMINISHING_RETURNS_THRESHOLD = 3  # Stop if last N tool calls yielded nothing new


class KnowledgeGardener:
    """The Knowledge Gardener - maintains holistic company understanding and graph health."""

    def __init__(
        self,
        settings: Settings,
        knowledge_graph: KnowledgeGraphService,
    ) -> None:
        self.settings = settings
        self.knowledge_graph = knowledge_graph
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-opus-4-5-20251101"
        self.supabase: SupabaseClient | None = None

        # Per-org caches keyed by org_id
        self._dashboard_cache: dict[str, DashboardContent] = {}
        self._dashboard_cache_time: dict[str, datetime] = {}

        # In-memory cache for weekly digest (keyed by (org_id, days))
        self._digest_cache: dict[tuple[str, int], WeeklyDigest] = {}
        self._digest_cache_time: dict[tuple[str, int], datetime] = {}

        # Track recordings since last reflection (per org)
        self._recordings_since_reflection: dict[str, int] = {}

        # Signal buffer for feedback loop from chat/retrieval
        self._signal_buffer: list[Signal] = []

    @property
    def org_id(self) -> str:
        """Get current org_id from context or fall back to default."""
        return OrgContext.get_optional() or DEFAULT_ORG_ID

    async def connect(self) -> None:
        """Initialize database connections."""
        self.supabase = SupabaseClient(self.settings)
        await self.supabase.connect()
        await self._ensure_state_table()

    async def _ensure_state_table(self) -> None:
        """Ensure company state exists in database for this org."""
        if not self.supabase:
            return

        try:
            result = await self.supabase.client.table(STATE_TABLE).select("organization_id").eq("organization_id", self.org_id).execute()
            if not result.data:
                initial_state = CompanyState(
                    id=self.org_id,
                    organization_id=self.org_id,
                    last_updated=datetime.now(timezone.utc),
                )
                await self.supabase.client.table(STATE_TABLE).insert({
                    "organization_id": self.org_id,
                    "state": initial_state.model_dump_json(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).execute()
                print(f"[Gardener] Created initial company state for org {self.org_id}", flush=True)
        except Exception as e:
            print(f"[Gardener] Warning: Could not ensure state table: {e}", flush=True)

    # -------------------------------------------------------------------------
    # Signal Ingestion & Processing (Brain feedback loop)
    # -------------------------------------------------------------------------

    def ingest_signal(self, signal: Signal) -> None:
        """Buffer a signal from chat, retrieval, or extraction.

        Auto-processes when buffer reaches threshold.
        """
        self._signal_buffer.append(signal)
        print(f"[Gardener] Ingested signal: {signal.source}/{signal.signal_type} "
              f"(buffer size: {len(self._signal_buffer)})", flush=True)

    async def _process_signals(self) -> None:
        """Process buffered signals to update attention manifest."""
        if not self._signal_buffer:
            return

        signals = self._signal_buffer.copy()
        self._signal_buffer.clear()

        print(f"[Gardener] Processing {len(signals)} buffered signals", flush=True)

        state = await self.get_company_state()
        if not state.attention_manifest:
            state.attention_manifest = AttentionManifest()

        # Group by type
        query_patterns: list[str] = []
        blind_spots: list[str] = []

        for signal in signals:
            if signal.signal_type == "query_pattern":
                query_text = signal.payload.get("query", "")
                if query_text:
                    query_patterns.append(query_text)
            elif signal.signal_type == "retrieval_miss":
                miss_query = signal.payload.get("query", "")
                if miss_query:
                    blind_spots.append(miss_query)

        # Update manifest with deduplicated patterns
        existing_patterns = set(state.attention_manifest.query_patterns)
        for pattern in query_patterns:
            if pattern not in existing_patterns:
                state.attention_manifest.query_patterns.append(pattern)
                existing_patterns.add(pattern)
        state.attention_manifest.query_patterns = state.attention_manifest.query_patterns[-20:]

        existing_spots = set(state.attention_manifest.blind_spots)
        for spot in blind_spots:
            if spot not in existing_spots:
                state.attention_manifest.blind_spots.append(spot)
                existing_spots.add(spot)
        state.attention_manifest.blind_spots = state.attention_manifest.blind_spots[-20:]

        await self.save_company_state(state)
        print(f"[Gardener] Processed signals: {len(query_patterns)} query patterns, "
              f"{len(blind_spots)} blind spots", flush=True)

    # -------------------------------------------------------------------------
    # Source Quality Learning
    # -------------------------------------------------------------------------

    async def update_source_quality(
        self,
        source_type: SourceType,
        signal_type: str,
        category: str | None = None,
        positive: bool = True,
    ) -> None:
        """Update source quality based on a quality signal.

        Signal types:
        - prediction_outcome: A prediction was confirmed/invalidated
        - user_feedback: User gave thumbs up/down on a fact
        - contradiction_resolved: A contradiction was resolved (winning source)

        Args:
            source_type: The type of source receiving the signal
            signal_type: Type of quality signal
            category: Optional category for category-specific reliability
            positive: Whether the signal is positive (confirms quality)
        """
        state = await self.get_company_state()
        source_key = source_type.value

        # Get or create profile
        if source_key not in state.source_quality_profiles:
            state.source_quality_profiles[source_key] = SourceQualityProfile(
                source_type=source_type
            )

        profile = state.source_quality_profiles[source_key]
        now = datetime.now(timezone.utc)

        # Bayesian-style update with decay for old signals
        # New signals have more weight, effect decays with signal count
        decay_factor = 0.95  # Each signal has slightly less impact
        learning_rate = 0.1 * (decay_factor ** min(profile.signal_count, 50))

        # Update base reliability
        target = 1.0 if positive else 0.0
        profile.base_reliability += learning_rate * (target - profile.base_reliability)
        profile.base_reliability = max(0.1, min(0.95, profile.base_reliability))

        # Update category-specific reliability if provided
        if category:
            current = profile.reliability_by_category.get(category, 0.5)
            profile.reliability_by_category[category] = (
                current + learning_rate * (target - current)
            )
            profile.reliability_by_category[category] = max(
                0.1, min(0.95, profile.reliability_by_category[category])
            )

        # Update recency trend (exponential moving average)
        signal_value = 1.0 if positive else -1.0
        alpha = 0.3  # EMA smoothing factor
        profile.recency_trend = alpha * signal_value + (1 - alpha) * profile.recency_trend
        profile.recency_trend = max(-1.0, min(1.0, profile.recency_trend))

        profile.signal_count += 1
        profile.last_signal_at = now

        state.source_quality_profiles[source_key] = profile
        await self.save_company_state(state)

        print(f"[Gardener] Updated source quality for {source_key}: "
              f"reliability={profile.base_reliability:.2f}, "
              f"signals={profile.signal_count}, "
              f"trend={profile.recency_trend:+.2f}", flush=True)

    def get_source_quality_profile(
        self,
        state: CompanyState,
        source_type: SourceType,
    ) -> SourceQualityProfile:
        """Get the quality profile for a source type, creating default if needed."""
        source_key = source_type.value
        if source_key in state.source_quality_profiles:
            return state.source_quality_profiles[source_key]
        return SourceQualityProfile(source_type=source_type)

    def build_source_context(
        self,
        source_metadata: SourceMetadata,
        profile: SourceQualityProfile,
    ) -> str:
        """Build source context string for synthesis prompts."""
        reliability_percent = int(profile.base_reliability * 100)

        # Build category reliability lines
        category_lines = []
        for cat, rel in profile.reliability_by_category.items():
            level = "high" if rel > 0.7 else "low" if rel < 0.4 else "medium"
            category_lines.append(f"  - {cat}: {int(rel * 100)}% ({level})")

        category_reliability = ""
        if category_lines:
            category_reliability = SOURCE_RELIABILITY_BY_CATEGORY.format(
                category_lines="\n".join(category_lines)
            )

        # Select reasoning guidance based on reliability and signal count
        priority_cats = [c for c, r in profile.reliability_by_category.items() if r > 0.7]
        skeptical_cats = [c for c, r in profile.reliability_by_category.items() if r < 0.4]

        if profile.signal_count < 10:
            reasoning_guidance = SOURCE_REASONING_COLD_START
        elif profile.base_reliability > 0.7:
            reasoning_guidance = SOURCE_REASONING_HIGH_RELIABILITY.format(
                priority_categories=", ".join(priority_cats) or "none identified yet"
            )
        elif profile.base_reliability < 0.4:
            reasoning_guidance = SOURCE_REASONING_LOW_RELIABILITY.format(
                skeptical_categories=", ".join(skeptical_cats) or "all categories"
            )
        else:
            reasoning_guidance = SOURCE_REASONING_MEDIUM_RELIABILITY.format(
                priority_categories=", ".join(priority_cats) or "none identified yet",
                skeptical_categories=", ".join(skeptical_cats) or "none identified yet",
            )

        # Add recency trend warning if declining
        if profile.recency_trend < -0.3:
            reasoning_guidance += "\n- WARNING: Recent quality has been DECLINING - verify carefully"

        return SOURCE_AWARE_SYNTHESIS_CONTEXT.format(
            source_type=source_metadata.source_type.value,
            origin_label=source_metadata.origin_label,
            reliability_percent=reliability_percent,
            signal_count=profile.signal_count,
            category_reliability=category_reliability,
            reasoning_guidance=reasoning_guidance,
        )

    def modulate_confidence(
        self,
        raw_confidence: float,
        profile: SourceQualityProfile,
    ) -> float:
        """Apply source reliability modulation to extraction confidence.

        Uses geometric mean to balance extraction confidence with source reliability.
        Applies cold start penalty for unknown sources.
        """
        # Geometric mean balances extraction confidence with source reliability
        modulated = (raw_confidence * profile.base_reliability) ** 0.5

        # Cold start penalty for unknown sources
        if profile.signal_count < 10:
            cold_start_factor = 0.7 + 0.3 * (profile.signal_count / 10)
            modulated *= cold_start_factor

        return max(0.1, min(0.95, modulated))

    async def on_extraction_complete(self, recording_id: str) -> None:
        """Central orchestration point after extraction finishes.

        The Brain decides what happens: synthesis, enrichment, proactive checks.
        """
        print(f"[Gardener] on_extraction_complete({recording_id})", flush=True)

        # 1. Process any buffered signals first
        if len(self._signal_buffer) >= SIGNAL_BUFFER_THRESHOLD:
            await self._process_signals()

        # 2. Incremental synthesis
        await self.synthesize(trigger="extraction", recording_id=recording_id)

        # 3. Decision enrichment
        await self.enrich_decisions(recording_id)

        # 4. Check proactive triggers
        await self._check_proactive_triggers(recording_id)

        # 5. Trigger agent for deeper exploration
        await self.trigger_event(
            event_type="recording_extracted",
            payload={"recording_id": recording_id},
            recording_id=recording_id,
        )

    async def on_engine_cycle_complete(self, org_id: str) -> None:
        """Central orchestration point after Engine processes a chunk window.

        Called by the unified Engine after processing chunks from all devices.
        Similar to on_extraction_complete but without recording_id dependency.

        Args:
            org_id: Organization that was processed
        """
        print(f"[Gardener] on_engine_cycle_complete(org={org_id})", flush=True)

        # 1. Process any buffered signals first
        if len(self._signal_buffer) >= SIGNAL_BUFFER_THRESHOLD:
            await self._process_signals()

        # 2. Incremental synthesis (no recording_id)
        await self.synthesize(trigger="engine_cycle")

        # 3. Trigger agent for deeper exploration
        await self.trigger_event(
            event_type="engine_cycle_complete",
            payload={"org_id": org_id},
        )

        print(f"[Gardener] Engine cycle processing complete for org {org_id}", flush=True)

    # -------------------------------------------------------------------------
    # Event-Driven Agent Architecture
    # -------------------------------------------------------------------------

    async def trigger_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        recording_id: str | None = None,
    ) -> dict[str, Any]:
        """Trigger the gardener agent with an event.

        Event types:
        - recording_extracted: A recording was processed, explore for patterns
        - blind_spot_detected: Chat/retrieval couldn't answer, explore the topic
        - task_agent_gap: Task executor found missing info, crystallize it
        - manual_trigger: User requested full reflection

        Args:
            event_type: Type of event triggering the gardener
            payload: Event-specific data
            recording_id: Associated recording if applicable

        Returns:
            Summary of what the agent discovered/changed
        """
        print(f"[Gardener Agent] Triggered: {event_type}", flush=True)

        # Create event record
        event = GardenerEvent(
            id=f"ge_{uuid4().hex[:8]}",
            event_type=event_type,
            payload=payload,
            recording_id=recording_id,
            created_at=datetime.now(timezone.utc),
        )

        # Run agent loop
        try:
            result = await self._run_agent_loop(event)
            event.processed = True

            # Store event in database for audit
            if self.supabase:
                await self.supabase.insert_gardener_event(
                    event_type=event_type,
                    summary=result.get("summary", "Agent completed"),
                    recording_id=recording_id,
                    metadata={"payload": payload, "result": result},
                )

            return result
        except Exception as e:
            print(f"[Gardener Agent] Error: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return {"error": str(e), "event_type": event_type}

    async def _run_agent_loop(self, event: GardenerEvent) -> dict[str, Any]:
        """Run the agent loop for an event.

        The loop: observe -> think -> act -> assess
        Continues until satisfied or max turns reached.
        """
        from src.services.gardener_tools import GardenerAgentTools

        # Initialize tools
        tools = GardenerAgentTools(
            supabase=self.supabase,
            knowledge_graph=self.knowledge_graph,
            get_state_fn=self.get_company_state,
            save_state_fn=self.save_company_state,
        )

        # Get current state for context
        state = await self.get_company_state()
        state_summary = {
            "themes_count": len(state.active_themes),
            "tensions_count": len(state.open_tensions),
            "facts_count": len(state.facts),
            "recent_themes": [t.label for t in state.active_themes[:5]],
            "meta_narrative": state.meta_narrative,
        }

        # Build initial prompt
        event_prompt = GARDENER_AGENT_EVENT_PROMPT.format(
            event_type=event.event_type,
            payload=json.dumps(event.payload, indent=2, default=str),
            brain_state=json.dumps(state_summary, indent=2),
        )

        messages = [{"role": "user", "content": event_prompt}]

        # Track for diminishing returns
        empty_results_count = 0
        total_actions = 0
        changes_made = []

        for turn in range(MAX_AGENT_TURNS):
            print(f"[Gardener Agent] Turn {turn + 1}/{MAX_AGENT_TURNS}", flush=True)

            # Call Claude with tools
            response = await self.anthropic.messages.create(
                model=self.model,
                max_tokens=4096,
                system=GARDENER_AGENT_SYSTEM_PROMPT,
                messages=messages,
                tools=GardenerAgentTools.get_tool_definitions(),
            )

            # Process response
            assistant_content = []
            tool_results = []
            should_stop = False

            for block in response.content:
                if block.type == "text":
                    assistant_content.append({"type": "text", "text": block.text})

                elif block.type == "tool_use":
                    assistant_content.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })

                    # Execute tool
                    tool_result = await self._execute_agent_tool(tools, block.name, block.input)
                    total_actions += 1

                    # Check if tool yielded useful results
                    if tool_result.get("success") and tool_result.get("data"):
                        empty_results_count = 0
                        if block.name in ["add_theme", "add_tension", "crystallize_fact", "update_theme", "create_connection"]:
                            changes_made.append({
                                "tool": block.name,
                                "data": tool_result.get("data"),
                            })
                    else:
                        empty_results_count += 1

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(tool_result, default=str),
                    })

                    # Check for stop signal
                    if block.name == "stop_exploration":
                        should_stop = True
                        print(f"[Gardener Agent] Stopped: {block.input.get('reason', 'unknown')}", flush=True)

            # Add assistant message
            messages.append({"role": "assistant", "content": assistant_content})

            # Add tool results if any
            if tool_results:
                messages.append({"role": "user", "content": tool_results})

            # Check stopping conditions
            if should_stop:
                break

            if empty_results_count >= DIMINISHING_RETURNS_THRESHOLD:
                print(f"[Gardener Agent] Stopping due to diminishing returns", flush=True)
                break

            if response.stop_reason == "end_turn" and not tool_results:
                print(f"[Gardener Agent] Stopping: no more actions", flush=True)
                break

        # Invalidate caches after agent changes (only for this org)
        if changes_made:
            self._dashboard_cache.pop(self.org_id, None)
            self._dashboard_cache_time.pop(self.org_id, None)
            # Clear digest cache for this org
            keys_to_remove = [k for k in self._digest_cache if k[0] == self.org_id]
            for k in keys_to_remove:
                self._digest_cache.pop(k, None)
                self._digest_cache_time.pop(k, None)

        return {
            "event_type": event.event_type,
            "turns": turn + 1,
            "total_actions": total_actions,
            "changes_made": len(changes_made),
            "changes": changes_made,
            "summary": f"Completed {turn + 1} turns, {total_actions} actions, {len(changes_made)} changes",
        }

    async def _execute_agent_tool(
        self,
        tools: Any,
        tool_name: str,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a tool call from the agent."""
        print(f"[Gardener Agent] Tool: {tool_name}", flush=True)

        try:
            if tool_name == "read_transcripts":
                result = await tools.read_transcripts(tool_input.get("recording_ids", []))
            elif tool_name == "search_transcripts":
                result = await tools.search_transcripts(
                    tool_input.get("query", ""),
                    tool_input.get("limit", 10),
                )
            elif tool_name == "get_brain_state":
                result = await tools.get_brain_state()
            elif tool_name == "update_theme":
                result = await tools.update_theme(
                    tool_input.get("theme_id", ""),
                    tool_input.get("updates", {}),
                )
            elif tool_name == "add_theme":
                result = await tools.add_theme(
                    tool_input.get("label", ""),
                    tool_input.get("summary", ""),
                    tool_input.get("evidence", []),
                    tool_input.get("confidence", 0.5),
                )
            elif tool_name == "resolve_theme":
                result = await tools.resolve_theme(
                    tool_input.get("theme_id", ""),
                    tool_input.get("reason", ""),
                )
            elif tool_name == "add_tension":
                result = await tools.add_tension(
                    tool_input.get("description", ""),
                    tool_input.get("signals", []),
                    tool_input.get("severity", "medium"),
                    tool_input.get("related_themes"),
                )
            elif tool_name == "resolve_tension":
                result = await tools.resolve_tension(
                    tool_input.get("tension_id", ""),
                    tool_input.get("resolution", ""),
                )
            elif tool_name == "crystallize_fact":
                result = await tools.crystallize_fact(
                    tool_input.get("category", ""),
                    tool_input.get("key", ""),
                    tool_input.get("value", ""),
                    tool_input.get("evidence", []),
                    tool_input.get("confidence", 0.7),
                )
            elif tool_name == "create_connection":
                result = await tools.create_connection(
                    tool_input.get("source_id", ""),
                    tool_input.get("target_id", ""),
                    tool_input.get("relationship", "RELATES_TO"),
                    tool_input.get("reasoning", ""),
                )
            elif tool_name == "assess_understanding":
                result = await tools.assess_understanding(tool_input.get("topic", ""))
            elif tool_name == "stop_exploration":
                return {
                    "success": True,
                    "data": {
                        "stopped": True,
                        "reason": tool_input.get("reason", ""),
                        "summary": tool_input.get("summary", ""),
                    }
                }
            else:
                return {"success": False, "error": f"Unknown tool: {tool_name}"}

            return result.model_dump() if hasattr(result, "model_dump") else result
        except Exception as e:
            print(f"[Gardener Agent] Tool error: {e}", flush=True)
            return {"success": False, "error": str(e)}

    async def trigger_blind_spot(self, topic: str, query: str) -> dict[str, Any]:
        """Trigger gardener when chat/retrieval can't answer a question.

        Args:
            topic: The topic that couldn't be answered
            query: The original user query

        Returns:
            Result of agent exploration
        """
        return await self.trigger_event(
            event_type="blind_spot_detected",
            payload={"topic": topic, "query": query},
        )

    async def trigger_task_gap(self, topic: str, task_id: str, content_type: str) -> dict[str, Any]:
        """Trigger gardener when task agent discovers information to crystallize.

        Args:
            topic: Topic the task agent found info about
            task_id: The task that triggered this
            content_type: Type of content found (fact, insight, connection)

        Returns:
            Result of agent exploration
        """
        return await self.trigger_event(
            event_type="task_agent_gap",
            payload={"topic": topic, "task_id": task_id, "content_type": content_type},
        )

    async def _check_proactive_triggers(self, recording_id: str) -> None:
        """Check for conditions that warrant proactive events."""
        state = await self.get_company_state()
        now = datetime.now(timezone.utc)
        new_events: list[ProactiveEvent] = []

        # Critical tension detected
        for tension in state.open_tensions:
            if tension.status == TensionStatus.ACTIVE and tension.severity == TensionSeverity.CRITICAL:
                already_emitted = any(
                    e.event_type == "critical_tension" and e.payload.get("tension_id") == tension.id
                    for e in state.proactive_events
                    if not e.acknowledged
                )
                if not already_emitted:
                    new_events.append(ProactiveEvent(
                        id=f"pe_{uuid4().hex[:8]}",
                        event_type="critical_tension",
                        payload={"tension_id": tension.id, "description": tension.description},
                        created_at=now,
                    ))

        # Prediction due (timeframe mentioned and still pending)
        for prediction in state.predictions:
            if prediction.status == "pending" and prediction.timeframe:
                already_emitted = any(
                    e.event_type == "prediction_due" and e.payload.get("prediction_id") == prediction.id
                    for e in state.proactive_events
                    if not e.acknowledged
                )
                if not already_emitted:
                    new_events.append(ProactiveEvent(
                        id=f"pe_{uuid4().hex[:8]}",
                        event_type="prediction_due",
                        payload={"prediction_id": prediction.id, "prediction": prediction.prediction},
                        created_at=now,
                    ))

        # Repeated blind spots (3+ occurrences)
        if state.attention_manifest and state.attention_manifest.blind_spots:
            from collections import Counter
            spot_counts = Counter(state.attention_manifest.blind_spots)
            for spot, count in spot_counts.items():
                if count >= 3:
                    already_emitted = any(
                        e.event_type == "repeated_blind_spot" and e.payload.get("topic") == spot
                        for e in state.proactive_events
                        if not e.acknowledged
                    )
                    if not already_emitted:
                        new_events.append(ProactiveEvent(
                            id=f"pe_{uuid4().hex[:8]}",
                            event_type="repeated_blind_spot",
                            payload={"topic": spot, "occurrences": count},
                            created_at=now,
                        ))

        if new_events:
            state.proactive_events.extend(new_events)
            # Keep only last 50 events
            state.proactive_events = state.proactive_events[-50:]
            await self.save_company_state(state)
            print(f"[Gardener] Emitted {len(new_events)} proactive events", flush=True)

    async def get_company_state(self, org_id: str | None = None) -> CompanyState:
        """Load the current company state from database for this org."""
        effective_org_id = org_id or self.org_id

        if not self.supabase:
            return CompanyState(id=effective_org_id, organization_id=effective_org_id)

        try:
            result = await self.supabase.client.table(STATE_TABLE).select("state").eq("organization_id", effective_org_id).single().execute()
            if result.data and result.data.get("state"):
                state_json = result.data["state"]
                if isinstance(state_json, str):
                    state = CompanyState.model_validate_json(state_json)
                else:
                    state = CompanyState.model_validate(state_json)
                # Ensure org_id is set correctly
                state.organization_id = effective_org_id
                return state
        except Exception as e:
            print(f"[Gardener] Error loading state for org {effective_org_id}: {e}", flush=True)

        return CompanyState(id=effective_org_id, organization_id=effective_org_id)

    async def save_company_state(self, state: CompanyState) -> None:
        """Persist the company state to database for this org.

        Uses state.organization_id as the authoritative org identifier.
        """
        if not self.supabase:
            return

        # Use the state's organization_id (should be set by caller)
        org_id = state.organization_id or self.org_id
        state.last_updated = datetime.now(timezone.utc)
        state.organization_id = org_id

        try:
            await self.supabase.client.table(STATE_TABLE).upsert({
                "organization_id": org_id,
                "state": state.model_dump_json(),
                "updated_at": state.last_updated.isoformat(),
            }).execute()
            print(f"[Gardener] Saved company state for org {org_id}", flush=True)
        except Exception as e:
            print(f"[Gardener] Error saving state for org {org_id}: {e}", flush=True)

    async def synthesize(
        self,
        trigger: str = "manual",
        recording_id: str | None = None,
        force_full: bool = False,
        org_id: str | None = None,
    ) -> tuple[CompanyState, str]:
        """Run synthesis to update company understanding.

        After synthesis, writes Theme/Tension nodes to graph and updates
        the attention manifest for extraction focus.

        Args:
            trigger: What triggered this synthesis
            recording_id: Optional recording ID for incremental synthesis
            force_full: Force full synthesis instead of incremental
            org_id: Override org_id for this request (for multi-tenant support)
        """
        effective_org_id = org_id or self.org_id
        start_time = time.time()
        print(f"[Gardener] Starting synthesis (trigger={trigger}, recording={recording_id}, org_id={effective_org_id})", flush=True)

        current_state = await self.get_company_state(org_id=effective_org_id)

        # Gather data from all stores (Supabase + Neo4j)
        recent_data = await self._gather_recent_data(org_id=effective_org_id)
        graph_context = await self._gather_graph_context(org_id=effective_org_id)

        # Decide synthesis strategy
        if force_full or not current_state.active_themes:
            changes_summary = await self._full_synthesis(current_state, recent_data, graph_context)
        elif recording_id:
            changes_summary = await self._incremental_synthesis(
                current_state, recording_id, recent_data, graph_context
            )
        else:
            changes_summary = await self._update_synthesis(current_state, recent_data, graph_context)

        # Record synthesis event
        synthesis_event = SynthesisEvent(
            id=f"synth_{uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc),
            trigger=trigger,
            recording_id=recording_id,
            changes_summary=changes_summary,
        )
        current_state.synthesis_history.append(synthesis_event)

        if len(current_state.synthesis_history) > 50:
            current_state.synthesis_history = current_state.synthesis_history[-50:]

        # Write Theme/Tension nodes to Neo4j graph (Phase 2)
        await self._sync_state_to_graph(current_state)

        # Update attention manifest (Phase 5)
        await self._update_attention_manifest(current_state)

        # Save updated state (uses effective_org_id via current_state.organization_id)
        current_state.organization_id = effective_org_id
        await self.save_company_state(current_state)

        # Invalidate caches for this org
        self._dashboard_cache.pop(effective_org_id, None)
        self._dashboard_cache_time.pop(effective_org_id, None)
        # Clear digest cache for this org
        keys_to_remove = [k for k in self._digest_cache if k[0] == effective_org_id]
        for k in keys_to_remove:
            self._digest_cache.pop(k, None)
            self._digest_cache_time.pop(k, None)

        # Track recordings for reflection trigger (per org)
        if recording_id:
            self._recordings_since_reflection[effective_org_id] = self._recordings_since_reflection.get(effective_org_id, 0) + 1
            if self._recordings_since_reflection[effective_org_id] >= REFLECTION_RECORDING_INTERVAL:
                print(f"[Gardener] {self._recordings_since_reflection[effective_org_id]} recordings since last reflection for org {effective_org_id}, scheduling reflection", flush=True)
                # Run reflection asynchronously (don't block the synthesis response)
                try:
                    await self.reflect()
                except Exception as e:
                    print(f"[Gardener] Reflection failed (non-blocking): {e}", flush=True)

        duration_ms = int((time.time() - start_time) * 1000)
        print(f"[Gardener] Complete in {duration_ms}ms: {changes_summary}", flush=True)

        return current_state, changes_summary

    # -------------------------------------------------------------------------
    # Data Gathering (Phase 1: reads from ALL stores)
    # -------------------------------------------------------------------------

    async def _gather_recent_data(self, org_id: str | None = None) -> dict[str, Any]:
        """Gather recent topics, decisions, insights from Supabase.

        Args:
            org_id: Override org_id for this request (for multi-tenant support)
        """
        if not self.supabase:
            return {"topics": [], "decisions": [], "insights": [], "recordings": []}

        effective_org_id = org_id or self.org_id
        client = self.supabase.client
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()

        topics_result = await client.table("topics").select(
            "id, label, description, total_mentions, importance_score, last_seen_at"
        ).eq("org_id", effective_org_id).order("last_seen_at", desc=True).limit(20).execute()

        decisions_result = await client.table("insights").select(
            "id, title, summary, timestamp, recording_id"
        ).eq("org_id", effective_org_id).eq("type", "decision").gte("timestamp", week_ago).order("timestamp", desc=True).limit(20).execute()

        insights_result = await client.table("insights").select(
            "id, title, summary, timestamp, recording_id"
        ).eq("org_id", effective_org_id).eq("type", "insight").gte("timestamp", week_ago).order("timestamp", desc=True).limit(20).execute()

        recordings_result = await client.table("recordings").select(
            "id, origin, created_at, status"
        ).eq("org_id", effective_org_id).order("created_at", desc=True).limit(20).execute()

        return {
            "topics": topics_result.data,
            "decisions": decisions_result.data,
            "insights": insights_result.data,
            "recordings": recordings_result.data,
        }

    async def _gather_graph_context(self, org_id: str | None = None) -> dict[str, Any]:
        """Gather context from Neo4j knowledge graph.

        Queries concept nodes, their IMPACTS relationships, recent decisions
        with connections, person entities, and existing concept clusters.

        Args:
            org_id: Override org_id for this request (for multi-tenant support)
        """
        effective_org_id = org_id or self.org_id
        try:
            graph_context = await self.knowledge_graph.get_graph_summary()
            concepts = await self.knowledge_graph.get_all_concepts_with_relationships(org_id=effective_org_id)
            recent_decisions = await self.knowledge_graph.get_recent_decisions_with_context(limit=15, org_id=effective_org_id)
            people = await self.knowledge_graph.get_all_people(org_id=effective_org_id)

            return {
                "summary": graph_context,
                "concepts": concepts,
                "recent_decisions": recent_decisions,
                "people": people,
            }
        except Exception as e:
            print(f"[Gardener] Warning: Could not gather graph context: {e}", flush=True)
            return {"summary": {}, "concepts": [], "recent_decisions": [], "people": []}

    # -------------------------------------------------------------------------
    # Synthesis Methods
    # -------------------------------------------------------------------------

    async def _full_synthesis(
        self, state: CompanyState, recent_data: dict[str, Any], graph_context: dict[str, Any]
    ) -> str:
        """Perform full synthesis from all available data."""
        print("[Gardener] Running full synthesis", flush=True)

        current_state_str = "No previous understanding (first synthesis or reset)"
        if state.active_themes:
            current_state_str = state.model_dump_json(indent=2)

        recent_data_str = json.dumps(recent_data, indent=2, default=str)
        graph_context_str = json.dumps(graph_context, indent=2, default=str)

        prompt = SYNTHESIS_UPDATE_PROMPT.format(
            current_state=current_state_str,
            new_extractions="Full synthesis - analyzing all available data",
            recent_data=recent_data_str,
            graph_context=graph_context_str,
        )

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=4096,
            system=SYNTHESIS_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text
        synthesis_result = self._parse_json_response(content)
        if not synthesis_result:
            return "Synthesis failed: could not parse LLM response"

        self._apply_synthesis_result(state, synthesis_result)
        return synthesis_result.get("changes_summary", "Full synthesis complete")

    async def _update_synthesis(
        self, state: CompanyState, recent_data: dict[str, Any], graph_context: dict[str, Any]
    ) -> str:
        """Perform regular update synthesis."""
        print("[Gardener] Running update synthesis", flush=True)

        current_state_str = state.model_dump_json(indent=2)
        recent_data_str = json.dumps(recent_data, indent=2, default=str)
        graph_context_str = json.dumps(graph_context, indent=2, default=str)

        prompt = SYNTHESIS_UPDATE_PROMPT.format(
            current_state=current_state_str,
            new_extractions="Regular update synthesis",
            recent_data=recent_data_str,
            graph_context=graph_context_str,
        )

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=4096,
            system=SYNTHESIS_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text
        synthesis_result = self._parse_json_response(content)

        if not synthesis_result:
            return "Synthesis failed: could not parse LLM response"

        self._apply_synthesis_result(state, synthesis_result)
        return synthesis_result.get("changes_summary", "Update synthesis complete")

    async def _incremental_synthesis(
        self,
        state: CompanyState,
        recording_id: str,
        recent_data: dict[str, Any],
        graph_context: dict[str, Any],
    ) -> str:
        """Perform incremental synthesis after a new recording extraction."""
        print(f"[Gardener] Running incremental synthesis for recording {recording_id}", flush=True)

        if not self.supabase:
            return "No database connection"

        client = self.supabase.client

        # Fetch recording with source metadata
        recording_result = await client.table("recordings").select(
            "id, origin, created_at, source_type, source_characteristics"
        ).eq("id", recording_id).single().execute()

        topics_result = await client.table("topic_occurrences").select(
            "topics(id, label, description)"
        ).eq("recording_id", recording_id).execute()

        decisions_result = await client.table("insights").select(
            "id, title, summary"
        ).eq("recording_id", recording_id).eq("type", "decision").execute()

        insights_result = await client.table("insights").select(
            "id, title, summary"
        ).eq("recording_id", recording_id).eq("type", "insight").execute()

        tasks_result = await client.table("agent_tasks").select(
            "id, title, description"
        ).eq("recording_id", recording_id).execute()

        current_state_str = state.model_dump_json(indent=2)
        graph_context_str = json.dumps(graph_context, indent=2, default=str)

        topic_labels = []
        for occ in topics_result.data:
            if occ.get("topics"):
                topic_labels.append(occ["topics"].get("label", ""))

        # Build source context if available
        source_context = ""
        recording_data = recording_result.data if recording_result.data else {}
        source_type_str = recording_data.get("source_type", "transcript")
        try:
            source_type = SourceType(source_type_str)
        except ValueError:
            source_type = SourceType.TRANSCRIPT

        source_metadata = SourceMetadata(
            source_id=recording_id,
            source_type=source_type,
            origin_label=recording_data.get("origin", "Unknown"),
            created_at=datetime.now(timezone.utc),
            characteristics=recording_data.get("source_characteristics") or {},
        )
        profile = self.get_source_quality_profile(state, source_type)
        source_context = self.build_source_context(source_metadata, profile)

        prompt = INCREMENTAL_SYNTHESIS_PROMPT.format(
            current_state=current_state_str,
            recording_id=recording_id,
            topics=json.dumps(topic_labels),
            decisions=json.dumps([d["title"] for d in decisions_result.data]),
            insights=json.dumps([i["title"] for i in insights_result.data]),
            tasks=json.dumps([t["title"] for t in tasks_result.data]),
            entities="[]",
            graph_context=graph_context_str,
        )

        # Augment system prompt with source context
        system_prompt = SYNTHESIS_SYSTEM_PROMPT
        if source_context:
            system_prompt = system_prompt + "\n\n" + source_context

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text
        changes = self._parse_json_response(content)

        if not changes:
            return "Incremental synthesis failed: could not parse response"

        self._apply_incremental_changes(state, changes, recording_id)
        return changes.get("changes_summary", "Incremental update complete")

    # -------------------------------------------------------------------------
    # Graph Sync (Phase 2: writes Theme/Tension/Prediction nodes)
    # -------------------------------------------------------------------------

    async def _sync_state_to_graph(self, state: CompanyState) -> None:
        """Write Theme/Tension/Prediction nodes to Neo4j after synthesis.

        The graph is the authoritative store for these nodes.
        company_state JSONB is a cached materialized view for fast API reads.
        """
        try:
            # Write Theme nodes
            for theme in state.active_themes:
                await self.knowledge_graph.create_or_update_theme(
                    theme_id=theme.id,
                    label=theme.label,
                    summary=theme.summary,
                    confidence=theme.confidence,
                    status=theme.status,
                )
                # Link theme to evidence (decisions/insights)
                if theme.evidence:
                    await self.knowledge_graph.link_theme_evidence(
                        theme_id=theme.id,
                        evidence_ids=theme.evidence,
                    )

            # Write Tension nodes
            for tension in state.open_tensions:
                await self.knowledge_graph.create_or_update_tension(
                    tension_id=tension.id,
                    description=tension.description,
                    severity=tension.severity.value,
                    status=tension.status.value,
                )
                # Link tension signals to source recordings
                source_ids = [s.source for s in tension.signals if s.source]
                if source_ids:
                    await self.knowledge_graph.link_tension_signals(
                        tension_id=tension.id,
                        source_ids=source_ids,
                    )

            # Write Prediction nodes
            for prediction in state.predictions:
                await self.knowledge_graph.create_or_update_prediction(
                    prediction_id=prediction.id,
                    prediction=prediction.prediction,
                    reasoning=prediction.reasoning,
                    confidence=prediction.confidence,
                    status=prediction.status,
                )

            print(f"[Gardener] Synced {len(state.active_themes)} themes, "
                  f"{len(state.open_tensions)} tensions, "
                  f"{len(state.predictions)} predictions to graph", flush=True)

        except Exception as e:
            print(f"[Gardener] Warning: Graph sync failed: {e}", flush=True)

    # -------------------------------------------------------------------------
    # Reflection (Phase 3: deep graph maintenance)
    # -------------------------------------------------------------------------

    async def reflect(self) -> dict[str, Any]:
        """Perform deep graph analysis and maintenance.

        This is the gardener's reflection mode - it analyzes the full graph
        for duplicates, stale nodes, orphans, and implicit connections.
        Triggered after every N recordings or via manual API call.
        """
        start_time = time.time()
        print(f"[Gardener] Starting reflection (deep graph maintenance) for org {self.org_id}", flush=True)

        self._recordings_since_reflection[self.org_id] = 0

        # Gather graph summary for the LLM
        graph_summary = await self.knowledge_graph.get_graph_summary()
        duplicate_candidates = await self.knowledge_graph.find_duplicate_concepts()
        stale_nodes = await self.knowledge_graph.find_stale_nodes(days_threshold=14)
        orphan_nodes = await self.knowledge_graph.find_orphan_nodes()

        reflection_input = {
            "graph_summary": graph_summary,
            "duplicate_candidates": duplicate_candidates,
            "stale_nodes": stale_nodes,
            "orphan_nodes": orphan_nodes,
        }

        # Ask LLM what maintenance to perform
        prompt = REFLECTION_PROMPT.format(
            graph_data=json.dumps(reflection_input, indent=2, default=str),
        )

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=2048,
            system=SYNTHESIS_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text
        maintenance_plan = self._parse_json_response(content)

        if not maintenance_plan:
            print("[Gardener] Reflection failed: could not parse maintenance plan", flush=True)
            return {"status": "failed", "reason": "parse_error"}

        # Execute maintenance operations
        results = await self._execute_maintenance(maintenance_plan)

        duration_ms = int((time.time() - start_time) * 1000)
        print(f"[Gardener] Reflection complete in {duration_ms}ms: {results}", flush=True)

        return {
            "status": "complete",
            "duration_ms": duration_ms,
            "operations": results,
        }

    async def _execute_maintenance(self, plan: dict[str, Any]) -> dict[str, int]:
        """Execute the maintenance operations decided by the LLM."""
        results = {
            "concepts_merged": 0,
            "nodes_decayed": 0,
            "orphans_pruned": 0,
            "connections_created": 0,
        }

        # Merge duplicate concepts
        for merge in plan.get("merges", []):
            keep_id = merge.get("keep_id")
            merge_ids = merge.get("merge_ids", [])
            if keep_id and merge_ids:
                try:
                    await self.knowledge_graph.merge_concepts(keep_id, merge_ids)
                    results["concepts_merged"] += len(merge_ids)
                except Exception as e:
                    print(f"[Gardener] Merge failed for {keep_id}: {e}", flush=True)

        # Decay confidence on stale nodes
        if plan.get("decay_stale", False):
            try:
                decayed = await self.knowledge_graph.decay_confidence(days_threshold=14)
                results["nodes_decayed"] = decayed
            except Exception as e:
                print(f"[Gardener] Decay failed: {e}", flush=True)

        # Prune orphans
        if plan.get("prune_orphans", False):
            try:
                pruned = await self.knowledge_graph.prune_orphans()
                results["orphans_pruned"] = pruned
            except Exception as e:
                print(f"[Gardener] Prune failed: {e}", flush=True)

        # Create new connections
        for connection in plan.get("new_connections", []):
            source_id = connection.get("source_id")
            target_id = connection.get("target_id")
            rel_type = connection.get("relationship", "RELATES_TO")
            if source_id and target_id:
                try:
                    await self.knowledge_graph.create_cross_connection(
                        source_id=source_id,
                        target_id=target_id,
                        relationship=rel_type,
                    )
                    results["connections_created"] += 1
                except Exception as e:
                    print(f"[Gardener] Connection failed: {e}", flush=True)

        return results

    # -------------------------------------------------------------------------
    # Attention Manifest (Phase 5: feedback loop to extraction)
    # -------------------------------------------------------------------------

    async def _update_attention_manifest(self, state: CompanyState) -> None:
        """Update the attention manifest based on current themes/tensions.

        The manifest tells extraction what to focus on and what to deprioritize.
        """
        now = datetime.now(timezone.utc)

        # Build watch_for from active themes
        watch_for = []
        for theme in state.active_themes:
            if theme.status == "active":
                watch_for.append(f"updates on {theme.label}")
            elif theme.status == "emerging":
                watch_for.append(f"further signals about {theme.label}")

        # Build tracking_tensions from open tensions
        tracking_tensions = []
        for tension in state.open_tensions:
            if tension.status == TensionStatus.ACTIVE:
                tracking_tensions.append(tension.description)

        # Build entities_of_interest from predictions and themes
        entities_of_interest = []
        for prediction in state.predictions:
            if prediction.status == "pending":
                # Extract key nouns from prediction as entities to watch
                entities_of_interest.append(prediction.prediction[:100])

        # Deprioritize resolved/fading themes
        deprioritize = []
        for theme in state.active_themes:
            if theme.status == "fading":
                deprioritize.append(f"routine mentions of {theme.label}")

        # Incorporate signal data into manifest (Step 7)
        existing_query_patterns: list[str] = []
        existing_blind_spots: list[str] = []
        if state.attention_manifest:
            existing_query_patterns = state.attention_manifest.query_patterns
            existing_blind_spots = state.attention_manifest.blind_spots

        # Add blind spots to watch_for with higher priority (prepend)
        for spot in existing_blind_spots[:3]:
            watch_for.insert(0, f"[BLIND SPOT] {spot}")

        # Add query patterns to watch_for
        for pattern in existing_query_patterns[:3]:
            watch_for.append(f"[USER INTEREST] {pattern}")

        # Build source guidance from quality profiles
        source_guidance: dict[str, SourceGuidance] = {}
        for source_key, profile in state.source_quality_profiles.items():
            try:
                source_type = SourceType(source_key)
            except ValueError:
                continue

            priority_cats = [c for c, r in profile.reliability_by_category.items() if r > 0.7]
            skeptical_cats = [c for c, r in profile.reliability_by_category.items() if r < 0.4]

            # Determine corroboration threshold based on reliability
            if profile.signal_count < 10:
                corroboration = 2  # Cold start needs more confirmation
            elif profile.base_reliability < 0.4:
                corroboration = 3  # Low reliability needs strong corroboration
            elif profile.base_reliability > 0.7:
                corroboration = 1  # High reliability can crystallize faster
            else:
                corroboration = 2  # Medium reliability

            special_instructions = []
            if profile.recency_trend < -0.3:
                special_instructions.append("Recent quality declining - verify carefully")
            if profile.signal_count < 5:
                special_instructions.append("Limited history - treat as provisional")

            source_guidance[source_key] = SourceGuidance(
                source_type=source_type,
                priority_categories=priority_cats,
                skeptical_categories=skeptical_cats,
                corroboration_threshold=corroboration,
                special_instructions=special_instructions,
            )

        state.attention_manifest = AttentionManifest(
            watch_for=watch_for[:15],
            tracking_tensions=tracking_tensions[:5],
            deprioritize=deprioritize[:5],
            entities_of_interest=entities_of_interest[:10],
            query_patterns=existing_query_patterns,
            blind_spots=existing_blind_spots,
            source_guidance=source_guidance,
            updated_at=now,
        )

        print(f"[Gardener] Updated attention manifest: "
              f"{len(watch_for)} watch items, "
              f"{len(tracking_tensions)} tensions tracked, "
              f"{len(source_guidance)} source profiles", flush=True)

    # -------------------------------------------------------------------------
    # Parsing & State Application
    # -------------------------------------------------------------------------

    def _parse_json_response(self, content: str) -> dict[str, Any] | None:
        """Parse JSON from LLM response, handling markdown code blocks."""
        original_content = content

        if "```json" in content:
            content = content.split("```json")[1].split("```")[0]
        elif "```" in content:
            content = content.split("```")[1].split("```")[0]

        try:
            parsed = json.loads(content.strip())
            if not isinstance(parsed, dict):
                print(f"[Gardener] ERROR: Response is not a dict: {type(parsed)}", flush=True)
                return None
            return parsed
        except json.JSONDecodeError as e:
            print(f"[Gardener] ERROR - JSON parse failed: {e}", flush=True)
            print(f"[Gardener] Raw content (first 500 chars): {original_content[:500]}", flush=True)
            return None

    def _apply_synthesis_result(
        self, state: CompanyState, result: dict[str, Any]
    ) -> None:
        """Apply full synthesis result to state."""
        now = datetime.now(timezone.utc)

        if "active_themes" in result:
            state.active_themes = []
            for theme_data in result["active_themes"]:
                theme = Theme(
                    id=theme_data.get("id", f"theme_{uuid4().hex[:8]}"),
                    label=theme_data.get("label", ""),
                    summary=theme_data.get("summary", ""),
                    evidence=theme_data.get("evidence", []),
                    first_detected=now,
                    last_reinforced=now,
                    confidence=theme_data.get("confidence", 0.5),
                    related_tensions=theme_data.get("related_tensions", []),
                    status=theme_data.get("status", "active"),
                )
                state.active_themes.append(theme)

        if "open_tensions" in result:
            state.open_tensions = []
            for tension_data in result["open_tensions"]:
                signals = []
                for sig in tension_data.get("signals", []):
                    signals.append(TensionSignal(
                        source=sig.get("source", ""),
                        signal=sig.get("signal", ""),
                        timestamp=now,
                    ))

                tension = Tension(
                    id=tension_data.get("id", f"tension_{uuid4().hex[:8]}"),
                    description=tension_data.get("description", ""),
                    signals=signals,
                    severity=TensionSeverity(tension_data.get("severity", "medium")),
                    status=TensionStatus(tension_data.get("status", "active")),
                    first_detected=now,
                    last_updated=now,
                    related_themes=tension_data.get("related_themes", []),
                    potential_resolution=tension_data.get("potential_resolution"),
                )
                state.open_tensions.append(tension)

        if "trajectory" in result:
            traj = result["trajectory"]
            state.trajectory = Trajectory(
                direction=TrajectoryDirection(traj.get("direction", "uncertain")),
                summary=traj.get("summary", ""),
                key_drivers=traj.get("key_drivers", []),
                confidence=traj.get("confidence", 0.5),
                last_assessed=now,
            )

        if "recent_shifts" in result:
            state.recent_shifts = []
            for shift_data in result["recent_shifts"]:
                shift = Shift(
                    id=shift_data.get("id", f"shift_{uuid4().hex[:8]}"),
                    description=shift_data.get("description", ""),
                    detected_at=now,
                    from_state=shift_data.get("from_state", ""),
                    to_state=shift_data.get("to_state", ""),
                    significance=shift_data.get("significance", "medium"),
                    evidence=shift_data.get("evidence", []),
                )
                state.recent_shifts.append(shift)

        if "predictions" in result:
            state.predictions = []
            for pred_data in result["predictions"]:
                pred = Prediction(
                    id=pred_data.get("id", f"pred_{uuid4().hex[:8]}"),
                    prediction=pred_data.get("prediction", ""),
                    reasoning=pred_data.get("reasoning", ""),
                    confidence=pred_data.get("confidence", 0.5),
                    made_at=now,
                    timeframe=pred_data.get("timeframe"),
                    status="pending",
                )
                state.predictions.append(pred)

        state.meta_narrative = result.get("meta_narrative", "")
        state.confidence = result.get("overall_confidence", 0.5)

    def _apply_incremental_changes(
        self, state: CompanyState, changes: dict[str, Any], recording_id: str
    ) -> None:
        """Apply incremental changes to state."""
        now = datetime.now(timezone.utc)

        for theme_data in changes.get("themes_to_add", []):
            theme = Theme(
                id=theme_data.get("id", f"theme_{uuid4().hex[:8]}"),
                label=theme_data.get("label", ""),
                summary=theme_data.get("summary", ""),
                evidence=[recording_id],
                first_detected=now,
                last_reinforced=now,
                confidence=theme_data.get("confidence", 0.5),
                status="emerging",
            )
            state.active_themes.append(theme)

        for update in changes.get("themes_to_update", []):
            theme_id = update.get("id")
            updates = update.get("updates", {})
            for theme in state.active_themes:
                if theme.id == theme_id:
                    if "confidence" in updates:
                        theme.confidence = updates["confidence"]
                    if "status" in updates:
                        theme.status = updates["status"]
                    theme.last_reinforced = now
                    if recording_id not in theme.evidence:
                        theme.evidence.append(recording_id)
                    if len(theme.evidence) > 20:
                        theme.evidence = theme.evidence[-20:]
                    break

        theme_ids_to_remove = set(changes.get("themes_to_remove", []))
        state.active_themes = [t for t in state.active_themes if t.id not in theme_ids_to_remove]

        for tension_data in changes.get("tensions_to_add", []):
            tension = Tension(
                id=tension_data.get("id", f"tension_{uuid4().hex[:8]}"),
                description=tension_data.get("description", ""),
                signals=[TensionSignal(
                    source=recording_id,
                    signal=tension_data.get("description", ""),
                    timestamp=now,
                )],
                severity=TensionSeverity(tension_data.get("severity", "medium")),
                status=TensionStatus.ACTIVE,
                first_detected=now,
                last_updated=now,
            )
            state.open_tensions.append(tension)

        tension_ids_to_resolve = set(changes.get("tensions_to_resolve", []))
        for tension in state.open_tensions:
            if tension.id in tension_ids_to_resolve:
                tension.status = TensionStatus.RESOLVED

        active_tensions = [t for t in state.open_tensions if t.status != TensionStatus.RESOLVED]
        resolved_tensions = [t for t in state.open_tensions if t.status == TensionStatus.RESOLVED]
        state.open_tensions = active_tensions + resolved_tensions[-5:]

        for shift_data in changes.get("shifts_to_add", []):
            shift = Shift(
                id=shift_data.get("id", f"shift_{uuid4().hex[:8]}"),
                description=shift_data.get("description", ""),
                detected_at=now,
                from_state=shift_data.get("from_state", ""),
                to_state=shift_data.get("to_state", ""),
                significance=shift_data.get("significance", "medium"),
                evidence=[recording_id],
            )
            state.recent_shifts.append(shift)

        if len(state.recent_shifts) > 20:
            state.recent_shifts = state.recent_shifts[-20:]

        if changes.get("trajectory_update"):
            traj = changes["trajectory_update"]
            state.trajectory = Trajectory(
                direction=TrajectoryDirection(traj.get("direction", state.trajectory.direction.value)),
                summary=traj.get("summary", state.trajectory.summary),
                key_drivers=traj.get("key_drivers", state.trajectory.key_drivers),
                confidence=traj.get("confidence", state.trajectory.confidence),
                last_assessed=now,
            )

        if changes.get("meta_narrative"):
            state.meta_narrative = changes["meta_narrative"]

    # -------------------------------------------------------------------------
    # Weekly Digest (Feature A)
    # -------------------------------------------------------------------------

    async def generate_weekly_digest(self, days: int = 7, force: bool = False, org_id: str | None = None) -> WeeklyDigest:
        """Generate a structured weekly digest/briefing.

        Synthesizes recordings, decisions, tasks, and company state
        into a structured briefing answering: what happened, what's open, what's next.
        Uses in-memory cache (5 min TTL) to avoid redundant LLM calls.

        Args:
            days: Number of days to include in the digest
            force: Bypass cache and regenerate
            org_id: Override org_id for this request (for multi-tenant support)
        """
        effective_org_id = org_id or self.org_id
        print(f"[Digest] org_id={effective_org_id}", flush=True)

        DIGEST_CACHE_TTL = 300  # 5 minutes
        cache_key = (effective_org_id, days)

        # Check cache
        if not force and cache_key in self._digest_cache:
            cache_age = (datetime.now(timezone.utc) - self._digest_cache_time[cache_key]).total_seconds()
            if cache_age < DIGEST_CACHE_TTL:
                print(f"[Gardener] Returning cached digest for org {effective_org_id} ({cache_age:.0f}s old)", flush=True)
                return self._digest_cache[cache_key]

        print(f"[Gardener] Generating weekly digest for org {effective_org_id}, last {days} days", flush=True)

        if not self.supabase:
            return WeeklyDigest(
                period_start=datetime.now(timezone.utc) - timedelta(days=days),
                period_end=datetime.now(timezone.utc),
                meta_summary="No data available",
            )

        client = self.supabase.client
        period_start = datetime.now(timezone.utc) - timedelta(days=days)

        # Gather all recordings from last N days (filtered by org)
        recordings_result = await client.table("recordings").select(
            "id, origin, created_at, status"
        ).eq("org_id", effective_org_id).gte(
            "created_at", period_start.isoformat()
        ).order("created_at", desc=True).execute()

        # Gather decisions from period (filtered by org)
        decisions_result = await client.table("insights").select(
            "id, title, summary, timestamp, recording_id, type"
        ).eq("org_id", effective_org_id).eq("type", "decision").gte(
            "timestamp", period_start.isoformat()
        ).order("timestamp", desc=True).execute()

        # Gather insights from period (filtered by org)
        insights_result = await client.table("insights").select(
            "id, title, summary, timestamp, recording_id, type"
        ).eq("org_id", effective_org_id).eq("type", "insight").gte(
            "timestamp", period_start.isoformat()
        ).order("timestamp", desc=True).execute()

        # Gather tasks from period (filtered by org)
        tasks_result = await client.table("agent_tasks").select(
            "id, title, description, status, recording_id, created_at"
        ).eq("org_id", effective_org_id).gte(
            "created_at", period_start.isoformat()
        ).execute()

        # Get current company state -- project from maintained state instead of re-deriving
        state = await self.get_company_state(org_id=effective_org_id)

        recordings = recordings_result.data or []
        decisions = decisions_result.data or []
        insights = insights_result.data or []
        tasks = tasks_result.data or []

        # V2: Also count processed chunks as activity (web recordings bypass recordings table)
        chunks_result = await client.table("chunks").select(
            "id", count="exact"
        ).eq("org_id", effective_org_id).eq("processed", True).gte(
            "timestamp", period_start.isoformat()
        ).execute()
        chunks_count = chunks_result.count or 0

        # Check for any activity (recordings OR processed chunks)
        total_activity = len(recordings) + chunks_count
        if total_activity == 0 and not decisions and not insights:
            return WeeklyDigest(
                period_start=period_start,
                period_end=datetime.now(timezone.utc),
                meta_summary="No recordings in this period",
                recordings_count=0,
            )

        # Build recording origin map for cross-referencing
        recording_map = {r["id"]: r.get("origin", "Unknown") for r in recordings}

        # -- Project themes from maintained state (no LLM) --
        themes_this_period = [
            {"label": t.label, "summary": t.summary, "status": t.status, "confidence": t.confidence}
            for t in state.active_themes
            if t.status in ("active", "emerging")
        ]

        # -- Project open items from maintained tensions (no LLM) --
        still_open = [
            DigestOpenItem(
                description=t.description,
                first_mentioned=t.first_detected.isoformat()[:10] if t.first_detected else "",
                times_discussed=len(t.signals),
                tension_id=t.id,
            )
            for t in state.open_tensions
            if t.status == TensionStatus.ACTIVE
        ]

        # -- Decisions from raw period data (factual) --
        digest_decisions = [
            DigestDecision(
                title=d.get("title", ""),
                recording_origin=recording_map.get(d.get("recording_id", ""), "Unknown"),
                recording_id=d.get("recording_id", ""),
                date=d.get("timestamp", "")[:10],
            )
            for d in decisions
        ]

        # -- Action items from raw period data (factual) --
        action_items = [
            DigestActionItem(
                title=t.get("title", ""),
                assignee=t.get("assignee"),
                assigned_date=t.get("created_at", "")[:10],
                recording_id=t.get("recording_id", ""),
                status=t.get("status", "no_follow_up"),
            )
            for t in tasks
        ]

        # -- Meta summary: use maintained narrative as base --
        meta_summary = state.meta_narrative or ""

        # -- Suggested agenda: narrow LLM editorial call (only creative part) --
        suggested_agenda: list[str] = []
        try:
            agenda_prompt = (
                f"Given these open tensions and themes, suggest 3-5 agenda items "
                f"for the next leadership meeting. Be specific and actionable.\n\n"
                f"Open tensions: {json.dumps([t.description for t in state.open_tensions if t.status == TensionStatus.ACTIVE], default=str)}\n"
                f"Active themes: {json.dumps([t.label for t in state.active_themes if t.status == 'active'], default=str)}\n"
                f"Recent decisions: {json.dumps([d.get('title', '') for d in decisions[:10]], default=str)}\n\n"
                f"Return a JSON array of strings. No explanation."
            )
            response = await self.anthropic.messages.create(
                model=self.model,
                max_tokens=512,
                messages=[{"role": "user", "content": agenda_prompt}],
            )
            content = response.content[0].text.strip()
            if "```" in content:
                content = content.split("```json")[-1].split("```")[0] if "```json" in content else content.split("```")[1].split("```")[0]
            parsed = json.loads(content.strip())
            if isinstance(parsed, list):
                suggested_agenda = parsed
        except Exception as e:
            print(f"[Gardener] Agenda generation failed (non-blocking): {e}", flush=True)

        digest = WeeklyDigest(
            period_start=period_start,
            period_end=datetime.now(timezone.utc),
            meta_summary=meta_summary,
            decisions_made=digest_decisions,
            still_open=still_open,
            action_items=action_items,
            themes_this_period=themes_this_period,
            suggested_agenda=suggested_agenda,
            recordings_count=len(recordings) + chunks_count,  # V2: include processed chunks
        )

        now = datetime.now(timezone.utc)
        digest.last_refreshed = now

        # Cache the result (keyed by org_id and days)
        self._digest_cache[cache_key] = digest
        self._digest_cache_time[cache_key] = now

        print(f"[Gardener] Digest projected: {len(recordings)} recordings + {chunks_count} chunks = {len(recordings) + chunks_count}, "
              f"{len(digest_decisions)} decisions, {len(still_open)} open items, {len(action_items)} action items", flush=True)

        return digest

    # -------------------------------------------------------------------------
    # Decision Enrichment & Tracking (Feature B)
    # -------------------------------------------------------------------------

    async def get_enriched_decisions(
        self,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        org_id: str | None = None,
    ) -> list[EnrichedDecision]:
        """Get enriched decisions with follow-up tracking.

        Args:
            status: Filter by decision status
            limit: Maximum number of decisions to return
            offset: Offset for pagination
            org_id: Override org_id for this request (for multi-tenant support)
        """
        if not self.supabase:
            return []

        effective_org_id = org_id or self.org_id
        client = self.supabase.client

        query = client.table("insights").select(
            "id, title, summary, timestamp, recording_id, confidence"
        ).eq("org_id", effective_org_id).eq("type", "decision").order("timestamp", desc=True)

        if limit:
            query = query.limit(limit)
        if offset:
            query = query.range(offset, offset + limit - 1)

        result = await query.execute()
        decisions = result.data or []

        # Get recording origins for all decisions
        recording_ids = list(set(d.get("recording_id", "") for d in decisions if d.get("recording_id")))
        recording_map: dict[str, dict] = {}
        if recording_ids:
            recordings_result = await client.table("recordings").select(
                "id, origin, created_at"
            ).in_("id", recording_ids).execute()
            recording_map = {r["id"]: r for r in (recordings_result.data or [])}

        # Get follow-ups from the decision_follow_ups table (if it exists)
        decision_ids = [d["id"] for d in decisions]
        follow_ups_map: dict[str, list[DecisionFollowUp]] = {}

        if decision_ids:
            try:
                follow_ups_result = await client.table("decision_follow_ups").select(
                    "decision_id, recording_id, recording_origin, date, signal, implication"
                ).in_("decision_id", decision_ids).order("date", desc=True).execute()

                for fu in (follow_ups_result.data or []):
                    did = fu["decision_id"]
                    if did not in follow_ups_map:
                        follow_ups_map[did] = []
                    follow_ups_map[did].append(DecisionFollowUp(
                        recording_id=fu.get("recording_id", ""),
                        recording_origin=fu.get("recording_origin", ""),
                        date=fu.get("date", ""),
                        signal=fu.get("signal", ""),
                        implication=fu.get("implication", "on_track"),
                    ))
            except Exception as e:
                # Table may not exist yet - continue without follow-ups
                print(f"[Gardener] Could not fetch follow-ups (table may not exist): {e}", flush=True)

        # Build enriched decisions
        enriched = []
        for d in decisions:
            recording = recording_map.get(d.get("recording_id", ""), {})
            decision_follow_ups = follow_ups_map.get(d["id"], [])

            # Determine status based on follow-ups
            decision_status = "active"
            if any(fu.implication == "completed" for fu in decision_follow_ups):
                decision_status = "completed"
            elif any(fu.implication == "at_risk" for fu in decision_follow_ups):
                decision_status = "at_risk"

            # Filter by requested status
            if status and decision_status != status:
                continue

            confidence_map = {"high": 0.9, "medium": 0.6, "low": 0.3}
            conf_value = confidence_map.get(d.get("confidence", "medium"), 0.6)

            enriched.append(EnrichedDecision(
                id=d["id"],
                title=d.get("title", ""),
                summary=d.get("summary", ""),
                recording_id=d.get("recording_id", ""),
                recording_origin=recording.get("origin", "Unknown"),
                date=d.get("timestamp", "")[:10],
                status=decision_status,
                follow_ups=decision_follow_ups,
                confidence=conf_value,
            ))

        return enriched

    async def get_enriched_decision(self, decision_id: str, org_id: str | None = None) -> EnrichedDecision | None:
        """Get a single enriched decision by ID.

        Args:
            decision_id: The decision ID to fetch
            org_id: Override org_id for this request (for multi-tenant support)
        """
        if not self.supabase:
            return None

        effective_org_id = org_id or self.org_id
        client = self.supabase.client

        result = await client.table("insights").select(
            "id, title, summary, timestamp, recording_id, confidence"
        ).eq("id", decision_id).eq("org_id", effective_org_id).eq("type", "decision").single().execute()

        if not result.data:
            return None

        d = result.data

        # Get recording info
        recording = {}
        if d.get("recording_id"):
            rec_result = await client.table("recordings").select(
                "id, origin, created_at"
            ).eq("id", d["recording_id"]).single().execute()
            recording = rec_result.data or {}

        # Get follow-ups (table may not exist yet)
        follow_ups: list[DecisionFollowUp] = []
        try:
            follow_ups_result = await client.table("decision_follow_ups").select(
                "recording_id, recording_origin, date, signal, implication"
            ).eq("decision_id", decision_id).order("date", desc=True).execute()

            follow_ups = [
                DecisionFollowUp(
                    recording_id=fu.get("recording_id", ""),
                    recording_origin=fu.get("recording_origin", ""),
                    date=fu.get("date", ""),
                    signal=fu.get("signal", ""),
                    implication=fu.get("implication", "on_track"),
                )
                for fu in (follow_ups_result.data or [])
            ]
        except Exception as e:
            print(f"[Gardener] Could not fetch follow-ups: {e}", flush=True)

        # Determine status
        decision_status = "active"
        if any(fu.implication == "completed" for fu in follow_ups):
            decision_status = "completed"
        elif any(fu.implication == "at_risk" for fu in follow_ups):
            decision_status = "at_risk"

        # Get why_context: surrounding transcript segments
        why_context = ""
        if d.get("recording_id"):
            try:
                segments_result = await client.table("transcript_segments").select(
                    "text, start_time"
                ).eq("recording_id", d["recording_id"]).order(
                    "start_time", desc=False
                ).limit(10).execute()
                if segments_result.data:
                    why_context = " ".join(s["text"] for s in segments_result.data[:5])
            except Exception:
                pass

        confidence_map = {"high": 0.9, "medium": 0.6, "low": 0.3}
        conf_value = confidence_map.get(d.get("confidence", "medium"), 0.6)

        return EnrichedDecision(
            id=d["id"],
            title=d.get("title", ""),
            summary=d.get("summary", ""),
            recording_id=d.get("recording_id", ""),
            recording_origin=recording.get("origin", "Unknown"),
            date=d.get("timestamp", "")[:10],
            why_context=why_context,
            status=decision_status,
            follow_ups=follow_ups,
            confidence=conf_value,
        )

    async def enrich_decisions(self, recording_id: str) -> None:
        """Check if new extraction data relates to existing decisions.

        Called after each extraction to detect follow-up signals and superseding.
        """
        if not self.supabase:
            return

        print(f"[Gardener] Enriching decisions from recording {recording_id}", flush=True)
        client = self.supabase.client

        # Get recording info
        recording_result = await client.table("recordings").select(
            "id, origin, created_at"
        ).eq("id", recording_id).single().execute()
        if not recording_result.data:
            return
        recording = recording_result.data

        # Get new data from this recording
        new_topics_result = await client.table("topic_occurrences").select(
            "topics(id, label, description)"
        ).eq("recording_id", recording_id).execute()

        new_insights_result = await client.table("insights").select(
            "id, title, summary, type"
        ).eq("recording_id", recording_id).execute()

        new_decisions = [i for i in (new_insights_result.data or []) if i.get("type") == "decision"]
        new_insights = [i for i in (new_insights_result.data or []) if i.get("type") == "insight"]

        # Get existing decisions (not from this recording)
        existing_result = await client.table("insights").select(
            "id, title, summary, recording_id, timestamp"
        ).eq("type", "decision").neq(
            "recording_id", recording_id
        ).order("timestamp", desc=True).limit(50).execute()

        existing_decisions = existing_result.data or []
        if not existing_decisions:
            print("[Gardener] No existing decisions to check against", flush=True)
            return

        # Format for LLM
        topic_labels = []
        for occ in (new_topics_result.data or []):
            if occ.get("topics"):
                topic_labels.append(occ["topics"].get("label", ""))

        existing_str = json.dumps([{
            "id": d["id"],
            "title": d["title"],
            "summary": d.get("summary", ""),
            "date": d.get("timestamp", "")[:10],
        } for d in existing_decisions], indent=2)

        prompt = DECISION_ENRICHMENT_PROMPT.format(
            existing_decisions=existing_str,
            recording_id=recording_id,
            recording_origin=recording.get("origin", "Unknown"),
            recording_date=recording.get("created_at", "")[:10],
            new_topics=json.dumps(topic_labels),
            new_insights=json.dumps([i["title"] for i in new_insights]),
            new_decisions=json.dumps([d["title"] for d in new_decisions]),
        )

        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=2048,
            system=SYNTHESIS_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )

        content = response.content[0].text
        enrichment_data = self._parse_json_response(content)

        if not enrichment_data:
            print("[Gardener] Decision enrichment failed: could not parse response", flush=True)
            return

        # Process follow-ups
        follow_ups = enrichment_data.get("follow_ups", [])
        for fu in follow_ups:
            decision_id = fu.get("decision_id")
            if not decision_id:
                continue

            try:
                await client.table("decision_follow_ups").insert({
                    "decision_id": decision_id,
                    "recording_id": recording_id,
                    "recording_origin": recording.get("origin", "Unknown"),
                    "date": recording.get("created_at", "")[:10],
                    "signal": fu.get("signal", ""),
                    "implication": fu.get("implication", "on_track"),
                }).execute()
                print(f"[Gardener] Created follow-up for decision {decision_id}: {fu.get('implication')}", flush=True)
            except Exception as e:
                print(f"[Gardener] Failed to create follow-up: {e}", flush=True)

        # Process superseding
        for superseded in enrichment_data.get("superseded", []):
            old_id = superseded.get("old_decision_id")
            if old_id:
                try:
                    await client.table("decision_follow_ups").insert({
                        "decision_id": old_id,
                        "recording_id": recording_id,
                        "recording_origin": recording.get("origin", "Unknown"),
                        "date": recording.get("created_at", "")[:10],
                        "signal": f"Superseded: {superseded.get('reason', '')}",
                        "implication": "modified",
                    }).execute()
                    print(f"[Gardener] Marked decision {old_id} as superseded", flush=True)
                except Exception as e:
                    print(f"[Gardener] Failed to mark superseded: {e}", flush=True)

        print(f"[Gardener] Decision enrichment complete: {len(follow_ups)} follow-ups, "
              f"{len(enrichment_data.get('superseded', []))} superseded", flush=True)

    async def get_digest_context_for_chat(self) -> dict[str, Any]:
        """Get recent digest data for chat context injection (Feature C)."""
        try:
            digest = await self.generate_weekly_digest(days=7)
            return {
                "meta_summary": digest.meta_summary,
                "decisions_made": [d.model_dump() for d in digest.decisions_made[:10]],
                "still_open": [o.model_dump() for o in digest.still_open[:10]],
                "action_items": [a.model_dump() for a in digest.action_items[:10]],
                "suggested_agenda": digest.suggested_agenda,
            }
        except Exception as e:
            print(f"[Gardener] Failed to get digest context: {e}", flush=True)
            return {}

    async def get_decisions_context_for_chat(self) -> list[dict[str, Any]]:
        """Get active decisions with follow-up status for chat context (Feature C)."""
        try:
            decisions = await self.get_enriched_decisions(status="active", limit=15)
            return [d.model_dump() for d in decisions]
        except Exception as e:
            print(f"[Gardener] Failed to get decisions context: {e}", flush=True)
            return []

    # -------------------------------------------------------------------------
    # Dashboard Generation
    # -------------------------------------------------------------------------

    async def generate_dashboard(self, force_refresh: bool = False, org_id: str | None = None) -> DashboardContent:
        """Generate dashboard as deterministic projection from CompanyState.

        No LLM call -- purely projects from maintained state.

        Args:
            force_refresh: Bypass cache and regenerate
            org_id: Override org_id for this request (for multi-tenant support)
        """
        # Use provided org_id or fall back to instance org_id
        effective_org_id = org_id or self.org_id

        cached_dashboard = self._dashboard_cache.get(effective_org_id)
        cached_time = self._dashboard_cache_time.get(effective_org_id)

        if not force_refresh and cached_dashboard and cached_time:
            cache_age = (datetime.now(timezone.utc) - cached_time).total_seconds()
            if cache_age < DASHBOARD_CACHE_TTL_SECONDS:
                print(f"[Gardener] Returning cached dashboard for org {effective_org_id} (age={cache_age:.1f}s)", flush=True)
                return cached_dashboard

        print(f"[Gardener] Projecting dashboard from state (no LLM) for org {effective_org_id}", flush=True)

        state = await self.get_company_state(org_id=effective_org_id)
        stats = await self._get_raw_stats(org_id=effective_org_id)

        if not state.active_themes and stats["total_recordings"] == 0:
            return self._generate_empty_dashboard(stats)

        if not state.active_themes and stats["total_recordings"] > 0:
            print("[Gardener] State empty but recordings exist, triggering synthesis", flush=True)
            state, _ = await self.synthesize(trigger="dashboard_init", org_id=effective_org_id)

        sections: list[DashboardSection] = []

        # Narrative section from meta_narrative
        if state.meta_narrative:
            sections.append(DashboardSection(
                id="section_narrative",
                title="Current State",
                type=DashboardSectionType.NARRATIVE,
                content=state.meta_narrative,
                priority=10,
            ))

        # Theme sections (top 5 active)
        active_themes = [t for t in state.active_themes if t.status in ("active", "emerging")][:5]
        if active_themes:
            theme_items = [
                {"label": t.label, "summary": t.summary, "status": t.status, "confidence": t.confidence}
                for t in active_themes
            ]
            sections.append(DashboardSection(
                id="section_themes",
                title="Active Themes",
                type=DashboardSectionType.LIST,
                content=theme_items,
                priority=8,
            ))

        # Tension sections (active, severity >= medium)
        active_tensions = [
            t for t in state.open_tensions
            if t.status == TensionStatus.ACTIVE
            and t.severity in (TensionSeverity.MEDIUM, TensionSeverity.HIGH, TensionSeverity.CRITICAL)
        ]
        for tension in active_tensions[:3]:
            sections.append(DashboardSection(
                id=f"section_tension_{tension.id}",
                title="Tension",
                type=DashboardSectionType.TENSION,
                content={
                    "description": tension.description,
                    "severity": tension.severity.value,
                    "signals": [s.signal for s in tension.signals[:3]],
                },
                priority=9 if tension.severity in (TensionSeverity.HIGH, TensionSeverity.CRITICAL) else 7,
            ))

        # Prediction sections (pending)
        pending_predictions = [p for p in state.predictions if p.status == "pending"]
        if pending_predictions:
            pred_items = [
                {"prediction": p.prediction, "confidence": p.confidence, "timeframe": p.timeframe}
                for p in pending_predictions[:5]
            ]
            sections.append(DashboardSection(
                id="section_predictions",
                title="Predictions",
                type=DashboardSectionType.LIST,
                content=pred_items,
                priority=6,
            ))

        # Knowledge Gaps from blind spots
        if state.attention_manifest and state.attention_manifest.blind_spots:
            sections.append(DashboardSection(
                id="section_blind_spots",
                title="Knowledge Gaps",
                type=DashboardSectionType.LIST,
                content=state.attention_manifest.blind_spots[:5],
                priority=5,
            ))

        sections.sort(key=lambda s: s.priority, reverse=True)

        dashboard = DashboardContent(
            generated_at=datetime.now(timezone.utc),
            sections=sections,
            meta_narrative=state.meta_narrative,
            state_confidence=state.confidence,
            stats=stats,
        )

        self._dashboard_cache[effective_org_id] = dashboard
        self._dashboard_cache_time[effective_org_id] = datetime.now(timezone.utc)

        return dashboard

    async def _get_raw_stats(self, org_id: str | None = None) -> dict[str, int]:
        """Get basic aggregate stats from database filtered by org."""
        effective_org_id = org_id or self.org_id

        if not self.supabase:
            return {
                "total_recordings": 0,
                "total_topics": 0,
                "total_decisions": 0,
                "pending_tasks": 0,
            }

        client = self.supabase.client

        recordings_count = await client.table("recordings").select("id", count="exact").eq("org_id", effective_org_id).execute()
        topics_count = await client.table("topics").select("id", count="exact").eq("org_id", effective_org_id).execute()
        decisions_count = await client.table("insights").select("id", count="exact").eq("type", "decision").eq("org_id", effective_org_id).execute()
        pending_tasks_count = await client.table("agent_tasks").select("id", count="exact").eq("status", "pending").eq("org_id", effective_org_id).execute()

        return {
            "total_recordings": recordings_count.count or 0,
            "total_topics": topics_count.count or 0,
            "total_decisions": decisions_count.count or 0,
            "pending_tasks": pending_tasks_count.count or 0,
        }

    def _generate_empty_dashboard(self, stats: dict[str, int]) -> DashboardContent:
        """Generate dashboard for empty state."""
        return DashboardContent(
            generated_at=datetime.now(timezone.utc),
            sections=[
                DashboardSection(
                    id="section_empty",
                    title="Getting Started",
                    type=DashboardSectionType.NARRATIVE,
                    content="No recordings yet. Start capturing meetings to build your company's knowledge brain. The system will automatically extract themes, detect tensions, and track trajectory as you record.",
                    priority=10,
                ),
            ],
            meta_narrative="Knowledge base is empty - ready to start capturing.",
            state_confidence=0.0,
            stats=stats,
        )

    def _generate_fallback_dashboard(
        self, state: CompanyState, stats: dict[str, int]
    ) -> DashboardContent:
        """Generate basic dashboard without LLM if parsing fails."""
        sections = []

        sections.append(DashboardSection(
            id="section_status",
            title="Status",
            type=DashboardSectionType.NARRATIVE,
            content=state.meta_narrative or f"{stats['total_recordings']} recordings / {stats['total_topics']} topics / {stats['total_decisions']} decisions",
            priority=10,
        ))

        if state.active_themes:
            theme_items = [{"label": t.label, "status": t.status} for t in state.active_themes[:5]]
            sections.append(DashboardSection(
                id="section_themes",
                title="Current Focus",
                type=DashboardSectionType.LIST,
                content=theme_items,
                priority=8,
            ))

        if state.open_tensions:
            for tension in state.open_tensions[:3]:
                if tension.status == TensionStatus.ACTIVE:
                    sections.append(DashboardSection(
                        id=f"section_tension_{tension.id}",
                        title="Tension",
                        type=DashboardSectionType.TENSION,
                        content={
                            "description": tension.description,
                            "severity": tension.severity.value,
                            "signals": [s.signal for s in tension.signals[:3]],
                        },
                        priority=9,
                    ))

        return DashboardContent(
            generated_at=datetime.now(timezone.utc),
            sections=sections,
            meta_narrative=state.meta_narrative,
            state_confidence=state.confidence,
            stats=stats,
        )

    def invalidate_cache(self, org_id: str | None = None) -> None:
        """Invalidate the dashboard and digest caches for this org.

        Args:
            org_id: Override org_id for this request (for multi-tenant support)
        """
        effective_org_id = org_id or self.org_id
        self._dashboard_cache.pop(effective_org_id, None)
        self._dashboard_cache_time.pop(effective_org_id, None)
        # Clear digest cache for this org
        keys_to_remove = [k for k in self._digest_cache if k[0] == effective_org_id]
        for k in keys_to_remove:
            self._digest_cache.pop(k, None)
            self._digest_cache_time.pop(k, None)
