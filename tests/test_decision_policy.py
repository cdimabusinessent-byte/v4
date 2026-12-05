from app.services.decision_policy import DecisionPolicy, DecisionPolicyInput


def test_policy_applies_common_live_and_backtest_gates() -> None:
    accepted = DecisionPolicy.evaluate(
        DecisionPolicyInput(action="BUY", confidence=0.7, minimum_confidence=0.6)
    )
    assert accepted.action == "BUY"
    assert not accepted.blocked

    blocked = DecisionPolicy.evaluate(
        DecisionPolicyInput(
            action="BUY",
            confidence=0.5,
            minimum_confidence=0.6,
            candle_closed=False,
            session_allowed=False,
        )
    )
    assert blocked.action == "HOLD"
    assert blocked.blocked_reasons == (
        "CONFIDENCE_BELOW_THRESHOLD",
        "CANDLE_NOT_CLOSED",
        "SESSION_NOT_ALLOWED",
    )


def test_policy_never_creates_a_naked_exit() -> None:
    blocked = DecisionPolicy.evaluate(
        DecisionPolicyInput(action="SELL", confidence=0.9, minimum_confidence=0.5, position_quantity=0)
    )
    assert blocked.action == "HOLD"
    assert "NO_POSITION_TO_EXIT" in blocked.blocked_reasons

    accepted = DecisionPolicy.evaluate(
        DecisionPolicyInput(action="SELL", confidence=0.9, minimum_confidence=0.5, position_quantity=1)
    )
    assert accepted.action == "SELL"
