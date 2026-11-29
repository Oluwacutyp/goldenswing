"""Survey finding 3.2: verdict_permits is a PAPER check, never live.

``verdict_permits`` decided whether the D1/H4/H1 hierarchy permits a
direction, and presented itself as a general permission check — but
its only production caller was the paper gate (``gate_live_signal``,
renamed ``gate_paper_signal`` by lane 14), so it permitted nothing
live.  It is renamed ``paper_verdict_permits``; the live MT5 path
never calls it (its hard lines run through ``hard_line_check`` /
``hard_line_findings``, which deliberately exclude gate 0).

These tests pin that shape:
- the old bare name is gone from the package (failing-first: on
  pristine the bare name is the definition and the call);
- the paper name is the gate-0 check, defined on the hierarchy
  module and called from the paper gate only — never from the live
  runner.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDENSWING = REPO_ROOT / "goldenswing"

# Bare `verdict_permits` — not preceded by `paper_`, so the renamed
# `paper_verdict_permits` never matches.
_OLD_NAME = re.compile(r"(?<![A-Za-z0-9_])verdict_permits")


def test_old_verdict_permits_name_is_gone_from_package():
    """No bare ``verdict_permits`` anywhere under goldenswing/."""
    hits = []
    for path in sorted(GOLDENSWING.rglob("*.py")):
        if _OLD_NAME.search(path.read_text()):
            hits.append(str(path.relative_to(REPO_ROOT)))
    assert hits == [], f"old verdict_permits name still present: {hits}"


def test_paper_verdict_permits_is_the_gate_0_check():
    """The paper name is defined, and only the paper gate calls it."""
    from goldenswing.live import hierarchy

    assert callable(getattr(hierarchy, "paper_verdict_permits", None))
    assert not hasattr(hierarchy, "verdict_permits")
    confluence = (GOLDENSWING / "confluence.py").read_text()
    assert "paper_verdict_permits(" in confluence
    live_runner = (GOLDENSWING / "execution" / "mt5_runner.py").read_text()
    assert "verdict_permits" not in live_runner
    assert "paper_verdict_permits" not in live_runner
