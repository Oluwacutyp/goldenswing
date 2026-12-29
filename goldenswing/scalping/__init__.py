"""One-setup scalping department (bias -> 1m break -> proof).

No order path; live_allowed stays False. See one_setup.py.
"""
from .one_setup import (
    Bar, Guardrails, Plan, ReplayResult, ReplayTrade, ScalpConfig,
    evaluate, higher_timeframe_bias, live_allowed, position_size,
    replay, scan, zone_rejection,
)

__all__ = [
    "Bar", "Guardrails", "Plan", "ReplayResult", "ReplayTrade",
    "ScalpConfig", "evaluate", "higher_timeframe_bias",
    "live_allowed", "position_size", "replay", "scan",
    "zone_rejection",
]
