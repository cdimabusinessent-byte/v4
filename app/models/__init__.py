from __future__ import annotations

from .tenancy import Base, Tenant, TenantMembership, TenantAuditEvent, TenantPrivacyRequest, TenantEntitlement, TenantRuntimeState, TenantCommand
from .billing import BillingWebhookEvent, CreditBucket, CreditPack, CreditTransaction, Invoice, Plan, ReferralAttribution, ReferralCode, ReferralReward, Subscription, UsageCounter
from .trading import Trade, SignalJournal, PositionManagementState
from .mt5 import Mt5Profile, Mt5ExecutionJob, Mt5WorkerLease, Mt5ProfileRiskOverride, TenantRiskDefault
from .users import AppUser, MobileSession, AuthRateLimitEntry
from .identity import PasswordResetToken, RegistrationInvite
from .mfa import MfaCredential, MfaChallenge
from .risk import RiskControlState, RiskControlEvent, AccountRiskLedger, RiskDecisionRecord, RiskHistorySnapshot
from .strategy import StrategyConfig, StrategyRegistry, StrategyScorecard, StrategyTradeAttribution, ResearchExperiment, TenantStrategyScorecard
from .paper import PaperAccount, PaperLedgerEntry, PaperShareLink
from .goal import TenantGoal
from .signal_ticket import ExternalSignalTicket
from .execution import ExecutionRequest, BrokerFillJournal, BrokerPositionJournal, ExecutionCostObservation, ExecutionCostProfile
from .members import TenantInvite
from .api_keys import PersonalApiKey
from .notifications import AlertRule, NotificationPreference, TenantNotification
from .operations import OperationalEvent, DeploymentEvidence, AlertDelivery, RestoreDrillRecord, SecretRotationRecord
from .push import PushNotification, PushNotificationDelivery, PushSubscription
from .macro import MacroSnapshot
from .intelligence import (
    CurrencyStrengthSnapshot,
    EconomicEvent,
    HistoricalEventReaction,
    MarketCandleCache,
    IntelligenceSource,
    IntelligenceSourceHealth,
    IntelligenceUserPreference,
    MarketAnomaly,
    MarketNews,
)
from .ai_credentials import AiCredential
from .strategy_assistant import StrategyAssistantConversation, StrategyAssistantMessage
from .leaderboard import LeaderboardEntry
from .ai_companion import (
    AiConversation,
    AiCourseProgress,
    AiIdempotencyKey,
    AiLearningProgress,
    AiMessage,
    AiQuizResult,
    AiUsageRecord,
    AiUserPreference,
)

__all__ = [
    "Base",
    # Tenancy
    "Tenant",
    "TenantMembership",
    "TenantAuditEvent",
    "TenantPrivacyRequest",
    "TenantEntitlement",
    "TenantRuntimeState",
    "TenantCommand",
    "TenantInvite",
    "PersonalApiKey",
    "TenantNotification",
    "NotificationPreference",
    "AlertRule",
    # Billing
    "Plan",
    "Subscription",
    "UsageCounter",
    "CreditBucket",
    "CreditPack",
    "CreditTransaction",
    "ReferralCode",
    "ReferralAttribution",
    "ReferralReward",
    # Trading
    "Trade",
    "SignalJournal",
    "PositionManagementState",
    # MT5
    "Mt5Profile",
    "Mt5ExecutionJob",
    "Mt5WorkerLease",
    "Mt5ProfileRiskOverride",
    "TenantRiskDefault",
    # Users
    "AppUser",
    "MobileSession",
    "AuthRateLimitEntry",
    "PasswordResetToken",
    "RegistrationInvite",
    "MfaCredential",
    "MfaChallenge",
    # Risk
    "RiskControlState",
    "RiskControlEvent",
    "AccountRiskLedger",
    "RiskDecisionRecord",
    "RiskHistorySnapshot",
    # Strategy
    "StrategyConfig",
    "TenantStrategyScorecard",
    "StrategyRegistry",
    "StrategyScorecard",
    "StrategyTradeAttribution",
    "ResearchExperiment",
    # Execution
    "ExecutionRequest",
    "BrokerFillJournal",
    "BrokerPositionJournal",
    "ExecutionCostObservation",
    "ExecutionCostProfile",
    # Paper ledger
    "PaperAccount",
    "PaperLedgerEntry",
    "PaperShareLink",
    "TenantGoal",
    "ExternalSignalTicket",
    # Operations
    "OperationalEvent",
    "DeploymentEvidence",
    "AlertDelivery",
    "RestoreDrillRecord",
    "SecretRotationRecord",
    # Push
    "PushNotification",
    "PushNotificationDelivery",
    "PushSubscription",
    # Macro
    "MacroSnapshot",
    "IntelligenceSource",
    "IntelligenceSourceHealth",
    "IntelligenceUserPreference",
    "MarketNews",
    "EconomicEvent",
    "HistoricalEventReaction",
    "MarketCandleCache",
    "CurrencyStrengthSnapshot",
    "MarketAnomaly",
    "AiCredential",
    # AI Companion
    "AiConversation",
    "AiIdempotencyKey",
    "AiMessage",
    "AiUserPreference",
    "AiUsageRecord",
    "AiLearningProgress",
    "AiQuizResult",
    "AiCourseProgress",
    # Strategy assistant
    "StrategyAssistantConversation",
    "StrategyAssistantMessage",
    "LeaderboardEntry",
]