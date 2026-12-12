"""Import contract for the retired duplicate modules.

`app/services/strategy_engine.py`, `app/services/strategy_modules.py` and
`app/services/pro_analysis.py` are compatibility shims. They must re-export the
domain objects, stay thin, and never be imported from inside ``app`` again.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

SHIM_EXPORTS = [
    ("app.services.strategy_engine", "StrategyEngine", "app.domain.strategy.engine"),
    ("app.services.strategy_engine", "StrategyDecision", "app.domain.strategy.types"),
    ("app.services.strategy_engine", "StrategySignal", "app.domain.strategy.types"),
    ("app.services.strategy_modules", "CallableStrategyModule", "app.domain.strategy.modules.base"),
    ("app.services.strategy_modules", "StrategyContext", "app.domain.strategy.modules.base"),
    ("app.services.strategy_modules", "StrategyModule", "app.domain.strategy.modules.base"),
    ("app.services.pro_analysis", "ProfessionalAnalysisService", "app.domain.analysis"),
    ("app.services.pro_analysis", "TimeframeAnalysis", "app.domain.analysis.timeframes.base"),
]

SHIM_MODULES = sorted({item[0] for item in SHIM_EXPORTS})

STRATEGY_MODULES = [
    "base",
    "utils",
    "trend_following",
    "breakout",
    "scalping",
    "mean_reversion",
    "momentum",
    "smart_money_concepts",
    "grid",
    "sentiment_bias",
    "pattern_heuristic",
    "multi_timeframe_confluence",
    "pivot_breakout",
]


@pytest.mark.parametrize(("shim_name", "attribute", "source_name"), SHIM_EXPORTS)
def test_shim_reexports_the_domain_object(shim_name: str, attribute: str, source_name: str) -> None:
    shim = importlib.import_module(shim_name)
    source = importlib.import_module(source_name)

    assert getattr(shim, attribute) is getattr(source, attribute)


@pytest.mark.parametrize("shim_name", SHIM_MODULES)
def test_shim_declares_all_and_stays_thin(shim_name: str) -> None:
    module = importlib.import_module(shim_name)

    assert module.__all__
    for name in module.__all__:
        assert hasattr(module, name), name

    lines = Path(module.__file__).read_text().splitlines()
    assert len(lines) <= 20, f"{shim_name} grew to {len(lines)} lines; move the code to app/domain"


@pytest.mark.parametrize("module_name", STRATEGY_MODULES)
def test_strategy_modules_use_the_shared_signal_type(module_name: str) -> None:
    from app.domain.strategy.types import StrategySignal

    module = importlib.import_module(f"app.domain.strategy.modules.{module_name}")

    assert getattr(module, "StrategySignal") is StrategySignal


def test_live_trading_service_uses_the_shared_signal_type() -> None:
    from app.domain.strategy.types import StrategyDecision
    from app.services import trading

    assert trading.StrategyDecision is StrategyDecision


def test_app_code_does_not_import_the_shims() -> None:
    pattern = re.compile(
        r"^\s*(?:from|import)\s+app\.services\.(?:strategy_engine|strategy_modules|pro_analysis)\b"
    )
    shim_files = {
        APP_ROOT / "services" / "strategy_engine.py",
        APP_ROOT / "services" / "strategy_modules.py",
        APP_ROOT / "services" / "pro_analysis.py",
    }
    offenders: list[str] = []
    for path in APP_ROOT.rglob("*.py"):
        if path in shim_files:
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if pattern.match(line):
                offenders.append(f"{path.relative_to(APP_ROOT)}:{number}: {line.strip()}")

    assert offenders == []
