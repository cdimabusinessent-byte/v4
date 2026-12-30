from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services import members as member_service
from app.services.members import MemberError


class InviteBody(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: str = Field(default="VIEWER", max_length=24)


class RoleBody(BaseModel):
    role: str = Field(min_length=2, max_length=24)


class AcceptBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)


def _refuse(exc: MemberError) -> HTTPException:
    return HTTPException(status_code=403, detail=str(exc))


def build_members_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    """Member list, invites, roles and seat checks for one tenant.

    Reads need a session. Writes need the profile and CSRF checks the
    billing routes use, and then the role rules in the member service.
    The invite preview is the one public-data endpoint: it shows only the
    email, role and workspace name the invite carries, never member lists.
    """

    router = APIRouter(tags=["members"])

    @router.get("/api/tenant/members")
    async def list_members(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        return {"schema_version": "1.0", **member_service.list_members(db, principal.scope)}

    @router.get("/api/tenant/members/invites")
    async def list_invites(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        return {"schema_version": "1.0", **member_service.list_invites(db, principal.scope)}

    @router.post("/api/tenant/members/invites")
    async def invite_member(
        payload: InviteBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.invite_member(
                db,
                principal.scope,
                principal,
                email=payload.email,
                role=payload.role,
            )
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/tenant/members/invites/{invite_id}/resend")
    async def resend_invite(
        invite_id: int,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.resend_invite(db, principal.scope, principal, invite_id)
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/tenant/members/invites/{invite_id}/revoke")
    async def revoke_invite(
        invite_id: int,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.revoke_invite(db, principal.scope, principal, invite_id)
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/tenant/members/{membership_id}/remove")
    async def remove_member(
        membership_id: int,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.remove_member(db, principal.scope, principal, membership_id)
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/tenant/members/{membership_id}/role")
    async def change_role(
        membership_id: int,
        payload: RoleBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.change_member_role(
                db, principal.scope, principal, membership_id, payload.role
            )
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    @router.get("/api/invites/{token}")
    async def preview_invite(token: str, db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            result = member_service.preview_invite(db, token)
        except MemberError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/invites/accept")
    async def accept_invite(
        payload: AcceptBody,
        request: Request,
        _: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        principal = request.state.principal
        try:
            result = member_service.accept_invite(db, principal, payload.token)
        except MemberError as exc:
            raise _refuse(exc) from exc
        return {"schema_version": "1.0", **result}

    return router
