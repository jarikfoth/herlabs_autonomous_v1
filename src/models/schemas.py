"""Pydantic schemas for API request/response models."""

from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# Enums
class SuggestionStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    READY = "ready"
    APPROVED = "approved"
    REJECTED = "rejected"
    MERGED = "merged"


class ExecutionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ChangeType(str, Enum):
    FEATURE = "feature"
    BUG_FIX = "bug_fix"
    REFACTOR = "refactor"
    DOCUMENTATION = "documentation"
    TEST = "test"
    OTHER = "other"


# Organization schemas
class OrgCreate(BaseModel):
    name: str


class Org(BaseModel):
    id: UUID
    name: str
    created_at: datetime

    class Config:
        from_attributes = True


# Project schemas
class ProjectCreate(BaseModel):
    name: str
    path: str = Field(..., description="Local filesystem path to the project")
    repo_url: str | None = Field(default=None, description="GitHub/GitLab URL (optional)")
    description: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    repo_url: str | None = None


class Project(BaseModel):
    id: UUID
    org_id: UUID
    name: str
    path: str
    repo_url: str | None = None
    description: str | None = None
    indexed_at: datetime | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class ProjectIndex(BaseModel):
    """Index data for a project."""
    readme_content: str | None = None
    package_json: dict[str, Any] | None = None
    key_files: list[str] = []
    architecture_notes: str | None = None
    tech_stack: list[str] = []


# Chunk schemas (for transcript ingestion)
class ChunkCreate(BaseModel):
    device_id: UUID = Field(..., description="UUID of the device that produced this chunk")
    timestamp: datetime = Field(..., description="When the audio was spoken")
    text: str = Field(..., min_length=1, description="Transcribed text")


class Chunk(BaseModel):
    id: UUID
    org_id: UUID
    device_id: UUID
    timestamp: datetime
    text: str
    processed: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


class ChunkBatch(BaseModel):
    chunks: list[ChunkCreate] = Field(..., min_length=1, max_length=100)


class EngineStatus(BaseModel):
    org_id: UUID
    last_run: datetime | None = None
    last_run_chunks_processed: int = 0
    pending_chunks: int = 0
    is_running: bool = False


class Conversation(BaseModel):
    """A detected conversation from grouped chunks."""
    chunks: list[Chunk]
    device_ids: set[UUID]
    start_time: datetime
    end_time: datetime
    merged_text: str | None = None

    class Config:
        arbitrary_types_allowed = True


# Extraction schemas
class ExtractedDecision(BaseModel):
    title: str
    summary: str
    confidence: ConfidenceLevel
    rationale: str | None = None


class ExtractedTask(BaseModel):
    title: str
    description: str
    change_type: ChangeType
    affected_areas: list[str] = []
    priority: str = "medium"


class ExtractedEntities(BaseModel):
    people: list[str] = []
    projects: list[str] = []
    technologies: list[str] = []


class ExtractionResult(BaseModel):
    decisions: list[ExtractedDecision] = []
    tasks: list[ExtractedTask] = []
    entities: ExtractedEntities = ExtractedEntities()
    summary: str = ""
    key_points: list[str] = []


# Decision schemas (for Org Brain)
class DecisionCreate(BaseModel):
    title: str
    summary: str
    context: str | None = None
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    meeting_context: str | None = None


class Decision(BaseModel):
    id: UUID
    org_id: UUID
    title: str
    summary: str
    context: str | None = None
    confidence: ConfidenceLevel
    meeting_context: str | None = None
    created_at: datetime

    class Config:
        from_attributes = True


# Suggestion schemas
class SuggestionCreate(BaseModel):
    project_id: UUID
    title: str
    summary: str
    plan: str
    meeting_context: str | None = None
    org_context: str | None = None
    change_type: ChangeType = ChangeType.FEATURE


class SuggestionUpdate(BaseModel):
    status: SuggestionStatus | None = None
    worktree_path: str | None = None
    branch_name: str | None = None


class Suggestion(BaseModel):
    id: UUID
    org_id: UUID
    project_id: UUID
    title: str
    summary: str
    plan: str
    meeting_context: str | None = None
    org_context: str | None = None
    change_type: ChangeType
    branch_name: str | None = None
    worktree_path: str | None = None
    status: SuggestionStatus
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class SuggestionWithProject(Suggestion):
    project: Project


# Execution schemas
class ExecutionCreate(BaseModel):
    suggestion_id: UUID


class ExecutionUpdate(BaseModel):
    status: ExecutionStatus | None = None
    logs: str | None = None
    commit_sha: str | None = None
    error_message: str | None = None


class Execution(BaseModel):
    id: UUID
    suggestion_id: UUID
    status: ExecutionStatus
    logs: str | None = None
    commit_sha: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime

    class Config:
        from_attributes = True


# Embedding schemas
class EmbeddingCreate(BaseModel):
    source_type: str  # "decision", "meeting", "codebase"
    source_id: UUID
    content: str


class Embedding(BaseModel):
    id: UUID
    org_id: UUID
    source_type: str
    source_id: UUID
    content: str
    created_at: datetime

    class Config:
        from_attributes = True


# Transcript input (for manual paste)
class TranscriptInput(BaseModel):
    """Input for pasting a meeting transcript manually."""
    text: str = Field(..., min_length=10, description="The meeting transcript text")
    project_id: UUID | None = Field(default=None, description="Target project for suggestions")
    meeting_title: str | None = Field(default=None, description="Optional title for the meeting")


# API response schemas
class DiffPreview(BaseModel):
    """Git diff preview for a suggestion."""
    suggestion_id: UUID
    branch_name: str
    diff: str
    files_changed: list[str]
    insertions: int
    deletions: int


class ApprovalResult(BaseModel):
    """Result of approving/rejecting a suggestion."""
    suggestion_id: UUID
    status: SuggestionStatus
    message: str
    commit_sha: str | None = None


# WebSocket schemas
class TranscriptChunk(BaseModel):
    text: str
    speaker_id: str | None = None
    start_time: float
    end_time: float
    is_final: bool


class WebSocketMessage(BaseModel):
    type: str
    data: dict[str, Any]
