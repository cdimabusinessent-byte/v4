from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, RiskControlEvent
from app.services.risk_controls import EmergencyStopService


def test_emergency_stop_is_durable_and_audited() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = EmergencyStopService()

    with Session(engine) as db:
        enabled = service.set_state(
            db,
            enabled=True,
            reason="Broker reconciliation mismatch",
            changed_by="risk-operator",
        )
        assert enabled["enabled"] is True
        assert service.entry_block_reason(db, "BUY") is not None
        assert service.entry_block_reason(db, "SELL") is None

    with Session(engine) as db:
        assert service.get_state(db)["enabled"] is True
        disabled = service.set_state(
            db,
            enabled=False,
            reason="Reconciliation completed and independently verified",
            changed_by="risk-operator",
        )
        assert disabled["enabled"] is False
        events = db.query(RiskControlEvent).order_by(RiskControlEvent.id).all()
        assert [(event.previous_enabled, event.enabled) for event in events] == [(False, True), (True, False)]
