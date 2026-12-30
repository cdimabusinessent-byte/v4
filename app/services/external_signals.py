"""Deterministic helpers for user-supplied signal tickets (version 1 start).

This module only parses pasted text and validates ticket fields. It does not
write a ticket, call a broker or place an order. Routes, the database model,
RLS and the manual execution gate come later.
"""

from __future__ import annotations

import math
import re
from typing import Any

MAX_RAW_TEXT = 2000
DEFAULT_RISK_PCT = 0.5
MAX_RISK_PCT = 1.0
DEFAULT_TTL_MINUTES = 5
MAX_TTL_MINUTES = 30

_NUMBER = r"([0-9]+(?:\.[0-9]+)?)"
_STOP_RE = re.compile(r"\b(?:stop\s*loss|stop|sl)\b\s*(?:[:=@-]|\bat\b|\bis\b)?\s*" + _NUMBER, re.I)
_TARGET_RE = re.compile(r"\b(?:take\s*profit|target|tp)\b\s*(?:[:=@-]|\bat\b|\bis\b)?\s*" + _NUMBER, re.I)
_ENTRY_RE = re.compile(r"\b(?:entry|reference(?:\s*price)?|ref|price)\b\s*(?:[:=@-]|\bat\b|\bis\b)?\s*" + _NUMBER, re.I)
_RISK_RE = re.compile(r"\brisk(?:\s*(?:per\s*trade|percent|%|pct))?\b\s*(?:[:=]|is|at)?\s*" + _NUMBER + r"\s*%?", re.I)
_TOKEN_RE = re.compile(r"[A-Za-z0-9._/-]+")

_KNOWN_PAIR_PARTS = {
    "USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNH",
    "HKD", "SGD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "MXN",
    "ZAR", "TRY", "XAU", "XAG", "XPT", "XPD", "BTC", "ETH", "LTC",
    "BCH", "XRP", "SOL", "DOT", "DOGE", "ADA",
}


def _find_symbol(text: str, allowed_symbols: list[str] | None) -> str | None:
    tokens = _TOKEN_RE.findall(text)
    if allowed_symbols:
        for wanted in allowed_symbols:
            for raw_token in tokens:
                token = raw_token.strip(".,;:()[]")
                if token.casefold() == str(wanted).casefold():
                    return str(wanted)
    for raw_token in tokens:
        cleaned = raw_token.strip(".,;:()[]").upper()
        if re.fullmatch(r"[A-Z]{3,5}[/_-][A-Z]{3,5}", cleaned):
            left, right = re.split(r"[/_-]", cleaned)
            if left in _KNOWN_PAIR_PARTS and right in _KNOWN_PAIR_PARTS:
                return left + right
        if len(cleaned) == 6 and cleaned[:3] in _KNOWN_PAIR_PARTS and cleaned[3:] in _KNOWN_PAIR_PARTS:
            return cleaned
        if re.fullmatch(r"[A-Z]{2,4}\d{2,4}[A-Z]?", cleaned):
            return cleaned
    return None


