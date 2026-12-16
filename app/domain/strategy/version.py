"""Version of the strategy set, stored on every attribution row.

Bump this whenever a strategy threshold, filter or stop rule changes. Outcome
rows keep their own version, so a calibration never mixes trades from two
different rule sets. See ``STRATEGY_TUNING_GUIDE.md``.
"""

STRATEGY_SET_VERSION = "2026-12-10.23"
