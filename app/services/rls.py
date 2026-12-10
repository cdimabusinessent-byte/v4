from __future__ import annotations

import logging

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.services.rls_manifest import RLS_TENANT_TABLES

logger = logging.getLogger("beacon.rls")

_PRODUCTION_ENVIRONMENTS = {"production", "live", "prod", "production-live"}


def _is_production(settings: Settings) -> bool:
    return settings.environment.lower() in _PRODUCTION_ENVIRONMENTS


def _table_rls_state(db: Session, table: str) -> tuple[bool, bool, int] | None:
    """Return (rls_enabled, force_rls, applicable_policy_count) for one table.

    ``None`` means the table does not exist in the current schema. A policy is
    considered applicable when it targets PUBLIC or the connected role and its
    expression references the tenant GUC used by ``set_database_tenant``.
    """
    row = db.execute(
        text(
            """
            SELECT c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relname = :table
              AND c.relkind = 'r'
            """
        ),
        {"table": table},
    ).first()
    if row is None:
        return None

    policy_count = db.execute(
        text(
            """
            SELECT count(*)
            FROM pg_policies
            WHERE schemaname = current_schema()
              AND tablename = :table
              AND ('public' = ANY(roles) OR current_user = ANY(roles))
              AND (
                  coalesce(qual, '') LIKE '%app.tenant_id%'
                  OR coalesce(with_check, '') LIKE '%app.tenant_id%'
              )
            """
        ),
        {"table": table},
    ).scalar_one()
    return bool(row[0]), bool(row[1]), int(policy_count)


def assert_rls_ready(db: Session, settings: Settings) -> None:
    """Verify PostgreSQL RLS is configured for every tenant-scoped table.

    In production, any missing table, disabled/forced RLS, missing policy, or a
    superuser/BYPASSRLS connection raises ``RuntimeError`` so the application
    fails closed. Outside production the same issues are logged as warnings.
    """
    if settings.database_url.startswith("sqlite"):
        logger.info("RLS guard: skipping (SQLite database)")
        return

    is_production = _is_production(settings)

    role_result = db.execute(text("SELECT current_user")).scalar()
    is_superuser = db.execute(
        text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    ).scalar()
    is_bypassrls = db.execute(
        text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).scalar()

    logger.info(
        "RLS guard: role=%s superuser=%s bypassrls=%s",
        role_result,
        is_superuser,
        is_bypassrls,
    )

    if is_production:
        if is_superuser:
            raise RuntimeError(
                f"Production database connection uses superuser role '{role_result}'. "
                "Must connect as 'beacon_app' (NOBYPASSRLS) role."
            )
        if is_bypassrls:
            raise RuntimeError(
                f"Production database role '{role_result}' has BYPASSRLS. "
                "Must connect as 'beacon_app' (NOBYPASSRLS) role."
            )

    problems: list[str] = []
    for table in RLS_TENANT_TABLES:
        state = _table_rls_state(db, table)
        if state is None:
            problems.append(f"Table '{table}' does not exist in database")
            continue

        rls_enabled, force_rls, policy_count = state
        if not rls_enabled:
            problems.append(f"RLS not enabled on table '{table}'")
        if not force_rls:
            problems.append(f"FORCE ROW LEVEL SECURITY not set on table '{table}'")
        if policy_count == 0:
            problems.append(f"No tenant RLS policy found on table '{table}'")

    if not problems:
        logger.info(
            "RLS guard: all %d tenant tables have forced RLS and tenant policies",
            len(RLS_TENANT_TABLES),
        )
        return

    if is_production:
        raise RuntimeError("RLS guard failed: " + "; ".join(problems))

    for problem in problems:
        logger.warning("RLS guard: %s", problem)


def get_rls_status(db: Session) -> dict:
    """Get RLS status for diagnostics."""
    from app.config import get_settings

    settings = get_settings()
    if settings.database_url.startswith("sqlite"):
        return {
            "current_role": "sqlite",
            "is_superuser": False,
            "is_bypassrls": False,
            "tables": [],
            "skipped": "SQLite database - RLS not applicable",
        }

    statement = text(
        """
        SELECT
            c.relname AS table_name,
            c.relrowsecurity AS rls_enabled,
            c.relforcerowsecurity AS force_rls,
            COUNT(p.polname) AS policy_count
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_policies p
          ON p.schemaname = n.nspname AND p.tablename = c.relname
        WHERE n.nspname = current_schema()
          AND c.relkind = 'r'
          AND c.relname IN :tables
        GROUP BY c.relname, c.relrowsecurity, c.relforcerowsecurity
        ORDER BY c.relname
        """
    ).bindparams(bindparam("tables", expanding=True))

    results = db.execute(statement, {"tables": list(RLS_TENANT_TABLES)}).fetchall()
    by_table = {row.table_name: row for row in results}

    return {
        "current_role": db.execute(text("SELECT current_user")).scalar(),
        "is_superuser": db.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        ).scalar(),
        "is_bypassrls": db.execute(
            text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).scalar(),
        "tables": [
            {
                "table": table,
                "exists": table in by_table,
                "rls_enabled": bool(by_table[table].rls_enabled) if table in by_table else False,
                "force_rls": bool(by_table[table].force_rls) if table in by_table else False,
                "policy_count": int(by_table[table].policy_count) if table in by_table else 0,
            }
            for table in RLS_TENANT_TABLES
        ],
    }
