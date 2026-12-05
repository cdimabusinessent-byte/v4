from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


# All models in this module are duplicates for backward compatibility.
# The actual definitions are in their respective domain modules.
# This module exists only for backward compatibility imports.

# ExecutionCostObservation is defined in execution.py
# ExecutionCostProfile is defined in execution.py
# AlertDelivery is defined in operations.py
# RestoreDrillRecord is defined in operations.py
# SecretRotationRecord is defined in operations.py
# PositionManagementState is defined in trading.py