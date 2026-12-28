"""Remaining producers stamp gross/risk/spread.

simulate_exit family, fvg_*, macd, narrative, range,
registered earners (+ r_net mutation sites), trend, and
experiments charged spread/cost inside r_net but left
Outcome unstamped, so candidate rows read partial/
unstamped and harness samples skipped them.  Every
producer now stamps r_gross/r_risk_usd/
precharged_spread_usd with
r_net == r_gross - spread/risk, or clears the stamp
where the charge cannot be proven (sweep 0.0 forged
return, zero-risk earner fallback, levels_h4 open mark).
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from goldenswing.playbooks.common import (  # noqa: E402
    simulate_exit,
    simulate_exit_stamped,
)


def _arrays():
    n = 20
    o = np.full(n, 4000.0)
    h = np.full(n, 4001.0)
    lo = np.full(n, 3999.0)
    c = np.full(n, 4000.0)
    h[5] = 4020.0  # target 4015 prints
    return o, h, lo, c


def test_simulate_exit_stamped_coheres_and_wrapper_matches():
    o, h, lo, c = _arrays()
    out = simulate_exit_stamped(
        1, 4000.0, 3990.0, 3995.0, 4015.0, o, h, lo, c, 0)
    assert out is not None
    r_net, idx, reason, r_gross, risk, spread = out
    assert reason == "target" and idx == 5
    assert risk == 10.0 and spread == 0.24
    assert r_gross == pytest.approx(1.5)
    assert r_net == pytest.approx(r_gross - spread / risk)
    assert simulate_exit(
        1, 4000.0, 3990.0, 3995.0, 4015.0, o, h, lo, c, 0) \
        == out[:3]


def test_simulate_exit_stamped_custom_spread_and_stop():
    o, h, lo, c = _arrays()
    lo[3] = 3980.0  # stop 3990 prints first
    out = simulate_exit_stamped(
        1, 4000.0, 3990.0, 3995.0, 4015.0, o, h, lo, c, 0,
        spread=0.45)
    r_net, idx, reason, r_gross, risk, spread = out
    assert reason == "stop" and spread == 0.45
    assert r_gross == pytest.approx(-1.0)
    assert r_net == pytest.approx(-1.0 - 0.45 / 10.0)


def test_simulate_exit_stamped_junk_is_none():
    o, h, lo, c = _arrays()
    assert simulate_exit_stamped(
        1, 4000.0, 3990.0, 3995.0, 4015.0, o, h, lo, c, 0,
        spread=-1.0) is None
    assert simulate_exit(
        1, 4000.0, 3990.0, 3995.0, 4015.0, o, h, lo, c, 0,
        spread=float("nan")) is None


# Every Outcome construction in goldenswing/ stamps, except
# the levels_h4 open mark (no charge yet, excluded as open).
def test_every_outcome_site_stamps_except_open_mark():
    unstamped = []
    for p in sorted((ROOT / "goldenswing").rglob("*.py")):
        text = p.read_text()
        for m in re.finditer(r"(?<!\w)Outcome\(", text):
            # Balanced-paren block for this construction.
            depth = 0
            end = m.end() - 1
            for j in range(m.end() - 1, len(text)):
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        end = j
                        break
            block = text[m.start():end + 1]
            if "precharged_spread_usd" not in block:
                unstamped.append(
                    (str(p.relative_to(ROOT)),
                     text[:m.start()].count("\n") + 1))
    assert unstamped == [
        ("goldenswing/playbooks/levels_h4.py", 658)]


def test_simulate_exit_callers_use_stamped_variant():
    for name in ("inversion", "judas_swing", "killzone_open",
                 "order_block", "retracement_trap",
                 "turtle_soup", "v_reversal"):
        text = (ROOT / "goldenswing" / "playbooks"
                / f"{name}.py").read_text()
        assert "simulate_exit_stamped(" in text, name
        assert "r, exit_idx, reason, r_gross, risk, spread = sim" \
            in text, name


def test_mutation_sites_restamp_or_clear():
    earners = (ROOT / "goldenswing" / "playbooks"
               / "registered_earners.py").read_text()
    # sweep forged-zero clears; OB uses sim-carried spread;
    # roster copy keeps only coherent stamps.
    assert "r_sweep != 0.0" in earners
    assert 'res.get("spread")' in earners
    assert "outcome.r_gross = None" in earners
    trend = (ROOT / "goldenswing" / "playbooks"
             / "trend_following.py").read_text()
    assert "cand.outcome.precharged_spread_usd" in trend
    ob = (ROOT / "goldenswing" / "playbooks"
          / "ob_definitions.py").read_text()
    assert '"spread": float(SPREAD)' in ob


def test_rounded_producers_unround_candidate_r_net():
    macd = (ROOT / "goldenswing" / "playbooks"
            / "macd_momentum.py").read_text()
    assert "r_net = r_gross - _spread / tr[\"stop_dist\"]" in macd
    edge = (ROOT / "goldenswing" / "playbooks"
            / "fvg_edge_m15.py").read_text()
    assert "r_net=_r_gross - _spread_r" in edge


def test_pin_list_covers_stamped_variant():
    base = (ROOT / "goldenswing" / "playbooks"
            / "base.py").read_text()
    assert '"simulate_exit_stamped"' in base


def test_ladder_exit_arm_returns_stamped_six_tuple():
    # Breaker blocker: judas/killzone ladder arm returned a
    # 3-tuple and the 6-unpack crashed whenever a ladder
    # trade resolved.
    from goldenswing.live.shared_mechanisms import (
        LadderDeclaration,
    )
    from goldenswing.playbooks.killzone_open import (
        simulate_ladder_exit,
    )
    o, h, lo, c = _arrays()
    lad = LadderDeclaration(
        tp1=4015.0, tp2=4025.0, runner=4040.0,
        legs=[{"role": "tp1", "price": 4015.0,
               "fraction": 0.5},
              {"role": "tp2", "price": 4025.0,
               "fraction": 0.25},
              {"role": "runner", "price": 4040.0,
               "fraction": 0.25}])
    out = simulate_ladder_exit(
        1, 4000.0, 3990.0, 3995.0, lad, o, h, lo, c, 0,
        max_hold=10)
    assert out is not None and len(out) == 6
    r_net, idx, reason, r_gross, risk, spread = out
    assert risk == 10.0 and spread == 0.24
    assert r_net == pytest.approx(r_gross - spread / risk)


def test_macd_closed_tp_remainder_subtracted():
    # Breaker blocker: CLOSED_TP1/CLOSED_TP2 are stop
    # closes; the unbanked remainder subtracts on every
    # non-TP3 close, not only SL.
    macd = (ROOT / "goldenswing" / "playbooks"
            / "macd_momentum.py").read_text()
    assert 'if tr["exit_reason"] != "TP3":' in macd
    assert 'if tr["exit_reason"] == "SL":' not in macd
