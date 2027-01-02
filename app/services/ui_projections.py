from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models import (
    AccountRiskLedger,
    DeploymentEvidence,
    Mt5ExecutionJob,
    Mt5Profile,
    Mt5WorkerLease,
    PositionManagementState,
    ResearchExperiment,
    RestoreDrillRecord,
    RiskDecisionRecord,
    SecretRotationRecord,
    Trade,
)
from app.services.execution_costs import ExecutionCostService
from app.services.intelligence.candle_cache import candle_cache_status
from app.services.mt5 import mt5_session_state
from app.services.tenancy import PlatformScope, TenantScope

EvidenceStatus = Literal["HEALTHY", "DEGRADED", "CRITICAL", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE"]


class ProjectionBase(BaseModel):
    as_of: datetime = Field(default_factory=lambda: datetime.now(UTC))
    freshness_seconds: int = 0
    status: EvidenceStatus = "HEALTHY"


class SystemHealthSummary(ProjectionBase):
    environment: str
    execution_mode: str
    live_armed: bool
    can_place_live_orders: bool
    auto_trading: bool
    emergency_halt: bool
    market_data_provider: str
    execution_provider: str
    database_dialect: str
    database_ready: bool
    reconciliation_status: str
    last_cycle: str | None = None
    last_error: str | None = None
    critical_messages: list[str] = Field(default_factory=list)
    mt5_session: dict[str, Any] = Field(default_factory=dict)
    candle_cache: dict[str, Any] = Field(default_factory=dict)


class PortfolioRiskSummary(ProjectionBase):
    daily_loss_limit_pct: float
    daily_kill_pct: float
    weekly_loss_limit_pct: float
    drawdown_limit_pct: float
    consecutive_loss_limit: int
    correlation_cap: float
    var_limit_pct: float
    es_limit_pct: float
    marginal_var_limit_pct: float
    open_managed_positions: int
    recent_rejections: int
    gross_open_notional: float
    largest_exposure_symbol: str | None = None
    largest_exposure_notional: float | None = None
    correlation_evidence: EvidenceStatus = "INSUFFICIENT_EVIDENCE"
    var_evidence: EvidenceStatus = "INSUFFICIENT_EVIDENCE"


class PositionBlotterRow(BaseModel):
    state_id: int
    entry_trade_id: int
    broker_position_id: str
    execution_symbol: str
    stage: str
    entry_price: float
    current_stop: float
    take_profit: float | None
    initial_quantity: float
    remaining_quantity: float
    highest_price: float
    risk_per_unit: float
    version: int
    opened_at: str
    updated_at: str


class ExecutionTimelineEvent(BaseModel):
    trade_id: int
    created_at: str
    symbol: str
    broker_position_id: str | None
    side: str
    status: str
    quantity: float
    intended_price: float | None
    fill_price: float | None
    slippage_pct: float | None
    fee_amount: float | None
    realized_pnl: float | None
    reconciliation_status: str | None
    is_dry_run: bool


class ResearchExperimentSummary(BaseModel):
    experiment_id: int
    strategy_id: str
    evaluation_stage: str
    dataset_fingerprint: str
    artifact_hash: str
    scorecard_id: int | None
    created_at: str


class OperationsSummary(ProjectionBase):
    open_incidents: int
    critical_incidents: int
    failed_alerts: int
    deployment_stage: str | None
    deployment_status: str | None
    empirical_cost_profiles: int


class CommandCenterSummary(BaseModel):
    system: SystemHealthSummary
    risk: PortfolioRiskSummary
    operations: OperationsSummary
    attention_items: list[dict[str, str]]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _freshness(value: datetime | None) -> int:
    if value is None:
        return 0
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return max(0, int((datetime.now(UTC) - aware).total_seconds()))


def _seconds_until(value: datetime | None, now: datetime) -> int:
    if value is None:
        return 0
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return max(0, int((aware - now).total_seconds()))


class UiProjectionService:
    """Builds JSON-safe, typed UI contracts without leaking ORM rows to templates."""

    NAVIGATION = (
        ("command-center", "Command Center", "/"),
        ("market-intelligence", "Market Intelligence", "/ui/market-intelligence"),
        ("signal-dashboard", "Signal Dashboard", "/ui/signal-dashboard"),
        ("companion", "Beacon AI", "/ui/companion"),
        ("strategies", "Strategies", "/ui/strategies"),
        ("trading-settings", "Trade management", "/ui/trading-settings"),
        ("paper-ledger", "Paper Ledger", "/ui/paper-ledger"),
        ("alerts", "Alerts", "/ui/alerts"),
        ("portfolio-risk", "Portfolio & Risk", "/ui/portfolio-risk"),
        ("positions-execution", "Positions & Execution", "/ui/positions-execution"),
        ("research-lab", "Research Lab", "/ui/research-lab"),
        ("operations", "Operations", "/ui/operations"),
        ("administration", "Administration", "/ui/administration"),
        ("billing", "Plan & usage", "/ui/billing"),
        ("members", "Members & seats", "/ui/members"),
    )

    NAVIGATION_GROUPS = (
        (
            "Monitor",
            ("command-center", "market-intelligence", "signal-dashboard", "companion", "strategies", "trading-settings", "paper-ledger"),
        ),
        (
            "Operate",
            (
                "portfolio-risk",
                "positions-execution",
                "research-lab",
                "operations",
                "administration",
            ),
        ),
        ("Workspace", ("alerts", "billing", "members")),
    )

    TIMEFRAME_HIERARCHY = (
        {"timeframe": "1D", "role": "Overall market direction", "layer": "BIAS"},
        {"timeframe": "4H", "role": "Market structure and trend", "layer": "STRUCTURE"},
        {"timeframe": "1H", "role": "Trading opportunity identification", "layer": "OPPORTUNITY"},
        {"timeframe": "15M", "role": "Setup confirmation", "layer": "CONFIRMATION"},
        {"timeframe": "5M", "role": "Entry execution", "layer": "EXECUTION"},
        {"timeframe": "1M", "role": "Optional execution refinement", "layer": "REFINEMENT"},
    )

    @staticmethod
    def _account_metrics(db: Session, tenant_id: str) -> dict[str, Any]:
        """Latest durable equity anchor for the tenant. Missing data stays None."""
        row = db.scalar(
            select(AccountRiskLedger)
            .where(AccountRiskLedger.tenant_id == tenant_id)
            .order_by(desc(AccountRiskLedger.updated_at))
            .limit(1)
        )
        if row is None:
            return {"equity": None, "day_start_equity": None, "day_pnl": None, "day_pnl_pct": None}
        day_pnl = float(row.current_equity) - float(row.day_start_equity)
        day_pnl_pct = (day_pnl / float(row.day_start_equity) * 100.0) if row.day_start_equity else None
        return {
            "equity": float(row.current_equity),
            "day_start_equity": float(row.day_start_equity),
            "day_pnl": day_pnl,
            "day_pnl_pct": round(day_pnl_pct, 2) if day_pnl_pct is not None else None,
        }

    def build(self, db: Session, app_state: Any, scope: TenantScope | PlatformScope) -> dict[str, Any]:
        """Build tenant-scoped projection. Platform evidence is excluded."""
        tenant_id = scope.tenant_id
        settings = app_state.settings
        bot_state = app_state.bot_state
        emergency = app_state.emergency_stop.get_state(db, scope)
        database = app_state.operations.database_readiness(
            db, production=str(settings.environment).lower() == "production"
        )
        incidents = app_state.operations.list_events(db, scope, limit=100)
        alerts = app_state.operations.list_alerts(db, scope, limit=100)
        # Tenants see the shared strategy mandate without platform scorecards.
        # Platform projection (build_platform) returns the measured evidence.
        strategies = app_state.strategy_governance.list_tenant_strategies(db, tenant_id)
        positions = self._positions(db, tenant_id)
        risk_decisions = self._risk_decisions(db, tenant_id)
        executions = self._executions(db, tenant_id)
        experiments = self._experiments(db, tenant_id)
        # Deployment evidence: only tenant's own evidence (platform tenant sees platform evidence via build_platform)
        deployment = db.scalar(select(DeploymentEvidence).where(DeploymentEvidence.tenant_id == tenant_id).order_by(desc(DeploymentEvidence.created_at)).limit(1))
        cost_profiles = [ExecutionCostService.to_dict(row) for row in ExecutionCostService.list_profiles(db, scope)]

        reconciliation_error = bot_state.get("reconciliation_last_error")
        reconciliation_status = "FAILED" if reconciliation_error else "READY" if bot_state.get("reconciliation_last_run") else "NOT_RUN"
        critical_messages: list[str] = []
        if settings.can_place_live_orders:
            critical_messages.append("Live order placement is armed.")
        if emergency["enabled"]:
            critical_messages.append(f"Emergency entry halt: {emergency.get('reason')}")
        if not database["ready"]:
            critical_messages.append("Database is not ready for this environment.")
        if reconciliation_error:
            critical_messages.append(f"Reconciliation failed: {reconciliation_error}")
        if bot_state.get("last_error"):
            critical_messages.append(str(bot_state["last_error"]))
        system_status: EvidenceStatus = "CRITICAL" if settings.can_place_live_orders or reconciliation_error else "DEGRADED" if critical_messages else "HEALTHY"

        system = SystemHealthSummary(
            status=system_status,
            freshness_seconds=_freshness(self._parse_datetime(bot_state.get("last_run"))),
            environment=str(settings.environment).upper(),
            execution_mode=str(bot_state.get("mode") or "UNKNOWN"),
            live_armed=bool(settings.live_trading_armed),
            can_place_live_orders=bool(settings.can_place_live_orders),
            auto_trading=bool(bot_state.get("auto_trading_enabled")),
            emergency_halt=bool(emergency["enabled"]),
            market_data_provider=settings.effective_market_data_provider,
            execution_provider=settings.effective_execution_provider,
            database_dialect=str(database["dialect"]),
            database_ready=bool(database["ready"]),
            reconciliation_status=reconciliation_status,
            last_cycle=bot_state.get("last_run"),
            last_error=bot_state.get("last_error"),
            critical_messages=critical_messages,
            mt5_session=mt5_session_state(),
            candle_cache=candle_cache_status(
                db,
                max_age_seconds=int(
                    getattr(settings, "intelligence_candle_cache_max_age_seconds", 900) or 900
                ),
            ),
        )
        recent_rejections = sum(1 for item in risk_decisions if not item["approved"])
        risk = PortfolioRiskSummary(
            status="DEGRADED" if recent_rejections else "HEALTHY",
            daily_loss_limit_pct=float(settings.risk_daily_loss_limit_pct),
            daily_kill_pct=float(settings.risk_daily_loss_kill_switch_pct),
            weekly_loss_limit_pct=float(settings.risk_weekly_loss_limit_pct),
            drawdown_limit_pct=float(settings.risk_total_drawdown_limit_pct),
            consecutive_loss_limit=int(settings.risk_max_consecutive_losses),
            correlation_cap=float(settings.risk_correlation_cap),
            var_limit_pct=float(settings.risk_portfolio_var_limit_pct),
            es_limit_pct=float(settings.risk_portfolio_es_limit_pct),
            marginal_var_limit_pct=float(settings.risk_max_marginal_var_increase_pct),
            open_managed_positions=sum(1 for item in positions if item["stage"] != "CLOSED"),
            recent_rejections=recent_rejections,
            gross_open_notional=sum(abs(item["remaining_quantity"] * item["entry_price"]) for item in positions if item["stage"] != "CLOSED"),
            largest_exposure_symbol=self._largest_exposure(positions)[0],
            largest_exposure_notional=self._largest_exposure(positions)[1],
        )
        open_incidents = [item for item in incidents if item["status"] == "OPEN"]
        operations = OperationsSummary(
            status="CRITICAL" if any(item["severity"] == "CRITICAL" for item in open_incidents) else "DEGRADED" if open_incidents else "HEALTHY",
            open_incidents=len(open_incidents),
            critical_incidents=sum(1 for item in open_incidents if item["severity"] == "CRITICAL"),
            failed_alerts=sum(1 for item in alerts if item["status"] == "FAILED"),
            deployment_stage=deployment.stage if deployment else None,
            deployment_status=deployment.status if deployment else None,
            empirical_cost_profiles=len(cost_profiles),
        )
        attention: list[dict[str, str]] = []
        attention.extend({"severity": "CRITICAL", "message": item} for item in critical_messages)
        attention.extend(
            {"severity": item["severity"], "message": item["message"]}
            for item in open_incidents[:5]
        )
        if not attention:
            attention.append({"severity": "INFO", "message": "No active institutional control exceptions."})

        command = CommandCenterSummary(system=system, risk=risk, operations=operations, attention_items=attention)
        return {
            "schema_version": "1.0",
            "navigation": [
                {"id": item[0], "label": item[1], "href": item[2]} for item in self.NAVIGATION
            ],
            "navigation_groups": self._navigation_groups(),
            "command_center": command.model_dump(mode="json"),
            "system_health": system.model_dump(mode="json"),
            "portfolio_risk": risk.model_dump(mode="json"),
            "operations_summary": operations.model_dump(mode="json"),
            "strategies": strategies,
            "positions": positions,
            "portfolio_exposures": self._exposures(positions),
            "risk_decisions": risk_decisions,
            "executions": executions,
            "experiments": experiments,
            "incidents": incidents,
            "alerts": alerts,
            # Platform-wide evidence excluded for tenant scope
            "deployment_evidence": self._deployment_evidence(db, tenant_id) if tenant_id != "platform" else [],
            "restore_drills": self._restore_drills(db, tenant_id) if tenant_id != "platform" else [],
            "secret_rotations": self._secret_rotations(db, tenant_id) if tenant_id != "platform" else [],
            "live_workers": self._live_workers(db, tenant_id),
            "execution_cost_profiles": cost_profiles,
            "timeframe_hierarchy": list(self.TIMEFRAME_HIERARCHY),
            "account_metrics": self._account_metrics(db, tenant_id),
        }

    def build_platform(self, db: Session, app_state: Any, platform_scope: PlatformScope) -> dict[str, Any]:
        """Build platform-scoped projection with platform-wide evidence."""
        tenant_id = platform_scope.tenant_id  # "platform"
        settings = app_state.settings
        bot_state = app_state.bot_state
        emergency = app_state.emergency_stop.get_state(db, platform_scope)
        database = app_state.operations.database_readiness(
            db, production=str(settings.environment).lower() == "production"
        )
        incidents = app_state.operations.list_events(db, platform_scope, limit=100)
        alerts = app_state.operations.list_alerts(db, platform_scope, limit=100)
        strategies = app_state.strategy_governance.list_strategies(db)
        positions = self._positions(db, tenant_id)
        risk_decisions = self._risk_decisions(db, tenant_id)
        executions = self._executions(db, tenant_id)
        experiments = self._experiments(db, tenant_id)
        deployment = db.scalar(select(DeploymentEvidence).where(DeploymentEvidence.tenant_id == tenant_id).order_by(desc(DeploymentEvidence.created_at)).limit(1))
        cost_profiles = ExecutionCostService.platform_aggregates(db)

        reconciliation_error = bot_state.get("reconciliation_last_error")
        reconciliation_status = "FAILED" if reconciliation_error else "READY" if bot_state.get("reconciliation_last_run") else "NOT_RUN"
        critical_messages: list[str] = []
        if settings.can_place_live_orders:
            critical_messages.append("Live order placement is armed.")
        if emergency["enabled"]:
            critical_messages.append(f"Emergency entry halt: {emergency.get('reason')}")
        if not database["ready"]:
            critical_messages.append("Database is not ready for this environment.")
        if reconciliation_error:
            critical_messages.append(f"Reconciliation failed: {reconciliation_error}")
        if bot_state.get("last_error"):
            critical_messages.append(str(bot_state["last_error"]))
        system_status: EvidenceStatus = "CRITICAL" if settings.can_place_live_orders or reconciliation_error else "DEGRADED" if critical_messages else "HEALTHY"

        system = SystemHealthSummary(
            status=system_status,
            freshness_seconds=_freshness(self._parse_datetime(bot_state.get("last_run"))),
            environment=str(settings.environment).upper(),
            execution_mode=str(bot_state.get("mode") or "UNKNOWN"),
            live_armed=bool(settings.live_trading_armed),
            can_place_live_orders=bool(settings.can_place_live_orders),
            auto_trading=bool(bot_state.get("auto_trading_enabled")),
            emergency_halt=bool(emergency["enabled"]),
            market_data_provider=settings.effective_market_data_provider,
            execution_provider=settings.effective_execution_provider,
            database_dialect=str(database["dialect"]),
            database_ready=bool(database["ready"]),
            reconciliation_status=reconciliation_status,
            last_cycle=bot_state.get("last_run"),
            last_error=bot_state.get("last_error"),
            critical_messages=critical_messages,
            mt5_session=mt5_session_state(),
            candle_cache=candle_cache_status(
                db,
                max_age_seconds=int(
                    getattr(settings, "intelligence_candle_cache_max_age_seconds", 900) or 900
                ),
            ),
        )
        recent_rejections = sum(1 for item in risk_decisions if not item["approved"])
        risk = PortfolioRiskSummary(
            status="DEGRADED" if recent_rejections else "HEALTHY",
            daily_loss_limit_pct=float(settings.risk_daily_loss_limit_pct),
            daily_kill_pct=float(settings.risk_daily_loss_kill_switch_pct),
            weekly_loss_limit_pct=float(settings.risk_weekly_loss_limit_pct),
            drawdown_limit_pct=float(settings.risk_total_drawdown_limit_pct),
            consecutive_loss_limit=int(settings.risk_max_consecutive_losses),
            correlation_cap=float(settings.risk_correlation_cap),
            var_limit_pct=float(settings.risk_portfolio_var_limit_pct),
            es_limit_pct=float(settings.risk_portfolio_es_limit_pct),
            marginal_var_limit_pct=float(settings.risk_max_marginal_var_increase_pct),
            open_managed_positions=sum(1 for item in positions if item["stage"] != "CLOSED"),
            recent_rejections=recent_rejections,
            gross_open_notional=sum(abs(item["remaining_quantity"] * item["entry_price"]) for item in positions if item["stage"] != "CLOSED"),
            largest_exposure_symbol=self._largest_exposure(positions)[0],
            largest_exposure_notional=self._largest_exposure(positions)[1],
        )
        open_incidents = [item for item in incidents if item["status"] == "OPEN"]
        operations = OperationsSummary(
            status="CRITICAL" if any(item["severity"] == "CRITICAL" for item in open_incidents) else "DEGRADED" if open_incidents else "HEALTHY",
            open_incidents=len(open_incidents),
            critical_incidents=sum(1 for item in open_incidents if item["severity"] == "CRITICAL"),
            failed_alerts=sum(1 for item in alerts if item["status"] == "FAILED"),
            deployment_stage=deployment.stage if deployment else None,
            deployment_status=deployment.status if deployment else None,
            empirical_cost_profiles=len(cost_profiles),
        )
        attention: list[dict[str, str]] = []
        attention.extend({"severity": "CRITICAL", "message": item} for item in critical_messages)
        attention.extend(
            {"severity": item["severity"], "message": item["message"]}
            for item in open_incidents[:5]
        )
        if not attention:
            attention.append({"severity": "INFO", "message": "No active institutional control exceptions."})

        command = CommandCenterSummary(system=system, risk=risk, operations=operations, attention_items=attention)
        return {
            "schema_version": "1.0",
            "navigation": [
                {"id": item[0], "label": item[1], "href": item[2]} for item in self.NAVIGATION
            ],
            "navigation_groups": self._navigation_groups(),
            "command_center": command.model_dump(mode="json"),
            "system_health": system.model_dump(mode="json"),
            "portfolio_risk": risk.model_dump(mode="json"),
            "operations_summary": operations.model_dump(mode="json"),
            "strategies": strategies,
            "positions": positions,
            "portfolio_exposures": self._exposures(positions),
            "risk_decisions": risk_decisions,
            "executions": executions,
            "experiments": experiments,
            "incidents": incidents,
            "alerts": alerts,
            "deployment_evidence": self._deployment_evidence(db, tenant_id),
            "restore_drills": self._restore_drills(db, tenant_id),
            "secret_rotations": self._secret_rotations(db, tenant_id),
            "live_workers": self._live_workers(db, None),
            "execution_cost_profiles": cost_profiles,
            "timeframe_hierarchy": list(self.TIMEFRAME_HIERARCHY),
            "account_metrics": self._account_metrics(db, tenant_id),
        }

    @staticmethod
    def _navigation_groups() -> list[dict[str, Any]]:
        lookup = {
            item[0]: {"id": item[0], "label": item[1], "href": item[2]}
            for item in UiProjectionService.NAVIGATION
        }
        groups: list[dict[str, Any]] = []
        for label, ids in UiProjectionService.NAVIGATION_GROUPS:
            entries = [lookup[item_id] for item_id in ids if item_id in lookup]
            if entries:
                groups.append({"label": label, "entries": entries})
        return groups

    @staticmethod
    def _positions(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(PositionManagementState).where(PositionManagementState.tenant_id == tenant_id).order_by(desc(PositionManagementState.updated_at)).limit(200)).all()
        trade_ids = [row.entry_trade_id for row in rows]
        trades = {row.id: row for row in db.scalars(select(Trade).where(Trade.tenant_id == tenant_id, Trade.id.in_(trade_ids))).all()} if trade_ids else {}
        return [
            PositionBlotterRow(
                state_id=row.id,
                entry_trade_id=row.entry_trade_id,
                broker_position_id=(trades[row.entry_trade_id].broker_position_id if row.entry_trade_id in trades and trades[row.entry_trade_id].broker_position_id else f"DRY-RUN-TRADE-{row.entry_trade_id}"),
                execution_symbol=row.execution_symbol,
                stage=row.stage,
                entry_price=row.entry_price,
                current_stop=row.current_stop,
                take_profit=row.take_profit,
                initial_quantity=row.initial_quantity,
                remaining_quantity=row.remaining_quantity,
                highest_price=row.highest_price,
                risk_per_unit=max(0.0, row.entry_price - row.current_stop),
                version=row.version,
                opened_at=_iso(row.opened_at) or "",
                updated_at=_iso(row.updated_at) or "",
            ).model_dump(mode="json")
            for row in rows
        ]

    @staticmethod
    def _exposures(positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        totals: dict[str, float] = {}
        for item in positions:
            if item["stage"] == "CLOSED":
                continue
            totals[item["execution_symbol"]] = totals.get(item["execution_symbol"], 0.0) + abs(item["remaining_quantity"] * item["entry_price"])
        return [{"symbol": symbol, "gross_notional": value, "status": "MEASURED"} for symbol, value in sorted(totals.items(), key=lambda pair: pair[1], reverse=True)]

    @staticmethod
    def _largest_exposure(positions: list[dict[str, Any]]) -> tuple[str | None, float | None]:
        exposures = UiProjectionService._exposures(positions)
        return (exposures[0]["symbol"], exposures[0]["gross_notional"]) if exposures else (None, None)

    @staticmethod
    def _risk_decisions(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(RiskDecisionRecord).where(RiskDecisionRecord.tenant_id == tenant_id).order_by(desc(RiskDecisionRecord.created_at)).limit(200)).all()
        return [
            {
                "id": row.id,
                "account_scope": row.account_scope,
                "execution_symbol": row.execution_symbol,
                "action": row.action,
                "approved": row.approved,
                "reason": row.reason,
                "rules": json.loads(row.rules_json or "[]"),
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]

    @staticmethod
    def _executions(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(Trade).where(Trade.tenant_id == tenant_id).order_by(desc(Trade.created_at)).limit(200)).all()
        return [
            ExecutionTimelineEvent(
                trade_id=row.id,
                created_at=_iso(row.created_at) or "",
                symbol=str(row.execution_symbol or row.symbol),
                broker_position_id=row.broker_position_id,
                side=row.side,
                status=row.status,
                quantity=row.quantity,
                intended_price=row.intended_price,
                fill_price=row.fill_price,
                slippage_pct=row.slippage_pct,
                fee_amount=row.fee_amount,
                realized_pnl=row.realized_pnl,
                reconciliation_status=row.reconciliation_status,
                is_dry_run=row.is_dry_run,
            ).model_dump(mode="json")
            for row in rows
        ]

    @staticmethod
    def _experiments(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(ResearchExperiment).where(ResearchExperiment.tenant_id == tenant_id).order_by(desc(ResearchExperiment.created_at)).limit(200)).all()
        return [
            ResearchExperimentSummary(
                experiment_id=row.id,
                strategy_id=row.strategy_id,
                evaluation_stage=row.evaluation_stage,
                dataset_fingerprint=row.dataset_fingerprint,
                artifact_hash=row.artifact_hash,
                scorecard_id=row.scorecard_id,
                created_at=_iso(row.created_at) or "",
            ).model_dump(mode="json")
            for row in rows
        ]

    @staticmethod
    def _deployment_evidence(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(DeploymentEvidence).where(DeploymentEvidence.tenant_id == tenant_id).order_by(desc(DeploymentEvidence.created_at)).limit(100)).all()
        return [
            {
                "id": row.id,
                "stage": row.stage,
                "status": row.status,
                "evidence_hash": row.evidence_hash,
                "details": json.loads(row.details_json or "{}"),
                "actor": row.actor,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]

    @staticmethod
    def _live_workers(db: Session, tenant_id: str | None) -> list[dict[str, Any]]:
        """Group the live worker leases by worker_id. Read-only: no new tables."""
        now = datetime.now(UTC)
        lease_filters = [Mt5WorkerLease.expires_at > now]
        if tenant_id is not None:
            lease_filters.append(Mt5WorkerLease.tenant_id == tenant_id)
        rows = db.execute(
            select(Mt5WorkerLease, Mt5Profile.label)
            .join(Mt5Profile, Mt5Profile.id == Mt5WorkerLease.profile_id)
            .where(*lease_filters)
            .order_by(Mt5WorkerLease.worker_id, Mt5WorkerLease.profile_id)
        ).all()
        claimed: dict[str, int] = {}
        worker_ids = sorted({lease.worker_id for lease, _ in rows})
        if worker_ids:
            claim_filters = [Mt5ExecutionJob.claimed_by_worker_id.in_(worker_ids)]
            if tenant_id is not None:
                claim_filters.append(Mt5ExecutionJob.tenant_id == tenant_id)
            for worker_id, count in db.execute(
                select(Mt5ExecutionJob.claimed_by_worker_id, func.count())
                .where(*claim_filters)
                .group_by(Mt5ExecutionJob.claimed_by_worker_id)
            ).all():
                claimed[str(worker_id)] = int(count)
        return [
            {
                "worker_id": lease.worker_id,
                "tenant_id": lease.tenant_id,
                "profile_id": lease.profile_id,
                "profile_label": label,
                "fencing_token": lease.fencing_token,
                "acquired_at": _iso(lease.acquired_at),
                "heartbeat_at": _iso(lease.heartbeat_at),
                "expires_at": _iso(lease.expires_at),
                "heartbeat_age_seconds": _freshness(lease.heartbeat_at),
                "expires_in_seconds": _seconds_until(lease.expires_at, now),
                "claimed_jobs": claimed.get(lease.worker_id, 0),
            }
            for lease, label in rows
        ]

    @staticmethod
    def _restore_drills(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(RestoreDrillRecord).where(RestoreDrillRecord.tenant_id == tenant_id).order_by(desc(RestoreDrillRecord.created_at)).limit(100)).all()
        return [
            {
                "id": row.id,
                "status": row.status,
                "source_fingerprint": row.source_fingerprint,
                "backup_fingerprint": row.backup_fingerprint,
                "source_tables": row.source_tables,
                "restored_tables": row.restored_tables,
                "details": json.loads(row.details_json or "{}"),
                "actor": row.actor,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]

    @staticmethod
    def _secret_rotations(db: Session, tenant_id: str) -> list[dict[str, Any]]:
        rows = db.scalars(select(SecretRotationRecord).where(SecretRotationRecord.tenant_id == tenant_id).order_by(desc(SecretRotationRecord.rotated_at)).limit(100)).all()
        return [
            {
                "id": row.id,
                "secret_name": row.secret_name,
                "previous_fingerprint": row.previous_fingerprint,
                "new_fingerprint": row.new_fingerprint,
                "evidence_reference": row.evidence_reference,
                "actor": row.actor,
                "rotated_at": _iso(row.rotated_at),
            }
            for row in rows
        ]

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value
        if not value:
            return None
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None