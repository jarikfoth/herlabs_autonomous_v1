"""Authentication API endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from supabase import create_client

from src.config import get_settings
from src.middleware.auth import get_current_user, CurrentUser
from src.models.database import SupabaseClient

router = APIRouter()


class CreateOrgRequest(BaseModel):
    """Request to create a new organization."""

    name: str


class CreateOrgResponse(BaseModel):
    """Response from creating an organization."""

    org_id: str
    name: str
    invite_code: str


class OrgMemberResponse(BaseModel):
    """Response with organization member info."""

    user_id: str
    role: str
    display_name: str | None


class UpdateMemberRoleRequest(BaseModel):
    """Request to update a member's role."""

    role: str  # owner, admin, or member


async def get_supabase() -> SupabaseClient:
    """Get Supabase client."""
    settings = get_settings()
    client = SupabaseClient(settings)
    await client.connect()
    return client


class JoinOrgRequest(BaseModel):
    """Request to join an organization."""

    invite_code: str
    display_name: str | None = None


class JoinOrgResponse(BaseModel):
    """Response from joining an organization."""

    success: bool
    org_id: str | None = None
    org_name: str | None = None
    message: str


class CurrentUserResponse(BaseModel):
    """Response with current user info."""

    user_id: str
    org_id: str | None  # None if user hasn't joined an org yet
    org_name: str | None
    display_name: str | None
    email: str | None
    role: str
    invite_code: str | None = None


