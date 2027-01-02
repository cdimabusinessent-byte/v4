from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE_PATH = PROJECT_ROOT / ".env"
ENV_LOCAL_PATH = PROJECT_ROOT / ".env.local"

# Candle timeframes the strategy engine and market data feeds support.
STRATEGY_TIMEFRAMES: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")

# Public symbol used when no trading symbol is configured (e.g. paper charts).
PUBLIC_FALLBACK_SYMBOL = "BTCUSDT"


class Settings(BaseSettings):
    """Flat settings class with nested organization for code clarity."""
    
    # App settings
    app_name: str = "Beacon"
    environment: str = "development"
    control_api_key: str = ""
    control_allowed_ips: str = "127.0.0.1,::1,testclient"
    trusted_hosts: str = "127.0.0.1,localhost,testserver,testclient"
    cors_allowed_origins: str = ""
    cors_allowed_origin_regex: str = ""
    cors_allow_credentials: bool = True
    https_redirect_enabled: bool = False
    gzip_minimum_size: int = 500
    live_trading_armed: bool = False
    allowed_live_environments: str = "production,live,production-live"
    startup_self_check_required: bool = True
    enabled_strategies: str = (
        "trend-following,breakout,scalping,mean-reversion,momentum,"
        "smart-money-concepts,grid,sentiment-bias,pattern-heuristic,multi-timeframe-confluence,"
        "rsi-signal,rsi-signal-gbpusdz,rsi-signal-usdjpyz,rsi-signal-audusdz,"
        "rsi-signal-usdcadz,rsi-signal-nzdusdz,rsi-signal-usdchfz"
    )
    # Runtime strategy config resolved from strategy_configs (item 14, Step 6).
    # Empty / None means "use enabled_strategies above", so local single-user
    # mode and old tests keep working with no config row.
    strategy_config_id: int | None = None
    strategy_config_track: str = ""
    strategy_config_name: str = ""
    # JSON mapping of strategy name -> parameters, from the active config row.
    strategy_parameters_json: str = "{}"
    # "live" = order path may use this config. "paper" = the config is a user
    # paper config and the order path must stay simulated (never broker).
    strategy_runtime_mode: str = "live"

    # Database settings
    database_url: str = "sqlite:///./beacon.db"
    database_run_migrations_on_startup: bool = True
    production_postgresql_required: bool = True

    # External API settings
    binance_api_key: str = ""
    binance_api_secret: str = ""
    binance_base_url: str = "https://api.binance.com"
    binance_http_trust_env: bool = True
    coinbase_base_url: str = "https://api.exchange.coinbase.com"
    coinbase_http_trust_env: bool = True
    kraken_base_url: str = "https://api.kraken.com"
    kraken_http_trust_env: bool = True
    okx_base_url: str = "https://www.okx.com"
    okx_http_trust_env: bool = True
    market_data_provider: str = "auto"
    market_data_symbol: str = ""

    # Market data licence confirmation (TODO item 9). Each provider stays off
    # in multi-tenant use until its licence is confirmed. Single-tenant use
    # keeps the current behaviour. The legal review itself is a human task.
    saas_multi_tenant: bool = False
    market_data_multi_tenant: bool | None = None
    market_data_licence_fail_closed: bool = True
    market_data_licence_confirmed_binance: bool = False
    market_data_licence_confirmed_coinbase: bool = False
    market_data_licence_confirmed_kraken: bool = False
    market_data_licence_confirmed_okx: bool = False
    market_data_licence_confirmed_mt5: bool = False
    market_data_licence_confirmed_exness: bool = False
    # Exness Trader API (market data). The API key must have the "Trading"
    # scope and the account must be linked to it, otherwise requests fail
    # with 403 AUTH_PERMISSION_DENIED.
    exness_account_id: str = ""
    exness_api_key: str = ""
    exness_private_key: str = ""
    exness_gateway_host: str = ""
    execution_provider: str = "binance"

    # AI strategy drafting (item 20). Server-side keys only.
    ai_api_key: str = ""
    ai_model_id: str = ""
    ai_api_url: str = ""

    # Trading settings
    trading_symbol: str = "BTCUSDT"
    candle_interval: str = "1h"
    strategy_candle_mode: str = ""
    candle_limit: int = 150
    rsi_period: int = 14
    rsi_buy_threshold: float = 30.0
    rsi_sell_threshold: float = 70.0
    trade_amount_usdt: float = 50.0
    dry_run: bool = True
    signal_engine_key: str = "v2"
    strategy_execution_mode: str = "all"
    single_strategy_name: str = ""
    signal_min_confidence_v2: float = 0.45
    signal_min_confidence_rsi: float = 0.45
    signal_min_confidence_ema: float = 0.45

    auto_trading_enabled: bool | None = None
    poll_interval_seconds: int = 300
    reconciliation_enabled: bool = False
    reconciliation_interval_seconds: int = 120
    stale_market_data_seconds: int = 900

    request_timeout_seconds: float = 10.0
    market_data_total_timeout_seconds: float = 15.0
    # Time limit for the market snapshot a signed-in page renders with.
    # A slow provider must not hold up the page.
    page_snapshot_timeout_seconds: float = 3.0
    fee_rate: float = 0.001
    # Paper fill simulation (TODO item 19): spread, adverse slippage and swap.
    paper_spread_bps: float = 5.0
    paper_slippage_bps: float = 3.0
    paper_swap_rate_daily: float = 0.00002
    news_sentiment_bias: str = "0"

    # Macro fundamental bias (plan point 1). Free sources: US Treasury real
    # yield XML (no key) and FRED series CSV/API (free key optional). When
    # macro_bias_enabled is false, sentiment-bias keeps the manual input.
    macro_bias_enabled: bool = False
    macro_refresh_interval_seconds: int = 21600
    fred_api_key: str = ""
    macro_data_ttl_minutes: int = 360
    macro_http_timeout_seconds: float = 10.0
    macro_bias_weight: float = 0.5
    macro_series_breakeven: str = "T10YIE"
    macro_series_cpi: str = "CPIAUCSL"
    macro_series_fed_funds: str = "DFF"
    macro_series_dollar: str = "DTWEXBGS"
    macro_dxy_proxy: str = "FRED DTWEXBGS (broad dollar index proxy)"
    macro_changes_window_bars: int = 20
    macro_fed_change_window_bars: int = 90
    macro_fomc_stand_aside_hours: float = 24.0

    # Market Intelligence Engine (docs/MARKET_INTELLIGENCE_ENGINE_PLAN.md).
    # Disabled by default. The engine writes only its own rows and never sits
    # on the order path. Secrets stay in env only.
    intelligence_enabled: bool = False
    intelligence_refresh_seconds: int = 300
    intelligence_news_retention_days: int = 90
    intelligence_anomaly_retention_days: int = 90
    intelligence_source_health_retention_days: int = 30
    intelligence_snapshot_retention_days: int = 30
    intelligence_source_timeout_seconds: float = 15.0
    intelligence_source_max_retries: int = 2
    intelligence_source_poll_seconds: int = 900
    intelligence_ai_enabled: bool = False
    intelligence_ai_daily_tokens: int = 20000
    intelligence_ai_min_confidence: float = 0.55
    intelligence_event_window_minutes_before: int = 60
    intelligence_event_window_minutes_after: int = 60
    intelligence_anomaly_cooldown_minutes: int = 30
    intelligence_notification_throttle_minutes: int = 60
    intelligence_calendar_provider: str = "manual"
    # Analysis limits: one slow pair read cannot block the refresh pass.
    intelligence_analysis_enabled: bool = True
    # MT5 is the market data on deployment, so the analysis may read it. The
    # client holds one process lock around each session.
    intelligence_analysis_allow_mt5: bool = True
    # The worker writes candles here and the web process reads them, so the
    # analysis needs no broker session of its own.
    intelligence_candle_cache_enabled: bool = True
    intelligence_candle_cache_max_age_seconds: int = 900
    intelligence_candle_cache_interval_seconds: int = 240
    intelligence_analysis_pair_timeout_seconds: float = 4.0
    intelligence_analysis_budget_seconds: float = 45.0
    intelligence_analysis_max_pairs: int = 28
    intelligence_news_sources: str = ""
    intelligence_calendar_api_key: str = ""
    intelligence_user_agent_contact: str = "ops@beacon.local"
    intelligence_contact_email: str = ""
    intelligence_contact: str = ""
    intelligence_collector_contact: str = ""
    intelligence_user_agent: str = ""

    # Position exit plan. These values are read when a position opens and saved
    # in position_management_state.policy_json. An open position keeps the values
    # it started with when these settings change later.
    use_auto_exit_plan: bool = True
    break_even_r: float = 1.0
    partial_target_r: float = 2.0
    partial_fraction: float = 0.5
    trailing_distance_r: float = 1.0
    maximum_holding_minutes: int = 1440
    trailing_mode: str = "r"
    trend_break_exit_enabled: bool = False
    # File that keeps values saved from the trade management settings page.
    # Empty means the project root trading_settings.json file.
    trading_settings_path: str = ""
    # File that keeps the FVG execution toggle. Empty means data/fvg_execution.json
    # under the project root.
    fvg_execution_state_path: str = ""

    backtest_spread_bps: float = 5.0
    backtest_slippage_bps: float = 3.0
    backtest_latency_bars: int = 1
    backtest_partial_fill_min_pct: float = 60.0
    backtest_train_pct: float = 60.0
    backtest_validation_pct: float = 20.0
    backtest_walk_forward_steps: int = 4
    backtest_monte_carlo_paths: int = 200
    backtest_random_seed: int = 42

    # Central reward-to-risk floor for directional entries (plan point 4).
    min_reward_risk_ratio: float = 2.0

    strategy_min_confidence_threshold: float = 0.5
    strategy_side_confidence_thresholds_enabled: bool = False
    strategy_min_confidence_threshold_buy: float = 0.6
    strategy_min_confidence_threshold_sell: float = 0.3
    backtest_empirical_cost_min_samples: int = 20
    strategy_governance_min_samples: int = 30
    tenant_scorecard_min_closed_trades: int = 30
    strategy_governance_min_profit_factor: float = 1.05
    strategy_governance_max_drawdown_pct: float = 20.0
    strategy_governance_min_marginal_sharpe_delta: float = 0.0
    strategy_governance_max_correlation: float = 0.85
    strategy_governance_max_drawdown_increase_pct: float = 2.0

    # MT5 settings
    mt5_terminal_path: str = r"C:\Program Files\MetaTrader 5\terminal64.exe"
    # Root folder for per-profile MT5 terminals on one Windows host (TODO item 2).
    # Each active profile gets C:\<root>\<tenant_id>\profile-<profile_id>\terminal64.exe.
    mt5_terminal_root: str = ""
    # Clean MetaTrader 5 install folder used to provision per-profile terminals.
    # Copy from a never-logged-in install. Empty disables auto-provisioning.
    mt5_terminal_template: str = ""
    # Auto-provision missing terminal folders before a worker starts.
    mt5_terminal_auto_provision: bool = True
    mt5_worker_host_id: str = ""
    mt5_profile_encryption_key: str = ""
    mt5_runtime_owner_id: str = "local"
    mt5_execution_mode: str = "direct"
    mt5_worker_poll_seconds: int = 5
    mt5_worker_claim_timeout_seconds: int = 120
    mt5_eager_startup_checks_enabled: bool = False
    mt5_operation_timeout_seconds: float = 12.0
    mt5_operation_max_retries: int = 2
    mt5_operation_retry_backoff_seconds: float = 1.0
    # How long a read waits for the shared MT5 session. 0 means auto:
    # twice the operation timeout, between 1 and 30 seconds.
    mt5_session_lock_timeout_seconds: float = 0.0

    mt5_login: int = 0
    mt5_password: str = ""
    mt5_server: str = ""
    mt5_symbol: str = "BTCUSDz"
    mt5_symbols: str = ""
    mt5_live_order_symbol_toggle_enabled: bool = False
    mt5_live_order_toggle_symbols: str = ""
    mt5_live_order_enabled_symbols: str = ""
    mt5_volume_lots: float = 0.01
    mt5_symbol_volumes_json: str = "{}"
    session_filter_json: str = "{}"
    mt5_deviation: int = 20
    mt5_magic: int = 20260318

    # Execution pair limits. A plan may override this value.
    max_execution_pairs: int = 2

    # SaaS settings
    saas_auth_required: bool = True
    saas_registration_enabled: bool = False
    saas_registration_invite_required: bool = False
    saas_cookie_name: str = "beacon_session"
    saas_cookie_secure: bool = False
    saas_csrf_signing_key: str = ""
    # Web push. The public key is safe to send to the browser; the private key is a secret.
    push_vapid_public_key: str = ""
    push_vapid_private_key: str = ""
    push_vapid_subject: str = "mailto:ops@localhost"
    saas_worker_lease_seconds: int = 60
    legacy_control_api_enabled: bool = True
    saas_platform_admin_enabled: bool = False

    mobile_session_days: int = 30
    mobile_max_active_sessions_per_user: int = 5
    mobile_session_retention_days: int = 7
    mobile_auth_rate_limit_window_seconds: int = 60
    mobile_auth_rate_limit_max_attempts: int = 10

    # Billing. Every gateway is optional; a gateway opens when its keys are set.
    billing_enabled: bool = False
    billing_provider: str = "stripe"
    billing_public_url: str = ""
    billing_trial_days: int = 14
    billing_dunning_grace_days: int = 7
    billing_maintenance_interval_seconds: int = 3600
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_portal_return_url: str = ""
    paystack_secret_key: str = ""
    paystack_webhook_secret: str = ""
    paystack_base_url: str = "https://api.paystack.co"
    coinbase_commerce_api_key: str = ""
    coinbase_commerce_webhook_secret: str = ""
    coinbase_commerce_base_url: str = "https://api.commerce.coinbase.com"
    custom_gateway_name: str = "Custom gateway"
    custom_gateway_checkout_url: str = ""
    custom_gateway_portal_url: str = ""
    custom_gateway_api_key: str = ""
    custom_gateway_webhook_secret: str = ""
    custom_gateway_webhook_header: str = "X-Beacon-Signature"
    custom_gateway_redirect_key: str = "url"

    # User-supplied signal tickets (docs/USER_SIGNAL_EXECUTION_PLAN.md).
    # Version 1 is off by default until the ticket path and gate are built.
    manual_signal_execution_enabled: bool = False
    manual_signal_ticket_ttl_minutes: int = 5
    manual_signal_max_spread_pct: float = 0.05
    manual_signal_max_drift_pct: float = 0.10
    manual_signal_default_risk_pct: float = 0.5
    manual_signal_max_lots: float = 1.0

    # Risk settings
    risk_max_spread_pips: float = 0.0
    risk_daily_loss_limit_pct: float = 3.0
    risk_daily_loss_kill_switch_pct: float = 4.0
    risk_weekly_loss_limit_pct: float = 6.0
    risk_total_drawdown_limit_pct: float = 10.0
    risk_max_consecutive_losses: int = 5
    risk_mt5_per_trade_pct: float = 0.5
    # Hard cap on risk per trade. A larger risk setting is rejected at sizing.
    risk_max_per_trade_pct: float = 1.0
    risk_mt5_max_active_positions: int = 5
    strict_no_reentry_enabled: bool = True
    strict_candle_close_enabled: bool = False
    risk_min_seconds_between_trades: int = 0
    risk_max_quote_exposure_pct: float = 0.0
    risk_max_loss_per_trade_pct: float = 0.0
    risk_max_position_size_quote: float = 0.0
    risk_max_portfolio_exposure_quote: float = 0.0
    risk_max_concurrent_positions: int = 0
    risk_max_spread_pct: float = 0.0
    risk_max_slippage_pct: float = 0.0
    risk_correlation_cap: float = 0.0
    risk_portfolio_var_limit_pct: float = 0.0
    risk_portfolio_es_limit_pct: float = 0.0
    risk_max_marginal_var_increase_pct: float = 0.5
    risk_var_confidence: float = 0.95
    risk_var_lookback_candles: int = 120
    risk_volatility_target_pct: float = 0.0
    risk_vol_lookback_candles: int = 30

    # Strategy assistant (chat history, BYOK through AiCredentialService).
    # The assistant can propose a paper draft but never places orders.
    strategy_assistant_daily_messages: int = 50
    strategy_assistant_rate_limit_per_minute: int = 10
    strategy_assistant_history_turns: int = 10
    strategy_assistant_max_chars: int = 2000

    # Opt-in paper leaderboard (TODO item 16). Off until explicit consent.
    leaderboard_min_closed_trades: int = 30
    leaderboard_min_entries: int = 5

    # AI news bias settings (OpenAI-compatible endpoint).
    ai_news_bias_enabled: bool = False
    ai_api_key: str = ""
    ai_model_id: str = ""
    ai_api_url: str = ""
    ai_http_timeout_seconds: float = 15.0

    # AI Companion (docs/AI_COMPANION_PLAN.md, Phase A). The model name and
    # endpoint come from configuration; no model name or price is hard-coded.
    # The companion never trades and never sits on the order path.
    ai_companion_enabled: bool = False
    ai_companion_model: str = ""
    ai_companion_model_fallback: str = ""
    ai_companion_api_url: str = ""
    ai_companion_api_key: str = ""
    ai_companion_timeout_seconds: float = 20.0
    ai_companion_max_output_tokens: int = 600
    ai_companion_history_turns: int = 8
    ai_companion_cache_seconds: int = 60
    ai_companion_daily_messages_paper: int = 10
    ai_companion_daily_messages_trader: int = 100
    ai_companion_daily_messages_desk: int = 400
    ai_companion_monthly_tokens_paper: int = 20000
    ai_companion_monthly_tokens_trader: int = 200000
    ai_companion_monthly_tokens_desk: int = 800000
    ai_companion_proactive_enabled: bool = False
    ai_companion_proactive_min_seconds: int = 3600

    # AI Companion voice (Phase G, OpenAI Audio API through the Beacon server).
    # Voice is off by default. Models, voices and limits are configurable; the
    # provider key stays on the server and never reaches the browser.
    ai_companion_voice_enabled: bool = False
    ai_companion_voice_provider: str = "openai"
    ai_companion_voice_api_url: str = ""
    ai_companion_voice_api_key: str = ""
    ai_companion_voice_stt_model: str = ""
    ai_companion_voice_tts_model: str = ""
    ai_companion_voice_timeout_seconds: float = 30.0
    ai_companion_voice_default: str = "alloy"
    ai_companion_voice_voices: str = "alloy,ash,ballad,coral,echo,fable,onyx,nova,sage,shimmer,verse,marin,cedar"
    ai_companion_voice_speed_min: float = 0.5
    ai_companion_voice_speed_max: float = 2.0
    ai_companion_voice_max_audio_bytes: int = 10_000_000
    ai_companion_voice_max_audio_seconds: int = 60
    ai_companion_voice_max_text_chars: int = 4096
    ai_companion_voice_daily_seconds_paper: int = 60
    ai_companion_voice_daily_seconds_trader: int = 300
    ai_companion_voice_daily_seconds_desk: int = 900
    ai_companion_voice_monthly_characters_paper: int = 3000
    ai_companion_voice_monthly_characters_trader: int = 30000
    ai_companion_voice_monthly_characters_desk: int = 90000

    # ML settings
    ml_enabled: bool = False
    ml_override_strategy: bool = False
    ml_auto_retrain_enabled: bool = False
    ml_retrain_interval_seconds: int = 3600
    ml_training_trade_limit: int = 2000
    ml_min_training_samples: int = 40
    ml_training_epochs: int = 250
    ml_learning_rate: float = 0.15
    ml_buy_probability_threshold: float = 0.58
    ml_sell_probability_threshold: float = 0.42
    ml_confirmation_threshold: float = 0.55
    ml_model_path: str = "./artifacts/ml_model.json"
    signal_model_path: str = "./artifacts/signal_model_v2.pkl"
    signal_engine_shadow_mode: bool = True
    signal_model_max_age_days: int = 30
    auto_trade_state_path: str = "./artifacts/auto_trade_disabled.json"

    # Pro Analysis settings
    pro_analysis_execution_enabled: bool = False
    pro_analysis_execution_min_vote_confidence: float = 0.68
    pro_analysis_execution_min_rr: float = 2.0
    pro_analysis_execution_trading_style: str = "DAY TRADING"
    pro_analysis_execution_risk_tolerance: str = "LOW"
    pro_analysis_execution_require_session_filter: bool = True
    pro_analysis_execution_disable_overlap: bool = False
    pro_analysis_execution_require_higher_timeframe_alignment: bool = True
    pro_analysis_execution_require_vwap_alignment: bool = True

    # Strategy-path session filter (plan point 6). Default off so behaviour
    # does not change until measured.
    strategy_session_filter_enabled: bool = False
    strategy_session_disable_overlap: bool = False
    # Free news calendar stand-aside window (plan point 6). Default off.
    news_stand_aside_enabled: bool = False
    news_stand_aside_minutes_before: int = 60
    news_stand_aside_minutes_after: int = 60
    news_high_impact_types: str = "FOMC,CPI,NFP"

    # Auto-suspend setups with negative expectancy (plan point 7).
    auto_suspend_enabled: bool = False
    auto_suspend_min_trades: int = 25
    auto_suspend_min_profit_factor: float = 1.0
    auto_suspend_net_expectancy_threshold: float = 0.0

    # Telegram settings
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_targets: str = ""
    telegram_send_hold: bool = True

    model_config = SettingsConfigDict(
        env_file=[str(ENV_FILE_PATH), str(ENV_LOCAL_PATH)],
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    def __init__(self, **values):
        has_field_overrides = any(not str(key).startswith("_") for key in values)
        if has_field_overrides and "_env_file" not in values:
            values["_env_file"] = None
        super().__init__(**values)

    @field_validator("mt5_login", mode="before")
    @classmethod
    def _normalize_mt5_login(cls, value: object) -> object:
        if value is None:
            return 0
        if isinstance(value, str) and not value.strip():
            return 0
        return value

    # ... rest of the properties and methods from the original config
    @property
    def has_live_credentials(self) -> bool:
        return bool(self.binance_api_key and self.binance_api_secret)

    @property
    def can_place_live_orders(self) -> bool:
        if self.dry_run:
            return False
        if self.effective_execution_provider == "mt5":
            return self.has_mt5_credentials
        return self.has_live_credentials

    @property
    def has_mt5_credentials(self) -> bool:
        return bool(self.mt5_login and self.mt5_password and self.mt5_server)

    @property
    def effective_execution_provider(self) -> str:
        return self.execution_provider.lower().strip() or "binance"

    @property
    def effective_market_data_provider(self) -> str:
        return self.market_data_provider.lower().strip() or "auto"

    @property
    def multi_tenant(self) -> bool:
        """True when this deployment serves more than one tenant."""
        if self.market_data_multi_tenant is not None:
            return bool(self.market_data_multi_tenant)
        return bool(self.saas_multi_tenant)

    @property
    def is_multi_tenant(self) -> bool:
        return self.multi_tenant

    def market_data_licence_confirmed(self, provider: str) -> bool:
        """Return True when a provider licence has been confirmed."""
        key = str(provider or "").strip().lower()
        field = f"market_data_licence_confirmed_{key}"
        return bool(getattr(self, field, False))

    def is_market_data_provider_allowed(self, provider: str, *, multi_tenant: bool | None = None) -> bool:
        """Fail closed in multi-tenant use unless the licence is confirmed."""
        key = str(provider or "").strip().lower()
        if key in {"", "auto", "none"}:
            return True
        if multi_tenant is None:
            multi_tenant = self.multi_tenant
        if not bool(multi_tenant):
            return True
        if not bool(getattr(self, "market_data_licence_fail_closed", True)):
            return True
        return self.market_data_licence_confirmed(key)

    def require_market_data_licence(self, provider: str, *, multi_tenant: bool | None = None) -> None:
        """Raise when a provider may not be used in this deployment."""
        if self.is_market_data_provider_allowed(provider, multi_tenant=multi_tenant):
            return
        try:
            from app.services.market_data_licence import MarketDataLicenceError
        except Exception:  # pragma: no cover - defensive import
            MarketDataLicenceError = ValueError  # type: ignore[misc]
        raise MarketDataLicenceError(
            f"Market data provider {provider!r} is not licensed for multi-tenant use. "
            "Confirm its licence before enabling it."
        )

    market_data_provider_licensed = is_market_data_provider_allowed
    is_market_data_provider_licensed = is_market_data_provider_allowed

    @property
    def effective_market_data_symbol(self) -> str:
        if self.market_data_symbol:
            return self.market_data_symbol
        if self.effective_market_data_provider == "mt5":
            return self.mt5_symbol
        if self.effective_market_data_provider == "exness":
            return self.trading_symbol
        if self.effective_market_data_provider == "coinbase":
            return _to_coinbase_product_id(self.trading_symbol)
        if self.effective_market_data_provider == "okx":
            return _to_dash_symbol(self.trading_symbol)
        if self.effective_market_data_provider == "kraken":
            return _to_kraken_symbol(self.trading_symbol)
        return self.trading_symbol

    @property
    def auto_market_data_priority(self) -> list[str]:
        priority = []
        # Prefer MT5 (the Exness terminal API) over the Exness REST gateway,
        # which currently returns 403 (insufficient scope) for this account.
        if self.has_mt5_credentials:
            priority.append("mt5")
        if self.exness_account_id and self.exness_api_key and self.exness_private_key and self.exness_gateway_host:
            priority.append("exness")
        priority.extend(["okx", "kraken", "coinbase", "binance"])
        return priority

    @property
    def effective_mt5_symbols(self) -> list[str]:
        if not self.mt5_symbols.strip():
            return [self.mt5_symbol] if str(self.mt5_symbol or "").strip() else []
        parsed = [item.strip() for item in self.mt5_symbols.split(",") if item.strip()]
        return parsed or ([self.mt5_symbol] if str(self.mt5_symbol or "").strip() else [])

    @property
    def effective_mt5_symbol_volumes(self) -> dict[str, float]:
        raw = getattr(self, "mt5_symbol_volumes_json", "") or ""
        if not str(raw).strip():
            return {}
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        result: dict[str, float] = {}
        for key, value in parsed.items():
            symbol = str(key).strip()
            if not symbol:
                continue
            if value is None or value is False or value == 0:
                continue
            try:
                result[symbol] = float(value)
            except (TypeError, ValueError):
                continue
        return result

    @property
    def effective_mt5_execution_mode(self) -> str:
        candidate = self.mt5_execution_mode.strip().lower()
        if candidate in {"direct", "queue"}:
            return candidate
        return "direct"

    @property
    def effective_mt5_live_order_toggle_symbols(self) -> list[str]:
        if not self.mt5_live_order_toggle_symbols.strip():
            return []
        return [item.strip() for item in self.mt5_live_order_toggle_symbols.split(",") if item.strip()]

    @property
    def effective_mt5_live_order_enabled_symbols(self) -> set[str]:
        if not self.mt5_live_order_enabled_symbols.strip():
            return set()
        return {item.strip() for item in self.mt5_live_order_enabled_symbols.split(",") if item.strip()}

    @property
    def effective_enabled_strategies(self) -> list[str]:
        parsed = [item.strip() for item in self.enabled_strategies.split(",") if item.strip()]
        return parsed

    @property
    def effective_strategy_candle_interval(self) -> str:
        candidate = (self.strategy_candle_mode or self.candle_interval or "1h").strip().lower()
        if candidate in STRATEGY_TIMEFRAMES:
            return candidate
        return "1h"

    @property
    def effective_control_allowed_ips(self) -> set[str]:
        return {item.strip() for item in self.control_allowed_ips.split(",") if item.strip()}

    @property
    def effective_allowed_live_environments(self) -> set[str]:
        return {item.strip().lower() for item in self.allowed_live_environments.split(",") if item.strip()}

    @property
    def effective_trusted_hosts(self) -> list[str]:
        return [item.strip() for item in self.trusted_hosts.split(",") if item.strip()]

    @property
    def effective_cors_allowed_origins(self) -> list[str]:
        return [item.strip() for item in self.cors_allowed_origins.split(",") if item.strip()]

    @property
    def control_api_key_is_configured(self) -> bool:
        return bool(self.control_api_key.strip())

    @property
    def effective_strategy_min_confidence_threshold(self) -> float:
        return min(max(float(self.strategy_min_confidence_threshold), 0.0), 1.0)

    @property
    def effective_strategy_min_confidence_threshold_buy(self) -> float:
        return min(max(float(self.strategy_min_confidence_threshold_buy), 0.0), 1.0)

    @property
    def effective_strategy_min_confidence_threshold_sell(self) -> float:
        return min(max(float(self.strategy_min_confidence_threshold_sell), 0.0), 1.0)

    @property
    def live_trading_enabled(self) -> bool:
        return self.can_place_live_orders and self.live_trading_armed

    @property
    def effective_pro_analysis_execution_trading_style(self) -> str:
        candidate = self.pro_analysis_execution_trading_style.strip().upper().replace("_", " ")
        if candidate in {"SCALPING", "DAY TRADING", "SWING"}:
            return candidate
        return "DAY TRADING"

    @property
    def effective_pro_analysis_execution_risk_tolerance(self) -> str:
        candidate = self.pro_analysis_execution_risk_tolerance.strip().upper()
        if candidate in {"LOW", "MEDIUM", "HIGH"}:
            return candidate
        return "LOW"

    def validate_live_trading_configuration(self) -> None:
        if not self.can_place_live_orders:
            return
        if not self.live_trading_armed:
            raise ValueError("Live trading requires LIVE_TRADING_ARMED=true.")
        if self.environment.lower() not in self.effective_allowed_live_environments:
            allowed = ", ".join(sorted(self.effective_allowed_live_environments))
            raise ValueError(
                f"Live trading is only allowed in these environments: {allowed}. Current environment: {self.environment}."
            )
        if self.production_postgresql_required and not self.database_url.lower().startswith(
            ("postgresql://", "postgresql+psycopg://")
        ):
            raise ValueError("Live production requires PostgreSQL; SQLite is restricted to research and development.")

    def validate_saas_configuration(self) -> None:
        if self.environment.lower() not in {"production", "live", "production-live"}:
            return
        if not self.saas_auth_required:
            raise ValueError("Production SaaS requires session authentication.")
        if not self.saas_cookie_secure:
            raise ValueError("Production SaaS session cookies must be Secure.")
        if len(self.saas_csrf_signing_key.strip()) < 32:
            raise ValueError("Production SaaS requires a CSRF signing key of at least 32 characters.")
        if self.saas_csrf_signing_key.strip() == "development-only-beacon-csrf-key":
            raise ValueError("Production SaaS must not use the development CSRF signing key.")
        if self.production_postgresql_required and not self.database_url.lower().startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("Production SaaS requires PostgreSQL for tenant row-level security.")
        if self.effective_mt5_execution_mode != "queue":
            raise ValueError("Production SaaS requires queued MT5 execution through isolated account workers.")
        if self.legacy_control_api_enabled:
            raise ValueError("Production SaaS requires LEGACY_CONTROL_API_ENABLED=false.")
        if self.billing_enabled and not self.billing_public_url.strip():
            raise ValueError("Production billing requires BILLING_PUBLIC_URL for checkout return links.")

    @property
    def telegram_is_configured(self) -> bool:
        return bool(self.effective_telegram_recipients)

    @property
    def effective_telegram_recipients(self) -> list[tuple[str, str]]:
        recipients: list[tuple[str, str]] = []

        raw_targets = self.telegram_targets.replace(";", ",")
        for item in [entry.strip() for entry in raw_targets.split(",") if entry.strip()]:
            token = ""
            chat_id = ""
            if "|" in item:
                token, chat_id = item.split("|", 1)
            elif ":" in item:
                token, chat_id = item.rsplit(":", 1)
            if token.strip() and chat_id.strip():
                recipients.append((token.strip(), chat_id.strip()))

        if self.telegram_bot_token.strip() and self.telegram_chat_id.strip():
            recipients.append((self.telegram_bot_token.strip(), self.telegram_chat_id.strip()))

        deduped: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for pair in recipients:
            if pair in seen:
                continue
            seen.add(pair)
            deduped.append(pair)
        return deduped


# Helper functions for symbol conversion
def _to_coinbase_product_id(symbol: str) -> str:
    if "-" in symbol:
        return symbol
    for quote in ("USDT", "USDC", "USD", "EUR", "GBP"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[: -len(quote)]
            return f"{base}-{quote}"
    return symbol


def _to_dash_symbol(symbol: str) -> str:
    if "-" in symbol:
        return symbol
    for quote in ("USDT", "USDC", "USD", "EUR", "GBP"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[: -len(quote)]
            return f"{base}-{quote}"
    return symbol


def _to_kraken_symbol(symbol: str) -> str:
    if "-" in symbol:
        symbol = symbol.replace("-", "")
    alias_map = {"BTC": "XBT"}
    for quote in ("USDT", "USD", "EUR", "GBP"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[: -len(quote)]
            kraken_base = alias_map.get(base, base)
            return f"{kraken_base}{quote}"
    return symbol


@lru_cache
def get_settings() -> Settings:
    return Settings()