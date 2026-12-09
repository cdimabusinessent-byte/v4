from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, ResearchExperiment
from app.services.research_validation import ResearchValidationService
from app.services.strategy_engine import StrategyEngine
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle
from app.services.tenancy import TenantScope
from app.config import Settings


def test_research_artifact_ingestion_creates_scorecard_and_is_immutable() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    governance = StrategyGovernanceService()
    service = ResearchValidationService(governance)
    result = {
        "market_data_symbol": "EURUSD",
        "interval": "1h",
        "candles": 500,
        "completed_trades": 4,
        "oos_trade_returns": [0.01, -0.003, 0.008, 0.004],
        "oos_equity_curve": [{"timestamp": 1, "equity": 1000}, {"timestamp": 2, "equity": 1019}],
        "bootstrap": {"samples": 500},
        "parameter_sensitivity": [],
        "trust_assessment": {"parameter_set_trusted": True},
    }
    scope = TenantScope(tenant_id="local")
    with Session(engine) as db:
        governance.ensure_registry(db, StrategyEngine(Settings()).strategy_catalog())
        ingested = service.ingest(
            db,
            scope,
            strategy_id="trend-following",
            stage=StrategyLifecycle.BACKTESTING,
            backtest_result=result,
        )
        assert ingested["scorecard"]["sample_size"] == 4
        assert db.query(ResearchExperiment).count() == 1
        try:
            service.ingest(
                db,
                scope,
                strategy_id="trend-following",
                stage=StrategyLifecycle.BACKTESTING,
                backtest_result=result,
            )
        except ValueError as exc:
            assert "already been ingested" in str(exc)
        else:
            raise AssertionError("Duplicate immutable artifact was accepted")
