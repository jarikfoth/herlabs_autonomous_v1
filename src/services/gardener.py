"""Knowledge Gardener - The Intelligence Layer.

This service maintains the living model of organizational knowledge.
It synthesizes raw extractions into a holistic understanding,
maintains themes and tensions, and generates attention manifests
to focus extraction.

Simplified from Ambient Jay to focus on meeting-first intelligence.
"""

import time
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from anthropic import AsyncAnthropic

from src.config import Settings
from src.context.org_context import OrgContext
from src.models.company_state import (
    AttentionManifest,
    CompanyState,
    DashboardContent,
    SourceQualityProfile,
    SynthesisEvent,
    SynthesisResponse,
    Tension,
    TensionSeverity,
    TensionSignal,
    TensionStatus,
    Theme,
    ThemeStatus,
    Trajectory,
    TrajectoryDirection,
)
from src.models.database import SupabaseClient


DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"

# Cache settings
DASHBOARD_CACHE_TTL_SECONDS = 60

# Synthesis prompts
SYNTHESIS_SYSTEM_PROMPT = """You are the Knowledge Gardener, maintaining holistic understanding of an organization.

Your role:
1. Synthesize patterns from meeting extractions into coherent themes
2. Detect tensions and conflicts between competing priorities
3. Track trajectory and direction of the organization
4. Generate insights that help inform code suggestions

Output JSON with:
{
  "themes": [{"label": string, "summary": string, "confidence": 0.0-1.0, "status": "active|emerging|fading"}],
  "tensions": [{"description": string, "severity": "low|medium|high|critical", "potential_resolution": string|null}],
  "trajectory": {"direction": "accelerating|steady|pivoting|decelerating|uncertain", "summary": string},
  "meta_narrative": "One sentence summary of company state"
}"""

INCREMENTAL_SYNTHESIS_PROMPT = """Given the current brain state and new extractions, update your understanding.

CURRENT STATE:
{current_state}

NEW EXTRACTIONS (decisions, tasks, insights):
{new_extractions}

Analyze for:
1. New or reinforced themes (patterns across multiple discussions)
2. New or evolving tensions (conflicting priorities, unresolved debates)
3. Trajectory changes (is the company accelerating, pivoting, steady?)
4. Status updates for existing themes/tensions (resolved, fading, etc.)

Respond with JSON updates to apply."""


