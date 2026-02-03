"""Authentication middleware for Supabase JWT verification."""

from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, Request
from supabase import create_client, Client

from src.config import get_settings
from src.context.org_context import OrgContext


# Default user/org for backward compatibility (dev mode)
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"


@dataclass
class CurrentUser:
    """Authenticated user context."""

    user_id: str
    org_id: Optional[str] = None  # None if user hasn't joined an org yet
    display_name: Optional[str] = None
    email: Optional[str] = None
    role: str = "member"


def _get_supabase_client() -> Client:
    """Get Supabase client for auth verification."""
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_anon_key)


async def get_current_user(request: Request) -> CurrentUser:
    """Extract and verify user from Supabase JWT token.

    This dependency requires authentication. For endpoints that should
    work both with and without auth, use get_optional_user instead.

    Supports:
    - Authorization: Bearer <token> header (production)
    - X-Dev-User-Id header (development only, when no auth token)
    """
    settings = get_settings()
    auth_header = request.headers.get("Authorization")

    # Try JWT auth first
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        try:
            supabase = _get_supabase_client()
            user_response = supabase.auth.get_user(token)

            if not user_response or not user_response.user:
                raise HTTPException(status_code=401, detail="Invalid auth token")

            user = user_response.user

            # Get organization membership from database
            org_result = supabase.rpc(
                "get_user_organization", {"p_user_id": user.id}
            ).execute()

            if org_result.data and len(org_result.data) > 0:
                org_data = org_result.data[0]
                # Set OrgContext for request-scoped isolation
                if org_data["org_id"]:
                    OrgContext.set(org_data["org_id"])
                return CurrentUser(
                    user_id=user.id,
                    org_id=org_data["org_id"],
                    display_name=org_data["display_name"]
                    or user.user_metadata.get("name")
                    or user.email,
                    email=user.email,
                    role=org_data["role"],
                )
            else:
                # User exists but no org membership - return None for org_id
                # Frontend will show onboarding flow to join/create org
                return CurrentUser(
                    user_id=user.id,
                    org_id=None,
                    display_name=user.user_metadata.get("name") or user.email,
                    email=user.email,
                    role="member",
                )

        except HTTPException:
            raise
        except Exception as e:
            print(f"[Auth] Token verification failed: {e}", flush=True)
            raise HTTPException(status_code=401, detail="Invalid auth token")

    # Dev mode fallback: X-Dev-User-Id header
    if settings.debug:
        dev_user_id = request.headers.get("X-Dev-User-Id")
        if dev_user_id:
            # Set OrgContext for request-scoped isolation
            OrgContext.set(DEFAULT_ORG_ID)
            return CurrentUser(
                user_id=dev_user_id,
                org_id=DEFAULT_ORG_ID,
                display_name="Dev User",
                role="member",
            )

        # Ultimate fallback in debug mode: use default user
        # Set OrgContext for request-scoped isolation
        OrgContext.set(DEFAULT_ORG_ID)
        return CurrentUser(
            user_id=DEFAULT_USER_ID,
            org_id=DEFAULT_ORG_ID,
            display_name="Default User",
            role="member",
        )

    # No auth in production mode
    raise HTTPException(status_code=401, detail="Authentication required")


async def get_optional_user(request: Request) -> Optional[CurrentUser]:
    """Get user if authenticated, otherwise return None.

    Use this for endpoints that should work both with and without auth,
    but may provide enhanced functionality when authenticated.
    """
    try:
        return await get_current_user(request)
    except HTTPException:
        return None


def require_org(user: CurrentUser) -> str:
    """Ensure user has an organization, raising 403 if not.

    Use this in endpoints that require org membership.
    Returns the org_id for convenience.
    """
    if not user.org_id:
        raise HTTPException(
            status_code=403,
            detail="You must join an organization to access this resource"
        )
    return user.org_id


def require_role(user: CurrentUser, allowed_roles: list[str]) -> None:
    """Ensure user has one of the allowed roles.

    Use this in endpoints that require specific permissions.
    """
    if user.role not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"This action requires one of these roles: {', '.join(allowed_roles)}"
        )