@router.get("/me", response_model=CurrentUserResponse)
async def get_current_user_info(
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> CurrentUserResponse:
    """Get current authenticated user information."""
    org_name = None
    invite_code = None

    # Only fetch org details if user has an org
    if current_user.org_id:
        org_result = await (
            supabase.client.table("organizations")
            .select("name, invite_code")
            .eq("id", current_user.org_id)
            .single()
            .execute()
        )

        if org_result.data:
            org_name = org_result.data.get("name")
            # All members can see and share the invite code
            invite_code = org_result.data.get("invite_code")

    return CurrentUserResponse(
        user_id=current_user.user_id,
        org_id=current_user.org_id,
        org_name=org_name,
        display_name=current_user.display_name,
        email=current_user.email,
        role=current_user.role,
        invite_code=invite_code,
    )


@router.post("/join", response_model=JoinOrgResponse)
async def join_organization(
    request: JoinOrgRequest,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> JoinOrgResponse:
    """Join an organization using an invite code."""
    # Call the database function to join
    settings = get_settings()
    client = create_client(settings.supabase_url, settings.supabase_key)

    result = client.rpc(
        "join_organization_by_invite",
        {
            "p_user_id": current_user.user_id,
            "p_invite_code": request.invite_code,
            "p_display_name": request.display_name,
        },
    ).execute()

    if not result.data or len(result.data) == 0:
        raise HTTPException(status_code=500, detail="Failed to join organization")

    org_data = result.data[0]

    if not org_data.get("success"):
        return JoinOrgResponse(
            success=False,
            message="Invalid invite code",
        )

    return JoinOrgResponse(
        success=True,
        org_id=org_data["org_id"],
        org_name=org_data["org_name"],
        message=f"Successfully joined {org_data['org_name']}",
    )


@router.post("/update-display-name")
async def update_display_name(
    display_name: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict:
    """Update the user's display name in their organization membership."""
    await (
        supabase.client.table("organization_members")
        .update({"display_name": display_name})
        .eq("user_id", current_user.user_id)
        .eq("organization_id", current_user.org_id)
        .execute()
    )
    return {"success": True, "display_name": display_name}


@router.post("/organizations", response_model=CreateOrgResponse)
async def create_organization(
    request: CreateOrgRequest,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> CreateOrgResponse:
    """Create a new organization and set the current user as owner."""
    # Create the organization
    org_result = await (
        supabase.client.table("organizations")
        .insert({"name": request.name})
        .execute()
    )

    if not org_result.data:
        raise HTTPException(status_code=500, detail="Failed to create organization")

    org = org_result.data[0]

    # Add current user as owner
    await (
        supabase.client.table("organization_members")
        .insert({
            "organization_id": org["id"],
            "user_id": current_user.user_id,
            "role": "owner",
            "display_name": current_user.display_name,
        })
        .execute()
    )

    return CreateOrgResponse(
        org_id=org["id"],
        name=org["name"],
        invite_code=org["invite_code"],
    )


@router.get("/organizations/{org_id}/members", response_model=list[OrgMemberResponse])
async def list_org_members(
    org_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> list[OrgMemberResponse]:
    """List all members of an organization."""
    # Verify user is a member of this org
    if current_user.org_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    result = await (
        supabase.client.table("organization_members")
        .select("user_id, role, display_name")
        .eq("organization_id", org_id)
        .execute()
    )

    return [
        OrgMemberResponse(
            user_id=m["user_id"],
            role=m["role"],
            display_name=m.get("display_name"),
        )
        for m in result.data
    ]


@router.delete("/organizations/{org_id}/members/{user_id}")
async def remove_org_member(
    org_id: str,
    user_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict:
    """Remove a member from an organization. Only owners/admins can remove members."""
    # Verify user is a member of this org and has permission
    if current_user.org_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    if current_user.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only owners and admins can remove members")

    # Cannot remove yourself if you're the only owner
    if user_id == current_user.user_id:
        owners_result = await (
            supabase.client.table("organization_members")
            .select("user_id")
            .eq("organization_id", org_id)
            .eq("role", "owner")
            .execute()
        )
        if len(owners_result.data) <= 1:
            raise HTTPException(status_code=400, detail="Cannot remove the only owner")

    # Get the target member's role
    target_result = await (
        supabase.client.table("organization_members")
        .select("role")
        .eq("organization_id", org_id)
        .eq("user_id", user_id)
        .single()
        .execute()
    )

    if not target_result.data:
        raise HTTPException(status_code=404, detail="Member not found")

    # Admins cannot remove owners
    target_role = target_result.data["role"]
    if current_user.role == "admin" and target_role == "owner":
        raise HTTPException(status_code=403, detail="Admins cannot remove owners")

    # Remove the member
    await (
        supabase.client.table("organization_members")
        .delete()
        .eq("organization_id", org_id)
        .eq("user_id", user_id)
        .execute()
    )

    return {"success": True, "removed_user_id": user_id}


@router.patch("/organizations/{org_id}/members/{user_id}/role")
async def update_member_role(
    org_id: str,
    user_id: str,
    request: UpdateMemberRoleRequest,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict:
    """Update a member's role. Only owners can change roles."""
    # Validate role
    if request.role not in ("owner", "admin", "member"):
        raise HTTPException(status_code=400, detail="Invalid role. Must be owner, admin, or member")

    # Verify user is a member of this org and is an owner
    if current_user.org_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    if current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Only owners can change member roles")

    # Cannot demote yourself if you're the only owner
    if user_id == current_user.user_id and request.role != "owner":
        owners_result = await (
            supabase.client.table("organization_members")
            .select("user_id")
            .eq("organization_id", org_id)
            .eq("role", "owner")
            .execute()
        )
        if len(owners_result.data) <= 1:
            raise HTTPException(status_code=400, detail="Cannot demote the only owner")

    # Update the role
    result = await (
        supabase.client.table("organization_members")
        .update({"role": request.role})
        .eq("organization_id", org_id)
        .eq("user_id", user_id)
        .execute()
    )

    if not result.data:
        raise HTTPException(status_code=404, detail="Member not found")

    return {"success": True, "user_id": user_id, "new_role": request.role}


@router.post("/organizations/{org_id}/regenerate-invite")
async def regenerate_invite_code(
    org_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
) -> dict:
    """Regenerate the organization's invite code. Only owners/admins can do this."""
    # Verify user is a member of this org and has permission
    if current_user.org_id != org_id:
        raise HTTPException(status_code=403, detail="Access denied")

    if current_user.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only owners and admins can regenerate invite codes")

    # Generate new invite code using SQL
    settings = get_settings()
    client = create_client(settings.supabase_url, settings.supabase_key)

    # Use raw SQL to generate new invite code with pgcrypto
    result = await (
        supabase.client.table("organizations")
        .update({"invite_code": None})  # Will trigger default
        .eq("id", org_id)
        .execute()
    )

    # The default doesn't work on update, so we need to explicitly generate
    import secrets
    new_code = secrets.token_hex(6)

    result = await (
        supabase.client.table("organizations")
        .update({"invite_code": new_code})
        .eq("id", org_id)
        .execute()
    )

    if not result.data:
        raise HTTPException(status_code=404, detail="Organization not found")

    return {"success": True, "invite_code": new_code}
