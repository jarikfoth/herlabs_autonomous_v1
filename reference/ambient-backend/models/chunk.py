"""Chunk models for the unified Engine architecture."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ChunkCreate(BaseModel):
    """Request model for creating a new chunk."""

    device_id: UUID = Field(..., description="UUID of the device that produced this chunk")
    timestamp: datetime = Field(..., description="When the audio was spoken")
    text: str = Field(..., min_length=1, description="Transcribed text")


class Chunk(BaseModel):
    """A raw transcript chunk from a device."""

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
    """Batch of chunks for bulk ingestion."""

    chunks: list[ChunkCreate] = Field(..., min_length=1, max_length=100)


class EngineStatus(BaseModel):
    """Status of the Engine for an organization."""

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
