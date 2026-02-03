"""WebSocket endpoints for real-time transcription.

V2 Architecture: Web recordings feed directly into chunks table, processed by Engine.
No recording_id needed - chunks are aggregated by org_id and processed periodically.
"""

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4, uuid5, UUID, NAMESPACE_DNS

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from src.dependencies import get_engine_service
from src.models.schemas import TranscriptChunk
from src.models.database import SupabaseClient
from src.config import get_settings
from src.services.transcription import TranscriptionService, ReconnectionStatus
from src.context.org_context import OrgContext

logger = logging.getLogger(__name__)
router = APIRouter()

# Configuration for long recordings
KEEPALIVE_INTERVAL = 15  # Send ping every 15 seconds
SEGMENT_FLUSH_INTERVAL = 30  # Flush segments to DB every 30 seconds
MAX_SEGMENTS_IN_MEMORY = 50  # Keep only last N segments in memory after flush

# Segment save retry configuration
SEGMENT_SAVE_MAX_RETRIES = 3
SEGMENT_SAVE_RETRY_DELAY = 1.0  # seconds

# Session health check configuration
SESSION_HEALTH_CHECK_INTERVAL = 120  # Check DB health every 2 minutes during recording

# Default org for dev mode
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


async def verify_auth_token(token: str, settings: Any) -> tuple[str, str] | None:
    """Verify auth token and return (user_id, org_id) or None."""
    if not token:
        return None
    try:
        from supabase import create_client
        supabase = create_client(settings.supabase_url, settings.supabase_key)
        user_response = supabase.auth.get_user(token)

        if not user_response or not user_response.user:
            return None

        user = user_response.user
        user_id = user.id

        # Get org membership
        org_result = supabase.rpc(
            "get_user_organization", {"p_user_id": user_id}
        ).execute()

        if org_result.data and len(org_result.data) > 0:
            org_id = org_result.data[0].get("org_id")
            if org_id:
                return (user_id, org_id)

        return None
    except Exception as e:
        print(f"[WS] Auth verification failed: {e}", flush=True)
        return None


