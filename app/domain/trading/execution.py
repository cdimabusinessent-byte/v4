"""
Thin execution entry points for BUY/SELL operations.

The real buy and sell logic lives in one place only:
``TradingService._execute_buy`` and ``TradingService._execute_sell``.
This class only forwards calls to that code, so both paths are
the same. There is no fallback lookup. A missing method fails
at once.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Trade
from app.services.mt5_execution import Mt5ExecutionService

from .snapshots import MarketSnapshot


class ExecutionService:
    def __init__(
        self,
        settings: Settings,
        mt5_execution: Mt5ExecutionService,
        binance_client: Any,
        mt5_client: Any,
        strategy_engine: Any,
        ml_service: Any,
        strategy_attribution: Any,
        strategy_calibrator: Any,
        position_management: Any,
        central_risk: Any,
        emergency_stop: Any,
        trading_service: Any = None,  # For callback methods
    ):
        self.settings = settings
        self.mt5_execution = mt5_execution
        self.binance = binance_client
        self.mt5 = mt5_client
        self.strategy_engine = strategy_engine
        self.ml_service = ml_service
        self.strategy_attribution = strategy_attribution
        self.strategy_calibrator = strategy_calibrator
        self.position_management = position_management
        self.central_risk = central_risk
        self.emergency_stop = emergency_stop
        self._trading_service = trading_service

    def _get_trading_service(self) -> Any:
        if self._trading_service is None:
            raise RuntimeError("ExecutionService requires trading_service for callbacks")
        return self._trading_service


    # --- Core execution methods ---

    async def execute_buy(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        tenant_id: str | None = None,
        scope: Any = None,
    ) -> Trade:
        # One copy lives in TradingService._execute_buy. This method calls it.
        if scope is None and tenant_id:
            from app.services.tenancy import TenantScope

            scope = TenantScope(tenant_id=tenant_id)
        return await self._get_trading_service()._execute_buy(
            db, snapshot, request_id=request_id, scope=scope
        )


    async def execute_sell(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        tenant_id: str | None = None,
        scope: Any = None,
    ) -> Trade:
        # One copy lives in TradingService._execute_sell. This method calls it.
        if scope is None and tenant_id:
            from app.services.tenancy import TenantScope

            scope = TenantScope(tenant_id=tenant_id)
        return await self._get_trading_service()._execute_sell(
            db, snapshot, request_id=request_id, scope=scope
        )

    async def build_snapshot_for_symbol(self, db: Session, market_data_symbol: str) -> MarketSnapshot:
        return await self._get_trading_service()._build_snapshot(db, symbol_override=market_data_symbol)

    async def build_snapshot_with_runtime_settings(
        self, db: Session, runtime_settings: Settings, market_data_symbol: str | None = None
    ) -> MarketSnapshot:
        # This creates a temporary service with runtime settings
        # For now, delegate to the trading service's method
        return await self._get_trading_service().build_snapshot_with_runtime_settings(
            db, runtime_settings, market_data_symbol
        )

    async def build_snapshot(self, db: Session) -> MarketSnapshot:
        """Build a market snapshot using the current settings."""
        return await self.build_snapshot_with_runtime_settings(db, self.settings)

    async def run_auto_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self._get_trading_service().run_auto_cycle(db, request_id=request_id)

    async def run_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self._get_trading_service().run_cycle(db, request_id=request_id)
