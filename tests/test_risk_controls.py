from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, RiskControlEvent
from app.services.risk_controls import EmergencyStopService
from app.services.tenancy import TenantScope


def test_emergency_stop_is_durable_and_audited() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = EmergencyStopService()
    scope = TenantScope(tenant_id="local")

    with Session(engine) as db:
        enabled = service.set_state(
            db,
            scope,
            enabled=True,
            reason="Broker reconciliation mismatch",
            changed_by="risk-operator",
        )
        assert enabled["enabled"] is True
        assert service.entry_block_reason(db, "BUY", scope) is not None
        assert service.entry_block_reason(db, "SELL", scope) is None

    with Session(engine) as db:
        assert service.get_state(db, scope)["enabled"] is True
        disabled = service.set_state(
            db,
            scope,
            enabled=False,
            reason="Reconciliation completed and independently verified",
            changed_by="risk-operator",
        )
        assert disabled["enabled"] is False
        events = db.query(RiskControlEvent).order_by(RiskControlEvent.id).all()
        assert [(event.previous_enabled, event.enabled) for event in events] == [(False, True), (True, False)]
