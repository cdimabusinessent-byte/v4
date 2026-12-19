from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class DecisionPolicyInput:
    action: str
    confidence: float
    minimum_confidence: float
    position_quantity: float = 0.0
    candle_closed: bool = True
    session_allowed: bool = True
    news_allowed: bool = True
    quality_gate_passed: bool = True


@dataclass(frozen=True, slots=True)
class DecisionPolicyResult:
    requested_action: str
    action: str
    blocked_reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def blocked(self) -> bool:
        return self.requested_action in {"BUY", "SELL"} and self.action == "HOLD"


class DecisionPolicy:
    """Shared, deterministic eligibility policy for live and simulated decisions."""

    @staticmethod
    def evaluate(policy_input: DecisionPolicyInput) -> DecisionPolicyResult:
        requested = str(policy_input.action).upper()
        if requested not in {"BUY", "SELL"}:
            return DecisionPolicyResult(requested_action=requested, action="HOLD")

        reasons: list[str] = []
        if float(policy_input.confidence) < float(policy_input.minimum_confidence):
            reasons.append("CONFIDENCE_BELOW_THRESHOLD")
        if not policy_input.candle_closed:
            reasons.append("CANDLE_NOT_CLOSED")
        if not policy_input.session_allowed:
            reasons.append("SESSION_NOT_ALLOWED")
        if not policy_input.news_allowed:
            reasons.append("NEWS_STAND_ASIDE")
        if not policy_input.quality_gate_passed:
            reasons.append("QUALITY_GATE_FAILED")
        if requested == "SELL" and float(policy_input.position_quantity) <= 0:
            reasons.append("NO_POSITION_TO_EXIT")

        return DecisionPolicyResult(
            requested_action=requested,
            action="HOLD" if reasons else requested,
            blocked_reasons=tuple(reasons),
        )
