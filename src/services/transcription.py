"""Transcription service using Deepgram streaming API."""

import asyncio
import time
from enum import Enum
from typing import Callable, Any
from uuid import uuid4

from deepgram import DeepgramClient, LiveOptions, LiveTranscriptionEvents

from src.config import Settings
from src.models.schemas import TranscriptChunk

# Reconnection configuration
MAX_RECONNECT_ATTEMPTS = 15
RECONNECT_BASE_DELAY = 2.0
RECONNECT_MAX_DELAY = 30.0
RECONNECT_TOTAL_TIMEOUT = 300.0

# Audio buffer configuration
AUDIO_BUFFER_MEMORY_LIMIT = 100


class ReconnectionStatus(Enum):
    """Status enum for reconnection events."""
    STARTED = "started"
    ATTEMPTING = "attempting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    GAVE_UP = "gave_up"


class TranscriptionService:
    """Service for real-time audio transcription using Deepgram."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = DeepgramClient(settings.deepgram_api_key)
        self._connections: list["LiveTranscriptionConnection"] = []

    async def create_live_connection(
        self,
        on_transcript: Callable[[TranscriptChunk], Any],
        on_error: Callable[[Exception], Any] | None = None,
        on_reconnect: Callable[[], Any] | None = None,
        on_status: Callable[[ReconnectionStatus, dict[str, Any]], Any] | None = None,
    ) -> "LiveTranscriptionConnection":
        """Create a new live transcription connection."""
        connection = LiveTranscriptionConnection(
            client=self.client,
            on_transcript=on_transcript,
            on_error=on_error,
            on_reconnect=on_reconnect,
            on_status=on_status,
        )
        self._connections.append(connection)
        return connection

    async def shutdown(self) -> None:
        """Shutdown all active connections."""
        for connection in self._connections:
            try:
                await connection.stop()
            except Exception as e:
                print(f"[Transcription] Error stopping connection: {e}", flush=True)
        self._connections.clear()


class LiveTranscriptionConnection:
    """Manages a single live transcription session with automatic reconnection."""

    def __init__(
        self,
        client: DeepgramClient,
        on_transcript: Callable[[TranscriptChunk], Any],
        on_error: Callable[[Exception], Any] | None = None,
        on_reconnect: Callable[[], Any] | None = None,
        on_status: Callable[[ReconnectionStatus, dict[str, Any]], Any] | None = None,
    ) -> None:
        self.client = client
        self.on_transcript = on_transcript
        self.on_error = on_error
        self.on_reconnect = on_reconnect
        self.on_status = on_status
        self._connection = None
        self._is_running = False
        self._should_reconnect = True
        self._reconnect_attempts = 0
        self._reconnect_start_time: float | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._audio_buffer: list[bytes] = []
        self._is_reconnecting = False
        self._last_activity = time.time()

    def _get_options(self) -> LiveOptions:
        """Get Deepgram live options."""
        return LiveOptions(
            model="nova-2",
            language="en",
            smart_format=True,
            punctuate=True,
            diarize=True,
            interim_results=True,
            utterance_end_ms=1000,
            vad_events=True,
        )

    async def start(self) -> None:
        """Start the live transcription connection."""
        self._loop = asyncio.get_running_loop()
        await self._connect()

    async def _connect(self) -> None:
        """Establish connection to Deepgram."""
        self._connection = self.client.listen.live.v("1")

        self._connection.on(LiveTranscriptionEvents.Open, self._on_open)
        self._connection.on(LiveTranscriptionEvents.Transcript, self._on_transcript_handler)
        self._connection.on(LiveTranscriptionEvents.Error, self._on_error_handler)
        self._connection.on(LiveTranscriptionEvents.Close, self._on_close)

        if self._connection.start(self._get_options()):
            self._is_running = True
            self._reconnect_attempts = 0
            self._last_activity = time.time()
        else:
            raise RuntimeError("Failed to start Deepgram connection")

    def _emit_status(self, status: ReconnectionStatus, details: dict[str, Any] | None = None) -> None:
        """Emit reconnection status to callback."""
        if not self.on_status:
            return

        data = details or {}
        data["status"] = status.value
        data["attempts"] = self._reconnect_attempts
        data["max_attempts"] = MAX_RECONNECT_ATTEMPTS

        if self._reconnect_start_time:
            data["elapsed_seconds"] = time.time() - self._reconnect_start_time
            data["timeout_seconds"] = RECONNECT_TOTAL_TIMEOUT

        try:
            if asyncio.iscoroutinefunction(self.on_status) and self._loop:
                asyncio.run_coroutine_threadsafe(self.on_status(status, data), self._loop)
            else:
                self.on_status(status, data)
        except Exception as e:
            print(f"[Deepgram] Error emitting status: {e}", flush=True)

    async def _attempt_reconnect(self) -> bool:
        """Attempt to reconnect to Deepgram with exponential backoff."""
        if not self._should_reconnect:
            return False

        if self._reconnect_start_time is None:
            self._reconnect_start_time = time.time()
            self._emit_status(ReconnectionStatus.STARTED)

        elapsed = time.time() - self._reconnect_start_time
        if elapsed >= RECONNECT_TOTAL_TIMEOUT:
            self._emit_status(ReconnectionStatus.GAVE_UP, {"reason": "timeout", "elapsed_seconds": elapsed})
            self._reconnect_start_time = None
            return False

        if self._reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
            self._emit_status(ReconnectionStatus.GAVE_UP, {"reason": "max_attempts"})
            self._reconnect_start_time = None
            return False

        self._is_reconnecting = True
        self._reconnect_attempts += 1

        import random
        base_delay = RECONNECT_BASE_DELAY * (2 ** (self._reconnect_attempts - 1))
        jitter = random.uniform(0, base_delay * 0.1)
        delay = min(base_delay + jitter, RECONNECT_MAX_DELAY)

        self._emit_status(ReconnectionStatus.ATTEMPTING, {"delay_seconds": delay})
        await asyncio.sleep(delay)

        try:
            await self._connect()
            self._emit_status(ReconnectionStatus.SUCCEEDED, {
                "total_attempts": self._reconnect_attempts,
                "total_elapsed": time.time() - self._reconnect_start_time,
            })
            self._reconnect_start_time = None

            if self.on_reconnect:
                if asyncio.iscoroutinefunction(self.on_reconnect) and self._loop:
                    asyncio.run_coroutine_threadsafe(self.on_reconnect(), self._loop)
                else:
                    self.on_reconnect()

            if self._audio_buffer:
                for audio_data in self._audio_buffer:
                    if self._connection:
                        self._connection.send(audio_data)
                self._audio_buffer.clear()

            self._is_reconnecting = False
            return True

        except Exception as e:
            self._emit_status(ReconnectionStatus.FAILED, {"error": str(e)})
            self._is_reconnecting = False

            if self._loop and self._should_reconnect:
                self._loop.create_task(self._attempt_reconnect())
            return False

    async def send_audio(self, audio_data: bytes) -> None:
        """Send audio data to Deepgram."""
        self._last_activity = time.time()

        if self._is_reconnecting:
            if len(self._audio_buffer) < AUDIO_BUFFER_MEMORY_LIMIT:
                self._audio_buffer.append(audio_data)
            return

        if self._connection and self._is_running:
            try:
                self._connection.send(audio_data)
            except Exception as e:
                print(f"[Deepgram] Send failed: {e}, buffering audio", flush=True)
                self._audio_buffer.append(audio_data)

    async def stop(self) -> None:
        """Stop the live transcription connection."""
        self._is_running = False
        self._should_reconnect = False
        self._audio_buffer.clear()
        if self._connection:
            try:
                self._connection.finish()
            except Exception as e:
                print(f"[Deepgram] Error finishing connection: {e}", flush=True)

    def _on_open(self, *args: Any, **kwargs: Any) -> None:
        """Handle connection open event."""
        print("[Deepgram] Connection opened", flush=True)

    def _on_transcript_handler(self, *args: Any, result: Any = None, **kwargs: Any) -> None:
        """Handle transcript event from Deepgram."""
        self._last_activity = time.time()

        if result is None:
            return

        try:
            channel = result.channel
            alternatives = channel.alternatives

            if not alternatives:
                return

            transcript = alternatives[0]
            text = transcript.transcript

            if not text:
                return

            words = transcript.words
            start_time = words[0].start if words else 0.0
            end_time = words[-1].end if words else start_time

            speaker_id = None
            if words and hasattr(words[0], "speaker"):
                speaker_num = words[0].speaker
                speaker_id = f"Speaker {speaker_num + 1}"

            is_final = result.is_final

            chunk = TranscriptChunk(
                text=text,
                speaker_id=speaker_id,
                start_time=start_time,
                end_time=end_time,
                is_final=is_final,
            )

            if asyncio.iscoroutinefunction(self.on_transcript) and self._loop:
                asyncio.run_coroutine_threadsafe(self.on_transcript(chunk), self._loop)
            else:
                self.on_transcript(chunk)

        except Exception as e:
            if self.on_error:
                self.on_error(e)

    def _on_error_handler(self, *args: Any, error: Exception = None, **kwargs: Any) -> None:
        """Handle error event."""
        print(f"[Deepgram] Error event: {error}", flush=True)
        self._is_running = False

        if self.on_error and error:
            self.on_error(error)

        if self._loop and self._should_reconnect and not self._is_reconnecting:
            self._loop.create_task(self._attempt_reconnect())

    def _on_close(self, *args: Any, **kwargs: Any) -> None:
        """Handle connection close event."""
        print("[Deepgram] Connection closed", flush=True)
        self._is_running = False

        if self._loop and self._should_reconnect and not self._is_reconnecting:
            self._loop.create_task(self._attempt_reconnect())
