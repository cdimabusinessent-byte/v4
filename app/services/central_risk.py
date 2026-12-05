from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from sqlalchemy.orm import Session

from app.models import RiskDecisionRecord


@dataclass(frozen=True, slots=True)
class RiskRuleResult:
    rule: str
    status: str
    detail: str


@dataclass(frozen=True, slots=True)
class RiskDecision:
    approved: bool
    reason: str | None
    rules: tuple[RiskRuleResult, ...]


class CentralRiskController:
    RULES = (
        "emergency_stop",
        "idempotency",
        "durable_loss_limits",
        "execution_readiness",
        "reconciliation",
        "portfolio_contribution",
        "exposure_limits",
        "market_quality",
    )

    def from_block_reason(self, reason: str | None) -> RiskDecision:
        if reason is None:
            return RiskDecision(
                approved=True,
                reason=None,
                rules=tuple(RiskRuleResult(rule, "PASSED", "Rule passed.") for rule in self.RULES),
            )
        failed_rule = self._classify(reason)
        rules = tuple(
            RiskRuleResult(
                rule,
                "FAILED" if rule == failed_rule else "NOT_EVALUATED",
                reason if rule == failed_rule else "Evaluation stopped after a prior failure.",
            )
            for rule in self.RULES
        )
        return RiskDecision(False, reason, rules)

    def persist(
        self,
        db: Session,
        *,
        account_scope: str,
        execution_symbol: str,
        action: str,
        decision: RiskDecision,
    ) -> RiskDecisionRecord:
        row = RiskDecisionRecord(
            account_scope=account_scope,
            execution_symbol=execution_symbol,
            action=action,
            approved=decision.approved,
            reason=decision.reason,
            rules_json=json.dumps([asdict(item) for item in decision.rules]),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    @staticmethod
    def _classify(reason: str) -> str:
        value = reason.lower()
        if "emergency" in value:
            return "emergency_stop"
        if "duplicate" in value or "pending request" in value or "cooldown" in value:
            return "idempotency"
        if any(item in value for item in ("daily", "weekly", "drawdown", "consecutive losses")):
            return "durable_loss_limits"
        if any(item in value for item in ("disarmed", "toggle", "active positions")):
            return "execution_readiness"
        if any(item in value for item in ("broker reports", "reconcil", "position")):
            return "reconciliation"
        if any(item in value for item in ("correlation", "var ", "es ", "portfolio contribution")):
            return "portfolio_contribution"
        if any(item in value for item in ("exposure", "position size", "concurrent")):
            return "exposure_limits"
        return "market_quality"