def _number(pattern: re.Pattern[str], text: str) -> float | None:
    match = pattern.search(text)
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def parse_signal_text(
    raw_text: str,
    *,
    allowed_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """Extract draft fields from pasted signal text. No order is placed."""
    text = (raw_text or "").strip()
    upper = text.upper()
    has_buy = bool(re.search(r"\b(?:BUY|LONG)\b", upper))
    has_sell = bool(re.search(r"\b(?:SELL|SHORT)\b", upper))
    side = None
    if has_buy and not has_sell:
        side = "BUY"
    elif has_sell and not has_buy:
        side = "SELL"

    order_type = "MARKET"
    if re.search(r"\bLIMIT\b", upper):
        order_type = "LIMIT"
    elif re.search(r"\b(?:BUY|SELL)\s+STOP\b|\bSTOP\s+ENTRY\b", upper):
        order_type = "STOP"

    return {
        "symbol": _find_symbol(text, allowed_symbols),
        "side": side,
        "order_type": order_type,
        "reference_price": _number(_ENTRY_RE, text),
        "stop_loss": _number(_STOP_RE, text),
        "take_profit": _number(_TARGET_RE, text),
        "risk_pct": _number(_RISK_RE, text),
        "source_label": None,
        "raw_text": text,
    }


def _positive_number(
    fields: dict[str, Any],
    key: str,
    errors: list[str],
) -> float | None:
    value = fields.get(key)
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        errors.append(f"{key.replace('_', ' ').title()} must be a number.")
        return None
    if not math.isfinite(number):
        errors.append(f"{key.replace('_', ' ').title()} must be a finite number.")
        return None
    if number <= 0:
        errors.append(f"{key.replace('_', ' ').title()} must be greater than zero.")
        return None
    return number


def validate_ticket_fields(
    fields: dict[str, Any],
    *,
    allowed_symbols: list[str] | None = None,
    live: bool = True,
    default_risk_pct: float = DEFAULT_RISK_PCT,
    max_risk_pct: float = MAX_RISK_PCT,
    default_ttl_minutes: int = DEFAULT_TTL_MINUTES,
    max_ttl_minutes: int = MAX_TTL_MINUTES,
) -> dict[str, Any]:
    """Validate draft fields and return errors, warnings and normalized values."""
    errors: list[str] = []
    warnings: list[str] = []

    raw_text = str(fields.get("raw_text") or "")
    if len(raw_text) > MAX_RAW_TEXT:
        errors.append(f"Signal text must be {MAX_RAW_TEXT} characters or fewer.")

    symbol = str(fields.get("symbol") or "").strip()
    if not symbol:
        errors.append("Pair is required.")
    elif allowed_symbols is not None:
        match = next(
            (item for item in allowed_symbols if str(item).casefold() == symbol.casefold()),
            None,
        )
        if match is None:
            errors.append("Pair is not one of your configured MT5 symbols.")
        else:
            symbol = str(match)

    side = str(fields.get("side") or "").strip().upper()
    if side in {"SELL", "SHORT"}:
        errors.append("Short entries are not supported yet. Use the Positions page to close a long.")
    elif side != "BUY":
        errors.append("Direction must be BUY in version 1.")

    order_type = str(fields.get("order_type") or "MARKET").strip().upper()
    if order_type != "MARKET":
        errors.append("Pending limit and stop orders are not supported yet.")

    reference_price = _positive_number(fields, "reference_price", errors)
    stop_loss = _positive_number(fields, "stop_loss", errors)
    take_profit = _positive_number(fields, "take_profit", errors)
    if fields.get("stop_loss") in (None, ""):
        errors.append("Stop loss is required.")
    if live and fields.get("take_profit") in (None, ""):
        errors.append("Take profit is required for live tickets.")
    if not live and fields.get("take_profit") in (None, ""):
        warnings.append("Paper ticket has no take profit.")

    if reference_price is not None and stop_loss is not None and side == "BUY":
        if stop_loss >= reference_price:
            errors.append("BUY stop loss must be below the reference price.")
    if reference_price is not None and take_profit is not None and side == "BUY":
        if take_profit <= reference_price:
            errors.append("BUY take profit must be above the reference price.")

    default_risk = min(float(default_risk_pct), float(max_risk_pct))
    risk_value = fields.get("risk_pct")
    if risk_value is None or risk_value == "":
        risk_pct = default_risk
    else:
        try:
            risk_pct = float(risk_value)
        except (TypeError, ValueError):
            risk_pct = default_risk
            errors.append("Risk percent must be a number.")
        else:
            if not math.isfinite(risk_pct):
                risk_pct = default_risk
                errors.append("Risk percent must be a finite number.")
            elif risk_pct <= 0:
                errors.append("Risk percent must be greater than zero.")
            elif risk_pct > max_risk_pct:
                errors.append(f"Risk must be at most {max_risk_pct:g}%.")

    ttl_value = fields.get("expiry_minutes")
    if ttl_value is None or ttl_value == "":
        expiry_minutes = int(default_ttl_minutes)
    else:
        try:
            ttl_number = float(ttl_value)
        except (TypeError, ValueError):
            ttl_number = None
            errors.append("Expiry minutes must be a number.")
        if ttl_number is None or not math.isfinite(ttl_number):
            expiry_minutes = int(default_ttl_minutes)
            if ttl_number is not None:
                errors.append("Expiry minutes must be a finite number.")
        elif not ttl_number.is_integer():
            expiry_minutes = int(default_ttl_minutes)
            errors.append("Expiry minutes must be a whole number.")
        else:
            expiry_minutes = int(ttl_number)
            if expiry_minutes < 1 or expiry_minutes > max_ttl_minutes:
                errors.append(f"Expiry must be between 1 and {max_ttl_minutes} minutes.")

    reward_to_risk: float | None = None
    if (
        side == "BUY"
        and reference_price is not None
        and stop_loss is not None
        and take_profit is not None
        and stop_loss < reference_price
        and take_profit > reference_price
    ):
        reward_to_risk = round(
            (take_profit - reference_price) / (reference_price - stop_loss), 2
        )
        if reward_to_risk < 1:
            warnings.append("Reward-to-risk is below 1:1.")

    warnings.append(
        "Beacon does not verify the signal source. You are responsible for the signal. "
        "Delay, slippage and gaps can cause loss."
    )

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "normalized": {
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "reference_price": reference_price,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "risk_pct": risk_pct,
            "expiry_minutes": expiry_minutes,
            "reward_to_risk": reward_to_risk,
            "source_label": fields.get("source_label"),
            "source_reference": fields.get("source_reference"),
            "raw_text": raw_text,
        },
    }
