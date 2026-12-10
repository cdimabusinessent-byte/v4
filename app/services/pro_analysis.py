"""Compatibility re-exports for the professional analysis service.

The implementation lives in ``app.domain.analysis``. This module stays importable so
existing imports keep working; see Step 4 of the dedupe plan before adding anything here.
"""

from __future__ import annotations

from app.domain.analysis import ProfessionalAnalysisService
from app.domain.analysis.timeframes.base import TimeframeAnalysis

__all__ = ["ProfessionalAnalysisService", "TimeframeAnalysis"]
