from __future__ import annotations

import logging
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings

logger = logging.getLogger("beacon.rls")


def assert_rls_ready(db: Session, settings: Settings) -> None:
    """
    Verify PostgreSQL RLS is properly configured for production.
    Raises RuntimeError if RLS is not ready (only in production).
    """
    # Skip RLS checks for SQLite (development/testing)
    if settings.database_url.startswith("sqlite"):
        logger.info("RLS guard: skipping (SQLite database)")
        return
    
    is_production = settings.environment.lower() in ("production", "live", "prod")
    
    # Check current role
    role_result = db.execute(text("SELECT current_user")).scalar()
    is_superuser = db.execute(
        text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    ).scalar()
    is_bypassrls = db.execute(
        text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).scalar()
    
    logger.info("RLS guard: role=%s superuser=%s bypassrls=%s", role_result, is_superuser, is_bypassrls)
    
    # In production, must not be superuser or bypass RLS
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
    
    # Verify RLS policies exist on all private tables
    private_tables = [
        "tenants",
        "tenant_memberships",
        "tenant_audit_events",
        "tenant_privacy_requests",
        "tenant_entitlements",
        "tenant_runtime_state",
        "tenant_commands",
        "app_users",
        "mobile_sessions",
        "mt5_profiles",
        "trades",
        "position_management_state",
        "execution_requests",
        "broker_fill_journal",
        "broker_position_journal",
        "mt5_execution_jobs",
        "mt5_worker_leases",
        "risk_control_state",
        "risk_control_events",
        "account_risk_ledger",
        "risk_decisions",
        "strategies",
        "strategy_scorecards",
        "strategy_trade_attribution",
        "research_experiments",
        "execution_cost_profiles",
        "deployment_evidence",
        "restore_drill_records",
        "secret_rotation_records",
    ]
    
    # Check each table has RLS enabled and at least one policy
    for table in private_tables:
        rls_result = db.execute(
            text("""
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relname = :table
            """),
            {"table": table}
        ).first()
        
        if not rls_result:
            if is_production:
                raise RuntimeError(f"Table '{table}' does not exist in database")
            continue
        
        relrowsecurity, relforcerowsecurity = rls_result
        
        if not relrowsecurity:
            if is_production:
                raise RuntimeError(f"RLS not enabled on table '{table}'")
            logger.warning("RLS not enabled on table '%s'", table)
        
        if is_production and not relforcerowsecurity:
            # FORCE ROW SECURITY ensures policies apply to table owner too
            logger.warning("FORCE ROW SECURITY not set on table '%s'", table)
        
        # Check policies exist
        policy_count = db.execute(
            text("""
                SELECT count(*) FROM pg_policies WHERE tablename = :table
            """),
            {"table": table}
        ).scalar()
        
        if policy_count == 0:
            if is_production:
                raise RuntimeError(f"No RLS policies found on table '{table}'")
            logger.warning("No RLS policies on table '%s'", table)
    
    logger.info("RLS guard: all private tables have RLS enabled and policies")


def get_rls_status(db: Session) -> dict:
    """Get RLS status for diagnostics."""
    # Skip for SQLite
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
    
    tables_query = text("""
        SELECT 
            c.relname as table_name,
            c.relrowsecurity as rls_enabled,
            c.relforcerowsecurity as force_rls,
            COUNT(p.polname) as policy_count
        FROM pg_class c
        LEFT JOIN pg_policies p ON p.tablename = c.relname
        WHERE c.relkind = 'r'
          AND c.relname IN (
              'tenants', 'tenant_memberships', 'tenant_audit_events', 'tenant_privacy_requests',
              'tenant_entitlements', 'tenant_runtime_state', 'tenant_commands',
              'app_users', 'mobile_sessions', 'mt5_profiles',
              'trades', 'position_management_state', 'execution_requests',
              'broker_fill_journal', 'broker_position_journal', 'mt5_execution_jobs',
              'mt5_worker_leases', 'risk_control_state', 'risk_control_events',
              'account_risk_ledger', 'risk_decisions', 'strategies', 'strategy_scorecards',
              'strategy_trade_attribution', 'research_experiments', 'execution_cost_profiles',
              'deployment_evidence', 'restore_drill_records', 'secret_rotation_records'
          )
        GROUP BY c.relname, c.relrowsecurity, c.relforcerowsecurity
        ORDER BY c.relname
    """)
    
    results = db.execute(tables_query).fetchall()
    
    return {
        "current_role": db.execute(text("SELECT current_user")).scalar(),
        "is_superuser": db.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar(),
        "is_bypassrls": db.execute(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar(),
        "tables": [
            {
                "table": row.table_name,
                "rls_enabled": row.rls_enabled,
                "force_rls": row.force_rls,
                "policy_count": row.policy_count,
            }
            for row in results
        ],
    }