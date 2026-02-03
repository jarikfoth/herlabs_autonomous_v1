"""Search API endpoints."""

from typing import Any

from fastapi import APIRouter, Depends, Query

from src.dependencies import get_retrieval_service
from src.middleware.auth import get_current_user, CurrentUser
from src.models.schemas import SearchResponse, SearchResult
from src.services.retrieval import RetrievalService

router = APIRouter()


@router.get("", response_model=SearchResponse)
async def search(
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    retrieval_service: RetrievalService = Depends(get_retrieval_service),
) -> SearchResponse:
    """Search across recordings, insights, and transcripts (org-scoped via OrgContext)."""
    results = await retrieval_service.retrieve(
        query=q,
        limit=limit,
        expand_query=True,
    )

    search_results = [
        SearchResult(
            type=r.get("type", "unknown"),
            id=r.get("id", ""),
            title=r.get("metadata", {}).get("title", ""),
            snippet=r.get("content", "")[:200],
            recording_id=r.get("metadata", {}).get("recording_id"),
            timestamp=None,
            relevance_score=r.get("relevance_score", 0.0),
        )
        for r in results
    ]

    return SearchResponse(
        query=q,
        results=search_results,
        total_count=len(search_results),
    )
