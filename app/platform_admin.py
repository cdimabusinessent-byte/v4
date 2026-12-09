"""Explicit PLATFORM_ADMIN bootstrap/revocation CLI.

Platform-wide routes are fail-closed until an operator grants the role through
this command. Public registration always creates an OWNER membership and can
never grant platform access.

Usage:
    python -m app.platform_admin grant --email operator@example.com
    python -m app.platform_admin revoke --email operator@example.com
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal, ensure_database_schema
from app.models import AppUser
from app.services.tenancy import TenantScope, record_tenant_audit, require_active_membership


def set_platform_admin(email: str, *, enabled: bool) -> dict[str, str]:
    settings = get_settings()
    if not settings.saas_platform_admin_enabled:
        raise SystemExit(
            "SAAS_PLATFORM_ADMIN_ENABLED must be true before granting or revoking platform access."
        )

    normalized_email = email.strip().lower()
    if not normalized_email:
        raise SystemExit("An email address is required.")

    ensure_database_schema()
    with SessionLocal() as db:
        user = db.scalar(select(AppUser).where(AppUser.email == normalized_email))
        if user is None:
            raise SystemExit(f"No user found for {normalized_email}.")
        membership = require_active_membership(db, tenant_id=user.tenant_id, user_id=user.id)
        target_role = "PLATFORM_ADMIN" if enabled else "OWNER"
        if membership.role == target_role:
            return {
                "email": normalized_email,
                "tenant_id": user.tenant_id,
                "role": membership.role,
                "changed": "false",
            }
        membership.role = target_role
        db.add(membership)
        db.commit()
        record_tenant_audit(
            db,
            TenantScope(
                tenant_id=user.tenant_id,
                actor_user_id=None,
                actor_public_id="bootstrap-cli",
                role="PLATFORM_ADMIN",
                request_id="platform-admin-cli",
            ),
            action="PLATFORM_ADMIN_GRANTED" if enabled else "PLATFORM_ADMIN_REVOKED",
            resource_type="TENANT_MEMBERSHIP",
            resource_id=membership.id,
            details={"email": normalized_email, "role": target_role, "source": "bootstrap-cli"},
        )
        return {
            "email": normalized_email,
            "tenant_id": user.tenant_id,
            "role": target_role,
            "changed": "true",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap or revoke Beacon platform administrator access")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("grant", "revoke"):
        subparser = subparsers.add_parser(command)
        subparser.add_argument("--email", required=True, help="Existing user email")
    args = parser.parse_args()

    result = set_platform_admin(args.email, enabled=args.command == "grant")
    print(
        f"{args.command}: email={result['email']} tenant={result['tenant_id']} "
        f"role={result['role']} changed={result['changed']}"
    )


if __name__ == "__main__":
    main()
