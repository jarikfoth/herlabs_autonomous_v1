"""Chat API endpoints."""

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from src.dependencies import get_chat_service
from src.middleware.auth import get_current_user, CurrentUser
from src.models.schemas import ChatRequest, ChatResponse, Conversation, ChatMessage
from src.models.database import SupabaseClient
from src.config import get_settings
from src.services.chat import ChatService, ConversationManager

router = APIRouter()

# Global conversation manager (in production, use Redis/DB)
conversation_manager = ConversationManager()


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


@router.post("", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    current_user: CurrentUser = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
    supabase: SupabaseClient = Depends(get_supabase),
) -> ChatResponse:
    """Send a chat message and get a response."""
    # Get or create conversation
    conversation_id = request.conversation_id
    if not conversation_id:
        conv = await supabase.create_conversation(current_user.user_id)
        conversation_id = conv["id"]

    # Get conversation history
    history = await supabase.get_conversation_messages(conversation_id)

    # Save user message
    await supabase.add_chat_message(
        conversation_id=conversation_id,
        message_type="user",
        content=request.message,
    )

    # Get response from chat service
    response = await chat_service.chat(
        message=request.message,
        conversation_history=history,
        conversation_id=conversation_id,
    )

    # Save assistant message
    await supabase.add_chat_message(
        conversation_id=conversation_id,
        message_type="assistant",
        content=response.content,
        sources=[s.model_dump() for s in response.sources],
    )

    return response


@router.post("/stream")
async def chat_stream(
    request: ChatRequest,
    current_user: CurrentUser = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
    supabase: SupabaseClient = Depends(get_supabase),
) -> StreamingResponse:
    """Stream a chat response."""
    # Get or create conversation
    conversation_id = request.conversation_id
    if not conversation_id:
        conv = await supabase.create_conversation(current_user.user_id)
        conversation_id = conv["id"]

    # Get conversation history
    history = await supabase.get_conversation_messages(conversation_id)

    # Save user message
    await supabase.add_chat_message(
        conversation_id=conversation_id,
        message_type="user",
        content=request.message,
    )

    async def generate():
        full_content = ""
        sources = []

        async for chunk in chat_service.chat_stream(
            message=request.message,
            conversation_history=history,
            conversation_id=conversation_id,
        ):
            if chunk["type"] == "content":
                full_content += chunk["data"]["text"]

            elif chunk["type"] == "sources":
                sources = chunk["data"]["sources"]

            elif chunk["type"] == "done":
                # Save assistant message
                await supabase.add_chat_message(
                    conversation_id=conversation_id,
                    message_type="assistant",
                    content=full_content,
                    sources=sources,
                )

            yield f"data: {json.dumps(chunk)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.get("/conversations", response_model=list[Conversation])
async def list_conversations(
    limit: int = 20,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[Conversation]:
    """List conversations for the current user."""
    conversations = await supabase.list_conversations(current_user.user_id, limit)

    # Fetch first user message for each conversation to use as preview
    result = []
    for c in conversations:
        # Get the first user message for this conversation
        messages = await supabase.get_conversation_messages(c["id"], limit=1)
        first_user_msg = next((m for m in messages if m["type"] == "user"), None)
        preview = None
        if first_user_msg:
            content = first_user_msg["content"]
            preview = content[:50] + "..." if len(content) > 50 else content

        result.append(
            Conversation(
                id=c["id"],
                created_at=c["created_at"],
                updated_at=c["updated_at"],
                message_count=0,
                last_message_preview=preview,
            )
        )

    return result


@router.get("/conversations/{conversation_id}", response_model=list[ChatMessage])
async def get_conversation(
    conversation_id: str,
    limit: int = 50,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[ChatMessage]:
    """Get messages for a conversation (org-scoped via OrgContext)."""
    # OrgContext is automatically set by auth middleware
    messages = await supabase.get_conversation_messages(conversation_id, limit)

    return [
        ChatMessage(
            id=m["id"],
            type=m["type"],
            content=m["content"],
            sources=m.get("sources"),
            timestamp=m["timestamp"],
        )
        for m in messages
    ]