@router.websocket("/chunks")
async def transcribe_chunks_websocket(
    websocket: WebSocket,
    token: str = Query(default=""),
) -> None:
    """V2 WebSocket endpoint for real-time transcription to chunks table.

    Client sends: binary audio data (16-bit PCM, 16kHz)
    Server sends: JSON transcript chunks

    Query params:
    - token: Auth token (optional in dev mode)

    Protocol:
    1. Client connects with optional token
    2. Client sends audio chunks as binary messages
    3. Server transcribes and saves to chunks table (no recording_id)
    4. Client sends "stop" text message to end
    5. Server triggers Engine processing
    6. Server closes connection

    Key difference from V1: No recording_id needed. Chunks go directly to
    the chunks table with org_id + device_id, and Engine processes them.
    """
    print("[WS V2] Connection attempt for chunks endpoint", flush=True)
    await websocket.accept()
    print("[WS V2] Accepted", flush=True)

    try:
        settings = get_settings()
        print("[WS V2] Settings loaded", flush=True)
    except Exception as e:
        print(f"[WS V2] ERROR loading settings: {e}", flush=True)
        await websocket.close(code=1011, reason="Settings error")
        return

    # Authenticate
    auth_result = await verify_auth_token(token, settings) if token else None

    if auth_result:
        user_id, org_id = auth_result
        # Generate deterministic UUID for web device based on user_id
        device_id = str(uuid5(NAMESPACE_DNS, f"web.ambient.{user_id}"))
        print(f"[WS V2] Authenticated: user={user_id}, org={org_id}", flush=True)
    elif settings.debug:
        # Dev mode fallback
        user_id = DEFAULT_ORG_ID
        org_id = DEFAULT_ORG_ID
        device_id = str(uuid4())  # Random UUID for dev mode
        print(f"[WS V2] Dev mode: org={org_id}, device={device_id}", flush=True)
    else:
        print("[WS V2] Auth required in production", flush=True)
        await websocket.close(code=1008, reason="Authentication required")
        return

    # Set OrgContext for this request
    OrgContext.set(org_id)

    try:
        supabase = SupabaseClient(settings)
        await supabase.connect()
        print("[WS V2] Supabase connected", flush=True)
    except Exception as e:
        print(f"[WS V2] ERROR connecting to Supabase: {e}", flush=True)
        await websocket.close(code=1011, reason="Database error")
        return

    try:
        transcription_service = TranscriptionService(settings)
        print("[WS V2] TranscriptionService created", flush=True)
    except Exception as e:
        print(f"[WS V2] ERROR creating TranscriptionService: {e}", flush=True)
        await websocket.close(code=1011, reason="Transcription service error")
        return

    # Track chunks saved
    total_chunk_count = 0
    last_activity_time = time.time()
    connection_healthy = True
    stop_requested = False
    is_reconnecting = False
    failed_chunks: list[dict[str, Any]] = []

    async def save_chunk_with_retry(
        chunk_data: dict[str, Any],
        max_retries: int = SEGMENT_SAVE_MAX_RETRIES,
    ) -> bool:
        """Save chunk to Supabase with retry logic."""
        for attempt in range(max_retries):
            try:
                await supabase.client.table("chunks").insert({
                    "org_id": chunk_data["org_id"],
                    "device_id": chunk_data["device_id"],
                    "timestamp": chunk_data["timestamp"],
                    "text": chunk_data["text"],
                    "processed": False,
                }).execute()
                return True
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"[WS V2] Chunk save attempt {attempt + 1} failed: {e}, retrying...", flush=True)
                    await asyncio.sleep(SEGMENT_SAVE_RETRY_DELAY * (attempt + 1))
                else:
                    print(f"[WS V2] Chunk save failed after {max_retries} attempts: {e}", flush=True)
                    return False
        return False

    async def retry_failed_chunks() -> int:
        """Retry saving all failed chunks. Returns count of successfully saved."""
        nonlocal failed_chunks
        if not failed_chunks:
            return 0

        print(f"[WS V2] Retrying {len(failed_chunks)} failed chunks...", flush=True)
        saved_count = 0
        still_failed = []

        for chunk_data in failed_chunks:
            if await save_chunk_with_retry(chunk_data, max_retries=5):
                saved_count += 1
            else:
                still_failed.append(chunk_data)

        failed_chunks = still_failed
        print(f"[WS V2] Recovered {saved_count} chunks, {len(still_failed)} still failed", flush=True)
        return saved_count

    async def on_transcript(chunk: TranscriptChunk) -> None:
        """Handle transcript chunk from Deepgram - save to chunks table."""
        nonlocal total_chunk_count, last_activity_time
        last_activity_time = time.time()

        # Only save final results with non-empty text
        if chunk.is_final and chunk.text.strip():
            chunk_data = {
                "org_id": org_id,
                "device_id": device_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "text": chunk.text,
            }

            if await save_chunk_with_retry(chunk_data):
                total_chunk_count += 1
                if total_chunk_count % 10 == 0:
                    print(f"[WS V2] Progress: {total_chunk_count} chunks saved", flush=True)
            else:
                # Queue for retry at end
                failed_chunks.append(chunk_data)
                print(f"[WS V2] Queued chunk for retry, {len(failed_chunks)} in queue", flush=True)

        # Send to client
        try:
            await websocket.send_json({
                "type": "transcript",
                "data": {
                    "segment_id": chunk.segment_id,
                    "speaker_id": chunk.speaker_id,
                    "text": chunk.text,
                    "start_time": chunk.start_time,
                    "end_time": chunk.end_time,
                    "is_final": chunk.is_final,
                },
            })
        except Exception as e:
            print(f"[WS V2] ERROR sending to client: {e}", flush=True)

    def on_error(error: Exception) -> None:
        """Handle transcription errors."""
        nonlocal connection_healthy
        print(f"[WS V2] Transcription error: {error}", flush=True)
        connection_healthy = False

    async def on_reconnection_status(status: ReconnectionStatus, data: dict[str, Any]) -> None:
        """Handle reconnection status updates from Deepgram connection."""
        nonlocal is_reconnecting, connection_healthy

        is_reconnecting = status in (ReconnectionStatus.STARTED, ReconnectionStatus.ATTEMPTING, ReconnectionStatus.FAILED)

        if status == ReconnectionStatus.SUCCEEDED:
            connection_healthy = True
        elif status == ReconnectionStatus.GAVE_UP:
            connection_healthy = False

        try:
            await websocket.send_json({
                "type": "reconnection_status",
                "data": data,
            })
        except Exception as e:
            print(f"[WS V2] ERROR sending reconnection status: {e}", flush=True)

    # Create live connection
    print("[WS V2] Creating Deepgram live connection...", flush=True)
    try:
        connection = await transcription_service.create_live_connection(
            on_transcript=on_transcript,
            on_error=on_error,
            on_status=on_reconnection_status,
        )
        print("[WS V2] Deepgram live connection created", flush=True)
    except Exception as e:
        print(f"[WS V2] ERROR creating Deepgram connection: {e}", flush=True)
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

    # Health check task
    async def health_check_task() -> None:
        """Periodically verify database health."""
        nonlocal connection_healthy
        while not stop_requested:
            try:
                await asyncio.sleep(SESSION_HEALTH_CHECK_INTERVAL)
                if stop_requested:
                    break

                try:
                    await supabase._client.table("chunks").select("id").limit(1).execute()
                    db_healthy = True
                except Exception as e:
                    db_healthy = False
                    print(f"[WS V2] Health check - DB unhealthy: {e}", flush=True)

                await websocket.send_json({
                    "type": "health_status",
                    "data": {
                        "timestamp": time.time(),
                        "database_healthy": db_healthy,
                        "transcription_healthy": connection_healthy,
                        "chunks_saved": total_chunk_count,
                        "failed_chunks_queued": len(failed_chunks),
                    },
                })
            except Exception:
                break

    keepalive = None
    health_check = None

    try:
        print("[WS V2] Starting Deepgram connection...", flush=True)
        await connection.start()
        print("[WS V2] Deepgram connection started", flush=True)

        keepalive = asyncio.create_task(keepalive_task())
        health_check = asyncio.create_task(health_check_task())

        # Send ready message
        await websocket.send_json({
            "type": "ready",
            "data": {"org_id": org_id, "device_id": device_id},
        })
        print("[WS V2] Sent ready message to client", flush=True)

        while True:
            try:
                message = await asyncio.wait_for(
                    websocket.receive(),
                    timeout=60.0
                )
            except asyncio.TimeoutError:
                try:
                    await websocket.send_json({
                        "type": "status",
                        "data": {
                            "chunks_saved": total_chunk_count,
                            "connection_healthy": connection_healthy,
                        },
                    })
                except Exception:
                    print("[WS V2] Failed to send status, connection may be dead", flush=True)
                    break
                continue

            last_activity_time = time.time()

            if message.get("type") == "websocket.disconnect":
                print("[WS V2] Received disconnect message", flush=True)
                break

            if "bytes" in message:
                audio_data = message["bytes"]
                await connection.send_audio(audio_data)

            elif "text" in message:
                text = message["text"]
                try:
                    cmd = json.loads(text)
                    if cmd.get("type") == "stop":
                        print("[WS V2] Received stop command", flush=True)
                        break
                    elif cmd.get("type") == "pong":
                        pass
                except json.JSONDecodeError:
                    if text == "stop":
                        break

    except WebSocketDisconnect:
        print("[WS V2] Client disconnected", flush=True)
    except Exception as e:
        print(f"[WS V2] ERROR in main loop: {e}", flush=True)
        import traceback
        traceback.print_exc()

    finally:
        stop_requested = True
        print(f"[WS V2] Cleaning up... Total chunks saved: {total_chunk_count}", flush=True)

        if keepalive and not keepalive.done():
            keepalive.cancel()
            try:
                await keepalive
            except asyncio.CancelledError:
                pass

        if health_check and not health_check.done():
            health_check.cancel()
            try:
                await health_check
            except asyncio.CancelledError:
                pass

        try:
            await connection.stop()
            print("[WS V2] Deepgram connection stopped", flush=True)
        except Exception as e:
            print(f"[WS V2] ERROR stopping Deepgram: {e}", flush=True)

        # Retry failed chunks
        recovered_count = 0
        if failed_chunks:
            print(f"[WS V2] Attempting to recover {len(failed_chunks)} failed chunks...", flush=True)
            recovered_count = await retry_failed_chunks()
            total_chunk_count += recovered_count

        # Trigger Engine processing
        if total_chunk_count > 0:
            print(f"[WS V2] Triggering Engine for org {org_id}...", flush=True)
            try:
                engine = get_engine_service()
                # Process with extended window to catch all recent chunks
                result = await engine.process_window(org_id=org_id, window_minutes=10)
                print(f"[WS V2] Engine result: {result}", flush=True)
            except Exception as e:
                print(f"[WS V2] Engine trigger failed: {e}", flush=True)

        # Send completion message
        try:
            await websocket.send_json({
                "type": "complete",
                "data": {
                    "org_id": org_id,
                    "chunk_count": total_chunk_count,
                    "recovered_chunks": recovered_count,
                    "failed_chunks": len(failed_chunks),
                },
            })
            print(f"[WS V2] Sent completion message", flush=True)
        except Exception:
            pass

        try:
            await websocket.close()
            print("[WS V2] WebSocket closed", flush=True)
        except Exception:
            pass


