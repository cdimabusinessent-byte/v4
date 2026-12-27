"""Deterministic classifier for the Market Intelligence Engine.

The first pass is keyword and phrase rules only. It is reproducible and costs
nothing. Missing values stay missing; a currency is never filled with zero.

The optional AI pass is not built yet. When text is unclear the classifier
marks ``ai_recommended`` and leaves the decision to the caller. AI output must
never change a number Beacon computed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD")

# Most specific phrase first. The first matching category wins ties by score.
CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "monetary_policy",
        (
            "interest rate",
            "rate decision",
            "rate hike",
            "rate cut",
            "rates unchanged",
            "keeps rates",
            "raises rates",
            "lowers rates",
            "holds rates",
            "monetary policy",
            "policy rate",
            "cash rate",
            "bank rate",
            "fomc",
            "federal funds",
            "quantitative easing",
            "quantitative tightening",
            "asset purchase",
            "minutes",
            "statement",
        ),
    ),
    (
        "inflation",
        (
            "inflation",
            "consumer price",
            "producer price",
            "prices",
            "cpi",
            "ppi",
            "pce",
            "deflation",
            "disinflation",
        ),
    ),
    (
        "employment",
        (
            "employment",
            "unemployment",
            "payroll",
            "jobless",
            "jobs report",
            "labour market",
            "labor market",
            "wage",
            "earnings",
            "hiring",
        ),
    ),
    (
        "growth",
        (
            "gdp",
            "gross domestic product",
            "growth",
            "recession",
            "pmi",
            "industrial production",
            "retail sales",
            "activity",
        ),
    ),
    (
        "trade",
        (
            "trade balance",
            "exports",
            "imports",
            "current account",
            "tariff",
            "trade war",
        ),
    ),
    (
        "housing",
        (
            "housing",
            "home sales",
            "house prices",
            "mortgage",
            "building permits",
        ),
    ),
    (
        "sentiment",
        (
            "confidence",
            "sentiment",
            "survey",
            "expectations",
            "consumer credit",
        ),
    ),
    (
        "energy",
        (
            "oil",
            "energy",
            "opec",
            "natural gas",
        ),
    ),
)

CURRENCY_RULES: dict[str, tuple[str, ...]] = {
    "USD": (
        "federal reserve",
        "fomc",
        "fed ",
        "united states",
        "u.s.",
        "us ",
        "dollar",
        "treasury",
        "bls",
        "bea",
        "census bureau",
    ),
    "EUR": (
        "european central bank",
        "ecb",
        "euro area",
        "eurozone",
        "euro",
        "eurostat",
    ),
    "GBP": (
        "bank of england",
        "boe",
        "uk ",
        "united kingdom",
        "britain",
        "pound",
        "sterling",
        "ons",
    ),
    "JPY": (
        "bank of japan",
        "boj",
        "japan",
        "yen",
        "tokyo",
    ),
    "CHF": (
        "swiss national bank",
        "snb",
        "switzerland",
        "swiss",
        "franc",
    ),
    "CAD": (
        "bank of canada",
        "canada",
        "canadian",
        "loonie",
    ),
    "AUD": (
        "reserve bank of australia",
        "rba",
        "australia",
        "australian",
        "aussie",
    ),
    "NZD": (
        "reserve bank of new zealand",
        "rbnz",
        "new zealand",
        "kiwi",
    ),
}

CURRENCY_BY_SOURCE: dict[str, str] = {
    "federal_reserve": "USD",
    "us_bls": "USD",
    "us_bea": "USD",
    "us_census": "USD",
    "ecb": "EUR",
    "eurostat": "EUR",
    "bank_of_england": "GBP",
    "uk_ons": "GBP",
    "bank_of_japan": "JPY",
    "snb": "CHF",
    "bank_of_canada": "CAD",
    "rba": "AUD",
    "rbnz": "NZD",
}

CODE_PATTERN = re.compile(r"\b(" + "|".join(CURRENCIES) + r")\b")
SENTIMENT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("negative", ("falls", "fell", "decline", "lower", "weak", "drops", "cuts", "contraction", "slows")),
    ("positive", ("rises", "rose", "gains", "higher", "strong", "beats", "hikes", "expansion", "accelerates")),
)


@dataclass(slots=True)
class Classification:
    """The deterministic result for one headline."""

    category: str
    currencies: tuple[str, ...] = ()
    primary_currency: str = ""
    sentiment: str = "neutral"
    confidence: float = 0.0
    matched_terms: tuple[str, ...] = field(default_factory=tuple)
    ai_recommended: bool = False


def _normalise(*parts: str) -> str:
    text = " ".join(part for part in parts if part)
    return " ".join(text.lower().replace("\n", " ").split())


def detect_currencies(*parts: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return ``(currencies, matched_terms)`` in a stable order."""
    text = _normalise(*parts)
    matched: list[str] = []
    found: set[str] = set()
    for currency, phrases in CURRENCY_RULES.items():
        for phrase in phrases:
            if phrase in text:
                found.add(currency)
                matched.append(phrase.strip())
    for code in CODE_PATTERN.findall(text.upper()):
        found.add(code)
        matched.append(code)
    ordered = tuple(code for code in CURRENCIES if code in found)
    return ordered, tuple(matched)


