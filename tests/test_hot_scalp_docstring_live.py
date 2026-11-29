"""Survey finding 3.5: Hot Scalp's docstring still said SHADOW-ONLY while live.

``goldenswing/live/hot_scalp.py:3`` presented the sleeve as
"intentionally SHADOW-ONLY" while the sleeve trades live
(``hot_scalp_live_enabled=True`` by default, mt5_runner.py:775, gated
at :13600 through the flag-gated placement path
``_place_hot_scalp_candidate``). The same stale vocabulary had spread
to the sleeve's own class docstring and to the runner's direct
references: a journal note stamped every Hot Scalp record
"— shadow only", the tick-loop comment claimed the sleeve "cannot
submit orders", and the placement method's docstring called its input
a "shadow candidate".

This lane fixes the words only — docstrings, comments, and two
journal/log strings; no behavior changes. The deliberately-left
items, pinned by tests here so a later sweep does not erase real
behavior, are the LEGACY planner shadow comparison (the retired
single-target plan is still computed and journaled alongside the
live plan, deciding nothing) and the journaled
``"execution_authority": "research_policy_only"`` data field on the
stacking policy (a data value, not a docstring, and ambiguous).

These tests pin that shape:
- no SHADOW-ONLY / shadow-candidate / "shadow only" claim remains
  about Hot Scalp in hot_scalp.py or mt5_runner.py;
- the module docstring states the sleeve trades live by default and
  names the disable switch;
- the live path is untouched: placement is still gated on
  ``hot_scalp_live_enabled`` and the legacy shadow comparison is
  still computed and journaled.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDENSWING = REPO_ROOT / "goldenswing"

HOT_SCALP = GOLDENSWING / "live" / "hot_scalp.py"
RUNNER = GOLDENSWING / "execution" / "mt5_runner.py"


def _module_docstring():
    """The module docstring: the first triple-quoted block."""
    text = HOT_SCALP.read_text()
    start = text.index('"""')
    end = text.index('"""', start + 3)
    return text[start + 3:end]


def test_module_docstring_no_longer_claims_shadow_only():
    """The SHADOW-ONLY claim is gone from the module docstring."""
    assert "SHADOW-ONLY" not in _module_docstring()
    assert "SHADOW-ONLY" not in HOT_SCALP.read_text()


def test_module_docstring_states_live_by_default():
    """The docstring says the sleeve trades live and names the off switch."""
    doc = _module_docstring()
    assert "trades live by default" in doc
    assert "hot_scalp_live_enabled=True by default" in doc
    assert "GS_HOT_SCALP_LIVE=0" in doc


def test_engine_docstring_no_longer_calls_it_shadow():
    """The engine docstring drops the *shadow* qualifier."""
    text = HOT_SCALP.read_text()
    assert "shadow* candidate evaluator" not in text
    assert "Persistent, multi-process-safe candidate evaluator." in text


def test_runner_journal_note_no_longer_says_shadow_only():
    """No Hot Scalp journal note is stamped 'shadow only'."""
    assert "— shadow only" not in RUNNER.read_text()


def test_runner_tick_comment_no_longer_denies_orders():
    """The tick-loop comment no longer claims the sleeve cannot submit orders."""
    text = RUNNER.read_text()
    assert "it cannot submit orders" not in text
    assert "flag-gated placement path" in text


def test_runner_placement_docstring_no_longer_says_shadow_candidate():
    """The placement method promotes a Hot Scalp candidate, not a shadow one."""
    text = RUNNER.read_text()
    assert "Promote one shadow candidate" not in text
    assert "Promote one Hot Scalp candidate" in text


def test_runner_m1_refresh_log_no_longer_says_shadow_scan():
    """The M1 refresh warning no longer calls the scan a shadow scan."""
    assert "shadow scan will fail closed" not in RUNNER.read_text()


def test_live_path_still_gated_on_the_flag():
    """Behavior untouched: placement still flows only when live is enabled."""
    text = RUNNER.read_text()
    assert "if self.cfg.hot_scalp_live_enabled:" in text
    assert "_place_hot_scalp_candidate(" in text


def test_legacy_shadow_comparison_is_kept():
    """The legacy planner comparison is real behavior, not stale wording."""
    text = HOT_SCALP.read_text()
    assert "as the journaled shadow comparison" in text
    assert "The shadow verdict records what the" in text