class KnowledgeGardener:
    """The Knowledge Gardener - maintains holistic company understanding."""

    def __init__(self, settings: Settings, db: SupabaseClient) -> None:
        self.settings = settings
        self.db = db
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-3-5-haiku-20241022"  # Fast model for synthesis

        # Per-org caches
        self._dashboard_cache: dict[str, DashboardContent] = {}
        self._dashboard_cache_time: dict[str, datetime] = {}

    @property
    def org_id(self) -> str:
        """Get current org_id from context or fall back to default."""
        return OrgContext.get_optional() or DEFAULT_ORG_ID

    async def get_company_state(self, org_id: str | None = None) -> CompanyState:
        """Load the current company state from database for this org."""
        effective_org_id = org_id or self.org_id

        try:
            result = await self.db.get_company_state(effective_org_id)
            if result and result.get("state"):
                state_data = result["state"]
                if isinstance(state_data, str):
                    import json
                    state_data = json.loads(state_data)
                return CompanyState.model_validate(state_data)
        except Exception as e:
            print(f"[Gardener] Error loading state: {e}", flush=True)

        # Return empty state for new org
        return CompanyState(id=effective_org_id, organization_id=effective_org_id)

    async def save_company_state(self, state: CompanyState) -> None:
        """Save company state to database."""
        state.last_updated = datetime.now(timezone.utc)
        await self.db.upsert_company_state(
            org_id=state.organization_id,
            state=state.model_dump(mode="json"),
        )

    async def synthesize(
        self,
        trigger: str = "manual",
        strategy: str = "incremental",
    ) -> SynthesisResponse:
        """Run synthesis to update company state.

        Args:
            trigger: What triggered this synthesis
            strategy: "full" rebuilds everything, "incremental" updates existing

        Returns:
            Summary of what changed
        """
        start_time = time.time()
        org_id = self.org_id
        print(f"[Gardener] Starting {strategy} synthesis for org {org_id}", flush=True)

        # Load current state
        state = await self.get_company_state(org_id)

        # Get recent extractions to synthesize
        recent_decisions = await self.db.list_decisions(org_id=org_id, limit=20)
        recent_insights = await self.db.list_insights(org_id=org_id, limit=20)
        recent_tasks = await self.db.list_agent_tasks(org_id=org_id, limit=20)

        # Format current state for prompt
        current_state_str = self._format_state_for_synthesis(state)

        # Format new extractions
        extractions_str = self._format_extractions(recent_decisions, recent_insights, recent_tasks)

        if not extractions_str.strip():
            return SynthesisResponse(
                success=True,
                synthesis_id=f"syn_{uuid4().hex[:8]}",
                changes_summary="No new extractions to synthesize",
                duration_ms=int((time.time() - start_time) * 1000),
            )

        # Run LLM synthesis
        try:
            response = await self.anthropic.messages.create(
                model=self.model,
                max_tokens=2048,
                system=SYNTHESIS_SYSTEM_PROMPT,
                messages=[{
                    "role": "user",
                    "content": INCREMENTAL_SYNTHESIS_PROMPT.format(
                        current_state=current_state_str,
                        new_extractions=extractions_str,
                    ),
                }],
            )

            # Parse response and apply updates
            synthesis_result = self._parse_synthesis_response(response.content[0].text)
            changes = await self._apply_synthesis_updates(state, synthesis_result)

            # Create synthesis event
            event_id = f"syn_{uuid4().hex[:8]}"
            event = SynthesisEvent(
                id=event_id,
                timestamp=datetime.now(timezone.utc),
                trigger=trigger,
                changes_summary=changes["summary"],
                themes_added=changes["themes_added"],
                tensions_detected=changes["tensions_detected"],
            )
            state.synthesis_history.append(event)

            # Keep only last 50 events
            state.synthesis_history = state.synthesis_history[-50:]

            # Save updated state
            await self.save_company_state(state)

            # Invalidate dashboard cache
            self._dashboard_cache.pop(org_id, None)

            duration_ms = int((time.time() - start_time) * 1000)
            print(f"[Gardener] Synthesis complete in {duration_ms}ms: {changes['summary']}", flush=True)

            return SynthesisResponse(
                success=True,
                synthesis_id=event_id,
                changes_summary=changes["summary"],
                new_themes=changes["themes_added"],
                resolved_tensions=changes.get("tensions_resolved", 0),
                duration_ms=duration_ms,
            )

        except Exception as e:
            print(f"[Gardener] Synthesis error: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return SynthesisResponse(
                success=False,
                synthesis_id=f"err_{uuid4().hex[:8]}",
                changes_summary=f"Error: {str(e)}",
                duration_ms=int((time.time() - start_time) * 1000),
            )

    def _format_state_for_synthesis(self, state: CompanyState) -> str:
        """Format current state for synthesis prompt."""
        themes_str = "\n".join([
            f"- {t.label}: {t.summary} (confidence: {t.confidence:.1f}, status: {t.status})"
            for t in state.themes[:10]
        ]) or "No themes yet"

        tensions_str = "\n".join([
            f"- {t.description} (severity: {t.severity}, status: {t.status})"
            for t in state.tensions[:10]
        ]) or "No tensions yet"

        return f"""THEMES:
{themes_str}

TENSIONS:
{tensions_str}

TRAJECTORY: {state.trajectory.direction} - {state.trajectory.summary}

META NARRATIVE: {state.meta_narrative}"""

    def _format_extractions(
        self,
        decisions: list[dict],
        insights: list[dict],
        tasks: list[dict],
    ) -> str:
        """Format extractions for synthesis prompt."""
        parts = []

        if decisions:
            dec_str = "\n".join([
                f"- {d['title']}: {d['summary']}"
                for d in decisions[:10]
            ])
            parts.append(f"DECISIONS:\n{dec_str}")

        if insights:
            ins_str = "\n".join([
                f"- [{i['type']}] {i['title']}: {i['summary']}"
                for i in insights[:10]
            ])
            parts.append(f"INSIGHTS:\n{ins_str}")

        if tasks:
            task_str = "\n".join([
                f"- {t['title']}: {t['description'][:100]}"
                for t in tasks[:10]
            ])
            parts.append(f"TASKS:\n{task_str}")

        return "\n\n".join(parts)

    def _parse_synthesis_response(self, response_text: str) -> dict[str, Any]:
        """Parse LLM synthesis response."""
        import json

        # Try to extract JSON from response
        try:
            # Find JSON block
            if "```json" in response_text:
                json_str = response_text.split("```json")[1].split("```")[0]
            elif "```" in response_text:
                json_str = response_text.split("```")[1].split("```")[0]
            else:
                json_str = response_text

            return json.loads(json_str.strip())
        except Exception as e:
            print(f"[Gardener] Failed to parse synthesis response: {e}", flush=True)
            return {}

    async def _apply_synthesis_updates(
        self,
        state: CompanyState,
        synthesis: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply synthesis updates to state."""
        themes_added = 0
        tensions_detected = 0
        now = datetime.now(timezone.utc)

        # Process new/updated themes
        for theme_data in synthesis.get("themes", []):
            label = theme_data.get("label", "")
            if not label:
                continue

            # Check if theme exists
            existing = next((t for t in state.themes if t.label.lower() == label.lower()), None)

            if existing:
                # Update existing theme
                existing.summary = theme_data.get("summary", existing.summary)
                existing.confidence = theme_data.get("confidence", existing.confidence)
                existing.last_reinforced = now
                status_str = theme_data.get("status", "active")
                existing.status = ThemeStatus(status_str) if status_str in [s.value for s in ThemeStatus] else ThemeStatus.ACTIVE
            else:
                # Add new theme
                new_theme = Theme(
                    id=f"theme_{uuid4().hex[:8]}",
                    label=label,
                    summary=theme_data.get("summary", ""),
                    confidence=theme_data.get("confidence", 0.5),
                    first_detected=now,
                    last_reinforced=now,
                    status=ThemeStatus.ACTIVE,
                )
                state.themes.append(new_theme)
                themes_added += 1

        # Process new tensions
        for tension_data in synthesis.get("tensions", []):
            description = tension_data.get("description", "")
            if not description:
                continue

            # Check if similar tension exists
            existing = next(
                (t for t in state.tensions if description.lower() in t.description.lower()),
                None
            )

            if not existing:
                severity_str = tension_data.get("severity", "medium")
                severity = TensionSeverity(severity_str) if severity_str in [s.value for s in TensionSeverity] else TensionSeverity.MEDIUM

                new_tension = Tension(
                    id=f"tension_{uuid4().hex[:8]}",
                    description=description,
                    severity=severity,
                    potential_resolution=tension_data.get("potential_resolution"),
                    first_detected=now,
                    last_updated=now,
                )
                state.tensions.append(new_tension)
                tensions_detected += 1

        # Update trajectory
        if synthesis.get("trajectory"):
            traj = synthesis["trajectory"]
            direction_str = traj.get("direction", "uncertain")
            state.trajectory.direction = TrajectoryDirection(direction_str) if direction_str in [d.value for d in TrajectoryDirection] else TrajectoryDirection.UNCERTAIN
            state.trajectory.summary = traj.get("summary", "")
            state.trajectory.last_assessed = now

        # Update meta narrative
        if synthesis.get("meta_narrative"):
            state.meta_narrative = synthesis["meta_narrative"]

        # Update attention manifest
        await self._update_attention_manifest(state)

        return {
            "themes_added": themes_added,
            "tensions_detected": tensions_detected,
            "summary": f"Added {themes_added} themes, detected {tensions_detected} tensions",
        }

    async def _update_attention_manifest(self, state: CompanyState) -> None:
        """Update attention manifest based on current state."""
        manifest = state.attention_manifest

        # Watch for high-severity tension topics
        manifest.tracking_tensions = [
            t.id for t in state.tensions
            if t.status == TensionStatus.ACTIVE
            and t.severity in [TensionSeverity.HIGH, TensionSeverity.CRITICAL]
        ]

        # Deprioritize resolved themes
        manifest.deprioritize = [
            t.label for t in state.themes
            if t.status == ThemeStatus.RESOLVED
        ]

        # Entities of interest from active themes
        manifest.entities_of_interest = [t.label for t in state.get_active_themes()[:5]]

        manifest.updated_at = datetime.now(timezone.utc)

    async def on_engine_cycle_complete(self, org_id: str) -> None:
        """Called after Engine processes a chunk window.

        This is the main hook for the Gardener to update the brain
        after new data has been extracted.
        """
        print(f"[Gardener] on_engine_cycle_complete(org={org_id})", flush=True)

        # Run incremental synthesis
        await self.synthesize(trigger="engine_cycle", strategy="incremental")

        print(f"[Gardener] Engine cycle processing complete for org {org_id}", flush=True)

    def generate_dashboard(self, state: CompanyState) -> DashboardContent:
        """Generate dashboard content without LLM (deterministic)."""
        now = datetime.now(timezone.utc)

        # Format themes
        active_themes = [
            {
                "id": t.id,
                "label": t.label,
                "summary": t.summary,
                "confidence": t.confidence,
                "status": t.status.value,
            }
            for t in state.get_active_themes()[:5]
        ]

        # Format top tensions (by severity)
        severity_order = {
            TensionSeverity.CRITICAL: 0,
            TensionSeverity.HIGH: 1,
            TensionSeverity.MEDIUM: 2,
            TensionSeverity.LOW: 3,
        }
        sorted_tensions = sorted(
            [t for t in state.tensions if t.status == TensionStatus.ACTIVE],
            key=lambda t: severity_order.get(t.severity, 4),
        )

        top_tensions = [
            {
                "id": t.id,
                "description": t.description,
                "severity": t.severity.value,
                "potential_resolution": t.potential_resolution,
            }
            for t in sorted_tensions[:3]
        ]

        return DashboardContent(
            generated_at=now,
            active_themes=active_themes,
            top_tensions=top_tensions,
            trajectory={
                "direction": state.trajectory.direction.value,
                "summary": state.trajectory.summary,
                "confidence": state.trajectory.confidence,
            },
            meta_narrative=state.meta_narrative,
            state_confidence=state.confidence,
            stats={
                "themes": len(state.themes),
                "active_themes": len(state.get_active_themes()),
                "tensions": len(state.tensions),
                "active_tensions": len([t for t in state.tensions if t.status == TensionStatus.ACTIVE]),
            },
        )

    async def get_dashboard(self, org_id: str | None = None) -> DashboardContent:
        """Get cached dashboard or generate new one."""
        effective_org_id = org_id or self.org_id
        now = datetime.now(timezone.utc)

        # Check cache
        cached = self._dashboard_cache.get(effective_org_id)
        cached_time = self._dashboard_cache_time.get(effective_org_id)

        if cached and cached_time:
            age = (now - cached_time).total_seconds()
            if age < DASHBOARD_CACHE_TTL_SECONDS:
                return cached

        # Generate new dashboard
        state = await self.get_company_state(effective_org_id)
        dashboard = self.generate_dashboard(state)

        # Cache it
        self._dashboard_cache[effective_org_id] = dashboard
        self._dashboard_cache_time[effective_org_id] = now

        return dashboard

    async def update_source_quality(
        self,
        device_id: str,
        extraction_quality: float,
    ) -> None:
        """Update source quality based on extraction quality.

        Uses Bayesian-style learning with decay.
        """
        state = await self.get_company_state()

        if device_id not in state.source_quality_profiles:
            state.source_quality_profiles[device_id] = SourceQualityProfile(
                source_type=device_id
            )

        profile = state.source_quality_profiles[device_id]

        # Decay old observations
        DECAY_FACTOR = 0.95
        profile.observation_count = int(profile.observation_count * DECAY_FACTOR)

        # Add new observation
        profile.observation_count += 1
        profile.base_reliability = (
            profile.base_reliability * (profile.observation_count - 1) + extraction_quality
        ) / profile.observation_count

        profile.last_signal_at = datetime.now(timezone.utc)

        await self.save_company_state(state)

    def get_attention_manifest(self, state: CompanyState) -> AttentionManifest:
        """Get the current attention manifest for extraction focus."""
        return state.attention_manifest

    async def get_brain_context_for_suggestion(self) -> dict[str, Any]:
        """Get brain context to enrich suggestion generation."""
        state = await self.get_company_state()

        return {
            "active_themes": [
                {"label": t.label, "summary": t.summary}
                for t in state.get_active_themes()[:5]
            ],
            "active_tensions": [
                {"description": t.description, "severity": t.severity.value}
                for t in state.get_high_severity_tensions()[:3]
            ],
            "trajectory": {
                "direction": state.trajectory.direction.value,
                "summary": state.trajectory.summary,
            },
            "meta_narrative": state.meta_narrative,
        }
