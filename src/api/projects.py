"""API routes for project registration and management."""

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.dependencies import get_db, get_indexer_service, get_embedding_service
from src.middleware.auth import get_current_user, CurrentUser, require_org
from src.models.database import SupabaseClient
from src.models.schemas import ProjectCreate, ProjectUpdate, ProjectIndex
from src.services.indexer import IndexerService
from src.services.embeddings import EmbeddingService

router = APIRouter()

# Directory to clone GitHub repos into
REPOS_DIR = Path.home() / ".autonomous-codebase" / "repos"


def is_github_url(path: str) -> bool:
    """Check if the path is a GitHub URL."""
    return path.startswith("https://github.com/") or path.startswith("git@github.com:")


def extract_repo_name(url: str) -> str:
    """Extract repo name from GitHub URL."""
    # Remove .git suffix if present
    url = url.rstrip("/").removesuffix(".git")
    # Get the last part of the URL
    return url.split("/")[-1]


def clone_github_repo(url: str) -> Path:
    """Clone a GitHub repo and return the local path."""
    # Ensure repos directory exists
    REPOS_DIR.mkdir(parents=True, exist_ok=True)

    repo_name = extract_repo_name(url)
    local_path = REPOS_DIR / repo_name

    # If already cloned, just pull latest
    if local_path.exists() and (local_path / ".git").exists():
        print(f"[Projects] Repo already exists, pulling latest: {local_path}", flush=True)
        try:
            subprocess.run(
                ["git", "pull"],
                cwd=local_path,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as e:
            print(f"[Projects] Warning: git pull failed: {e.stderr}", flush=True)
        return local_path

    # Clone the repo
    print(f"[Projects] Cloning {url} to {local_path}", flush=True)
    try:
        subprocess.run(
            ["git", "clone", url, str(local_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to clone repository: {e.stderr}"
        )

    return local_path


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


class ProjectLinkRequest(BaseModel):
    """Request to link a project with keywords."""
    auto_suggest: bool = True
    keywords: list[str] | None = None


class ProjectLinkResponse(BaseModel):
    """Response for project link."""
    id: str
    project_id: str
    org_id: str
    auto_suggest: bool
    keywords: list[str]
    created_at: str


@router.post("", response_model=ProjectResponse)
async def create_project(
    project: ProjectCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
) -> ProjectResponse:
    """Register a new project (codebase).

    The project path can be:
    - A local filesystem path (e.g., /Users/me/myproject)
    - A GitHub URL (e.g., https://github.com/user/repo) - will be auto-cloned

    After registration, the project will be indexed to extract key information
    and embeddings will be created for brain integration.
    """
    org_id = require_org(current_user)
    input_path = project.path.strip()
    repo_url = project.repo_url

    # Handle GitHub URLs - clone them locally
    if is_github_url(input_path):
        repo_url = input_path  # Store the original URL
        path = clone_github_repo(input_path)
        print(f"[Projects] Cloned GitHub repo to: {path}", flush=True)
    else:
        path = Path(input_path)
        if not path.exists():
            raise HTTPException(status_code=400, detail=f"Path does not exist: {project.path}")
        if not path.is_dir():
            raise HTTPException(status_code=400, detail=f"Path is not a directory: {project.path}")

    # Check for .git directory
    git_dir = path / ".git"
    if not git_dir.exists():
        raise HTTPException(
            status_code=400,
            detail=f"Path is not a git repository: {path}. Initialize with 'git init' first."
        )

    # Create project in database
    result = await db.create_project(
        org_id=org_id,
        name=project.name,
        path=str(path.resolve()),  # Store absolute path
        repo_url=repo_url,  # Use cloned URL if from GitHub
        description=project.description,
    )

    project_id = result["id"]

    # Index the project and create embeddings
    index = None
    try:
        # Set up indexer with embedding service
        indexer.set_embedding_service(embedding_service)
        indexer.set_db(db)

        index, embeddings_count = await indexer.index_and_embed_project(
            org_id=org_id,
            project_id=project_id,
            project_path=str(path.resolve()),
        )
        print(f"[Projects] Created {embeddings_count} embeddings for project", flush=True)

        # Extract keywords for auto-linking
        keywords = await indexer.get_project_keywords(str(path.resolve()))

        # Auto-create project link with keywords
        await db.create_project_link(
            org_id=org_id,
            project_id=project_id,
            auto_suggest=True,
            keywords=keywords,
        )

        # Update with indexed_at timestamp and index data
        result = await db.update_project(
            project_id,
            indexed_at=datetime.utcnow().isoformat(),
            index_data=index.model_dump() if hasattr(index, 'model_dump') else None,
        )
    except Exception as e:
        print(f"[Projects] Warning: Failed to index project: {e}", flush=True)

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
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> ProjectListResponse:
    """List all registered projects for the organization."""
    org_id = require_org(current_user)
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
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
) -> ProjectResponse:
    """Get a project by ID with its index."""
    require_org(current_user)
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
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> ProjectResponse:
    """Update a project's metadata."""
    require_org(current_user)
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
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> dict[str, str]:
    """Delete a project registration.

    Note: This does not delete the actual codebase, only the registration.
    """
    require_org(current_user)
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    await db.delete_project(project_id)

    return {"message": "Project deleted successfully"}


@router.post("/{project_id}/reindex", response_model=ProjectResponse)
async def reindex_project(
    project_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
) -> ProjectResponse:
    """Re-index a project to refresh its metadata and embeddings."""
    org_id = require_org(current_user)
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Check path still exists
    if not Path(project["path"]).exists():
        raise HTTPException(
            status_code=400,
            detail=f"Project path no longer exists: {project['path']}"
        )

    # Re-index with embeddings
    try:
        indexer.set_embedding_service(embedding_service)
        indexer.set_db(db)

        index, embeddings_count = await indexer.index_and_embed_project(
            org_id=org_id,
            project_id=project_id,
            project_path=project["path"],
        )
        print(f"[Projects] Re-indexed with {embeddings_count} embeddings", flush=True)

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


@router.post("/{project_id}/link", response_model=ProjectLinkResponse)
async def link_project(
    project_id: str,
    request: ProjectLinkRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
    indexer: IndexerService = Depends(get_indexer_service),
) -> ProjectLinkResponse:
    """Link a project to the organization with keywords for task matching."""
    org_id = require_org(current_user)
    project = await db.get_project(project_id)

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Get keywords from request or auto-extract
    keywords = request.keywords
    if not keywords and Path(project["path"]).exists():
        try:
            keywords = await indexer.get_project_keywords(project["path"])
        except Exception as e:
            print(f"[Projects] Warning: Failed to extract keywords: {e}", flush=True)
            keywords = []

    # Create or update link
    try:
        link = await db.create_project_link(
            org_id=org_id,
            project_id=project_id,
            auto_suggest=request.auto_suggest,
            keywords=keywords or [],
        )
    except Exception:
        # Link might already exist, try to update
        links = await db.get_project_links(org_id=org_id, project_id=project_id)
        if links:
            link = await db.update_project_link(
                links[0]["id"],
                auto_suggest=request.auto_suggest,
                keywords=keywords or [],
            )
        else:
            raise HTTPException(status_code=500, detail="Failed to create project link")

    return ProjectLinkResponse(
        id=link["id"],
        project_id=link["project_id"],
        org_id=link["org_id"],
        auto_suggest=link["auto_suggest"],
        keywords=link["keywords"] or [],
        created_at=link["created_at"],
    )


@router.get("/{project_id}/link", response_model=ProjectLinkResponse | None)
async def get_project_link(
    project_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    db: SupabaseClient = Depends(get_db),
) -> ProjectLinkResponse | None:
    """Get the link settings for a project."""
    org_id = require_org(current_user)

    links = await db.get_project_links(org_id=org_id, project_id=project_id)

    if not links:
        return None

    link = links[0]
    return ProjectLinkResponse(
        id=link["id"],
        project_id=link["project_id"],
        org_id=link["org_id"],
        auto_suggest=link["auto_suggest"],
        keywords=link["keywords"] or [],
        created_at=link["created_at"],
    )
