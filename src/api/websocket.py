"""WebSocket endpoints for real-time transcription."""

import asyncio
import time
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from src.config import get_settings
from src.context.org_context import OrgContext
from src.models.database import SupabaseClient
from src.models.schemas import TranscriptChunk
from src.services.transcription import TranscriptionService, ReconnectionStatus

router = APIRouter()

# Configuration
KEEPALIVE_INTERVAL = 15
SEGMENT_SAVE_MAX_RETRIES = 3
SEGMENT_SAVE_RETRY_DELAY = 1.0

# Default org for dev mode
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


@router.websocket("/transcribe")
async def transcribe_websocket(
    websocket: WebSocket,
    org_id: str = Query(default=DEFAULT_ORG_ID),
    device_id: str = Query(default=""),
) -> None:
    """WebSocket endpoint for real-time transcription to chunks table.

    Client sends: binary audio data (16-bit PCM, 16kHz)
    Server sends: JSON transcript chunks

    Query params:
    - org_id: Organization ID
    - device_id: Device ID (generated if not provided)

    Protocol:
    1. Client connects with org_id and optional device_id
    2. Client sends audio chunks as binary messages
    3. Server transcribes and saves to chunks table
    4. Client sends "stop" text message to end
    5. Server closes connection
    """
    print("[WS] Connection attempt", flush=True)
    await websocket.accept()
    print("[WS] Accepted", flush=True)

    settings = get_settings()

    # Use provided device_id or generate one
    effective_device_id = device_id or str(uuid4())
    print(f"[WS] Session: org={org_id}, device={effective_device_id}", flush=True)

    # Set OrgContext
    OrgContext.set(org_id)

    # Initialize services
    try:
        supabase = SupabaseClient(settings)
        await supabase.connect()
        print("[WS] Supabase connected", flush=True)
    except Exception as e:
        print(f"[WS] ERROR connecting to Supabase: {e}", flush=True)
        await websocket.close(code=1011, reason="Database error")
        return

    try:
        transcription_service = TranscriptionService(settings)
        print("[WS] TranscriptionService created", flush=True)
    except Exception as e:
        print(f"[WS] ERROR creating TranscriptionService: {e}", flush=True)
        await websocket.close(code=1011, reason="Transcription service error")
        return

    # Track state
    total_chunk_count = 0
    stop_requested = False
    is_reconnecting = False
    failed_chunks: list[dict[str, Any]] = []

    async def save_chunk_with_retry(chunk_data: dict[str, Any]) -> bool:
        """Save chunk to Supabase with retry logic."""
        for attempt in range(SEGMENT_SAVE_MAX_RETRIES):
            try:
                await supabase.create_chunk(
                    org_id=chunk_data["org_id"],
                    device_id=chunk_data["device_id"],
                    timestamp=datetime.fromisoformat(chunk_data["timestamp"].replace("Z", "+00:00")),
                    text=chunk_data["text"],
                )
                return True
            except Exception as e:
                if attempt < SEGMENT_SAVE_MAX_RETRIES - 1:
                    print(f"[WS] Chunk save attempt {attempt + 1} failed: {e}, retrying...", flush=True)
                    await asyncio.sleep(SEGMENT_SAVE_RETRY_DELAY * (attempt + 1))
                else:
                    print(f"[WS] Chunk save failed after {SEGMENT_SAVE_MAX_RETRIES} attempts: {e}", flush=True)
                    return False
        return False

    async def on_transcript(chunk: TranscriptChunk) -> None:
        """Handle transcript chunk from Deepgram."""
        nonlocal total_chunk_count

        # Only save final results with non-empty text
        if chunk.is_final and chunk.text.strip():
            chunk_data = {
                "org_id": org_id,
                "device_id": effective_device_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "text": chunk.text,
            }

            if await save_chunk_with_retry(chunk_data):
                total_chunk_count += 1
                if total_chunk_count % 10 == 0:
                    print(f"[WS] Progress: {total_chunk_count} chunks saved", flush=True)
            else:
                failed_chunks.append(chunk_data)

        # Send to client
        try:
            await websocket.send_json({
                "type": "transcript",
                "data": {
                    "speaker_id": chunk.speaker_id,
                    "text": chunk.text,
                    "start_time": chunk.start_time,
                    "end_time": chunk.end_time,
                    "is_final": chunk.is_final,
                },
            })
        except Exception as e:
            print(f"[WS] ERROR sending to client: {e}", flush=True)

    def on_error(error: Exception) -> None:
        """Handle transcription errors."""
        print(f"[WS] Transcription error: {error}", flush=True)

    async def on_reconnection_status(status: ReconnectionStatus, data: dict[str, Any]) -> None:
        """Handle reconnection status updates."""
        nonlocal is_reconnecting
        is_reconnecting = status in (ReconnectionStatus.STARTED, ReconnectionStatus.ATTEMPTING, ReconnectionStatus.FAILED)

        try:
            await websocket.send_json({
                "type": "reconnection_status",
                "data": data,
            })
        except Exception as e:
            print(f"[WS] ERROR sending reconnection status: {e}", flush=True)

    # Create live connection
    print("[WS] Creating Deepgram live connection...", flush=True)
    try:
        connection = await transcription_service.create_live_connection(
            on_transcript=on_transcript,
            on_error=on_error,
            on_status=on_reconnection_status,
        )
        await connection.start()
        print("[WS] Deepgram live connection started", flush=True)
    except Exception as e:
        print(f"[WS] ERROR creating Deepgram connection: {e}", flush=True)
        await websocket.close(code=1011, reason="Deepgram connection error")
        return

    # Keepalive task
    async def keepalive_task() -> None:
        """Send periodic pings to keep connection alive."""
        while not stop_requested:
            try:
                await asyncio.sleep(KEEPALIVE_INTERVAL)
                if stop_requested:
                    break
                await websocket.send_json({
                    "type": "ping",
                    "data": {
                        "timestamp": time.time(),
                        "chunks_saved": total_chunk_count,
                    },
                })
            except Exception:
                break

    keepalive = asyncio.create_task(keepalive_task())

    # Main message loop
    try:
        await websocket.send_json({
            "type": "ready",
            "data": {
                "org_id": org_id,
                "device_id": effective_device_id,
            },
        })

        while True:
            message = await websocket.receive()

            if message["type"] == "websocket.disconnect":
                print("[WS] Client disconnected", flush=True)
                break

            if "bytes" in message:
                # Audio data
                await connection.send_audio(message["bytes"])

            elif "text" in message:
                text = message["text"]
                if text == "stop":
                    print("[WS] Stop requested by client", flush=True)
                    stop_requested = True
                    break

    except WebSocketDisconnect:
        print("[WS] WebSocket disconnected", flush=True)
    except Exception as e:
        print(f"[WS] ERROR in message loop: {e}", flush=True)
    finally:
        stop_requested = True
        keepalive.cancel()
        await connection.stop()

        # Retry failed chunks
        if failed_chunks:
            print(f"[WS] Retrying {len(failed_chunks)} failed chunks...", flush=True)
            for chunk_data in failed_chunks:
                await save_chunk_with_retry(chunk_data)

        print(f"[WS] Session ended. Total chunks saved: {total_chunk_count}", flush=True)

        try:
            await websocket.send_json({
                "type": "session_end",
                "data": {
                    "total_chunks": total_chunk_count,
                    "failed_chunks": len(failed_chunks),
                },
            })
        except Exception:
            pass