# Legacy endpoint kept for backward compatibility
@router.websocket("/transcribe/{recording_id}")
async def transcribe_websocket(
    websocket: WebSocket,
    recording_id: str,
) -> None:
    """Legacy WebSocket endpoint for real-time audio transcription.

    NOTE: This endpoint is deprecated. Use /ws/chunks instead.

    Client sends: binary audio data (16-bit PCM, 16kHz)
    Server sends: JSON transcript chunks

    Protocol:
    1. Client connects
    2. Client sends audio chunks as binary messages
    3. Server responds with transcript chunks as JSON
    4. Client sends "stop" text message to end
    5. Server closes connection

    Long recording features:
    - Keepalive ping every 15 seconds to prevent proxy timeouts
    - Memory management: segments flushed periodically
    - Connection health monitoring
    """
    print(f"[WS] Connection attempt for recording {recording_id}", flush=True)
    await websocket.accept()
    print(f"[WS] Accepted for recording {recording_id}", flush=True)

    try:
        settings = get_settings()
        print("[WS] Settings loaded", flush=True)
    except Exception as e:
        print(f"[WS] ERROR loading settings: {e}", flush=True)
        await websocket.close(code=1011, reason="Settings error")
        return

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

    # Track segments - these are already saved to DB, just kept for final count
    # and potential extraction use
    total_segment_count = 0
    recent_segments: list[dict[str, Any]] = []  # Only keep recent for memory efficiency
    last_activity_time = time.time()
    connection_healthy = True
    stop_requested = False
    is_reconnecting = False
    failed_segments: list[dict[str, Any]] = []  # Queue for failed segment saves

    async def save_segment_with_retry(
        segment_data: dict[str, Any],
        max_retries: int = SEGMENT_SAVE_MAX_RETRIES,
    ) -> dict[str, Any] | None:
        """Save segment to Supabase with retry logic."""
        for attempt in range(max_retries):
            try:
                segment = await supabase.create_transcript_segment(
                    recording_id=segment_data["recording_id"],
                    speaker_id=segment_data["speaker_id"],
                    text=segment_data["text"],
                    start_time=segment_data["start_time"],
                    end_time=segment_data["end_time"],
                )
                return segment
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"[WS] Segment save attempt {attempt + 1} failed: {e}, retrying...", flush=True)
                    await asyncio.sleep(SEGMENT_SAVE_RETRY_DELAY * (attempt + 1))
                else:
                    print(f"[WS] Segment save failed after {max_retries} attempts: {e}", flush=True)
                    return None
        return None

    async def retry_failed_segments() -> int:
        """Retry saving all failed segments. Returns count of successfully saved."""
        nonlocal failed_segments
        if not failed_segments:
            return 0

        print(f"[WS] Retrying {len(failed_segments)} failed segments...", flush=True)
        saved_count = 0
        still_failed = []

        for segment_data in failed_segments:
            segment = await save_segment_with_retry(segment_data, max_retries=5)
            if segment:
                saved_count += 1
            else:
                still_failed.append(segment_data)

        failed_segments = still_failed
        print(f"[WS] Recovered {saved_count} segments, {len(still_failed)} still failed", flush=True)
        return saved_count

    async def on_transcript(chunk: TranscriptChunk) -> None:
        """Handle transcript chunk from Deepgram."""
        nonlocal total_segment_count, last_activity_time
        last_activity_time = time.time()

        # Only save final results
        if chunk.is_final:
            segment_data = {
                "recording_id": recording_id,
                "speaker_id": chunk.speaker_id,
                "text": chunk.text,
                "start_time": chunk.start_time,
                "end_time": chunk.end_time,
            }

            segment = await save_segment_with_retry(segment_data)

            if segment:
                total_segment_count += 1
                recent_segments.append(segment)

                # Memory management: keep only recent segments
                if len(recent_segments) > MAX_SEGMENTS_IN_MEMORY:
                    recent_segments.pop(0)

                if total_segment_count % 10 == 0:
                    print(f"[WS] Progress: {total_segment_count} segments saved", flush=True)
            else:
                # Queue for retry at end of recording
                failed_segments.append(segment_data)
                print(f"[WS] Queued segment for retry, {len(failed_segments)} in queue", flush=True)

        # Send to client
        try:
            await websocket.send_json({
                "type": "transcript",
                "data": {
                    "segment_id": chunk.segment_id,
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
        nonlocal connection_healthy
        print(f"[WS] Transcription error: {error}", flush=True)
        connection_healthy = False

    async def on_reconnection_status(status: ReconnectionStatus, data: dict[str, Any]) -> None:
        """Handle reconnection status updates from Deepgram connection."""
        nonlocal is_reconnecting, connection_healthy

        is_reconnecting = status in (ReconnectionStatus.STARTED, ReconnectionStatus.ATTEMPTING, ReconnectionStatus.FAILED)

        if status == ReconnectionStatus.SUCCEEDED:
            connection_healthy = True
        elif status == ReconnectionStatus.GAVE_UP:
            connection_healthy = False

        # Forward status to client
        try:
            await websocket.send_json({
                "type": "reconnection_status",
                "data": data,
            })
        except Exception as e:
            print(f"[WS] ERROR sending reconnection status to client: {e}", flush=True)

    # Create live connection
    print("[WS] Creating Deepgram live connection...", flush=True)
    try:
        connection = await transcription_service.create_live_connection(
            on_transcript=on_transcript,
            on_error=on_error,
            on_status=on_reconnection_status,
        )
        print("[WS] Deepgram live connection created", flush=True)
    except Exception as e:
        print(f"[WS] ERROR creating Deepgram connection: {e}", flush=True)
        await websocket.close(code=1011, reason="Deepgram connection error")
        return

    # Keepalive task to prevent connection timeouts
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
                        "segments_saved": total_segment_count,
                    },
                })
            except Exception:
                # Connection likely closed, exit silently
                break

    # Session health check task to verify DB connectivity
    async def health_check_task() -> None:
        """Periodically verify database health during recording."""
        nonlocal connection_healthy
        while not stop_requested:
            try:
                await asyncio.sleep(SESSION_HEALTH_CHECK_INTERVAL)
                if stop_requested:
                    break

                # Check Supabase connectivity
                try:
                    await supabase._client.table("recordings").select("id").limit(1).execute()
                    db_healthy = True
                except Exception as e:
                    db_healthy = False
                    print(f"[WS] Session health check - Supabase unhealthy: {e}", flush=True)

                # Notify client of health status
                await websocket.send_json({
                    "type": "health_status",
                    "data": {
                        "timestamp": time.time(),
                        "database_healthy": db_healthy,
                        "transcription_healthy": connection_healthy,
                        "segments_saved": total_segment_count,
                        "failed_segments_queued": len(failed_segments),
                    },
                })

            except Exception:
                # Connection likely closed, exit silently
                break

    keepalive = None
    health_check = None

    try:
        print("[WS] Starting Deepgram connection...", flush=True)
        await connection.start()
        print("[WS] Deepgram connection started successfully", flush=True)

        # Start keepalive task
        keepalive = asyncio.create_task(keepalive_task())

        # Start health check task for long recordings
        health_check = asyncio.create_task(health_check_task())

        # Send ready message
        await websocket.send_json({
            "type": "ready",
            "data": {"recording_id": recording_id},
        })
        print("[WS] Sent ready message to client", flush=True)

        while True:
            # Receive message with timeout to allow checking connection health
            try:
                message = await asyncio.wait_for(
                    websocket.receive(),
                    timeout=60.0  # Check every 60 seconds even if no message
                )
            except asyncio.TimeoutError:
                # No message for 60 seconds, but connection might still be alive
                # (audio silence). Send a status update.
                try:
                    await websocket.send_json({
                        "type": "status",
                        "data": {
                            "segments_saved": total_segment_count,
                            "connection_healthy": connection_healthy,
                        },
                    })
                except Exception:
                    print("[WS] Failed to send status, connection may be dead", flush=True)
                    break
                continue

            last_activity_time = time.time()

            if message.get("type") == "websocket.disconnect":
                print("[WS] Received disconnect message, breaking loop", flush=True)
                break

            if "bytes" in message:
                # Audio data
                audio_data = message["bytes"]
                await connection.send_audio(audio_data)

            elif "text" in message:
                # Text command
                text = message["text"]
                try:
                    cmd = json.loads(text)
                    if cmd.get("type") == "stop":
                        print("[WS] Received stop command", flush=True)
                        break
                    elif cmd.get("type") == "pong":
                        # Client responded to ping, connection is alive
                        pass
                except json.JSONDecodeError:
                    if text == "stop":
                        break

    except WebSocketDisconnect:
        print("[WS] Client disconnected", flush=True)
    except Exception as e:
        print(f"[WS] ERROR in main loop: {e}", flush=True)
        import traceback
        traceback.print_exc()

    finally:
        stop_requested = True
        print(f"[WS] Cleaning up... Total segments saved: {total_segment_count}", flush=True)

        # Cancel keepalive task
        if keepalive and not keepalive.done():
            keepalive.cancel()
            try:
                await keepalive
            except asyncio.CancelledError:
                pass

        # Cancel health check task
        if health_check and not health_check.done():
            health_check.cancel()
            try:
                await health_check
            except asyncio.CancelledError:
                pass

        # Stop transcription
        try:
            await connection.stop()
            print("[WS] Deepgram connection stopped", flush=True)
        except Exception as e:
            print(f"[WS] ERROR stopping Deepgram: {e}", flush=True)

        # Retry any failed segments before marking complete
        recovered_count = 0
        if failed_segments:
            print(f"[WS] Attempting to recover {len(failed_segments)} failed segments...", flush=True)
            recovered_count = await retry_failed_segments()
            total_segment_count += recovered_count

        # Send completion message with segment count
        try:
            await websocket.send_json({
                "type": "complete",
                "data": {
                    "recording_id": recording_id,
                    "segment_count": total_segment_count,
                    "recovered_segments": recovered_count,
                    "failed_segments": len(failed_segments),
                },
            })
            print(f"[WS] Sent completion message, {total_segment_count} segments (recovered: {recovered_count}, failed: {len(failed_segments)})", flush=True)
        except Exception:
            pass

        # Close websocket
        try:
            await websocket.close()
            print("[WS] WebSocket closed", flush=True)
        except Exception:
            pass


@router.websocket("/test")
async def test_websocket(websocket: WebSocket) -> None:
    """Test WebSocket endpoint for connection verification."""
    await websocket.accept()

    await websocket.send_json({
        "type": "connected",
        "message": "WebSocket connection established",
    })

    try:
        while True:
            data = await websocket.receive_text()
            await websocket.send_json({
                "type": "echo",
                "data": data,
            })
    except WebSocketDisconnect:
        pass
