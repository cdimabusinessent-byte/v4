"""Team members, invites, roles and seat quotas (M5).

The plan decides how many people may use a tenant. The snapshot's
``max_members`` limit is the seat count. An active member takes one seat.
A pending invite reserves one seat, so a tenant cannot invite its way past
its limit and accept every invite later.

Roles follow the plan document:

* OWNER can invite, remove, change roles, and change the plan and billing;
* ADMIN can invite and remove members, but cannot invite as OWNER, cannot
  change a role, and cannot remove the owner;
* TRADER works in the workspace but cannot invite or remove anyone;
* VIEWER only reads. Cuts and emergency stops stay open for every role.

An accepted invite adds a membership in the inviting tenant. It does not
move the person's home workspace and it does not end any sign-in. The
person chooses the workspace at sign-in, or switches to it with
``POST /api/me/workspaces/switch``. Their old sessions keep working in
the workspace they name.

Repair: the first M5 build moved the account home to the inviting tenant
and ended every sign-in. ``repair_home_tenants`` puts such an account
back: when a person owns a personal workspace, accepted an invite for
the workspace their home now names, and the personal workspace was
created before that acceptance, home moves back to the personal
workspace. The invited membership stays. Running it again changes
nothing.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AppUser, MobileSession, Tenant, TenantInvite, TenantMembership
from app.services.entitlements import QuotaExceeded, require_write_allowed
from app.services.entitlements import _limits as _snapshot_limits
from app.services.tenancy import CurrentPrincipal, TenantScope, record_tenant_audit, set_database_tenant

INVITE_DAYS = 7

ROLES = ("OWNER", "ADMIN", "TRADER", "VIEWER")
# A person a tenant invites joins as one of these. OWNER is granted only by
# the current owner, through a role change, never through an invite.
INVITABLE_ROLES = ("ADMIN", "TRADER", "VIEWER")
MANAGE_ROLES = {"OWNER", "ADMIN"}

SEAT_METRIC = "max_members"


class MemberError(ValueError):
    """A member request the server refuses, with the reason in plain words."""


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def principal_role(principal: CurrentPrincipal) -> str:
    return str(principal.role or "").upper()


def require_manage_role(principal: CurrentPrincipal) -> None:
    if principal_role(principal) not in MANAGE_ROLES:
        raise MemberError("Only the owner or an admin can manage members.")


def require_owner_role(principal: CurrentPrincipal) -> None:
    if principal_role(principal) != "OWNER":
        raise MemberError("Only the owner can do that.")


def normalize_role(role: str) -> str:
    normalized = str(role or "").strip().upper()
    if normalized not in ("OWNER",) + INVITABLE_ROLES:
        raise MemberError(f"Role must be one of: {', '.join(ROLES)}.")
    return normalized


def _seat_limit(db: Session, scope: TenantScope) -> int:
    """Seat limit from the stored entitlement snapshot, never the catalog.

    The snapshot is what the tenant bought, so a snapshot that differs from
    the catalog entry for its plan code still governs. An empty snapshot
    falls back to the plan's limits, the same rule the quota gates use.
    """
    from app.models import TenantEntitlement

    entitlement = db.get(TenantEntitlement, scope.tenant_id)
    if entitlement is None:
        return 0
    return int(_snapshot_limits(entitlement).get(SEAT_METRIC, 0))


def _active_member_count(db: Session, tenant_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(TenantMembership.id)).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.status == "ACTIVE",
            )
        )
        or 0
    )


def _pending_invite_count(db: Session, tenant_id: str, *, exclude_invite_id: int | None = None) -> int:
    now = _now()
    stmt = select(TenantInvite.id, TenantInvite.expires_at).where(
        TenantInvite.tenant_id == tenant_id,
        TenantInvite.status == "PENDING",
    )
    if exclude_invite_id is not None:
        stmt = stmt.where(TenantInvite.id != exclude_invite_id)
    rows = db.execute(stmt).all()
    return sum(1 for _invite_id, expires_at in rows if _aware(expires_at) > now)


def seat_usage(db: Session, scope: TenantScope, *, exclude_invite_id: int | None = None) -> dict[str, Any]:
    """Seats in use (people plus open invites) against the plan limit."""
    limit = _seat_limit(db, scope)
    members = _active_member_count(db, scope.tenant_id)
    pending = _pending_invite_count(db, scope.tenant_id, exclude_invite_id=exclude_invite_id)
    return {
        "metric": SEAT_METRIC,
        "limit": limit,
        "members": members,
        "pending_invites": pending,
        "used": members + pending,
        "free": max(0, limit - members - pending) if limit else 0,
    }


def _require_free_seat(db: Session, scope: TenantScope, *, exclude_invite_id: int | None = None) -> dict[str, Any]:
    usage = seat_usage(db, scope, exclude_invite_id=exclude_invite_id)
    if usage["limit"] and usage["used"] >= usage["limit"]:
        resets_at = _now() + timedelta(days=30)
        raise QuotaExceeded(SEAT_METRIC, int(usage["limit"]), int(usage["used"]), resets_at)
    return usage


def list_members(db: Session, scope: TenantScope) -> dict[str, Any]:
    """Every member of this tenant, with the person behind the membership."""
    rows = db.execute(
        select(TenantMembership, AppUser)
        .join(AppUser, AppUser.id == TenantMembership.user_id)
        .where(TenantMembership.tenant_id == scope.tenant_id)
        .order_by(TenantMembership.created_at, TenantMembership.id)
    ).all()
    items = [
        {
            "membership_id": membership.id,
            "user_id": user.id,
            "user_public_id": user.public_id,
            "email": user.email,
            "display_name": user.display_name,
            "role": membership.role,
            "status": membership.status,
            "created_at": membership.created_at.isoformat() if membership.created_at else None,
        }
        for membership, user in rows
    ]
    return {"members": items, "seats": seat_usage(db, scope)}


def list_invites(db: Session, scope: TenantScope) -> dict[str, Any]:
    now = _now()
    rows = db.scalars(
        select(TenantInvite)
        .where(TenantInvite.tenant_id == scope.tenant_id)
        .order_by(TenantInvite.created_at.desc(), TenantInvite.id.desc())
    ).all()
    items = []
    for row in rows:
        status = row.status
        if status == "PENDING" and _aware(row.expires_at) <= now:
            status = "EXPIRED"
        items.append(
            {
                "invite_id": row.id,
                "email": row.email,
                "role": row.role,
                "status": status,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "accepted_at": row.accepted_at.isoformat() if row.accepted_at else None,
            }
        )
    return {"invites": items, "seats": seat_usage(db, scope)}


def invite_member(
    db: Session,
    scope: TenantScope,
    principal: CurrentPrincipal,
    *,
    email: str,
    role: str,
) -> dict[str, Any]:
    """Invite one person. Returns the plain token once; only its hash is kept."""
    require_manage_role(principal)
    require_write_allowed(db, scope)
    normalized_email = str(email or "").strip().lower()
    if "@" not in normalized_email or len(normalized_email) < 3:
        raise MemberError("Enter a valid email address.")
    normalized_role = normalize_role(role)
    if normalized_role == "OWNER":
        raise MemberError("An invite cannot make someone the owner. Change the role after they join.")
    if principal_role(principal) != "OWNER" and normalized_role == "ADMIN":
        raise MemberError("Only the owner can invite a new admin.")
    if principal.email.lower() == normalized_email:
        raise MemberError("You are already a member of this workspace. You do not need an invite.")

    existing_user = db.scalar(select(AppUser).where(AppUser.email == normalized_email))
    if existing_user is not None:
        already = db.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == scope.tenant_id,
                TenantMembership.user_id == existing_user.id,
                TenantMembership.status == "ACTIVE",
            )
        )
        if already is not None:
            raise MemberError("That person is already a member of this workspace.")

    now = _now()
    pending = db.scalar(
        select(TenantInvite).where(
            TenantInvite.tenant_id == scope.tenant_id,
            TenantInvite.email == normalized_email,
            TenantInvite.status == "PENDING",
            TenantInvite.expires_at > now,
        )
    )
    if pending is not None:
        raise MemberError("That person already has an open invite. Revoke it before inviting again.")

    _require_free_seat(db, scope)

    raw_token = secrets.token_urlsafe(32)
    invite = TenantInvite(
        tenant_id=scope.tenant_id,
        email=normalized_email,
        role=normalized_role,
        token_hash=_hash_token(raw_token),
        invited_by_user_id=principal.user_id,
        status="PENDING",
        expires_at=now + timedelta(days=INVITE_DAYS),
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    record_tenant_audit(
        db,
        scope,
        action="MEMBER_INVITED",
        resource_type="TENANT_INVITE",
        resource_id=invite.id,
        details={"email": normalized_email, "role": normalized_role},
    )
    workspace_name = None
    from app.models import Tenant

    tenant = db.get(Tenant, scope.tenant_id)
    if tenant is not None:
        workspace_name = tenant.name
    email_sent = False
    try:
        from app.services.email import build_member_invite_deliverer

        deliverer = build_member_invite_deliverer()
        if deliverer is not None:
            deliverer(
                normalized_email,
                f"/invite/{raw_token}",
                normalized_role,
                workspace_name or "",
            )
            email_sent = True
    except Exception:
        email_sent = False
    return {
        "invite_id": invite.id,
        "email": invite.email,
        "role": invite.role,
        "token": raw_token,
        "invite_url": f"/invite/{raw_token}",
        "expires_at": invite.expires_at.isoformat(),
        "email_sent": email_sent,
    }


def resend_invite(db: Session, scope: TenantScope, principal: CurrentPrincipal, invite_id: int) -> dict[str, Any]:
    """Send a fresh invite token for an open or expired invite."""
    require_manage_role(principal)
    require_write_allowed(db, scope)
    invite = db.scalar(
        select(TenantInvite).where(TenantInvite.id == invite_id, TenantInvite.tenant_id == scope.tenant_id)
    )
    if invite is None:
        raise MemberError("That invite is not available.")
    if invite.status not in {"PENDING", "EXPIRED"}:
        # Allow resending a pending or expired invite. Accepted and revoked
        # invites keep their history and are not reopened.
        raise MemberError("That invite cannot be resent.")
    if invite.status == "EXPIRED":
        # An expired invite may be reopened with a new token.
        pass

    now = _now()
    raw_token = secrets.token_urlsafe(32)
    invite.token_hash = _hash_token(raw_token)
    invite.status = "PENDING"
    invite.expires_at = now + timedelta(days=INVITE_DAYS)
    invite.revoked_at = None
    invite.accepted_at = None
    invite.accepted_by_user_id = None
    db.add(invite)
    db.commit()
    db.refresh(invite)

    workspace_name = None
    from app.models import Tenant

    tenant = db.get(Tenant, scope.tenant_id)
    if tenant is not None:
        workspace_name = tenant.name
    email_sent = False
    try:
        from app.services.email import build_member_invite_deliverer

        deliverer = build_member_invite_deliverer()
        if deliverer is not None:
            deliverer(
                invite.email,
                f"/invite/{raw_token}",
                invite.role,
                workspace_name or "",
            )
            email_sent = True
    except Exception:
        email_sent = False
    record_tenant_audit(
        db,
        scope,
        action="MEMBER_INVITE_RESENT",
        resource_type="TENANT_INVITE",
        resource_id=invite.id,
        details={"email": invite.email, "role": invite.role, "email_sent": email_sent},
    )
    return {
        "invite_id": invite.id,
        "email": invite.email,
        "role": invite.role,
        "token": raw_token,
        "invite_url": f"/invite/{raw_token}",
        "expires_at": invite.expires_at.isoformat(),
        "email_sent": email_sent,
    }


def revoke_invite(db: Session, scope: TenantScope, principal: CurrentPrincipal, invite_id: int) -> dict[str, Any]:
    require_manage_role(principal)
    require_write_allowed(db, scope)
    invite = db.scalar(
        select(TenantInvite).where(TenantInvite.id == invite_id, TenantInvite.tenant_id == scope.tenant_id)
    )
    if invite is None or invite.status != "PENDING":
        raise MemberError("That invite is not open.")
    invite.status = "REVOKED"
    invite.revoked_at = _now()
    db.add(invite)
    db.commit()
    record_tenant_audit(db, scope, action="MEMBER_INVITE_REVOKED", resource_type="TENANT_INVITE", resource_id=invite.id, details={"email": invite.email, "role": invite.role})
    return {"invite_id": invite.id, "status": invite.status, "email": invite.email, "role": invite.role}


def _load_pending_invite(db: Session, raw_token: str) -> TenantInvite:
    token = str(raw_token or "").strip()
    if not token:
        raise MemberError("An invite token is required.")
    invite = db.scalar(select(TenantInvite).where(TenantInvite.token_hash == _hash_token(token)))
    if invite is None or invite.status != "PENDING":
        raise MemberError("This invite is not valid. It may have been used or revoked.")
    if _aware(invite.expires_at) <= _now():
        raise MemberError("This invite has expired. Ask for a new one.")
    return invite


def preview_invite(db: Session, raw_token: str) -> dict[str, Any]:
    """Public-safe summary for the accept page. No tenant data beyond its name."""
    invite = _load_pending_invite(db, raw_token)
    joined = db.scalar(select(AppUser).where(AppUser.email == invite.email))
    tenant_name = None
    inviter_name = None
    if invite.tenant_id:
        from app.models import Tenant

        tenant = db.get(Tenant, invite.tenant_id)
        tenant_name = tenant.name if tenant else None
    if invite.invited_by_user_id:
        inviter = db.get(AppUser, invite.invited_by_user_id)
        inviter_name = inviter.display_name if inviter else None
    return {
        "email": invite.email,
        "role": invite.role,
        "tenant_name": tenant_name,
        "invited_by": inviter_name,
        "expires_at": invite.expires_at.isoformat(),
        "needs_account": joined is None,
    }


def accept_invite(db: Session, principal: CurrentPrincipal, raw_token: str) -> dict[str, Any]:
    """Add a membership in the inviting workspace.

    The person's home workspace stays home. No sign-in ends. The person
    opens this workspace by choosing it at sign-in or by switching.
    """
    invite = _load_pending_invite(db, raw_token)
    if invite.email.lower() != principal.email.lower():
        raise MemberError("Sign in with the email this invite was sent to.")

    user = db.get(AppUser, principal.user_id)
    if user is None:
        raise MemberError("Your account is unavailable.")

    inviting_scope = TenantScope(tenant_id=invite.tenant_id, actor_user_id=principal.user_id, actor_public_id=principal.user_public_id, session_id=principal.session_id, role=principal.role, request_id=principal.request_id)
    require_write_allowed(db, inviting_scope)
    # This invite already holds its seat, so it must not count against
    # itself. Other open invites still count.
    _require_free_seat(db, inviting_scope, exclude_invite_id=invite.id)

    already = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == invite.tenant_id,
            TenantMembership.user_id == user.id,
            TenantMembership.status == "ACTIVE",
        )
    )
    if already is not None:
        raise MemberError("You are already a member of this workspace.")

    now = _now()
    set_database_tenant(db, invite.tenant_id)
    # Membership only. The person's home workspace (user.tenant_id) does not
    # change and no session is revoked, so the personal workspace they
    # already use keeps working.
    membership = TenantMembership(tenant_id=invite.tenant_id, user_id=user.id, role=invite.role, status="ACTIVE")
    db.add(membership)
    invite.status = "ACCEPTED"
    invite.accepted_at = now
    invite.accepted_by_user_id = user.id
    db.add(invite)
    db.commit()
    db.refresh(membership)
    record_tenant_audit(
        db,
        inviting_scope,
        action="MEMBER_JOINED",
        resource_type="TENANT_MEMBERSHIP",
        resource_id=membership.id,
        details={"role": invite.role, "email": invite.email, "home_tenant_unchanged": True},
    )
    return {
        "tenant_id": invite.tenant_id,
        "home_tenant_id": user.tenant_id,
        "role": invite.role,
        "membership_id": membership.id,
        "status": "ACTIVE",
    }


def _target_membership(db: Session, scope: TenantScope, membership_id: int) -> TenantMembership:
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.id == membership_id,
            TenantMembership.tenant_id == scope.tenant_id,
        )
    )
    if membership is None:
        raise MemberError("That member is not in this workspace.")
    return membership


def _owner_count(db: Session, tenant_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(TenantMembership.id)).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.role == "OWNER",
                TenantMembership.status == "ACTIVE",
            )
        )
        or 0
    )


def remove_member(db: Session, scope: TenantScope, principal: CurrentPrincipal, membership_id: int) -> dict[str, Any]:
    """Remove one member. Sessions for this workspace die at once; the audit row stays."""
    require_manage_role(principal)
    require_write_allowed(db, scope)
    membership = _target_membership(db, scope, membership_id)
    if membership.id == _own_membership_id(db, scope, principal):
        raise MemberError("You cannot remove yourself. Ask another owner to remove you.")
    if membership.role == "OWNER" and _owner_count(db, scope.tenant_id) <= 1:
        raise MemberError("The last owner cannot be removed.")
    if membership.role == "OWNER" and principal_role(principal) != "OWNER":
        raise MemberError("Only the owner can remove an owner.")

    now = _now()
    membership.status = "REMOVED"
    db.add(membership)
    sessions = db.scalars(
        select(MobileSession).where(
            MobileSession.user_id == membership.user_id,
            MobileSession.tenant_id == scope.tenant_id,
            MobileSession.revoked_at.is_(None),
        )
    ).all()
    for session in sessions:
        session.revoked_at = now
        db.add(session)
    removed_user_id = membership.user_id
    removed_role = membership.role
    db.commit()
    record_tenant_audit(
        db,
        scope,
        action="MEMBER_REMOVED",
        resource_type="TENANT_MEMBERSHIP",
        resource_id=membership.id,
        details={"role": removed_role, "user_id": removed_user_id},
    )
    return {"membership_id": membership.id, "status": membership.status, "role": removed_role, "revoked_sessions": len(sessions)}


def _own_membership_id(db: Session, scope: TenantScope, principal: CurrentPrincipal) -> int | None:
    row = db.scalar(
        select(TenantMembership.id).where(
            TenantMembership.tenant_id == scope.tenant_id,
            TenantMembership.user_id == principal.user_id,
        )
    )
    return int(row) if row is not None else None


def change_member_role(db: Session, scope: TenantScope, principal: CurrentPrincipal, membership_id: int, role: str) -> dict[str, Any]:
    """Change one member's role. Only the owner may do this."""
    require_owner_role(principal)
    require_write_allowed(db, scope)
    normalized_role = normalize_role(role)
    membership = _target_membership(db, scope, membership_id)
    if membership.status != "ACTIVE":
        raise MemberError("That member is no longer active.")
    if membership.role == "OWNER" and normalized_role != "OWNER" and _owner_count(db, scope.tenant_id) <= 1:
        raise MemberError("The last owner cannot lose the owner role.")
    old_role = membership.role
    membership.role = normalized_role
    db.add(membership)
    db.commit()
    record_tenant_audit(
        db,
        scope,
        action="MEMBER_ROLE_CHANGED",
        resource_type="TENANT_MEMBERSHIP",
        resource_id=membership.id,
        details={"from_role": old_role, "to_role": normalized_role},
    )
    return {"membership_id": membership.id, "role": membership.role, "previous_role": old_role}


