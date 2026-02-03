"""Transcription service using Deepgram streaming API."""

import asyncio
import time
from enum import Enum
from typing import AsyncGenerator, Callable, Any
from uuid import uuid4

from deepgram import DeepgramClient, LiveOptions, LiveTranscriptionEvents

from src.config import Settings
from src.models.schemas import TranscriptChunk

# Reconnection configuration - optimized for long recordings (4-6 hours)
MAX_RECONNECT_ATTEMPTS = 15           # Was 3 - allow more attempts for extended recovery
RECONNECT_BASE_DELAY = 2.0            # Was 1.0 - start with 2s delay
RECONNECT_MAX_DELAY = 30.0            # Was 10.0 - cap at 30s between attempts
RECONNECT_TOTAL_TIMEOUT = 300.0       # 5 minutes total reconnection window

# Audio buffer configuration for reconnection
AUDIO_BUFFER_MEMORY_LIMIT = 100       # chunks in memory during reconnection (~25 sec)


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

    async def create_live_connection(
        self,
        on_transcript: Callable[[TranscriptChunk], Any],
        on_error: Callable[[Exception], Any] | None = None,
        on_reconnect: Callable[[], Any] | None = None,
        on_status: Callable[[ReconnectionStatus, dict[str, Any]], Any] | None = None,
    ) -> "LiveTranscriptionConnection":
        """Create a new live transcription connection.

        Args:
            on_transcript: Callback for transcript chunks
            on_error: Callback for errors
            on_reconnect: Callback when reconnection succeeds
            on_status: Callback for reconnection status updates (new)
        """
        return LiveTranscriptionConnection(
            client=self.client,
            on_transcript=on_transcript,
            on_error=on_error,
            on_reconnect=on_reconnect,
            on_status=on_status,
        )


