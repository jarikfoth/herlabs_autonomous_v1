"""Company State models for the Intelligence Hub.

This module defines the persistent, structured representation of
"what we understand about this company" - the living model that
evolves continuously with each new piece of information.

Simplified from Ambient Jay's full model to focus on meeting-first intelligence.
"""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# =============================================================================
# Enums
# =============================================================================


class TensionSeverity(str, Enum):
    """Severity level of a detected tension."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TensionStatus(str, Enum):
    """Current status of a tension."""
    ACTIVE = "active"
    MONITORING = "monitoring"
    RESOLVED = "resolved"


class TrajectoryDirection(str, Enum):
    """Direction of company trajectory."""
    ACCELERATING = "accelerating"
    STEADY = "steady"
    PIVOTING = "pivoting"
    DECELERATING = "decelerating"
    UNCERTAIN = "uncertain"


class ThemeStatus(str, Enum):
    """Status of an active theme."""
    ACTIVE = "active"
    EMERGING = "emerging"
    FADING = "fading"
    RESOLVED = "resolved"


# =============================================================================
# Core State Models
# =============================================================================


class Theme(BaseModel):
    """An active theme the company is focused on.

    Themes represent sustained areas of attention - things the organization
    is actively working on, discussing, or concerned about.
    """
    id: str
    label: str
    summary: str = Field(description="Brief description of what this theme represents")
    evidence: list[str] = Field(
        default_factory=list,
        description="IDs of decisions, insights, or chunks supporting this theme"
    )
    first_detected: datetime
    last_reinforced: datetime
    confidence: float = Field(ge=0.0, le=1.0, description="How confident in this theme")
    related_tensions: list[str] = Field(default_factory=list)
    status: ThemeStatus = ThemeStatus.ACTIVE


class TensionSignal(BaseModel):
    """A signal contributing to a tension."""
    source: str = Field(description="Chunk ID or other source identifier")
    signal: str = Field(description="The actual observation that creates tension")
    timestamp: datetime


class Tension(BaseModel):
    """A conflict or tension detected in the organization.

    Tensions arise when there are competing priorities, conflicting signals,
    or misaligned goals detected across different contexts.
    """
    id: str
    description: str = Field(description="Brief description of the tension")
    signals: list[TensionSignal] = Field(default_factory=list)
    severity: TensionSeverity = TensionSeverity.MEDIUM
    status: TensionStatus = TensionStatus.ACTIVE
    first_detected: datetime
    last_updated: datetime
    related_themes: list[str] = Field(default_factory=list)
    potential_resolution: str | None = None


class Trajectory(BaseModel):
    """The overall direction the company appears to be heading."""
    direction: TrajectoryDirection = TrajectoryDirection.UNCERTAIN
    summary: str = Field(default="", description="Narrative explanation of current trajectory")
    key_drivers: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    last_assessed: datetime | None = None


class SynthesisEvent(BaseModel):
    """Record of a synthesis operation."""
    id: str
    timestamp: datetime
    trigger: str = Field(description="What triggered this: extraction, scheduled, manual")
    changes_summary: str = Field(default="")
    themes_added: int = 0
    themes_removed: int = 0
    tensions_detected: int = 0
    tensions_resolved: int = 0


class AttentionManifest(BaseModel):
    """Directs extraction focus based on current understanding.

    The gardener generates this after each synthesis to tell
    the extraction pipeline what to pay attention to.
    """
    watch_for: list[str] = Field(
        default_factory=list,
        description="Items to watch for in new recordings"
    )
    tracking_tensions: list[str] = Field(
        default_factory=list,
        description="Active tensions to monitor for updates"
    )
    deprioritize: list[str] = Field(
        default_factory=list,
        description="Items to de-emphasize in extraction"
    )
    entities_of_interest: list[str] = Field(
        default_factory=list,
        description="People, projects, or concepts to pay special attention to"
    )
    blind_spots: list[str] = Field(
        default_factory=list,
        description="Topics asked about but poorly covered in knowledge base"
    )
    updated_at: datetime | None = None


class SourceQualityProfile(BaseModel):
    """Learned quality profile for a source type.

    The Gardener learns which sources are reliable through outcomes.
    """
    source_type: str
    base_reliability: float = Field(default=0.5, ge=0.0, le=1.0)
    observation_count: int = 0
    reliability_by_category: dict[str, float] = Field(default_factory=dict)
    recency_trend: float = Field(default=0.0, ge=-1.0, le=1.0)
    last_signal_at: datetime | None = None


class CompanyState(BaseModel):
    """The complete company state - the living model of organizational knowledge.

    This is the core data structure maintained by the Knowledge Gardener.
    It represents a holistic understanding of what's happening in the company.
    """
    # Identity
    id: str = Field(default="default")
    organization_id: str = Field(default="default")

    # Current understanding
    themes: list[Theme] = Field(default_factory=list, description="Active focus areas")
    tensions: list[Tension] = Field(default_factory=list, description="Conflicting signals detected")
    trajectory: Trajectory = Field(default_factory=Trajectory)

    # Meta
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    last_updated: datetime | None = None
    synthesis_history: list[SynthesisEvent] = Field(default_factory=list)
    meta_narrative: str = Field(default="", description="One-sentence summary of company state")

    # Attention manifest (feedback loop to extraction)
    attention_manifest: AttentionManifest = Field(default_factory=AttentionManifest)

    # Source quality tracking (learned reliability)
    source_quality_profiles: dict[str, SourceQualityProfile] = Field(default_factory=dict)

    def get_active_themes(self) -> list[Theme]:
        """Get only active themes."""
        return [t for t in self.themes if t.status == ThemeStatus.ACTIVE]

    def get_high_severity_tensions(self) -> list[Tension]:
        """Get high and critical severity tensions."""
        return [
            t for t in self.tensions
            if t.status == TensionStatus.ACTIVE
            and t.severity in [TensionSeverity.HIGH, TensionSeverity.CRITICAL]
        ]


# =============================================================================
# Dashboard Models
# =============================================================================


class DashboardContent(BaseModel):
    """Dashboard output from the Brain - deterministic, no LLM."""
    generated_at: datetime
    active_themes: list[dict[str, Any]] = Field(default_factory=list)
    top_tensions: list[dict[str, Any]] = Field(default_factory=list)
    trajectory: dict[str, Any] = Field(default_factory=dict)
    meta_narrative: str = ""
    state_confidence: float = 0.5
    stats: dict[str, int] = Field(default_factory=dict)


# =============================================================================
# Request/Response Models
# =============================================================================


class SynthesisRequest(BaseModel):
    """Request to trigger a synthesis operation."""
    trigger: str = Field(default="manual")
    force_full: bool = Field(default=False)


class SynthesisResponse(BaseModel):
    """Response from a synthesis operation."""
    success: bool
    synthesis_id: str
    changes_summary: str
    new_themes: int = 0
    resolved_tensions: int = 0
    duration_ms: int = 0
