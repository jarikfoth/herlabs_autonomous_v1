"""API routes for suggestions management and approval flow."""

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header, BackgroundTasks
from pydantic import BaseModel

from src.dependencies import (
    get_db,
    get_suggestion_service,
    get_execution_service,
    get_worktree_service,
    get_markdown_service,
)
from src.models.database import SupabaseClient
from src.models.schemas import (
    Suggestion,
    SuggestionCreate,
    SuggestionUpdate,
    SuggestionStatus,
    DiffPreview,
    ApprovalResult,
)
from src.services.suggestion import SuggestionService
from src.services.execution import ExecutionService
from src.services.worktree import WorktreeService, WorktreeError
from src.services.markdown import MarkdownService

router = APIRouter()

# Default org for development
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class SuggestionResponse(BaseModel):
    id: str
    org_id: str
    project_id: str
    title: str
    summary: str
    plan: str
    meeting_context: str | None
    org_context: str | None
    change_type: str
    branch_name: str | None
    worktree_path: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class SuggestionListResponse(BaseModel):
    suggestions: list[SuggestionResponse]
    total: int


async def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    return x_org_id or DEFAULT_ORG_ID


@router.get("", response_model=SuggestionListResponse)
async def list_suggestions(
    project_id: str | None = None,
    status: str | None = None,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> SuggestionListResponse:
    """List suggestions with optional filters."""
    suggestions = await db.list_suggestions(
        org_id=org_id,
        project_id=project_id,
        status=status,
    )

    return SuggestionListResponse(
        suggestions=[
            SuggestionResponse(
                id=s["id"],
                org_id=s["org_id"],
                project_id=s["project_id"],
                title=s["title"],
                summary=s["summary"],
                plan=s["plan"],
                meeting_context=s.get("meeting_context"),
                org_context=s.get("org_context"),
                change_type=s.get("change_type", "feature"),
                branch_name=s.get("branch_name"),
                worktree_path=s.get("worktree_path"),
                status=s["status"],
                created_at=s["created_at"],
                updated_at=s["updated_at"],
            )
            for s in suggestions
        ],
        total=len(suggestions),
    )


@router.get("/{suggestion_id}", response_model=SuggestionResponse)
async def get_suggestion(
    suggestion_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> SuggestionResponse:
    """Get a suggestion by ID."""
    suggestion = await db.get_suggestion(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    return SuggestionResponse(
        id=suggestion["id"],
        org_id=suggestion["org_id"],
        project_id=suggestion["project_id"],
        title=suggestion["title"],
        summary=suggestion["summary"],
        plan=suggestion["plan"],
        meeting_context=suggestion.get("meeting_context"),
        org_context=suggestion.get("org_context"),
        change_type=suggestion.get("change_type", "feature"),
        branch_name=suggestion.get("branch_name"),
        worktree_path=suggestion.get("worktree_path"),
        status=suggestion["status"],
        created_at=suggestion["created_at"],
        updated_at=suggestion["updated_at"],
    )


@router.post("/{suggestion_id}/execute")
async def execute_suggestion(
    suggestion_id: str,
    background_tasks: BackgroundTasks,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    execution_service: ExecutionService = Depends(get_execution_service),
) -> dict[str, Any]:
    """Execute a suggestion (create worktree and run Claude Code).

    This triggers the execution in the background and returns immediately.
    Poll the execution status endpoint to check progress.
    """
    suggestion = await db.get_suggestion(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    if suggestion["status"] not in ["pending", "ready"]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot execute suggestion with status: {suggestion['status']}"
        )

    # Execute in background
    background_tasks.add_task(
        execution_service.execute_suggestion,
        suggestion_id=suggestion_id,
    )

    return {
        "message": "Execution started",
        "suggestion_id": suggestion_id,
        "status": "in_progress",
    }


@router.get("/{suggestion_id}/diff", response_model=DiffPreview)
async def get_suggestion_diff(
    suggestion_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    worktree_service: WorktreeService = Depends(get_worktree_service),
) -> DiffPreview:
    """Get diff preview for a suggestion."""
    suggestion = await db.get_suggestion_with_project(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    project = suggestion.get("projects")
    if not project:
        raise HTTPException(status_code=400, detail="Project not found")

    if not suggestion.get("worktree_path"):
        raise HTTPException(status_code=400, detail="Suggestion has no worktree")

    try:
        diff_info = worktree_service.get_diff(
            project_path=project["path"],
            suggestion_id=suggestion_id,
        )
    except WorktreeError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return DiffPreview(
        suggestion_id=suggestion_id,
        branch_name=diff_info["branch_name"],
        diff=diff_info["diff"],
        files_changed=diff_info["files_changed"],
        insertions=diff_info["insertions"],
        deletions=diff_info["deletions"],
    )


@router.post("/{suggestion_id}/approve", response_model=ApprovalResult)
async def approve_suggestion(
    suggestion_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    worktree_service: WorktreeService = Depends(get_worktree_service),
    markdown_service: MarkdownService = Depends(get_markdown_service),
) -> ApprovalResult:
    """Approve and merge a suggestion.

    This merges the suggestion branch into main and cleans up the worktree.
    """
    suggestion = await db.get_suggestion_with_project(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    project = suggestion.get("projects")
    if not project:
        raise HTTPException(status_code=400, detail="Project not found")

    if suggestion["status"] != "ready":
        raise HTTPException(
            status_code=400,
            detail=f"Can only approve suggestions with status 'ready', got: {suggestion['status']}"
        )

    try:
        # Merge to main
        merge_result = worktree_service.merge_to_main(
            project_path=project["path"],
            suggestion_id=suggestion_id,
        )

        # Update suggestion status
        await db.update_suggestion(
            suggestion_id,
            status="merged",
        )

        # Clean up worktree
        worktree_service.remove_worktree(
            project_path=project["path"],
            suggestion_id=suggestion_id,
            delete_branch=True,
        )

        # Update markdown files
        suggestions = await db.list_suggestions(project_id=project["id"])
        await markdown_service.update_project_suggestions(
            project_path=project["path"],
            suggestions=suggestions,
        )

        return ApprovalResult(
            suggestion_id=suggestion_id,
            status=SuggestionStatus.MERGED,
            message="Suggestion approved and merged successfully",
            commit_sha=merge_result["commit_sha"],
        )

    except WorktreeError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{suggestion_id}/reject", response_model=ApprovalResult)
async def reject_suggestion(
    suggestion_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    worktree_service: WorktreeService = Depends(get_worktree_service),
    markdown_service: MarkdownService = Depends(get_markdown_service),
) -> ApprovalResult:
    """Reject a suggestion.

    This deletes the worktree and branch without merging.
    """
    suggestion = await db.get_suggestion_with_project(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    project = suggestion.get("projects")
    if not project:
        raise HTTPException(status_code=400, detail="Project not found")

    # Clean up worktree if it exists
    if suggestion.get("worktree_path"):
        try:
            worktree_service.remove_worktree(
                project_path=project["path"],
                suggestion_id=suggestion_id,
                delete_branch=True,
            )
        except WorktreeError as e:
            print(f"[Suggestions] Warning: Failed to remove worktree: {e}", flush=True)

    # Update suggestion status
    await db.update_suggestion(
        suggestion_id,
        status="rejected",
        worktree_path=None,
        branch_name=None,
    )

    # Update markdown files
    suggestions = await db.list_suggestions(project_id=project["id"])
    await markdown_service.update_project_suggestions(
        project_path=project["path"],
        suggestions=suggestions,
    )

    return ApprovalResult(
        suggestion_id=suggestion_id,
        status=SuggestionStatus.REJECTED,
        message="Suggestion rejected",
        commit_sha=None,
    )


@router.delete("/{suggestion_id}")
async def delete_suggestion(
    suggestion_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    worktree_service: WorktreeService = Depends(get_worktree_service),
) -> dict[str, str]:
    """Delete a suggestion and its associated worktree."""
    suggestion = await db.get_suggestion_with_project(suggestion_id)

    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    project = suggestion.get("projects")

    # Clean up worktree if it exists
    if suggestion.get("worktree_path") and project:
        try:
            worktree_service.remove_worktree(
                project_path=project["path"],
                suggestion_id=suggestion_id,
                delete_branch=True,
            )
        except WorktreeError:
            pass

    await db.delete_suggestion(suggestion_id)

    return {"message": "Suggestion deleted successfully"}