def detect_category(*parts: str) -> tuple[str, tuple[str, ...]]:
    """Return ``(category, matched_terms)``. Default is ``other``."""
    text = _normalise(*parts)
    best = "other"
    best_score = 0
    best_terms: list[str] = []
    for category, phrases in CATEGORY_RULES:
        terms = [phrase for phrase in phrases if phrase in text]
        if len(terms) > best_score:
            best, best_score, best_terms = category, len(terms), terms
    return best, tuple(best_terms)


def detect_sentiment(*parts: str) -> str:
    text = _normalise(*parts)
    for sentiment, phrases in SENTIMENT_RULES:
        if any(phrase in text for phrase in phrases):
            return sentiment
    return "neutral"


def classify_text(
    title: str,
    summary: str = "",
    *,
    source_code: str = "",
    currency_hint: str = "",
    min_confidence: float = 0.55,
) -> Classification:
    """Classify one headline with rules only.

    The confidence rises with the number of matched terms. Below
    ``min_confidence`` the result is marked for an optional AI pass.
    """
    category, category_terms = detect_category(title, summary)
    currencies, currency_terms = detect_currencies(title, summary)
    hint = str(currency_hint or CURRENCY_BY_SOURCE.get(str(source_code).strip(), "")).strip().upper()
    if hint in CURRENCIES and hint not in currencies:
        currencies = tuple(code for code in CURRENCIES if code == hint or code in currencies)

    primary = currencies[0] if currencies else ""
    confidence = 0.0
    if category != "other":
        confidence += min(0.5, 0.25 + 0.1 * len(category_terms))
    if primary:
        confidence += 0.3 if hint and primary == hint else 0.25
    if len(currencies) > 1:
        # More than one currency weakens the primary-currency claim.
        confidence -= 0.05 * (len(currencies) - 1)
    confidence = round(max(0.0, min(0.95, confidence)), 2)

    return Classification(
        category=category,
        currencies=currencies,
        primary_currency=primary,
        sentiment=detect_sentiment(title, summary),
        confidence=confidence,
        matched_terms=tuple(dict.fromkeys(category_terms + currency_terms)),
        ai_recommended=bool(primary) and confidence < min_confidence,
    )


__all__ = [
    "CATEGORY_RULES",
    "CURRENCIES",
    "CURRENCY_BY_SOURCE",
    "CURRENCY_RULES",
    "Classification",
    "classify_text",
    "detect_category",
    "detect_currencies",
    "detect_sentiment",
]
