from typing import Any

from sqlalchemy.orm import Session

from app.models import PositionManagementState, ResearchExperiment, RiskDecisionRecord
from app.services.execution_costs import ExecutionCostService
from app.services.tenancy import PlatformScope, TenantScope
from app.services.ui_projections import UiProjectionService


class DashboardService:
    """Read-only institutional dashboard projection, separate from HTTP orchestration."""

    @staticmethod
    def institutional_context(
        db: Session,
        app_state: Any,
        scope: TenantScope | PlatformScope,
    ) -> dict[str, Any]:
        tenant_id = scope.tenant_id
        return {
            "strategy_governance_items": app_state.strategy_governance.list_strategies(db),
            "emergency_stop_state": app_state.emergency_stop.get_state(db, scope),
            "operational_events": app_state.operations.list_events(db, limit=10, tenant_id=tenant_id),
            "alert_deliveries": app_state.operations.list_alerts(db, limit=10, tenant_id=tenant_id),
            "database_readiness": app_state.operations.database_readiness(
                db, production=str(app_state.settings.environment).lower() == "production"
            ),
            "execution_cost_profiles": [
                ExecutionCostService.to_dict(item) for item in ExecutionCostService.list_profiles(db)
            ],
            "research_experiment_count": db.query(ResearchExperiment)
            .filter(ResearchExperiment.tenant_id == tenant_id)
            .count(),
            "recent_risk_decisions": db.query(RiskDecisionRecord)
            .filter(RiskDecisionRecord.tenant_id == tenant_id)
            .order_by(RiskDecisionRecord.created_at.desc())
            .limit(10)
            .all(),
            "managed_positions": db.query(PositionManagementState)
            .filter(PositionManagementState.tenant_id == tenant_id)
            .order_by(PositionManagementState.updated_at.desc())
            .limit(20)
            .all(),
        }

    @staticmethod
    def ui_context(db: Session, app_state: Any, tenant_id: str = "local") -> dict[str, Any]:
        return UiProjectionService().build(db, app_state, tenant_id=tenant_id)
