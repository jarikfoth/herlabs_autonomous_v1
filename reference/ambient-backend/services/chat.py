"""Chat service using Claude Opus 4.5 with hybrid retrieval."""

import json
from typing import Any, AsyncGenerator, TYPE_CHECKING
from uuid import uuid4

from datetime import datetime, timezone

from anthropic import AsyncAnthropic

from src.config import Settings
from src.models.company_state import Signal
from src.services.retrieval import RetrievalService
from src.models.schemas import ChatMessage, ChatSource, ChatResponse
from src.utils.prompts import CHAT_SYSTEM_PROMPT, CHAT_NO_CONTEXT_SYSTEM_PROMPT, PREP_MODE_SYSTEM_PROMPT

if TYPE_CHECKING:
    from src.services.gardener import KnowledgeGardener


class ChatService:
    """Service for chat with Claude Opus 4.5 using company context."""

    def __init__(
        self,
        settings: Settings,
        retrieval_service: RetrievalService,
        gardener_service: "KnowledgeGardener | None" = None,
    ) -> None:
        self.settings = settings
        self.retrieval = retrieval_service
        self.gardener_service = gardener_service
        self.anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = "claude-opus-4-5-20251101"  # Opus 4.5 for chat quality

    def _is_synthesis_query(self, message: str) -> bool:
        """Detect if a message is a preparation/catch-up/synthesis query."""
        synthesis_indicators = [
            "prepare", "catch me up", "catch up", "what should i know",
            "status of", "what's the status", "what happened", "brief me",
            "what should i", "before the meeting", "before our", "get ready",
            "summary of", "overview of", "fill me in", "bring me up to speed",
            "what's going on with", "where do we stand", "what do i need to know",
        ]
        lower = message.lower()
        return any(indicator in lower for indicator in synthesis_indicators)

    async def _build_synthesis_context(self) -> str:
        """Build rich context for synthesis/prep queries using gardener data."""
        if not self.gardener_service:
            return ""

        try:
            state = await self.gardener_service.get_company_state()
            digest_context = await self.gardener_service.get_digest_context_for_chat()
            decisions_context = await self.gardener_service.get_decisions_context_for_chat()

            # Build company intelligence section
            intelligence = {
                "active_themes": [
                    {"label": t.label, "summary": t.summary, "status": t.status}
                    for t in state.active_themes[:10]
                ],
                "open_tensions": [
                    {"description": t.description, "severity": t.severity.value, "status": t.status.value}
                    for t in state.open_tensions if t.status.value == "active"
                ],
                "trajectory": {
                    "direction": state.trajectory.direction.value,
                    "summary": state.trajectory.summary,
                },
                "recent_shifts": [
                    {"description": s.description, "from": s.from_state, "to": s.to_state}
                    for s in state.recent_shifts[:5]
                ],
            }

            return json.dumps({
                "company_intelligence": intelligence,
                "recent_digest": digest_context,
                "active_decisions": decisions_context[:10],
            }, indent=2, default=str)
        except Exception as e:
            print(f"[Chat] Failed to build synthesis context: {e}", flush=True)
            return ""

    async def chat(
        self,
        message: str,
        conversation_history: list[dict[str, Any]] | None = None,
        conversation_id: str | None = None,
    ) -> ChatResponse:
        """Process a chat message with context retrieval.

        For synthesis/prep queries, injects full company intelligence.

        Args:
            message: User's message
            conversation_history: Previous messages in the conversation
            conversation_id: Optional conversation ID

        Returns:
            ChatResponse with content and sources
        """
        # Retrieve relevant context
        retrieval_results = await self.retrieval.retrieve(
            query=message,
            limit=5,
        )

        # Format context for prompt
        context = await self.retrieval.get_context_for_chat(message, limit=5)

        # Format conversation history
        history_text = self._format_history(conversation_history or [])

        # Detect if this is a synthesis/prep query
        is_synthesis = self._is_synthesis_query(message)

        # Build system prompt
        if is_synthesis and self.gardener_service:
            # Use prep mode with rich context
            synthesis_context = await self._build_synthesis_context()
            system_prompt = PREP_MODE_SYSTEM_PROMPT.format(
                company_intelligence=synthesis_context,
                recent_digest=json.dumps(
                    (await self.gardener_service.get_digest_context_for_chat()),
                    default=str,
                ) if synthesis_context else "No digest data available",
                active_decisions=json.dumps(
                    (await self.gardener_service.get_decisions_context_for_chat()),
                    default=str,
                ) if synthesis_context else "No decision data available",
                retrieval_context=context or "No matching recordings found",
                history=history_text,
            )
        elif context:
            system_prompt = CHAT_SYSTEM_PROMPT.format(
                context=context,
                history=history_text,
            )
        else:
            system_prompt = CHAT_NO_CONTEXT_SYSTEM_PROMPT.format(
                history=history_text,
            )

        # Build messages
        messages = []

        # Add conversation history as messages
        if conversation_history:
            for msg in conversation_history[-10:]:  # Last 10 messages
                messages.append({
                    "role": "user" if msg.get("type") == "user" else "assistant",
                    "content": msg.get("content", ""),
                })

        # Add current message
        messages.append({"role": "user", "content": message})

        # Call Claude
        response = await self.anthropic.messages.create(
            model=self.model,
            max_tokens=2048,
            system=system_prompt,
            messages=messages,
        )

        content = response.content[0].text

        # Report query pattern signal to Gardener
        self._report_query_signal(message)

        # Report blind spot if retrieval was poor
        await self._report_blind_spot(message, retrieval_results)

        # Format sources
        sources = await self._format_sources(retrieval_results)

        return ChatResponse(
            id=str(uuid4()),
            content=content,
            sources=sources,
            conversation_id=conversation_id or str(uuid4()),
        )

    async def chat_stream(
        self,
        message: str,
        conversation_history: list[dict[str, Any]] | None = None,
        conversation_id: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Stream a chat response with context retrieval.

        For synthesis/prep queries, injects full company intelligence.

        Yields:
            Dict with type ("content", "sources", "done") and data
        """
        # Retrieve relevant context first
        retrieval_results = await self.retrieval.retrieve(
            query=message,
            limit=5,
        )

        # Format context
        context = await self.retrieval.get_context_for_chat(message, limit=5)
        history_text = self._format_history(conversation_history or [])

        # Detect synthesis queries and build appropriate prompt
        is_synthesis = self._is_synthesis_query(message)

        if is_synthesis and self.gardener_service:
            synthesis_context = await self._build_synthesis_context()
            system_prompt = PREP_MODE_SYSTEM_PROMPT.format(
                company_intelligence=synthesis_context,
                recent_digest=json.dumps(
                    (await self.gardener_service.get_digest_context_for_chat()),
                    default=str,
                ) if synthesis_context else "No digest data available",
                active_decisions=json.dumps(
                    (await self.gardener_service.get_decisions_context_for_chat()),
                    default=str,
                ) if synthesis_context else "No decision data available",
                retrieval_context=context or "No matching recordings found",
                history=history_text,
            )
        elif context:
            system_prompt = CHAT_SYSTEM_PROMPT.format(
                context=context,
                history=history_text,
            )
        else:
            system_prompt = CHAT_NO_CONTEXT_SYSTEM_PROMPT.format(
                history=history_text,
            )

        # Build messages
        messages = []
        if conversation_history:
            for msg in conversation_history[-10:]:
                messages.append({
                    "role": "user" if msg.get("type") == "user" else "assistant",
                    "content": msg.get("content", ""),
                })
        messages.append({"role": "user", "content": message})

        # Stream response
        response_id = str(uuid4())
        conv_id = conversation_id or str(uuid4())

        async with self.anthropic.messages.stream(
            model=self.model,
            max_tokens=2048,
            system=system_prompt,
            messages=messages,
        ) as stream:
            async for text in stream.text_stream:
                yield {
                    "type": "content",
                    "data": {
                        "id": response_id,
                        "text": text,
                        "conversation_id": conv_id,
                    },
                }

        # Report query pattern signal to Gardener
        self._report_query_signal(message)

        # Report blind spot if retrieval was poor
        await self._report_blind_spot(message, retrieval_results)

        # Send sources at the end
        sources = await self._format_sources(retrieval_results)
        yield {
            "type": "sources",
            "data": {
                "sources": [s.model_dump() for s in sources],
            },
        }

        # Signal completion
        yield {
            "type": "done",
            "data": {
                "id": response_id,
                "conversation_id": conv_id,
            },
        }

    def _report_query_signal(self, message: str) -> None:
        """Report a chat query as a signal to the Gardener."""
        if not self.gardener_service:
            return
        try:
            self.gardener_service.ingest_signal(Signal(
                id=f"sig_{uuid4().hex[:8]}",
                source="chat",
                signal_type="query_pattern",
                payload={"query": message[:200]},
                timestamp=datetime.now(timezone.utc),
            ))
        except Exception as e:
            print(f"[Chat] Failed to report signal: {e}", flush=True)

    async def _report_blind_spot(self, message: str, retrieval_results: list[dict[str, Any]]) -> None:
        """Report a blind spot when retrieval returns no/poor results.

        Triggers the gardener agent to explore the topic in transcripts.
        """
        if not self.gardener_service:
            return

        # Check if retrieval was poor (no results or very low scores)
        has_good_results = False
        for r in retrieval_results:
            score = r.get("score", 0)
            if score > 0.5:  # Threshold for "good" result
                has_good_results = True
                break

        if has_good_results:
            return

        # Report blind spot signal
        try:
            self.gardener_service.ingest_signal(Signal(
                id=f"sig_{uuid4().hex[:8]}",
                source="chat",
                signal_type="retrieval_miss",
                payload={"query": message[:200]},
                timestamp=datetime.now(timezone.utc),
            ))

            # Extract topic from query for focused exploration
            # Use the query directly as the topic for now
            topic = message[:100]

            # Trigger gardener agent asynchronously (don't block chat response)
            import asyncio
            asyncio.create_task(self.gardener_service.trigger_blind_spot(topic, message))
            print(f"[Chat] Reported blind spot: {topic[:50]}...", flush=True)

        except Exception as e:
            print(f"[Chat] Failed to report blind spot: {e}", flush=True)

    def _format_history(self, history: list[dict[str, Any]]) -> str:
        """Format conversation history for the prompt."""
        if not history:
            return "No previous messages."

        lines = []
        for msg in history[-5:]:  # Last 5 messages for context
            role = "User" if msg.get("type") == "user" else "Assistant"
            content = msg.get("content", "")[:500]  # Truncate long messages
            lines.append(f"{role}: {content}")

        return "\n".join(lines)

    async def _format_sources(
        self,
        retrieval_results: list[dict[str, Any]],
    ) -> list[ChatSource]:
        """Format retrieval results as ChatSource objects."""
        sources = []

        for r in retrieval_results:
            metadata = r.get("metadata", {})

            # Try to get recording info
            recording_id = metadata.get("recording_id", r.get("id", ""))
            recording_origin = metadata.get("recording_origin", "Unknown")
            segment_id = metadata.get("segment_id", r.get("id", ""))

            # Get content preview
            content = r.get("content", "")[:200]

            sources.append(ChatSource(
                recording_id=recording_id,
                recording_origin=recording_origin,
                segment_id=segment_id,
                text=content,
            ))

        return sources


class ConversationManager:
    """Manages conversation state and history."""

    def __init__(self) -> None:
        # In production, this would use Redis or database
        self._conversations: dict[str, list[dict[str, Any]]] = {}

    def get_history(self, conversation_id: str) -> list[dict[str, Any]]:
        """Get conversation history."""
        return self._conversations.get(conversation_id, [])

    def add_message(
        self,
        conversation_id: str,
        message_type: str,
        content: str,
        sources: list[dict[str, Any]] | None = None,
    ) -> None:
        """Add a message to conversation history."""
        if conversation_id not in self._conversations:
            self._conversations[conversation_id] = []

        self._conversations[conversation_id].append({
            "type": message_type,
            "content": content,
            "sources": sources,
        })

    def clear(self, conversation_id: str) -> None:
        """Clear conversation history."""
        if conversation_id in self._conversations:
            del self._conversations[conversation_id]
