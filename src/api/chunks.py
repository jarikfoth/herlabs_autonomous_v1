"""API routes for chunk ingestion."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel

from src.dependencies import get_db
from src.models.database import SupabaseClient
from src.models.schemas import ChunkCreate, ChunkBatch

router = APIRouter()

# Default org for development
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


class ChunkResponse(BaseModel):
    """Response for single chunk creation."""
    id: str
    message: str = "Chunk received"


class ChunkBatchResponse(BaseModel):
    """Response for batch chunk creation."""
    count: int
    ids: list[str]
    message: str = "Chunks received"


class ChunkStatusResponse(BaseModel):
    """Response for chunk status."""
    pending: int
    processed: int
    total: int


async def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    """Get org_id from header or use default."""
    return x_org_id or DEFAULT_ORG_ID


@router.post("", response_model=ChunkResponse)
async def create_chunk(
    chunk: ChunkCreate,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> ChunkResponse:
    """Ingest a single chunk from a device.

    This is the main ingestion endpoint for the unified Engine architecture.
    Chunks are stored in the database and processed by the Engine in batches.
    """
    try:
        result = await db.create_chunk(
            org_id=org_id,
            device_id=str(chunk.device_id),
            timestamp=chunk.timestamp,
            text=chunk.text,
        )
        chunk_id = result["id"]
        print(f"[Chunks] Received chunk {chunk_id} from device {chunk.device_id}", flush=True)
        return ChunkResponse(id=chunk_id)
    except Exception as e:
        print(f"[Chunks] ERROR: Failed to insert chunk: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Failed to store chunk")


@router.post("/batch", response_model=ChunkBatchResponse)
async def create_chunk_batch(
    batch: ChunkBatch,
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> ChunkBatchResponse:
    """Ingest multiple chunks at once.

    More efficient for batched uploads from devices.
    """
    try:
        chunks_data = [
            {
                "device_id": chunk.device_id,
                "timestamp": chunk.timestamp,
                "text": chunk.text,
            }
            for chunk in batch.chunks
        ]
        results = await db.create_chunks_batch(org_id=org_id, chunks=chunks_data)
        chunk_ids = [r["id"] for r in results]
        print(f"[Chunks] Received batch of {len(chunk_ids)} chunks", flush=True)
        return ChunkBatchResponse(count=len(chunk_ids), ids=chunk_ids)
    except Exception as e:
        print(f"[Chunks] ERROR: Failed to insert batch: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Failed to store chunks")


@router.get("/status", response_model=ChunkStatusResponse)
async def get_chunk_status(
    org_id: str = Depends(get_org_id),
    db: SupabaseClient = Depends(get_db),
) -> ChunkStatusResponse:
    """Get chunk processing status for the organization."""
    pending = await db.count_pending_chunks(org_id)

    # Get processed count
    result = await db.client.table("chunks") \
        .select("id", count="exact") \
        .eq("org_id", org_id) \
        .eq("processed", True) \
        .execute()
    processed = result.count or 0

    return ChunkStatusResponse(
        pending=pending,
        processed=processed,
        total=pending + processed,
    )