def _personal_home(db: Session, user_id: int) -> Tenant | None:
    """The personal workspace this person owns, if they still have one active."""
    rows = db.execute(
        select(Tenant, TenantMembership.created_at)
        .join(TenantMembership, TenantMembership.tenant_id == Tenant.id)
        .where(
            TenantMembership.user_id == user_id,
            TenantMembership.role == "OWNER",
            TenantMembership.status == "ACTIVE",
            Tenant.kind == "PERSONAL",
            Tenant.status == "ACTIVE",
        )
        .order_by(TenantMembership.created_at, TenantMembership.id)
    ).all()
    return rows[0][0] if rows else None


def repair_home_tenants(db: Session, *, emails: list[str] | None = None) -> dict[str, Any]:
    """Put home back for accounts the old invite accept flow moved.

    An account is moved when all of these hold: their home workspace is
    not their own personal workspace; they accepted an invite for the
    workspace their home now names; and their personal workspace was
    created before that acceptance. Home then moves back to the personal
    workspace. The invited membership stays. A second run changes nothing.

    ``emails`` limits the repair to those accounts. Without it, every
    user is checked. The caller commits. Returns counts and the emails
    repaired.
    """
    from app.services.tenancy import set_database_tenant as _set_tenant  # local, avoids loop at import

    stmt = select(AppUser)
    if emails:
        wanted = {str(e).strip().lower() for e in emails if str(e).strip()}
        if not wanted:
            return {"checked": 0, "repaired": 0, "emails": []}
        stmt = stmt.where(func.lower(AppUser.email).in_(wanted))
    users = db.scalars(stmt.order_by(AppUser.id)).all()
    repaired: list[str] = []
    for user in users:
        personal = _personal_home(db, user.id)
        if personal is None or personal.id == user.tenant_id:
            continue
        invite = db.scalar(
            select(TenantInvite).where(
                TenantInvite.tenant_id == user.tenant_id,
                TenantInvite.status == "ACCEPTED",
                TenantInvite.accepted_by_user_id == user.id,
            )
        )
        if invite is None or invite.accepted_at is None:
            continue
        # The personal workspace must pre-date the acceptance, or the
        # person created it after joining and home is not a moved account.
        personal_membership = db.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == personal.id,
                TenantMembership.user_id == user.id,
                TenantMembership.role == "OWNER",
            )
        )
        if personal_membership is None or personal_membership.created_at is None:
            continue
        if _aware(personal_membership.created_at) >= _aware(invite.accepted_at):
            continue
        old_home = user.tenant_id
        user.tenant_id = personal.id
        db.add(user)
        db.flush()
        _set_tenant(db, personal.id)
        scope = TenantScope(tenant_id=personal.id, actor_user_id=user.id)
        record_tenant_audit(
            db,
            scope,
            action="HOME_TENANT_REPAIRED",
            resource_type="USER",
            resource_id=str(user.id),
            details={"from_tenant_id": old_home, "to_tenant_id": personal.id},
            commit=False,
        )
        repaired.append(user.email)
    return {"checked": len(users), "repaired": len(repaired), "emails": sorted(repaired)}
