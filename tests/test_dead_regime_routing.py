"""Survey finding 3.3: route_signal / hierarchical_filter / REGIME_ROUTING
are dead — zero callers.

``goldenswing/system/regime.py`` held a second regime router: a regime
-> config table plus ``route_signal`` (gate a signal by regime) and
``hierarchical_filter`` (strict D1/H1 post-filter, docstring claiming
"+7.6%" proven). Nothing in the package ever called them — no
production caller, no test caller, no import of the module at all.
The whole table is dead, including its CHOP ``min_score=100.0``
"impossible" stand-aside. They are removed; ``RegimeConfig`` (which
existed only to serve the table) goes with them.

Kept, per the lane's scope: ``Regime`` and ``classify_regime`` in the
same module. NOTE on the survey's "classify_regime is live" line: the
live calls the survey cited (mt5_runner.py, then :8579/:11338) resolve
to ``goldenswing.live.regime.classify_regime`` — the bedrock five-axis
classifier imported at mt5_runner.py:174, taking bars — NOT this
module's ``MarketState`` classifier, whose only caller was the dead
``route_signal``. The system classifier is kept, not wired live; its
fate (remove the module vs. keep as a spare) is a separate decision.

These tests pin that shape:
- the three dead names + RegimeConfig are gone from the package;
- Regime + classify_regime still exist in system/regime.py;
- the live path is untouched: mt5_runner.py still imports its
  classify_regime from live.regime.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDENSWING = REPO_ROOT / "goldenswing"
SYSTEM_REGIME = GOLDENSWING / "system" / "regime.py"

_DEAD_NAMES = ("route_signal", "hierarchical_filter", "REGIME_ROUTING",
               "RegimeConfig")


def _dead_name_hits():
    hits = []
    for path in sorted(GOLDENSWING.rglob("*.py")):
        text = path.read_text()
        for name in _DEAD_NAMES:
            if re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])",
                         text):
                hits.append(f"{path.relative_to(REPO_ROOT)}: {name}")
    return hits


def test_dead_regime_router_names_are_gone_from_package():
    """No dead router name anywhere under goldenswing/."""
    assert _dead_name_hits() == []


def test_dead_regime_router_names_are_gone_from_tests():
    """No test references the removed names either."""
    tests = REPO_ROOT / "tests"
    hits = []
    for path in sorted(tests.rglob("*.py")):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text()
        for name in _DEAD_NAMES:
            if re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])",
                         text):
                hits.append(f"{path.relative_to(REPO_ROOT)}: {name}")
    assert hits == []


def test_system_regime_keeps_regime_and_classify():
    """Regime + classify_regime survive (kept per scope, not deleted)."""
    from goldenswing.system.regime import Regime, classify_regime

    assert Regime.CHOP.value == "chop"
    assert callable(classify_regime)


def test_live_classify_regime_still_comes_from_live_regime():
    """The live path's classify_regime is the bedrock one, untouched."""
    runner = (GOLDENSWING / "execution" / "mt5_runner.py").read_text()
    assert "from ..live.regime import classify_regime" in runner
    assert "system.regime" not in runner
