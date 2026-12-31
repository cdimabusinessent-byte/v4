from __future__ import annotations

import inspect
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import require_platform_access
from app.schemas import ExecutionCostObservationRequest, PortfolioBacktestRequest
from app.services.credits import consume_credits, cost_for, require_credits
from app.services.entitlements import (
    consume_quota,
    require_feature,
    require_quota,
    require_write_allowed,
)
from app.services.execution_costs import ExecutionCostService
from app.services.tenancy import CurrentPrincipal, PlatformScope
import json

from app.models import ResearchExperiment
from app.services.trading import TradingService


def _accepts_keyword(callable_object: Any, name: str) -> bool:
    return name in inspect.signature(callable_object).parameters


def build_research_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["research"])

    @router.post("/api/backtest/run")
    async def run_backtest(
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        market_data_symbol: str | None = None,
        principal: CurrentPrincipal = Depends(operator_dependency),
        _: None = Depends(write_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_write_allowed(db, principal.scope)
        require_feature(db, principal.scope, "research.backtest")
        require_quota(db, principal.scope, "research_runs_per_month")
        bt_credit = cost_for("backtest_single")
        require_credits(db, principal.scope, bt_credit.bucket, bt_credit.cost)
        try:
            kwargs = {"history_limit": history_limit, "initial_balance": initial_balance, "trade_amount": trade_amount, "fee_rate": fee_rate, "market_data_symbol": market_data_symbol}
            if _accepts_keyword(trading_service.run_backtest, "db"):
                kwargs["db"] = db
            if _accepts_keyword(trading_service.run_backtest, "tenant_id"):
                kwargs["tenant_id"] = principal.scope.tenant_id
            result = await trading_service.run_backtest(**kwargs)
            consume_quota(db, principal.scope, "research_runs_per_month")
            consume_credits(db, principal.scope, bt_credit.bucket, bt_credit.cost, "backtest_single")
            return result
        except HTTPException:
            raise
        except PermissionError:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Backtest failed. Check the market data connection and try again.") from exc

    @router.post("/api/backtest/run-mt5-batch")
    async def run_mt5_batch(
        request: Request,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        symbols: str | None = None,
        principal: CurrentPrincipal = Depends(operator_dependency),
        _: None = Depends(write_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_write_allowed(db, principal.scope)
        require_feature(db, principal.scope, "research.portfolio")
        requested = [item.strip() for item in (symbols or "").split(",") if item.strip()]
        targets = list(dict.fromkeys(requested)) or request.app.state.settings.effective_mt5_symbols
        if not targets:
            raise HTTPException(status_code=400, detail="No MT5 symbols configured.")
        require_quota(db, principal.scope, "research_runs_per_month", amount=len(targets))
        batch_credit = cost_for("backtest_single")
        require_credits(db, principal.scope, batch_credit.bucket, batch_credit.cost * len(targets))
        results, errors = [], {}
        for symbol in targets:
            try:
                kwargs = {"history_limit": history_limit, "initial_balance": initial_balance, "trade_amount": trade_amount, "fee_rate": fee_rate, "market_data_symbol": symbol}
                if _accepts_keyword(trading_service.run_backtest, "db"):
                    kwargs["db"] = db
                if _accepts_keyword(trading_service.run_backtest, "tenant_id"):
                    kwargs["tenant_id"] = principal.scope.tenant_id
                results.append(await trading_service.run_backtest(**kwargs))
            except Exception as exc:
                errors[symbol] = "Backtest failed."
        if results:
            consume_quota(db, principal.scope, "research_runs_per_month", amount=len(results))
            consume_credits(db, principal.scope, batch_credit.bucket, batch_credit.cost * len(results), "backtest_single")
        return {"symbols": targets, "results": results, "errors": errors}

    @router.post("/api/backtest/sweep")
    async def run_parameter_sweep(
        payload: dict[str, Any],
        principal: CurrentPrincipal = Depends(operator_dependency),
        _: None = Depends(write_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_write_allowed(db, principal.scope)
        require_feature(db, principal.scope, "research.backtest")
        variants = payload.get("variants")
        if not isinstance(variants, list) or not variants:
            raise HTTPException(status_code=400, detail="Provide one or more parameter variants.")
        if len(variants) > 10:
            raise HTTPException(status_code=400, detail="A sweep can run at most 10 variants.")
        symbol = str(payload.get("symbol") or "").strip() or None
        require_quota(db, principal.scope, "research_runs_per_month", amount=len(variants))
        sweep_credit = cost_for("backtest_single")
        require_credits(db, principal.scope, sweep_credit.bucket, sweep_credit.cost * len(variants))
        rows: list[dict[str, Any]] = []
        for index, raw in enumerate(variants):
            variant = raw if isinstance(raw, dict) else {}
            label = str(variant.get("label") or f"Variant {index + 1}")[:80]
            try:
                kwargs = {
                    "history_limit": int(variant.get("history_limit") or 1000),
                    "initial_balance": float(variant.get("initial_balance") or 1000.0),
                    "trade_amount": float(variant["trade_amount"]) if variant.get("trade_amount") is not None else None,
                    "fee_rate": float(variant["fee_rate"]) if variant.get("fee_rate") is not None else None,
                    "market_data_symbol": symbol,
                }
                if _accepts_keyword(trading_service.run_backtest, "db"):
                    kwargs["db"] = db
                if _accepts_keyword(trading_service.run_backtest, "tenant_id"):
                    kwargs["tenant_id"] = principal.scope.tenant_id
                result = await trading_service.run_backtest(**kwargs)
                rows.append({
                    "label": label,
                    "trade_amount": kwargs["trade_amount"],
                    "fee_rate": kwargs["fee_rate"],
                    "net_pnl": result.get("net_pnl"),
                    "roi_pct": result.get("roi_pct"),
                    "completed_trades": result.get("completed_trades"),
                    "win_rate_pct": result.get("win_rate_pct"),
                    "max_drawdown_pct": result.get("max_drawdown_pct"),
                })
            except Exception:
                rows.append({"label": label, "error": "Backtest failed for this variant."})
        if rows:
            consume_quota(db, principal.scope, "research_runs_per_month", amount=len(rows))
            consume_credits(db, principal.scope, sweep_credit.bucket, sweep_credit.cost * len(rows), "backtest_single")
        return {"symbol": symbol, "variants": rows}

    @router.post("/api/backtest/portfolio")
    async def portfolio_backtest(
        payload: PortfolioBacktestRequest,
        principal: CurrentPrincipal = Depends(operator_dependency),
        _: None = Depends(write_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_write_allowed(db, principal.scope)
        require_feature(db, principal.scope, "research.portfolio")
        require_quota(db, principal.scope, "research_runs_per_month")
        pf_credit = cost_for("backtest_portfolio")
        require_credits(db, principal.scope, pf_credit.bucket, pf_credit.cost)
        try:
            kwargs = {"history_limit": payload.history_limit, "initial_balance": payload.initial_balance}
            if _accepts_keyword(trading_service.run_portfolio_backtest, "db"):
                kwargs["db"] = db
            if _accepts_keyword(trading_service.run_portfolio_backtest, "tenant_id"):
                kwargs["tenant_id"] = principal.scope.tenant_id
            result = await trading_service.run_portfolio_backtest(payload.symbols, **kwargs)
            consume_quota(db, principal.scope, "research_runs_per_month")
            consume_credits(db, principal.scope, pf_credit.bucket, pf_credit.cost, "backtest_portfolio")
            return result
        except PermissionError:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Portfolio backtest failed. Check the symbols and try again.") from exc

    @router.get("/api/research/execution-cost-profiles")
    async def cost_profiles(principal: CurrentPrincipal = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> list[dict[str, object]]:
        return [ExecutionCostService.to_dict(item) for item in ExecutionCostService.list_profiles(db, principal.scope)]

    @router.get("/api/research/execution-cost-aggregates")
    async def cost_aggregates(platform_scope: PlatformScope = Depends(require_platform_access), db: Session = Depends(database_dependency)) -> list[dict[str, object]]:
        return ExecutionCostService.platform_aggregates(db)

    @router.post("/api/research/execution-cost-observations")
    async def record_cost(payload: ExecutionCostObservationRequest, principal: CurrentPrincipal = Depends(operator_dependency), _: None = Depends(write_dependency), db: Session = Depends(database_dependency)) -> dict[str, object]:
        profile = ExecutionCostService.record(db, scope=principal.scope, provider=payload.provider, execution_symbol=payload.execution_symbol, session_label=payload.session_label, spread_bps=payload.spread_bps, slippage_bps=payload.slippage_bps, fee_bps=payload.fee_bps, source=payload.source)
        db.commit()
        return ExecutionCostService.to_dict(profile)

    @router.get("/api/research/experiments/{experiment_id}")
    async def experiment_detail(
        experiment_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        row = db.scalar(
            select(ResearchExperiment).where(
                ResearchExperiment.id == experiment_id,
                ResearchExperiment.tenant_id == principal.scope.tenant_id,
            )
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        try:
            result = json.loads(row.artifact_json)
        except (TypeError, ValueError):
            result = {}
        return {
            "schema_version": "1.0",
            "experiment_id": row.id,
            "strategy_id": row.strategy_id,
            "evaluation_stage": row.evaluation_stage,
            "dataset_fingerprint": row.dataset_fingerprint,
            "artifact_hash": row.artifact_hash,
            "scorecard_id": row.scorecard_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "result": result,
        }

    return router
