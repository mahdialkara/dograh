"""Workspaces: who is in them, switching between them, and the caller's access."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from api.db.models import UserModel
from api.schemas.membership import (
    AccessContextResponse,
    CreatedMemberResponse,
    CreateMemberRequest,
    DeleteWorkspaceRequest,
    MembersResponse,
    ResetMemberPasswordRequest,
    RoleInfo,
    SwitchWorkspaceRequest,
    UpdateMemberRoleRequest,
    UpdateWorkspaceRequest,
    WorkspaceProfileResponse,
    WorkspaceSummary,
)
from api.services.auth.depends import get_user, get_workspace_user
from api.services.authz.context import AuthContext, get_auth_context, require
from api.services.authz.permissions import Perm
from api.services.membership import service

router = APIRouter(tags=["workspaces"])


@router.get("/user/access", response_model=AccessContextResponse)
async def get_access_context(user: UserModel = Depends(get_workspace_user)):
    """The caller's workspaces, role, permissions and enabled features."""
    return await service.get_access_context(user)


@router.post("/organizations/switch", response_model=WorkspaceSummary)
async def switch_workspace(
    request: SwitchWorkspaceRequest, user: UserModel = Depends(get_user)
):
    """Select another workspace the caller belongs to."""
    return await service.switch_workspace(user, request.organization_id)


@router.get(
    "/organizations/roles",
    response_model=list[RoleInfo],
    dependencies=[Depends(require())],
)
async def list_roles(context: AuthContext = Depends(get_auth_context)):
    return service.list_roles(context)


@router.get(
    "/organizations/current",
    response_model=WorkspaceProfileResponse,
    dependencies=[Depends(require())],
)
async def get_workspace_profile(context: AuthContext = Depends(get_auth_context)):
    return await service.get_workspace_profile(context)


@router.patch(
    "/organizations/current",
    response_model=WorkspaceProfileResponse,
    dependencies=[Depends(require(Perm.ORG_MANAGE))],
)
async def update_workspace_profile(
    request: UpdateWorkspaceRequest,
    context: AuthContext = Depends(get_auth_context),
):
    return await service.update_workspace_profile(
        context,
        name=request.name,
        default_member_role=request.default_member_role,
    )


@router.delete(
    "/organizations/current",
    status_code=204,
    dependencies=[Depends(require(Perm.ORG_OWNERSHIP))],
)
async def delete_workspace(
    request: Request,
    confirmation: DeleteWorkspaceRequest,
    context: Annotated[AuthContext, Depends(get_auth_context)],
):
    """Mark the selected workspace as deleted for everyone, retaining its data."""
    if request.headers.get("X-API-Key"):
        raise HTTPException(status_code=403, detail="Sign in to delete a workspace.")
    await service.delete_workspace(
        context, confirmation.organization_id, confirmation.confirmation_name
    )
    return Response(status_code=204)


@router.get(
    "/organizations/members",
    response_model=MembersResponse,
    dependencies=[Depends(require(Perm.MEMBERS_READ))],
)
async def list_members(context: AuthContext = Depends(get_auth_context)):
    return MembersResponse(members=await service.list_members(context))


@router.post(
    "/organizations/members",
    response_model=CreatedMemberResponse,
    status_code=201,
    dependencies=[Depends(require(Perm.MEMBERS_MANAGE))],
)
async def create_member(
    request: CreateMemberRequest, context: AuthContext = Depends(get_auth_context)
):
    """Give someone access to this workspace.

    Creates a new account (email, name and password) or adds an email that
    already has one. Self-hosted installations only, where this app owns
    sign-in.
    """
    return await service.create_local_member(
        context,
        email=request.email,
        name=request.name,
        password=request.password,
        role=request.role,
    )


@router.patch(
    "/organizations/members/{user_id}",
    status_code=204,
    dependencies=[Depends(require(Perm.MEMBERS_MANAGE))],
)
async def change_member_role(
    user_id: int,
    request: UpdateMemberRoleRequest,
    context: AuthContext = Depends(get_auth_context),
):
    """Change what a member may do in this workspace."""
    await service.change_member_role(
        context, user_id, service.parse_assignable_role(request.role)
    )
    return Response(status_code=204)


@router.put(
    "/organizations/members/{user_id}/password",
    status_code=204,
    dependencies=[Depends(require(Perm.MEMBERS_MANAGE))],
)
async def reset_member_password(
    user_id: int,
    request: ResetMemberPasswordRequest,
    context: AuthContext = Depends(get_auth_context),
):
    """Set a member's password and sign out their sessions."""
    await service.reset_member_password(context, user_id, request.password)
    return Response(status_code=204)


@router.delete(
    "/organizations/members/{user_id}",
    status_code=204,
    dependencies=[Depends(require(Perm.MEMBERS_MANAGE))],
)
async def remove_member(user_id: int, context: AuthContext = Depends(get_auth_context)):
    await service.remove_member(context, user_id)
    return Response(status_code=204)


@router.post("/organizations/leave", status_code=204, dependencies=[Depends(require())])
async def leave_workspace(context: AuthContext = Depends(get_auth_context)):
    await service.leave_workspace(context)
    return Response(status_code=204)
