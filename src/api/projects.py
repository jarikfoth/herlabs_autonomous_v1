"""API routes for project registration and management."""

from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel

from src.dependencies import get_db, get_indexer_service
from src.models.database import SupabaseClient
from src.models.schemas import Project, ProjectCreate, ProjectUpdate, ProjectIndex
from src.services.indexer import IndexerService

router = APIRouter()

# Default org for development
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class ProjectResponse(BaseModel):
    """Full project response with index."""
    id: str
    org_id: str
    name: str
    path: str
    repo_url: str | None = None
    description: str | None = None
    indexed_at: datetime | None = None
    created_at: datetime
    index: ProjectIndex | None = None


class ProjectListResponse(BaseModel):
    """List of projects."""
    projects: list[ProjectResponse]
    total: int


async def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    """Get org_id from header or use default."""
    return x_org_id or DEFAULT_ORG_ID


@router.post("", response_model=ProjectResponse)
async def create_project(
    project: ProjectCreate,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
) -> ProjectResponse:
    """Register a new project (codebase).

    The project path must exist on the local filesystem.
    After registration, the project will be indexed to extract key information.
    """
    # Validate path exists
    path = Path(project.path)
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"Path does not exist: {project.path}")
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {project.path}")

    # Check for .git directory
    git_dir = path / ".git"
    if not git_dir.exists():
        raise HTTPException(
            status_code=400,
            detail=f"Path is not a git repository: {project.path}. Initialize with 'git init' first."
        )

    # Create project in database
    result = await db.create_project(
        org_id=org_id,
        name=project.name,
        path=str(path.resolve()),  # Store absolute path
        repo_url=project.repo_url,
        description=project.description,
    )

    # Index the project
    try:
        index = await indexer.index_project(str(path.resolve()))
        # Update with indexed_at timestamp
        result = await db.update_project(
            result["id"],
            indexed_at=datetime.utcnow().isoformat(),
        )
    except Exception as e:
        print(f"[Projects] Warning: Failed to index project: {e}", flush=True)
        index = None

    return ProjectResponse(
        id=result["id"],
        org_id=result["org_id"],
        name=result["name"],
        path=result["path"],
        repo_url=result.get("repo_url"),
        description=result.get("description"),
        indexed_at=result.get("indexed_at"),
        created_at=result["created_at"],
        index=index,
    )


@router.get("", response_model=ProjectListResponse)
async def list_projects(
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> ProjectListResponse:
    """List all registered projects for the organization."""
    projects = await db.list_projects(org_id=org_id)

    return ProjectListResponse(
        projects=[
            ProjectResponse(
                id=p["id"],
                org_id=p["org_id"],
                name=p["name"],
                path=p["path"],
                repo_url=p.get("repo_url"),
                description=p.get("description"),
                indexed_at=p.get("indexed_at"),
                created_at=p["created_at"],
                index=None,  # Don't include full index in list
            )
            for p in projects
        ],
        total=len(projects),
    )


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
) -> ProjectResponse:
    """Get a project by ID with its index."""
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Re-index if needed
    index = None
    if Path(project["path"]).exists():
        try:
            index = await indexer.index_project(project["path"])
        except Exception as e:
            print(f"[Projects] Warning: Failed to index project: {e}", flush=True)

    return ProjectResponse(
        id=project["id"],
        org_id=project["org_id"],
        name=project["name"],
        path=project["path"],
        repo_url=project.get("repo_url"),
        description=project.get("description"),
        indexed_at=project.get("indexed_at"),
        created_at=project["created_at"],
        index=index,
    )


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    update: ProjectUpdate,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> ProjectResponse:
    """Update a project's metadata."""
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    updates = {}
    if update.name is not None:
        updates["name"] = update.name
    if update.description is not None:
        updates["description"] = update.description
    if update.repo_url is not None:
        updates["repo_url"] = update.repo_url

    if updates:
        project = await db.update_project(project_id, **updates)

    return ProjectResponse(
        id=project["id"],
        org_id=project["org_id"],
        name=project["name"],
        path=project["path"],
        repo_url=project.get("repo_url"),
        description=project.get("description"),
        indexed_at=project.get("indexed_at"),
        created_at=project["created_at"],
        index=None,
    )


@router.delete("/{project_id}")
async def delete_project(
    project_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> dict[str, str]:
    """Delete a project registration.

    Note: This does not delete the actual codebase, only the registration.
    """
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    await db.delete_project(project_id)

    return {"message": "Project deleted successfully"}


@router.post("/{project_id}/reindex", response_model=ProjectResponse)
async def reindex_project(
    project_id: str,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
) -> ProjectResponse:
    """Re-index a project to refresh its metadata."""
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Check path still exists
    if not Path(project["path"]).exists():
        raise HTTPException(
            status_code=400,
            detail=f"Project path no longer exists: {project['path']}"
        )

    # Re-index
    try:
        index = await indexer.index_project(project["path"])
        project = await db.update_project(
            project_id,
            indexed_at=datetime.utcnow().isoformat(),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to index project: {e}")

    return ProjectResponse(
        id=project["id"],
        org_id=project["org_id"],
        name=project["name"],
        path=project["path"],
        repo_url=project.get("repo_url"),
        description=project.get("description"),
        indexed_at=project.get("indexed_at"),
        created_at=project["created_at"],
        index=index,
    )
