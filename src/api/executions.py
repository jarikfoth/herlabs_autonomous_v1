"""API routes for execution status and management."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel

from src.dependencies import get_db, get_execution_service
from src.models.database import SupabaseClient
from src.services.execution import ExecutionService

router = APIRouter()

# Default org for development
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class ExecutionResponse(BaseModel):
    id: str
    suggestion_id: str
    status: str
    logs: str | None
    commit_sha: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class ExecutionListResponse(BaseModel):
    executions: list[ExecutionResponse]
    total: int


async def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    return x_org_id or DEFAULT_ORG_ID


@router.get("", response_model=ExecutionListResponse)
async def list_executions(
    suggestion_id: str | None = None,
    status: str | None = None,
    db: SupabaseClient = Depends(get_db),
) -> ExecutionListResponse:
    """List executions with optional filters."""
    executions = await db.list_executions(
        suggestion_id=suggestion_id,
        status=status,
    )

    return ExecutionListResponse(
        executions=[
            ExecutionResponse(
                id=e["id"],
                suggestion_id=e["suggestion_id"],
                status=e["status"],
                logs=e.get("logs"),
                commit_sha=e.get("commit_sha"),
                error_message=e.get("error_message"),
                started_at=e.get("started_at"),
                completed_at=e.get("completed_at"),
                created_at=e["created_at"],
            )
            for e in executions
        ],
        total=len(executions),
    )


@router.get("/{execution_id}", response_model=ExecutionResponse)
async def get_execution(
    execution_id: str,
    db: SupabaseClient = Depends(get_db),
) -> ExecutionResponse:
    """Get an execution by ID."""
    execution = await db.get_execution(execution_id)

    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")

    return ExecutionResponse(
        id=execution["id"],
        suggestion_id=execution["suggestion_id"],
        status=execution["status"],
        logs=execution.get("logs"),
        commit_sha=execution.get("commit_sha"),
        error_message=execution.get("error_message"),
        started_at=execution.get("started_at"),
        completed_at=execution.get("completed_at"),
        created_at=execution["created_at"],
    )


@router.get("/suggestion/{suggestion_id}", response_model=ExecutionResponse | None)
async def get_execution_by_suggestion(
    suggestion_id: str,
    db: SupabaseClient = Depends(get_db),
) -> ExecutionResponse | None:
    """Get the latest execution for a suggestion."""
    execution = await db.get_execution_by_suggestion(suggestion_id)

    if not execution:
        return None

    return ExecutionResponse(
        id=execution["id"],
        suggestion_id=execution["suggestion_id"],
        status=execution["status"],
        logs=execution.get("logs"),
        commit_sha=execution.get("commit_sha"),
        error_message=execution.get("error_message"),
        started_at=execution.get("started_at"),
        completed_at=execution.get("completed_at"),
        created_at=execution["created_at"],
    )
