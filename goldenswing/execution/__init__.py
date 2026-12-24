"""GoldenSwing execution layer (Phase 8).

Risk guards that can refuse but never trade (persisted, latching),
a never-round-up lot sizer, two executors behind one interface —
PaperExecutor (bar-driven simulation, works anywhere) and
MT5Executor (the official MetaTrader5 Python library on a Windows
host with an active terminal; imported lazily) — the Phase-2 exit
stepper shared by both, the append-only trade journal + performance
book (the learning loop), the alerts CallbackHandler implementation,
and the live runner.

Nothing in this package imports MetaTrader5 at module level.

Exports are lazy (battery85): importing a light submodule
(``execution.coverage_depth`` from the signal-web page build)
dragged manager/runner/backtest/intelligence — 313 regex
compiles, ~3s cold — into a page build whose flood bound is
3.0s.  Each export loads its owning submodule on first
access and caches in the package namespace, so
``from goldenswing.execution import MT5Executor`` and
attribute access behave exactly as the eager imports did.
"""
from __future__ import annotations

import importlib as _importlib

_EXPORTS = {
    "ExecutionCallbackHandler": "callbacks",
    "AccountState": "executor",
    "Executor": "executor",
    "OrderRequest": "executor",
    "OrderResult": "executor",
    "Position": "executor",
    "PerformanceBook": "learning",
    "TradeJournal": "learning",
    "export_training_data": "learning",
    "ExitEvent": "manager",
    "ExitStepper": "manager",
    "TrackedPosition": "manager",
    "MT5Executor": "mt5",
    "MT5Unavailable": "mt5",
    "CloseRecord": "paper",
    "PaperExecutor": "paper",
    "GuardDecision": "risk",
    "RiskConfig": "risk",
    "RiskGuards": "risk",
    "SizingResult": "risk",
    "SymbolSpec": "risk",
    "gold_spec": "risk",
    "size_position": "risk",
    "ForecasterScorer": "runner",
    "LiveRunner": "runner",
    "RunnerConfig": "runner",
}

__all__ = [
    "AccountState", "CloseRecord", "ExecutionCallbackHandler", "Executor",
    "ExitEvent", "ExitStepper", "ForecasterScorer", "GuardDecision",
    "LiveRunner", "MT5Executor", "MT5Unavailable", "OrderRequest",
    "OrderResult", "PaperExecutor", "PerformanceBook", "Position",
    "RiskConfig", "RiskGuards", "RunnerConfig", "SizingResult",
    "SymbolSpec", "TradeJournal", "TrackedPosition", "export_training_data",
    "gold_spec", "size_position",
]


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}")
    value = getattr(
        _importlib.import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
