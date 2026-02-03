"""API routes for third-party integrations (Notion, etc.)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.middleware.auth import get_current_user, CurrentUser


router = APIRouter()


def get_nango_service():
    """Get Nango service from dependencies."""
    from src.dependencies import get_nango_service as _get_nango_service
    return _get_nango_service()


# =============================================================================
# Request/Response Models
# =============================================================================


class IntegrationStatusResponse(BaseModel):
    """Response for integration status check."""
    connected: bool
    integration: str
    connection_id: str | None = None
    metadata: dict | None = None


class ConnectNotionRequest(BaseModel):
    """Request to register a Notion connection."""
    connection_id: str  # From Nango OAuth flow


class ConnectNotionResponse(BaseModel):
    """Response after connecting Notion."""
    success: bool
    message: str


class NangoConfigResponse(BaseModel):
    """Response with Nango configuration for frontend."""
    public_key: str | None
    configured: bool


class NangoSessionResponse(BaseModel):
    """Response with Nango connect session token."""
    token: str
    expires_at: str


# =============================================================================
# Nango Configuration Endpoints
# =============================================================================


@router.get("/nango/config", response_model=NangoConfigResponse)
async def get_nango_config(
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
) -> NangoConfigResponse:
    """Get Nango configuration for frontend OAuth flows.

    The frontend uses the public key to initiate OAuth with Nango.
    """
    return NangoConfigResponse(
        public_key=nango_service.public_key,
        configured=nango_service.is_configured,
    )


@router.post("/nango/session", response_model=NangoSessionResponse)
async def create_nango_session(
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
) -> NangoSessionResponse:
    """Create a Nango connect session for OAuth flow.

    Nango deprecated public keys in favor of Connect Session Tokens.
    The frontend calls this endpoint to get a session token before
    initiating the OAuth popup.
    """
    if not nango_service.is_configured:
        raise HTTPException(status_code=503, detail="Nango not configured")

    session = await nango_service.create_connect_session(
        end_user_id=current_user.user_id,
        allowed_integrations=["notion"],
    )
    if not session:
        raise HTTPException(status_code=500, detail="Failed to create session")

    return NangoSessionResponse(
        token=session["token"],
        expires_at=session["expires_at"],
    )


# =============================================================================
# Notion Integration Endpoints
# =============================================================================


@router.get("/notion/status", response_model=IntegrationStatusResponse)
async def get_notion_status(
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
) -> IntegrationStatusResponse:
    """Check if Notion is connected for the current user.

    Checks for connection using the user's ID (used with Connect Session Tokens).
    Also checks connections list for any connection with matching user metadata.
    """
    if not nango_service.is_configured:
        return IntegrationStatusResponse(
            connected=False,
            integration="notion",
            metadata={"error": "Nango not configured"},
        )

    # Primary lookup: filter by end_user_id (works regardless of Nango's internal connection_id)
    connections = await nango_service.list_connections("notion", end_user_id=current_user.user_id)
    print(f"[Nango] Status check for user={current_user.user_id}: found {len(connections)} connections via endUserId filter", flush=True)
    connection = connections[0] if connections else None

    # Fallback: search connections by metadata if primary lookup fails
    if not connection:
        all_connections = await nango_service.list_connections("notion")
        print(f"[Nango] Fallback: found {len(all_connections)} total notion connections", flush=True)
        for conn in all_connections:
            print(f"[Nango] Connection: id={conn.connection_id}, metadata={conn.metadata}", flush=True)
            if conn.metadata.get("user_id") == current_user.user_id:
                connection = conn
                break

    if connection:
        return IntegrationStatusResponse(
            connected=True,
            integration="notion",
            connection_id=connection.connection_id,
            metadata=connection.metadata,
        )

    return IntegrationStatusResponse(
        connected=False,
        integration="notion",
    )


@router.post("/notion/connect", response_model=ConnectNotionResponse)
async def connect_notion(
    request: ConnectNotionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
) -> ConnectNotionResponse:
    """Register a Notion connection after OAuth flow completes.

    The frontend completes the OAuth flow with Nango, then calls this
    endpoint to associate the connection with the user's org.

    Note: With Connect Session Tokens, Nango uses end_user.id as the
    connection_id, but we also check the provided ID for robustness.
    """
    if not nango_service.is_configured:
        raise HTTPException(
            status_code=503,
            detail="Nango integration not configured",
        )

    print(f"[Nango] connect_notion: frontend sent connection_id={request.connection_id}, user_id={current_user.user_id}", flush=True)

    # Try the provided connection_id first
    connection = await nango_service.get_connection("notion", request.connection_id)

    # If not found, try user_id (session token uses end_user.id)
    if not connection and request.connection_id != current_user.user_id:
        print(f"[Nango] Connection not found for id={request.connection_id}, trying user_id={current_user.user_id}", flush=True)
        connection = await nango_service.get_connection("notion", current_user.user_id)

    # If still not found, use end_user_id filter (works regardless of Nango's internal connection_id)
    if not connection:
        print(f"[Nango] Direct lookups failed, trying end_user_id filter", flush=True)
        connections = await nango_service.list_connections("notion", end_user_id=current_user.user_id)
        if connections:
            connection = connections[0]

    if not connection:
        raise HTTPException(
            status_code=404,
            detail=f"Connection not found for id={request.connection_id} or user={current_user.user_id}",
        )

    # Set metadata with user/org info using the actual connection ID
    await nango_service.set_connection_metadata(
        integration="notion",
        connection_id=connection.connection_id,
        metadata={
            "user_id": current_user.user_id,
            "org_id": current_user.org_id,
        },
    )

    return ConnectNotionResponse(
        success=True,
        message="Notion connected successfully",
    )


@router.delete("/notion/disconnect")
async def disconnect_notion(
    current_user: CurrentUser = Depends(get_current_user),
    nango_service=Depends(get_nango_service),
) -> dict:
    """Disconnect Notion integration.

    Removes the OAuth connection from Nango.
    """
    if not nango_service.is_configured:
        raise HTTPException(
            status_code=503,
            detail="Nango integration not configured",
        )

    success = await nango_service.delete_connection("notion", current_user.user_id)

    if success:
        return {"success": True, "message": "Notion disconnected"}

    return {"success": False, "message": "No connection found or already disconnected"}
