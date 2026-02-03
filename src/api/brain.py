"""Brain API endpoints for the Intelligence Hub.

Provides access to the company brain state, themes, tensions, and dashboard.
"""

from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Any

from src.dependencies import get_db, get_gardener
from src.middleware.auth import get_current_user, CurrentUser, require_org
from src.models.database import SupabaseClient
from src.services.gardener import KnowledgeGardener
from src.models.company_state import (
    CompanyState,
    DashboardContent,
    SynthesisRequest,
    SynthesisResponse,
)

router = APIRouter()


# ============ RESPONSE MODELS ============


class ThemeResponse(BaseModel):
    """Response with theme info."""
    id: str
    label: str
    summary: str
    confidence: float
    status: str


class TensionResponse(BaseModel):
    """Response with tension info."""
    id: str
    description: str
    severity: str
    status: str
    potential_resolution: str | None = None


class TrajectoryResponse(BaseModel):
    """Response with trajectory info."""
    direction: str
    summary: str
    confidence: float


class BrainStateResponse(BaseModel):
    """Full brain state response."""
    themes: list[ThemeResponse]
    tensions: list[TensionResponse]
    trajectory: TrajectoryResponse
    meta_narrative: str
    confidence: float
    last_updated: str | None


class DecisionResponse(BaseModel):
    """Response with decision info."""
    id: str
    title: str
    summary: str
    confidence: str
    created_at: str


# ============ ENDPOINTS ============


@router.get("/state", response_model=BrainStateResponse)
async def get_brain_state(
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> BrainStateResponse:
    """Get the full company brain state."""
    org_id = require_org(current_user)

    state = await gardener.get_company_state(org_id)

    return BrainStateResponse(
        themes=[
            ThemeResponse(
                id=t.id,
                label=t.label,
                summary=t.summary,
                confidence=t.confidence,
                status=t.status.value,
            )
            for t in state.themes
        ],
        tensions=[
            TensionResponse(
                id=t.id,
                description=t.description,
                severity=t.severity.value,
                status=t.status.value,
                potential_resolution=t.potential_resolution,
            )
            for t in state.tensions
        ],
        trajectory=TrajectoryResponse(
            direction=state.trajectory.direction.value,
            summary=state.trajectory.summary,
            confidence=state.trajectory.confidence,
        ),
        meta_narrative=state.meta_narrative,
        confidence=state.confidence,
        last_updated=state.last_updated.isoformat() if state.last_updated else None,
    )


@router.get("/dashboard", response_model=DashboardContent)
async def get_dashboard(
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> DashboardContent:
    """Get the brain dashboard (cached, deterministic)."""
    org_id = require_org(current_user)
    return await gardener.get_dashboard(org_id)


@router.get("/themes", response_model=list[ThemeResponse])
async def get_themes(
    active_only: bool = True,
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> list[ThemeResponse]:
    """Get active themes."""
    org_id = require_org(current_user)

    state = await gardener.get_company_state(org_id)
    themes = state.get_active_themes() if active_only else state.themes

    return [
        ThemeResponse(
            id=t.id,
            label=t.label,
            summary=t.summary,
            confidence=t.confidence,
            status=t.status.value,
        )
        for t in themes
    ]


@router.get("/tensions", response_model=list[TensionResponse])
async def get_tensions(
    active_only: bool = True,
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> list[TensionResponse]:
    """Get active tensions."""
    org_id = require_org(current_user)

    state = await gardener.get_company_state(org_id)

    if active_only:
        from src.models.company_state import TensionStatus
        tensions = [t for t in state.tensions if t.status == TensionStatus.ACTIVE]
    else:
        tensions = state.tensions

    return [
        TensionResponse(
            id=t.id,
            description=t.description,
            severity=t.severity.value,
            status=t.status.value,
            potential_resolution=t.potential_resolution,
        )
        for t in tensions
    ]


@router.get("/decisions", response_model=list[DecisionResponse])
async def get_decisions(
    limit: int = 50,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> list[DecisionResponse]:
    """Get decision history."""
    org_id = require_org(current_user)

    decisions = await db.list_decisions(org_id=org_id, limit=limit)

    return [
        DecisionResponse(
            id=d["id"],
            title=d["title"],
            summary=d["summary"],
            confidence=d.get("confidence", "medium"),
            created_at=d["created_at"],
        )
        for d in decisions
    ]


@router.post("/synthesize", response_model=SynthesisResponse)
async def trigger_synthesis(
    request: SynthesisRequest = SynthesisRequest(),
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> SynthesisResponse:
    """Manually trigger brain synthesis."""
    require_org(current_user)

    strategy = "full" if request.force_full else "incremental"
    return await gardener.synthesize(trigger=request.trigger, strategy=strategy)


@router.get("/context")
async def get_brain_context(
    current_user: CurrentUser = Depends(get_current_user),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> dict[str, Any]:
    """Get brain context for suggestion enrichment."""
    require_org(current_user)
    return await gardener.get_brain_context_for_suggestion()


class DigestResponse(BaseModel):
    """Weekly digest response."""
    period_start: str
    period_end: str
    decisions_count: int
    decisions: list[DecisionResponse]
    themes_summary: list[ThemeResponse]
    tensions_summary: list[TensionResponse]
    trajectory_summary: str
    highlights: list[str]


@router.get("/digest", response_model=DigestResponse)
async def get_weekly_digest(
    days: int = 7,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
    gardener: KnowledgeGardener = Depends(get_gardener),
) -> DigestResponse:
    """Get a digest of the last N days (default 7).

    Summarizes decisions, active themes, tensions, and trajectory.
    """
    org_id = require_org(current_user)

    # Calculate period
    now = datetime.now(timezone.utc)
    period_start = now - timedelta(days=days)

    # Get recent decisions
    decisions = await db.list_decisions(org_id=org_id, limit=100)
    # Filter to period (decisions are returned in descending order)
    period_decisions = [
        d for d in decisions
        if datetime.fromisoformat(d["created_at"].replace("Z", "+00:00")) >= period_start
    ]

    # Get current brain state
    state = await gardener.get_company_state(org_id)

    # Build highlights
    highlights = []
    if period_decisions:
        highlights.append(f"{len(period_decisions)} decisions made in the last {days} days")
    active_themes = state.get_active_themes()
    if active_themes:
        highlights.append(f"{len(active_themes)} active themes being tracked")
    high_tensions = [t for t in state.tensions if t.severity.value in ["high", "critical"]]
    if high_tensions:
        highlights.append(f"{len(high_tensions)} high-priority tensions to monitor")

    return DigestResponse(
        period_start=period_start.isoformat(),
        period_end=now.isoformat(),
        decisions_count=len(period_decisions),
        decisions=[
            DecisionResponse(
                id=d["id"],
                title=d["title"],
                summary=d["summary"],
                confidence=d.get("confidence", "medium"),
                created_at=d["created_at"],
            )
            for d in period_decisions[:10]  # Top 10
        ],
        themes_summary=[
            ThemeResponse(
                id=t.id,
                label=t.label,
                summary=t.summary,
                confidence=t.confidence,
                status=t.status.value,
            )
            for t in active_themes[:5]
        ],
        tensions_summary=[
            TensionResponse(
                id=t.id,
                description=t.description,
                severity=t.severity.value,
                status=t.status.value,
                potential_resolution=t.potential_resolution,
            )
            for t in state.get_high_severity_tensions()[:3]
        ],
        trajectory_summary=f"{state.trajectory.direction.value}: {state.trajectory.summary}",
        highlights=highlights,
    )
