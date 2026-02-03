"""API routes for Notion import functionality."""

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel

from src.middleware.auth import get_current_user, CurrentUser
from src.models.notion import (
    NotionImportRequest,
    NotionImportResponse,
    NotionImportStatus,
)


router = APIRouter()


def get_nango_service():
    """Get Nango service from dependencies."""
    from src.dependencies import get_nango_service as _get_nango_service
    return _get_nango_service()


def get_notion_import_service():
    """Get Notion import service from dependencies."""
    from src.dependencies import get_notion_import_service as _get_notion_import_service
    return _get_notion_import_service()


# =============================================================================
# Response Models
# =============================================================================


class ImportStartResponse(BaseModel):
    """Response when starting an import."""
    import_id: str
    status: NotionImportStatus
    message: str


class ImportStatusResponse(BaseModel):
    """Response for import status check."""
    import_id: str
    status: NotionImportStatus
    pages_found: int
    pages_processed: int
    databases_found: int
    databases_processed: int
    recordings_created: int
    recording_ids: list[str]
    error: str | None = None


# =============================================================================
# Import Endpoints
# =============================================================================


@router.post("/notion", response_model=ImportStartResponse)
async def start_notion_import(
    request: NotionImportRequest,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
    notion_import_service=Depends(get_notion_import_service),
) -> ImportStartResponse:
    """Start a Notion import.

    Imports pages and databases from Notion into the Brain as recordings
    with source_type="import_structured".

    The import runs in the background and can be monitored via the status endpoint.

    Args:
        request: Import configuration (which pages, include databases, etc.)

    Returns:
        Import job ID and initial status
    """
    if not nango_service.is_configured:
        raise HTTPException(
            status_code=503,
            detail="Nango integration not configured. Cannot import from Notion.",
        )

    # Check Notion connection
    user_id = current_user.id
    connection = await nango_service.get_connection("notion", user_id)
    if not connection:
        raise HTTPException(
            status_code=400,
            detail="Notion not connected. Please connect your Notion account first.",
        )

    # Start import
    job = await notion_import_service.start_import(
        org_id=current_user.org_id,
        user_id=user_id,
        root_page_ids=request.root_page_ids,
        include_databases=request.include_databases,
        include_comments=request.include_comments,
        recursive=request.recursive,
    )

    return ImportStartResponse(
        import_id=job.import_id,
        status=job.status,
        message="Import started. Use the status endpoint to monitor progress.",
    )


@router.get("/notion/{import_id}", response_model=ImportStatusResponse)
async def get_notion_import_status(
    import_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    notion_import_service=Depends(get_notion_import_service),
) -> ImportStatusResponse:
    """Get the status of a Notion import.

    Args:
        import_id: The import job ID returned from start_notion_import

    Returns:
        Current status and progress of the import
    """
    job = await notion_import_service.get_import_status(import_id)

    if not job:
        raise HTTPException(
            status_code=404,
            detail=f"Import job {import_id} not found",
        )

    # Verify user has access to this import
    if job.org_id != current_user.org_id:
        raise HTTPException(
            status_code=403,
            detail="Access denied to this import job",
        )

    return ImportStatusResponse(
        import_id=job.import_id,
        status=job.status,
        pages_found=job.pages_found,
        pages_processed=job.pages_processed,
        databases_found=job.databases_found,
        databases_processed=job.databases_processed,
        recordings_created=job.recordings_created,
        recording_ids=job.recording_ids,
        error=job.error,
    )


@router.get("/notion", response_model=list[ImportStatusResponse])
async def list_notion_imports(
    current_user: CurrentUser = Depends(get_current_user),
    notion_import_service=Depends(get_notion_import_service),
) -> list[ImportStatusResponse]:
    """List all Notion imports for the current organization.

    Returns:
        List of import jobs with their status
    """
    # Note: In production, this would query the database
    # For now, we only have in-memory tracking, so this returns
    # jobs from the current session only
    jobs = [
        job for job in notion_import_service._jobs.values()
        if job.org_id == current_user.org_id
    ]

    return [
        ImportStatusResponse(
            import_id=job.import_id,
            status=job.status,
            pages_found=job.pages_found,
            pages_processed=job.pages_processed,
            databases_found=job.databases_found,
            databases_processed=job.databases_processed,
            recordings_created=job.recordings_created,
            recording_ids=job.recording_ids,
            error=job.error,
        )
        for job in sorted(jobs, key=lambda j: j.created_at, reverse=True)
    ]
