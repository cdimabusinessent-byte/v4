"""Canonical list of tenant-scoped tables protected by PostgreSQL RLS.

Keep this manifest in sync with the migrations that enable row-level security:

* ``20261202_000017_saas_tenancy`` - ``PRIVATE_TABLES``
* ``20261202_000020_tenant_evidence_and_keys`` - evidence tables
* ``20261202_000022_execution_cost_tenant`` - execution-cost tables
* ``20261213_000027_saas_plans`` - subscriptions
* ``20261213_000028_usage_counters`` - usage counters
* ``20261213_000029_billing_gateways`` - billing webhook inbox and invoices
* ``20261213_000030_tenant_invites`` - team invites
* ``20261213_000031_api_keys_notifications`` - personal API keys and notices
* ``20261215_000034_strategy_configs`` - per-tenant strategy configs
* ``20261215_000035_paper_ledger`` - paper accounts and ledger entries
* ``20261215_000036_one_active_user_paper`` - one active user paper config per tenant
* ``20261215_000037_tenant_strategy_scorecards`` - per-tenant scorecards
* ``20261226_000050_ai_companion`` - AI companion conversations and usage
* ``20261226_000052_ai_companion_idempotency`` - AI companion request keys
* ``20261227_000054_market_intelligence_core`` - intelligence user preferences
* ``20261229_000063_ai_course_progress`` - AI course progress
* ``20261229_000064_credit_buckets`` - credit buckets, transactions, packs
* ``20261230_000067_referral_rls`` - referral codes and attributions
* ``20261230_000068_billing_webhook_rls`` - billing lookup and unmatched inbox policies
* ``20261230_000069_alerts_center`` - notification preferences
* ``20261230_000072_alert_builder`` - alert rules
* ``20261230_000070_referral_rewards`` - referral renewal rewards
* ``20261230_000076_paper_share_links`` - revocable paper track-record links
* ``20261230_000077_risk_history`` - daily risk history snapshots
* ``20261230_000078_goal_tracker`` - informational tenant goals
* ``20261230_000079_external_signal_tickets`` - external signal tickets

``macro_snapshots`` (migration ``20261217_000039_macro_snapshots``) is a global
public-data table and is intentionally outside tenant RLS. The intelligence
source registry, source health and future public intelligence tables follow
the same rule.

Every table in this tuple must have ``ENABLE ROW LEVEL SECURITY``, ``FORCE ROW
LEVEL SECURITY``, and at least one tenant policy. Most tables use a ``tenant_id``
column. ``referral_attributions`` is a two-tenant link table, so its policy uses
``referrer_tenant_id`` and ``referred_tenant_id``. Tables that
are intentionally outside tenant RLS (the tenant registry itself, auth
lookups, global strategy catalogs, and rate-limit counters) are not listed.

The startup guard, diagnostics endpoint, and PostgreSQL tests all read this
single list so the checked schema cannot drift from the deployed policy set.
"""

from __future__ import annotations

RLS_TENANT_TABLES: tuple[str, ...] = (
    "account_risk_ledger",
    "alert_rules",
    "ai_conversations",
    "ai_course_progress",
    "ai_idempotency_keys",
    "ai_learning_progress",
    "ai_messages",
    "ai_quiz_results",
    "ai_usage_records",
    "ai_user_preferences",
    "ai_credentials",
    "billing_webhook_events",
    "credit_buckets",
    "credit_packs",
    "credit_transactions",
    "alert_deliveries",
    "broker_fill_journal",
    "broker_position_journal",
    "deployment_evidence",
    "execution_cost_observations",
    "execution_cost_profiles",
    "execution_requests",
    "intelligence_user_preferences",
    "invoices",
    "leaderboard_entries",
    "mt5_execution_jobs",
    "mt5_profile_risk_overrides",
    "mt5_profiles",
    "mt5_worker_leases",
    "operational_events",
    "paper_accounts",
    "paper_ledger_entries",
    "paper_share_links",
    "personal_api_keys",
    "position_management_state",
    "risk_history_snapshots",
    "tenant_goals",
    "external_signal_tickets",
    "push_notification_deliveries",
    "push_notifications",
    "push_subscriptions",
    "referral_attributions",
    "referral_codes",
    "referral_rewards",
    "notification_preferences",
    "research_experiments",
    "restore_drill_records",
    "risk_control_events",
    "risk_control_state",
    "risk_decisions",
    "secret_rotation_records",
    "strategy_assistant_conversations",
    "strategy_assistant_messages",
    "strategy_configs",
    "tenant_strategy_scorecards",
    "strategy_trade_attribution",
    "subscriptions",
    "tenant_audit_events",
    "tenant_commands",
    "tenant_entitlements",
    "tenant_notifications",
    "tenant_invites",
    "tenant_privacy_requests",
    "tenant_risk_defaults",
    "tenant_runtime_state",
    "trades",
    "usage_counters",
)

__all__ = ["RLS_TENANT_TABLES"]
