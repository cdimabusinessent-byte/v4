from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol


class TimeframeVote(Protocol):
    timeframe: str
    vote: str
    confidence: float


@dataclass(frozen=True, slots=True)
class HierarchicalDecision:
    action: str
    confidence: float
    score: float
    bias_action: str
    opportunity_action: str
    setup_confirmed: bool
    execution_confirmed: bool
    refinement_supports: bool | None
    role_breakdown: dict[str, dict[str, object]]
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["reasons"] = list(self.reasons)
        return payload


class MultiTimeframeDecisionEngine:
    """Uses timeframe roles instead of requiring unanimous timeframe votes."""

    ROLE_MAP: dict[str, tuple[str, str, float]] = {
        "1d": ("direction", "Overall market direction", 0.30),
        "4h": ("structure", "Market structure and trend", 0.25),
        "1h": ("opportunity", "Trading opportunity identification", 0.20),
        "15m": ("confirmation", "Setup confirmation", 0.15),
        "5m": ("execution", "Entry execution", 0.08),
        "1m": ("refinement", "Optional execution refinement", 0.02),
    }

    def evaluate(self, analyses: list[TimeframeVote]) -> HierarchicalDecision:
        by_timeframe = {item.timeframe: item for item in analyses}
        missing = [timeframe for timeframe in self.ROLE_MAP if timeframe not in by_timeframe]
        if missing:
            raise ValueError(f"Missing timeframe analyses: {', '.join(missing)}")

        role_breakdown = {
            role: {
                "timeframe": timeframe,
                "responsibility": responsibility,
                "vote": by_timeframe[timeframe].vote,
                "confidence": float(by_timeframe[timeframe].confidence),
                "weight": weight,
            }
            for timeframe, (role, responsibility, weight) in self.ROLE_MAP.items()
        }
        daily = by_timeframe["1d"]
        structure = by_timeframe["4h"]
        opportunity = by_timeframe["1h"]
        confirmation = by_timeframe["15m"]
        execution = by_timeframe["5m"]
        refinement = by_timeframe["1m"]

        bias_action = self._resolve_bias(daily, structure)
        opportunity_action = opportunity.vote if opportunity.vote in {"BUY", "SELL"} else "HOLD"
        setup_confirmed = confirmation.vote == bias_action and bias_action in {"BUY", "SELL"}
        execution_confirmed = execution.vote == bias_action and bias_action in {"BUY", "SELL"}
        refinement_supports = None if refinement.vote == "HOLD" else refinement.vote == bias_action

        reasons: list[str] = []
        action = bias_action
        if bias_action == "HOLD":
            reasons.append("Daily direction and 4H structure do not establish a usable directional bias.")
        if action in {"BUY", "SELL"} and opportunity_action != action:
            reasons.append("The 1H opportunity does not align with the higher-timeframe bias.")
            action = "HOLD"
        if action in {"BUY", "SELL"} and not (setup_confirmed or execution_confirmed):
            reasons.append("Neither 15M setup confirmation nor 5M execution confirms the opportunity.")
            action = "HOLD"
        if action in {"BUY", "SELL"} and confirmation.vote not in {action, "HOLD"}:
            reasons.append("The 15M setup actively opposes the proposed trade.")
            action = "HOLD"

        direction = 1.0 if bias_action == "BUY" else -1.0 if bias_action == "SELL" else 0.0
        signed_score = 0.0
        supporting_weight = 0.0
        for timeframe, (_, _, weight) in self.ROLE_MAP.items():
            item = by_timeframe[timeframe]
            signed = 1.0 if item.vote == "BUY" else -1.0 if item.vote == "SELL" else 0.0
            signed_score += signed * float(item.confidence) * weight
            if direction and signed == direction:
                supporting_weight += weight

        confidence = min(0.99, abs(signed_score))
        if refinement_supports is False:
            confidence *= 0.95
        if action == "HOLD":
            confidence = min(confidence, 0.49)

        return HierarchicalDecision(
            action=action,
            confidence=round(confidence, 4),
            score=round(signed_score, 4),
            bias_action=bias_action,
            opportunity_action=opportunity_action,
            setup_confirmed=setup_confirmed,
            execution_confirmed=execution_confirmed,
            refinement_supports=refinement_supports,
            role_breakdown=role_breakdown,
            reasons=tuple(reasons),
        )

    def _resolve_bias(self, daily: TimeframeVote, structure: TimeframeVote) -> str:
        daily_action = daily.vote if daily.vote in {"BUY", "SELL"} else "HOLD"
        structure_action = structure.vote if structure.vote in {"BUY", "SELL"} else "HOLD"
        if daily_action == structure_action:
            return daily_action
        if daily_action == "HOLD":
            return structure_action
        if structure_action == "HOLD" and float(daily.confidence) >= 0.65:
            return daily_action
        return "HOLD"
