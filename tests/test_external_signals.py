"""Focused tests for the first deterministic slice of signal tickets."""

from __future__ import annotations

from app.config import Settings
from app.services.external_signals import (
    parse_signal_text,
    preview_ticket,
    size_position,
    validate_ticket_fields,
)


def test_parse_signal_text_extracts_buy_fields() -> None:
    parsed = parse_signal_text(
        "BUY EURUSD entry 1.0850 stop loss 1.0810 take profit 1.0930 risk 0.5%",
        allowed_symbols=["EURUSDz", "EURUSD"],
    )
    assert parsed["symbol"] == "EURUSD"
    assert parsed["side"] == "BUY"
    assert parsed["order_type"] == "MARKET"
    assert parsed["reference_price"] == 1.0850
    assert parsed["stop_loss"] == 1.0810
    assert parsed["take_profit"] == 1.0930
    assert parsed["risk_pct"] == 0.5


def test_parse_signal_text_uses_configured_symbol_spelling() -> None:
    parsed = parse_signal_text("buy eurusdz. sl 1.0810 tp 1.0930", allowed_symbols=["EURUSDz"])
    assert parsed["symbol"] == "EURUSDz"
    assert parsed["side"] == "BUY"
    assert parsed["stop_loss"] == 1.0810
    assert parsed["take_profit"] == 1.0930


def test_parse_signal_text_ignores_words_and_uses_known_pairs() -> None:
    assert parse_signal_text("Strong buy EURUSD entry 1.0850 sl 1.0810 tp 1.0930")["symbol"] == "EURUSD"
    assert parse_signal_text("stop-loss buy EURUSD sl 1.0810 tp 1.0930")["symbol"] == "EURUSD"
    assert parse_signal_text("buying EURUSD sl 1.0810 tp 1.0930")["symbol"] == "EURUSD"
    assert parse_signal_text("BUY EUR/USD sl 1.0810 tp 1.0930")["symbol"] == "EURUSD"
    assert parse_signal_text("buy now")["symbol"] is None


def test_validation_accepts_a_complete_live_buy_ticket() -> None:
    parsed = parse_signal_text(
        "BUY EURUSD entry 1.0850 stop 1.0810 target 1.0930 risk 0.5%",
        allowed_symbols=["EURUSD"],
    )
    result = validate_ticket_fields(parsed, allowed_symbols=["EURUSD"], live=True)
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["normalized"]["stop_loss"] == 1.0810
    assert result["normalized"]["take_profit"] == 1.0930
    assert result["normalized"]["risk_pct"] == 0.5
    assert result["normalized"]["expiry_minutes"] == 5
    assert result["normalized"]["reward_to_risk"] == 2.0


def test_validation_rejects_sell_and_limit_entries() -> None:
    sell = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "SELL",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0890,
            "take_profit": 1.0770,
        },
        allowed_symbols=["EURUSD"],
        live=True,
    )
    assert sell["valid"] is False
    assert any("Short entries are not supported" in item for item in sell["errors"])

    limit = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "LIMIT",
            "reference_price": 1.0850,
            "stop_loss": 1.0810,
            "take_profit": 1.0930,
        },
        allowed_symbols=["EURUSD"],
        live=True,
    )
    assert limit["valid"] is False
    assert any("Pending limit and stop orders" in item for item in limit["errors"])


def test_validation_checks_sides_target_and_risk_cap() -> None:
    wrong_stop = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0860,
            "take_profit": 1.0930,
        },
        allowed_symbols=["EURUSD"],
    )
    assert wrong_stop["valid"] is False
    assert any("stop loss must be below" in item for item in wrong_stop["errors"])

    missing_target = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0810,
        },
        allowed_symbols=["EURUSD"],
        live=True,
    )
    assert missing_target["valid"] is False
    assert any("Take profit is required for live tickets" in item for item in missing_target["errors"])

    high_risk = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0810,
            "take_profit": 1.0930,
            "risk_pct": 2.0,
        },
        allowed_symbols=["EURUSD"],
    )
    assert high_risk["valid"] is False
    assert any("at most 1%" in item for item in high_risk["errors"])


