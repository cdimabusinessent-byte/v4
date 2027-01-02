from datetime import datetime

from pydantic import BaseModel, Field


class TradeRead(BaseModel):
    id: int
    symbol: str
    signal_symbol: str | None
    execution_symbol: str | None
    side: str
    quantity: float
    price: float
    quote_amount: float
    rsi_value: float
    signal: str
    status: str
    exchange_order_id: str | None
    realized_pnl: float | None
    realized_pnl_pct: float | None
    outcome: str | None
    is_dry_run: bool
    notes: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class MLTrainRequest(BaseModel):
    min_samples: int = 40
    epochs: int = 250
    learning_rate: float = 0.15
    validation_size: float = 0.2
    random_state: int = 42


class MLPredictRequest(BaseModel):
    rsi_norm: float
    confidence: float
    momentum_5: float
    momentum_20: float
    volatility_20: float
    atr_pct: float
    strategy_count_norm: float


class ProAnalysisRequest(BaseModel):
    symbols: list[str] | None = None
    account_size: float | None = None
    risk_tolerance: str = "MEDIUM"
    trading_style: str = "DAY TRADING"


class ProAnalysisExecuteRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    account_size: float | None = None
    risk_tolerance: str = "MEDIUM"
    trading_style: str = "DAY TRADING"


class StrategyScorecardCreateRequest(BaseModel):
    evaluation_stage: str
    strategy_returns: list[float] = Field(min_length=2)
    portfolio_returns: list[float] | None = Field(default=None, min_length=2)
    candidate_weight: float = Field(default=0.10, ge=0.0, le=1.0)
    turnover: float = Field(default=0.0, ge=0.0)
    transaction_costs: float = Field(default=0.0, ge=0.0)
    periods_per_year: int = Field(default=252, ge=1)
    metadata: dict[str, object] = Field(default_factory=dict)


class StrategyLifecycleTransitionRequest(BaseModel):
    target_stage: str
    reason: str = Field(min_length=1, max_length=1000)


class EmergencyStopUpdateRequest(BaseModel):
    enabled: bool
    reason: str = Field(min_length=1, max_length=1000)


class PortfolioBacktestRequest(BaseModel):
    symbols: list[str] = Field(min_length=2)
    history_limit: int = Field(default=1000, gt=60, le=10000)
    initial_balance: float = Field(default=1000.0, gt=0)


class ExecutionCostObservationRequest(BaseModel):
    provider: str = Field(min_length=1, max_length=20)
    execution_symbol: str = Field(min_length=1, max_length=32)
    session_label: str | None = Field(default=None, max_length=20)
    spread_bps: float = Field(ge=0.0)
    slippage_bps: float = Field(ge=0.0)
    fee_bps: float = Field(ge=0.0)
    source: str = Field(default="MANUAL_TCA_IMPORT", min_length=1, max_length=40)


class ResearchIngestRequest(BaseModel):
    evaluation_stage: str
    market_data_symbol: str | None = Field(default=None, max_length=32)
    history_limit: int = Field(default=1000, gt=60, le=10000)
    initial_balance: float = Field(default=1000.0, gt=0)
    portfolio_returns: list[float] | None = Field(default=None, min_length=2)


class Mt5ProfileCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    owner_id: str | None = Field(default=None, min_length=1, max_length=64)
    login: int = Field(gt=0)
    password: str = Field(min_length=1, max_length=255)
    server: str = Field(min_length=1, max_length=100)
    terminal_path: str | None = Field(default=None, max_length=255)
    worker_host_id: str | None = Field(default=None, max_length=64)
    primary_symbol: str | None = Field(default=None, max_length=32)
    symbols: list[str] = Field(default_factory=list)
    volume_lots: float = Field(default=0.01, gt=0)
    set_active: bool = False
    # Optional link to a strategy config row. The live profile path only
    # honors it when it points at the active Beacon default; a user paper
    # config id is refused (see Mt5ProfileService.create_profile).
    strategy_config_id: int | None = Field(default=None, gt=0)


class Mt5ProfileUpdateRequest(BaseModel):
    """Partial update for a saved MT5 profile. Omitted fields keep their value."""

    label: str | None = Field(default=None, min_length=1, max_length=100)
    login: int | None = Field(default=None, gt=0)
    password: str | None = Field(default=None, min_length=1, max_length=255)
    server: str | None = Field(default=None, min_length=1, max_length=100)
    terminal_path: str | None = Field(default=None, max_length=255)
    worker_host_id: str | None = Field(default=None, max_length=64)
    primary_symbol: str | None = Field(default=None, max_length=32)
    symbols: list[str] | None = None
    volume_lots: float | None = Field(default=None, gt=0)


class Mt5ProfileActivateRequest(BaseModel):
    owner_id: str | None = Field(default=None, min_length=1, max_length=64)


class OwnerScopedRequest(BaseModel):
    owner_id: str | None = Field(default=None, min_length=1, max_length=64)


class MobileAuthRegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=255)
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    device_name: str | None = Field(default=None, max_length=120)
    referral_code: str | None = Field(default=None, max_length=40)


class MobileAuthLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=255)
    device_name: str | None = Field(default=None, max_length=120)
    # Optional workspace choice. Without it the session opens the person's
    # home workspace. A person may also belong to invited workspaces.
    tenant_id: str | None = Field(default=None, max_length=64)
    # Web sign-in probe: check the password and return the workspace list
    # only. No session is created, so the picker can show names after the
    # password passes without opening a throwaway session.
    workspaces_only: bool = False
    # Optional MFA code (TOTP or recovery code) for accounts with MFA enabled.
    mfa_code: str | None = Field(default=None, max_length=32)
