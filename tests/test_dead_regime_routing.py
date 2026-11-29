"""Survey finding 3.3 (remainder): the dead regime module is gone.

``goldenswing/system/regime.py`` held a second regime router: a regime
-> config table plus ``route_signal`` (gate a signal by regime) and
``hierarchical_filter`` (strict D1/H1 post-filter, docstring claiming
"+7.6%" proven). Lane 16 removed the router (the table, the gate, the
post-filter, ``RegimeConfig``) and kept ``Regime`` + ``classify_regime``
as a spare. The spare was dead too: its only caller was the removed
``route_signal``, and nothing in the package ever imported the module.
This lane removes the module and the whole ``goldenswing/system/``
package (its ``__init__.py`` was a one-line docstring and nothing
imported the package at all).

NOTE on the survey's "classify_regime is live" line: the live calls the
survey cited (mt5_runner.py, then :8579/:11338) resolve to
``goldenswing.live.regime.classify_regime`` — the bedrock five-axis
classifier imported at mt5_runner.py:174, taking bars — NOT this
module's ``MarketState`` classifier. The system classifier is deleted,
not wired live; the live path's regime brain is the bedrock one.

NOTE on scripts/: three research scripts
(``scripts/test_hybrid_system.py``, ``scripts/test_lecture_system.py``,
``scripts/test_v2_confluence.py``) import the removed
``hierarchical_filter``. They have been broken since lane 16 shipped
(``ImportError: cannot import name`` on the base) and nothing runs
them; they are left untouched here — deleting research scripts is a
separate decision, not part of removing the module.

These tests pin that shape:
- the three dead router names + RegimeConfig are gone from the package
  and from the tests;
- the ``system`` package itself is gone, and no reference to the
  system module remains in goldenswing/ or tests/;
- the live path is untouched: mt5_runner.py still imports its
  classify_regime from live.regime.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDENSWING = REPO_ROOT / "goldenswing"

_DEAD_NAMES = ("route_signal", "hierarchical_filter", "REGIME_ROUTING",
               "RegimeConfig")

# Strings that would reference the deleted system module. The bare
# name ``classify_regime`` is deliberately NOT in this list: the live
# bedrock classifier has the same name and is called all over the
# live path.
_MODULE_REFS = ("system.regime", "goldenswing.system")


def _dead_name_hits():
    hits = []
    for path in sorted(GOLDENSWING.rglob("*.py")):
        text = path.read_text()
        for name in _DEAD_NAMES:
            if re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])",
                         text):
                hits.append(f"{path.relative_to(REPO_ROOT)}: {name}")
    return hits


def _module_ref_hits():
    hits = []
    for root in (GOLDENSWING, REPO_ROOT / "tests"):
        for path in sorted(root.rglob("*.py")):
            if path.name == Path(__file__).name:
                continue
            text = path.read_text()
            for ref in _MODULE_REFS:
                if ref in text:
                    hits.append(f"{path.relative_to(REPO_ROOT)}: {ref}")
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


def test_system_regime_module_is_gone():
    """The whole goldenswing/system/ package is deleted."""
    assert not (GOLDENSWING / "system").exists()


def test_no_reference_to_system_regime_module():
    """No reference to the deleted system module in goldenswing/ or tests/."""
    assert _module_ref_hits() == []


def test_live_classify_regime_still_comes_from_live_regime():
    """The live path's classify_regime is the bedrock one, untouched."""
    runner = (GOLDENSWING / "execution" / "mt5_runner.py").read_text()
    assert "from ..live.regime import classify_regime" in runner
    assert "system.regime" not in runner
