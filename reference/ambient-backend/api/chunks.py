"""API routes for chunk ingestion (unified Engine architecture)."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel

from src.middleware.auth import get_current_user, CurrentUser
from src.models.chunk import Chunk, ChunkCreate, ChunkBatch, EngineStatus

router = APIRouter()


async def get_supabase():
    """Get Supabase client."""
    from src.models.database import SupabaseClient
    from src.config import get_settings
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


def get_engine_service():
    """Get engine service from dependencies."""
    from src.dependencies import get_engine_service as _get_engine_service
    return _get_engine_service()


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


@router.post("", response_model=ChunkResponse)
async def create_chunk(
    chunk: ChunkCreate,
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
) -> ChunkResponse:
    """Ingest a single chunk from a device.

    This is the main ingestion endpoint for the unified Engine architecture.
    Chunks are stored in the database and processed by the Engine in batches.
    """
    chunk_id = str(uuid4())

    data = {
        "id": chunk_id,
        "org_id": current_user.org_id,
        "device_id": str(chunk.device_id),
        "timestamp": chunk.timestamp.isoformat(),
        "text": chunk.text,
        "processed": False,
        "created_at": datetime.utcnow().isoformat(),
    }

    try:
        await supabase.client.table("chunks").insert(data).execute()
    except Exception as e:
        print(f"[Chunks] ERROR: Failed to insert chunk: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Failed to store chunk")

    print(f"[Chunks] Received chunk {chunk_id} from device {chunk.device_id}", flush=True)

    return ChunkResponse(id=chunk_id)


@router.post("/batch", response_model=ChunkBatchResponse)
async def create_chunk_batch(
    batch: ChunkBatch,
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
) -> ChunkBatchResponse:
    """Ingest multiple chunks at once.

    More efficient for batched uploads from devices.
    """
    chunk_ids = []
    now = datetime.utcnow().isoformat()

    rows = []
    for chunk in batch.chunks:
        chunk_id = str(uuid4())
        chunk_ids.append(chunk_id)
        rows.append({
            "id": chunk_id,
            "org_id": current_user.org_id,
            "device_id": str(chunk.device_id),
            "timestamp": chunk.timestamp.isoformat(),
            "text": chunk.text,
            "processed": False,
            "created_at": now,
        })

    try:
        await supabase.client.table("chunks").insert(rows).execute()
    except Exception as e:
        print(f"[Chunks] ERROR: Failed to insert batch: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Failed to store chunks")

    print(f"[Chunks] Received batch of {len(chunk_ids)} chunks", flush=True)

    return ChunkBatchResponse(count=len(chunk_ids), ids=chunk_ids)


@router.get("/status", response_model=ChunkStatusResponse)
async def get_chunk_status(
    current_user: CurrentUser = Depends(get_current_user),
    supabase=Depends(get_supabase),
) -> ChunkStatusResponse:
    """Get chunk processing status for the organization."""
    # Get pending count
    pending_result = await supabase.client.table("chunks") \
        .select("id", count="exact") \
        .eq("org_id", current_user.org_id) \
        .eq("processed", False) \
        .execute()
    pending = pending_result.count or 0

    # Get processed count
    processed_result = await supabase.client.table("chunks") \
        .select("id", count="exact") \
        .eq("org_id", current_user.org_id) \
        .eq("processed", True) \
        .execute()
    processed = processed_result.count or 0

    return ChunkStatusResponse(
        pending=pending,
        processed=processed,
        total=pending + processed,
    )
