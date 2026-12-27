"""QM replay spread charged exactly once.

qm_m5._simulate already returns R net of SPREAD/risk
($0.24/risk). qm_checklist_replay, qm_validity_replay and
candles_replay.measure_qm subtracted SPREAD/risk again,
double-charging 0.48/risk and understating every QM replay
row. The playbook consumers (qm_m5/levels_qm/levels_h4
candidates) use sim R directly as r_net — that is the
parity shape the scripts must match.

Also pinned: checklist/candles bypass the touch target
floor with min_target_r=0.0, which _simulate refuses
(<= 0), silently emptying both populations. The bypass
is the population floor itself (1.5, already filtered).
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import ast
import dataclasses
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCRIPTS = ("qm_checklist_replay", "qm_validity_replay",
           "candles_replay")


def _src(name):
    return (ROOT / "scripts" / f"{name}.py").read_text(
        encoding="utf-8")


def _touch(**kw):
    from goldenswing.playbooks.qm_m5 import _Touch
    base = dict(direction=1, touch_index=0, qm_level=4000.0,
                head=3990.0, neckline=4020.0, break_index=0,
                p0_index=0, p1_index=0, p2_index=0, atr=10.0,
                stop_buffer_atr=0.0, max_hold_bars=2,
                clock_expiry=True)
    base.update(kw)
    return _Touch(**base)


def _flat(n=5):
    return (np.full(n, 4000.0), np.full(n, 4001.0),
            np.full(n, 3999.0), np.full(n, 4000.0))


def test_simulate_charges_spread_exactly_once():
    from goldenswing.playbooks.qm_m5 import SPREAD, _simulate
    assert SPREAD == 0.24
    touch = _touch()
    assert touch.risk == 10.0 and touch.target_r == 2.0
    sim = _simulate(touch, *_flat())
    # Flat timeout at entry: gross 0R, net is one charge.
    assert sim is not None and sim[5] == "timeout"
    assert sim[3] == -SPREAD / touch.risk == -0.024


def test_no_script_subtracts_spread_from_sim_result():
    # Population pin: no script anywhere may take a QM
    # _simulate result and subtract a spread term again.
    offenders = []
    for path in sorted((ROOT / "scripts").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "_simulate" not in text:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"\bsim\[3\]\s*-", code) or re.search(
                    r"\br_net\s*=\s*r\s*-", code):
                offenders.append(f"{path.name}:{i}:{line.strip()}")
    assert offenders == []
    for name in SCRIPTS:
        assert "double-charg" in _src(name), name


def test_qm_scripts_have_no_second_spread_constant():
    # qm_checklist/qm_validity charged only via _simulate;
    # a local SPREAD constant is the double-charge seed.
    for name in ("qm_checklist_replay", "qm_validity_replay"):
        tree = ast.parse(_src(name))
        assigned = {t.id for node in ast.walk(tree)
                    if isinstance(node, ast.Assign)
                    for t in node.targets
                    if isinstance(t, ast.Name)}
        assert "SPREAD" not in assigned, name


def test_candles_own_walk_still_charges_once():
    # Bias/pullback rows use candles_replay's own exit walk
    # (not _simulate) and must keep their single charge.
    text = _src("candles_replay")
    assert text.count("- SPREAD / risk") == 5
    assert "r = sim[3]  # net" in text


def test_floor_bypass_is_population_floor_not_zero():
    from goldenswing.playbooks.qm_m5 import _simulate
    # The old bypass shape is refused by _simulate...
    dead = dataclasses.replace(_touch(), min_target_r=0.0)
    assert _simulate(dead, *_flat()) is None
    # ...the population floor (already filtered >= 1.5)
    # simulates and charges once.
    live = dataclasses.replace(_touch(), min_target_r=1.5)
    sim = _simulate(live, *_flat())
    assert sim is not None and sim[3] == -0.024
    for name in ("qm_checklist_replay", "candles_replay"):
        text = _src(name)
        assert "min_target_r=0.0" not in text, name
        assert "min_target_r=1.5" in text, name