def test_validation_allows_paper_without_target_with_warning_and_checks_limits() -> None:
    paper = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0810,
        },
        allowed_symbols=["EURUSD"],
        live=False,
    )
    assert paper["valid"] is True
    assert any("Paper ticket has no take profit" in item for item in paper["warnings"])

    unknown = validate_ticket_fields(
        {
            "symbol": "GBPUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.25,
            "stop_loss": 1.24,
            "take_profit": 1.27,
        },
        allowed_symbols=["EURUSD"],
    )
    assert unknown["valid"] is False
    assert any("configured MT5 symbols" in item for item in unknown["errors"])

    long_text = validate_ticket_fields(
        {"symbol": "EURUSD", "side": "BUY", "stop_loss": 1.081, "raw_text": "x" * 2001},
        allowed_symbols=["EURUSD"],
        live=False,
    )
    assert long_text["valid"] is False
    assert any("2000 characters" in item for item in long_text["errors"])

    long_expiry = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "stop_loss": 1.081,
            "take_profit": 1.09,
            "expiry_minutes": 31,
        },
        allowed_symbols=["EURUSD"],
    )
    assert long_expiry["valid"] is False
    assert any("between 1 and 30 minutes" in item for item in long_expiry["errors"])


def test_validation_rejects_non_finite_and_non_whole_numbers() -> None:
    result = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": "nan",
            "stop_loss": "nan",
            "take_profit": "inf",
            "risk_pct": "nan",
            "expiry_minutes": "inf",
        },
        allowed_symbols=["EURUSD"],
    )
    assert result["valid"] is False
    assert any("Reference Price must be a finite number" in item for item in result["errors"])
    assert any("Risk percent must be a finite number" in item for item in result["errors"])
    assert any("Expiry minutes must be a finite number" in item for item in result["errors"])

    fractional = validate_ticket_fields(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "stop_loss": 1.081,
            "take_profit": 1.093,
            "expiry_minutes": 5.5,
        },
        allowed_symbols=["EURUSD"],
    )
    assert fractional["valid"] is False
    assert any("whole number" in item for item in fractional["errors"])


def test_long_signal_text_is_not_truncated_before_validation() -> None:
    parsed = parse_signal_text(
        "BUY EURUSD sl 1.081 tp 1.093 " + "x" * 2001,
        allowed_symbols=["EURUSD"],
    )
    assert len(parsed["raw_text"]) > 2000
    result = validate_ticket_fields(parsed, allowed_symbols=["EURUSD"])
    assert result["valid"] is False
    assert any("2000 characters" in item for item in result["errors"])


def test_manual_signal_settings_default_off_with_safe_limits() -> None:
    settings = Settings(database_url="sqlite:///:memory:")
    assert settings.manual_signal_execution_enabled is False
    assert settings.manual_signal_ticket_ttl_minutes == 5
    assert settings.manual_signal_max_spread_pct == 0.05
    assert settings.manual_signal_max_drift_pct == 0.10
    assert settings.manual_signal_default_risk_pct == 0.5
    assert settings.manual_signal_max_lots == 1.0


def test_size_position_rounds_down_and_reports_risk() -> None:
    result = size_position(
        equity=10000,
        risk_pct=0.5,
        entry_price=1.0850,
        stop_loss=1.0810,
        lot_step=0.01,
        min_lot=0.01,
        max_lot=1.0,
    )
    assert result["valid"] is True
    assert result["lot_size"] == 0.12
    assert result["risk_amount"] <= result["risk_budget"] + 0.01
    assert result["notional"] > 0


def test_size_position_rejects_stop_above_entry_and_small_lots() -> None:
    bad_stop = size_position(equity=10000, risk_pct=0.5, entry_price=1.0800, stop_loss=1.0810)
    assert bad_stop["valid"] is False
    too_small = size_position(equity=100, risk_pct=0.1, entry_price=1.0850, stop_loss=1.0810, min_lot=0.01)
    assert too_small["valid"] is False
    assert any("below broker minimum" in item for item in too_small["errors"])


def test_preview_ticket_builds_complete_preview_without_saving() -> None:
    preview = preview_ticket(
        {
            "symbol": "EURUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "reference_price": 1.0850,
            "stop_loss": 1.0810,
            "take_profit": 1.0930,
            "raw_text": "BUY EURUSD",
        },
        equity=10000,
        entry_price=1.0850,
        allowed_symbols=["EURUSD"],
        live=False,
    )
    assert preview["valid"] is True
    assert preview["lot_size"] > 0
    assert preview["risk_amount"] > 0
    assert preview["notional"] > 0
    assert preview["entry_price"] == 1.0850
