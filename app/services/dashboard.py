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
        projection = UiProjectionService()
        if isinstance(scope, PlatformScope):
            return projection.build_platform(db, app_state, scope)
        return projection.build(db, app_state, scope)

    @staticmethod
    def ui_context(db: Session, app_state: Any, tenant_id: str = "local") -> dict[str, Any]:
        # Backward compatibility for legacy dashboard
        from app.services.tenancy import TenantScope
        return UiProjectionService().build(db, app_state, TenantScope(tenant_id=tenant_id))