class LiveTranscriptionConnection:
    """Manages a single live transcription session with automatic reconnection.

    Enhanced for long recordings (4-6 hours) with:
    - Extended reconnection window (5 minutes, 15 attempts)
    - Status callbacks for client notification
    - Total timeout tracking to prevent infinite retries
    """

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
        self.on_status = on_status  # New: status callback for reconnection progress
        self._connection = None
        self._is_running = False
        self._should_reconnect = True
        self._reconnect_attempts = 0
        self._reconnect_start_time: float | None = None  # Track total reconnection duration
        self._loop: asyncio.AbstractEventLoop | None = None
        self._audio_buffer: list[bytes] = []  # Buffer audio during reconnection
        self._is_reconnecting = False
        self._last_activity = time.time()

    def _get_options(self) -> LiveOptions:
        """Get Deepgram live options."""
        return LiveOptions(
            model="nova-2",
            language="en",
            smart_format=True,
            punctuate=True,
            diarize=True,  # Speaker detection
            interim_results=True,
            utterance_end_ms=1000,
            vad_events=True,
        )

    async def start(self) -> None:
        """Start the live transcription connection."""
        # Capture the event loop for thread-safe callback scheduling
        self._loop = asyncio.get_running_loop()
        await self._connect()

    async def _connect(self) -> None:
        """Establish connection to Deepgram."""
        self._connection = self.client.listen.live.v("1")

        # Set up event handlers
        self._connection.on(LiveTranscriptionEvents.Open, self._on_open)
        self._connection.on(LiveTranscriptionEvents.Transcript, self._on_transcript_handler)
        self._connection.on(LiveTranscriptionEvents.Error, self._on_error_handler)
        self._connection.on(LiveTranscriptionEvents.Close, self._on_close)

        # Start the connection (Deepgram SDK v3 uses synchronous start)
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
        """Attempt to reconnect to Deepgram with exponential backoff.

        Enhanced for long recordings with:
        - 15 attempts over 5-minute window
        - Status callbacks for client notification
        - Total timeout tracking
        """
        if not self._should_reconnect:
            return False

        # Track reconnection start time
        if self._reconnect_start_time is None:
            self._reconnect_start_time = time.time()
            self._emit_status(ReconnectionStatus.STARTED)

        # Check total timeout
        elapsed = time.time() - self._reconnect_start_time
        if elapsed >= RECONNECT_TOTAL_TIMEOUT:
            print(f"[Deepgram] Reconnection timeout ({RECONNECT_TOTAL_TIMEOUT}s) exceeded", flush=True)
            self._emit_status(ReconnectionStatus.GAVE_UP, {
                "reason": "timeout",
                "elapsed_seconds": elapsed,
            })
            self._reconnect_start_time = None
            return False

        # Check max attempts
        if self._reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
            print(f"[Deepgram] Max reconnect attempts ({MAX_RECONNECT_ATTEMPTS}) reached", flush=True)
            self._emit_status(ReconnectionStatus.GAVE_UP, {
                "reason": "max_attempts",
            })
            self._reconnect_start_time = None
            return False

        self._is_reconnecting = True
        self._reconnect_attempts += 1

        # Exponential backoff with jitter
        import random
        base_delay = RECONNECT_BASE_DELAY * (2 ** (self._reconnect_attempts - 1))
        jitter = random.uniform(0, base_delay * 0.1)  # 10% jitter
        delay = min(base_delay + jitter, RECONNECT_MAX_DELAY)

        print(f"[Deepgram] Reconnect attempt {self._reconnect_attempts}/{MAX_RECONNECT_ATTEMPTS} in {delay:.1f}s (elapsed: {elapsed:.0f}s)", flush=True)
        self._emit_status(ReconnectionStatus.ATTEMPTING, {
            "delay_seconds": delay,
        })

        await asyncio.sleep(delay)

        try:
            await self._connect()
            print(f"[Deepgram] Reconnected successfully after {self._reconnect_attempts} attempts", flush=True)

            # Emit success status
            self._emit_status(ReconnectionStatus.SUCCEEDED, {
                "total_attempts": self._reconnect_attempts,
                "total_elapsed": time.time() - self._reconnect_start_time,
            })

            # Reset reconnection tracking
            self._reconnect_start_time = None

            # Notify caller of reconnection
            if self.on_reconnect:
                if asyncio.iscoroutinefunction(self.on_reconnect) and self._loop:
                    asyncio.run_coroutine_threadsafe(self.on_reconnect(), self._loop)
                else:
                    self.on_reconnect()

            # Send any buffered audio
            if self._audio_buffer:
                print(f"[Deepgram] Sending {len(self._audio_buffer)} buffered audio chunks", flush=True)
                for audio_data in self._audio_buffer:
                    if self._connection:
                        self._connection.send(audio_data)
                self._audio_buffer.clear()

            self._is_reconnecting = False
            return True

        except Exception as e:
            print(f"[Deepgram] Reconnect attempt {self._reconnect_attempts} failed: {e}", flush=True)
            self._emit_status(ReconnectionStatus.FAILED, {
                "error": str(e),
            })
            self._is_reconnecting = False

            # Schedule another reconnect attempt
            if self._loop and self._should_reconnect:
                self._loop.create_task(self._attempt_reconnect())
            return False

    async def send_audio(self, audio_data: bytes) -> None:
        """Send audio data to Deepgram."""
        self._last_activity = time.time()

        if self._is_reconnecting:
            # Buffer audio during reconnection (limit buffer size to prevent memory issues)
            if len(self._audio_buffer) < 100:  # ~25 seconds of audio at 250ms chunks
                self._audio_buffer.append(audio_data)
            return

        if self._connection and self._is_running:
            try:
                # Deepgram SDK v3 uses synchronous send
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
            # Deepgram SDK v3 uses synchronous finish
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
            # Extract transcript data
            channel = result.channel
            alternatives = channel.alternatives

            if not alternatives:
                return

            transcript = alternatives[0]
            text = transcript.transcript

            if not text:
                return

            # Get timing info
            words = transcript.words
            start_time = words[0].start if words else 0.0
            end_time = words[-1].end if words else start_time

            # Get speaker info if available (store as text label)
            speaker_id = None
            if words and hasattr(words[0], "speaker"):
                speaker_num = words[0].speaker
                speaker_id = f"Speaker {speaker_num + 1}"  # 0-indexed to 1-indexed

            # Check if this is a final result
            is_final = result.is_final

            # Create transcript chunk
            chunk = TranscriptChunk(
                segment_id=str(uuid4()),
                speaker_id=speaker_id,
                text=text,
                start_time=start_time,
                end_time=end_time,
                is_final=is_final,
            )

            # Call the callback (use run_coroutine_threadsafe since this is called from Deepgram's thread)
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

        # Attempt to reconnect on error
        if self._loop and self._should_reconnect and not self._is_reconnecting:
            print("[Deepgram] Scheduling reconnection after error", flush=True)
            self._loop.create_task(self._attempt_reconnect())

    def _on_close(self, *args: Any, **kwargs: Any) -> None:
        """Handle connection close event."""
        print("[Deepgram] Connection closed", flush=True)
        self._is_running = False

        # Attempt to reconnect on unexpected close
        if self._loop and self._should_reconnect and not self._is_reconnecting:
            print("[Deepgram] Scheduling reconnection after close", flush=True)
            self._loop.create_task(self._attempt_reconnect())


    async def transcribe_audio(self, audio_bytes: bytes) -> str:
        """Transcribe audio bytes using Deepgram's prerecorded REST API.

        Args:
            audio_bytes: Raw audio data (any format Deepgram supports).

        Returns:
            Transcribed text string.
        """
        from deepgram import PrerecordedOptions

        options = PrerecordedOptions(
            model="nova-2",
            language="en",
            smart_format=True,
            punctuate=True,
            diarize=True,
        )

        source = {"buffer": audio_bytes}
        response = self.client.listen.prerecorded.v("1").transcribe_file(source, options)

        # Extract transcript text from response
        paragraphs = []
        for channel in response.results.channels:
            for alternative in channel.alternatives:
                if alternative.transcript:
                    paragraphs.append(alternative.transcript)

        return " ".join(paragraphs) if paragraphs else ""


class MockTranscriptionService:
    """Mock transcription service for testing without Deepgram API."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def create_live_connection(
        self,
        on_transcript: Callable[[TranscriptChunk], Any],
        on_error: Callable[[Exception], Any] | None = None,
    ) -> "MockLiveConnection":
        """Create a mock live connection."""
        return MockLiveConnection(on_transcript=on_transcript)


class MockLiveConnection:
    """Mock live connection for testing."""

    def __init__(self, on_transcript: Callable[[TranscriptChunk], Any]) -> None:
        self.on_transcript = on_transcript
        self._is_running = False
        self._current_time = 0.0

    async def start(self) -> None:
        """Start the mock connection."""
        self._is_running = True

    async def send_audio(self, audio_data: bytes) -> None:
        """Simulate receiving audio and generating transcripts."""
        if not self._is_running:
            return

        # Simulate transcript generation
        await asyncio.sleep(0.1)  # Simulate processing delay

        chunk = TranscriptChunk(
            segment_id=str(uuid4()),
            speaker_id="speaker-0",
            text="This is a mock transcript segment.",
            start_time=self._current_time,
            end_time=self._current_time + 2.0,
            is_final=True,
        )
        self._current_time += 2.0

        if asyncio.iscoroutinefunction(self.on_transcript):
            await self.on_transcript(chunk)
        else:
            self.on_transcript(chunk)

    async def stop(self) -> None:
        """Stop the mock connection."""
        self._is_running = False
