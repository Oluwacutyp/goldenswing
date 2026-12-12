"""Tests for fvg_edge_m15 — the FvgGold entry shape on M15.

The reference is the port's exact machine
(``~/workspace/gs-fvgold-verify/prove/fvgold_port.py``) as
measured by the A/B (``~/workspace/gs-fvg-ab-verify``,
arm A1-nogates): FVG limit at the gap edge, stop beyond the
SAME edge ($4.50), target 1.5R, BE at +0.5 ATR, pending
expiry tied to zone lifetime.  No score, no HTF-bias gate,
no killzone, no $5/day limit.

Price scale is realistic gold (~3700, $8 bars, $0.50 gap):
the bullish gap triple sits at bars 14-16 (old high
3700.000, new low 3700.500); the zone is placed at bar 17
(age 2), entry 3701.50, stop 3697.00, target 3708.25,
midpoint 3700.25.  Two scale facts the tests encode, both
verbatim from the port:

* the fill is ask-based — a buy fills only when the bar's
  low <= entry - $0.24 (the spread), so a fill bar's low is
  always below the zone midpoint; placement therefore happens
  on an earlier bar, above the midpoint, and the fill comes
  later (a zone admitted on a bar whose low already crosses
  the midpoint is mitigated before it can place);
* the min-dist guard needs the ask >= $0.24 above the entry
  at placement, so the placement bar's close sits >= entry +
  $0.12.

The gap bars inflate the true range, so the BE tests run
the machine with a constant ATR override (8.0) — the BE
rule itself under test; the ATR computation is tested
directly, and the prove replay tests the integrated machine
against the A/B numbers.
"""

import numpy as np
import pandas as pd
import pytest

from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.fvg_edge_m15 import (
    POINT,
    RR,
    SPREAD,
    FVGEdgeM15Playbook,
    _detect_triples,
    _EdgeMachine,
    _run_stream,
    _times_s,
)

PAD = 14            # flat bars before the gap triple
OLD, MID, NEW = PAD, PAD + 1, PAD + 2
PLACE = PAD + 3     # placement bar (age 2)
ENTRY, STOP, TARGET = 3701.50, 3697.00, 3708.25
MIDPOINT = 3700.25
# Bearish mirror (top 3700.000, bottom 3699.500).
B_ENTRY, B_STOP, B_TARGET = 3698.50, 3703.00, 3691.75
B_MIDPOINT = 3699.75


# ---------------------------------------------------------------- helpers


def _frame(rows):
    idx = pd.date_range("2026-01-05 00:00", periods=len(rows),
                        freq="15min", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx)


def _flat(price=3700.0, rng=8.0):
    return (price, price + rng / 2, price - rng / 2, price)


def _gap_frame(extra):
    """14 flat bars, then the bullish gap triple (old high
    3700.000, new low 3700.500 — a 500-point gap), then `extra`
    bars starting at PLACE (bar 17)."""
    rows = [_flat(3700.0)] * PAD
    rows.append((3696.0, 3700.000, 3692.000, 3696.0))  # OLD
    rows.append((3696.0, 3704.0, 3692.0, 3700.0))      # MID
    rows.append((3704.0, 3708.500, 3700.500, 3704.0))  # NEW
    rows.extend(extra)
    return _frame(rows)


def _bear_frame(extra):
    """Bearish mirror: OLD low 3700.000, NEW high 3699.500
    (500-point gap); entry 3698.50, stop 3703.00, TP 3691.75."""
    rows = [_flat(3700.0)] * PAD
    rows.append((3704.0, 3708.0, 3700.000, 3704.0))    # OLD
    rows.append((3700.0, 3704.0, 3696.0, 3700.0))      # MID
    rows.append((3699.70, 3699.500, 3699.20, 3699.50))  # NEW
    rows.extend(extra)
    return _frame(rows)


def _bear_big_gap_frame(extra):
    """Bearish with a $3.00 gap (top 3700.000, bottom 3697.000,
    midpoint 3698.500): the midpoint sits BELOW the fill
    threshold (entry + $0.24 = 3698.74), so a bar can cross the
    midpoint without filling — the only shape in which the
    placed-zone-never-mitigated quirk is observable."""
    rows = [_flat(3700.0)] * PAD
    rows.append((3704.0, 3708.0, 3700.000, 3704.0))    # OLD
    rows.append((3700.0, 3704.0, 3696.0, 3700.0))      # MID
    rows.append((3697.20, 3697.000, 3696.80, 3697.00))  # NEW
    rows.extend(extra)
    return _frame(rows)


def _arrays(df):
    return (df["open"].to_numpy(float), df["high"].to_numpy(float),
            df["low"].to_numpy(float), df["close"].to_numpy(float))


def _stream(df, **kw):
    o, h, l, c = _arrays(df)
    return _run_stream(o, h, l, c, _times_s(df), start=0, **kw)


def _const_atr_machine(df, atr_value=8.0):
    """A machine bound to `df` with a constant ATR — the BE
    rule under test, isolated from the gap's TR spike."""
    o, h, l, c = _arrays(df)
    m = _EdgeMachine(start=0)
    m.bind(o, h, l, c, _times_s(df))
    m.atr = np.full(len(df), atr_value)
    return m


def _ctx(df):
    return EngineContext(df=df, states=[], years=1.0)


# ---------------------------------------------------------------- ATR


def test_canonical_atr_constant_range():
    n = 30
    h = np.full(n, 108.0)
    l = np.full(n, 100.0)
    c = np.full(n, 104.0)
    atr = atr_series(h, l, c)
    # Canonical convention: 0.0 where unmeasured (bars < 13).
    assert (atr[:13] == 0.0).all()
    assert (atr[13:] == 8.0).all()


def test_canonical_atr_short_frame_is_zero_not_a_crash():
    atr = atr_series(np.array([1.0, 2.0]), np.array([0.5, 1.5]),
                     np.array([1.0, 1.8]))
    assert len(atr) == 2
    assert (atr == 0.0).all()


# ---------------------------------------------------------------- detection


def test_detect_bullish_gap():
    rows = [(3696.0, 3700.0, 3692.0, 3696.0),
            (3700.0, 3704.0, 3696.0, 3700.0),
            (3704.0, 3708.5, 3700.5, 3704.0)]
    df = _frame(rows)
    o, h, l, _ = _arrays(df)
    tr = _detect_triples(o, h, l)
    assert 1 in tr
    d, top, bot = tr[1]
    assert d == 1
    assert top == pytest.approx(3700.500)
    assert bot == pytest.approx(3700.000)


def test_detect_bearish_gap():
    rows = [(3704.0, 3708.0, 3700.0, 3704.0),
            (3700.0, 3704.0, 3696.0, 3700.0),
            (3699.7, 3699.5, 3699.2, 3699.5)]
    df = _frame(rows)
    o, h, l, _ = _arrays(df)
    tr = _detect_triples(o, h, l)
    assert 1 in tr
    d, top, bot = tr[1]
    assert d == -1
    assert top == pytest.approx(3700.000)   # old low
    assert bot == pytest.approx(3699.500)   # new high


def test_detect_rejects_small_gap():
    # Gap of $0.020 = 20 points < MIN_GAP_POINTS (25).
    rows = [(3696.0, 3700.0, 3692.0, 3696.0),
            (3700.0, 3704.0, 3696.0, 3700.0),
            (3704.0, 3708.5, 3700.020, 3704.0)]
    df = _frame(rows)
    o, h, l, _ = _arrays(df)
    assert _detect_triples(o, h, l) == {}


def test_detect_rejects_no_gap():
    rows = [(3696.0, 3700.0, 3692.0, 3696.0),
            (3700.0, 3704.0, 3696.0, 3700.0),
            (3699.0, 3704.0, 3699.0, 3701.0)]  # new low < old high
    df = _frame(rows)
    o, h, l, _ = _arrays(df)
    assert _detect_triples(o, h, l) == {}


# ---------------------------------------------------------------- geometry


def test_geometry_entry_stop_target():
    # Bar 17 places the pending (price above the midpoint, ask
    # $2.62 above the entry); bar 18 fills it (low 3700.00 <=
    # entry - $0.24); bar 19 runs straight to the target.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),  # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3704.0, 3709.0, 3704.0, 3708.0),   # 19: TP
    ])
    res = _stream(df)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    assert tr["direction"] == 1
    assert tr["entry"] == pytest.approx(ENTRY)    # bottom + $1.50
    assert tr["sl"] == pytest.approx(STOP)        # bottom - $3.00
    assert tr["tp"] == pytest.approx(TARGET)      # entry + 1.5R
    assert tr["exit"] == "target"
    assert tr["r_gross"] == pytest.approx(RR)
    assert tr["r_net"] == pytest.approx(RR - SPREAD / 4.5, abs=5e-4)
    assert tr["placed_idx"] == PLACE
    assert tr["fill_idx"] == PLACE + 1
    assert tr["zone_top"] == pytest.approx(3700.500)
    assert tr["zone_bottom"] == pytest.approx(3700.000)


def test_bearish_geometry():
    # Bar 17 places (high below the midpoint, ask $0.62 below
    # the entry); bar 18 fills (high 3699.00 >= entry + $0.24);
    # bar 19 hits TP.
    df = _bear_frame([
        (3698.00, 3698.20, 3697.80, 3698.00),  # 17: place
        (3698.80, 3699.00, 3698.50, 3698.80),  # 18: fill (ask)
        (3692.00, 3692.50, 3691.00, 3691.50),  # 19: TP
    ])
    res = _stream(df)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    assert tr["direction"] == -1
    assert tr["entry"] == pytest.approx(B_ENTRY)   # top - $1.50
    assert tr["sl"] == pytest.approx(B_STOP)       # top + $3.00
    assert tr["tp"] == pytest.approx(B_TARGET)     # entry - 1.5R
    assert tr["exit"] == "target"


# ---------------------------------------------------------------- BE rule


def test_be_arms_at_half_atr_and_exits_at_entry_plus_two():
    # Constant ATR 8.0: BE arms once price moves +$4.00.
    # Bar 17 places; bar 18 fills; bar 19's high reaches entry
    # + $6.00 (above +0.5 ATR, below TP = entry + $6.75) so BE
    # arms; bar 20 retraces to entry + $1.00, below the BE stop
    # (entry + $0.002) -> BE exit at r_gross 0.0, r_net
    # -spread/R (the port's convention: a BE exit books 0.0R
    # gross, not +0.44R).
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),   # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3704.0, 3707.50, 3704.0, 3706.0),  # 19: arm BE
        (3701.20, 3702.0, 3701.0, 3701.50),  # 20: BE exit
    ])
    m = _const_atr_machine(df)
    for j in range(len(df)):
        m.step(j)
    assert len(m.trades) == 1
    tr = m.trades[0]
    assert tr["exit"] == "breakeven"
    assert tr["be_sl"] == pytest.approx(ENTRY + 2 * POINT)
    assert tr["r_gross"] == pytest.approx(0.0)
    assert tr["r_net"] == pytest.approx(-SPREAD / 4.5, abs=5e-4)


def test_no_be_below_half_atr_then_stop_is_full_loss():
    # Bar 17 places; bar 18 fills; bar 19 rises only +$3.00
    # (below +0.5 ATR), so no BE arms; bar 20 hits the
    # original stop -> full -1.0R.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),  # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3702.0, 3704.50, 3702.0, 3703.0),  # 19: +$3.00
        (3697.50, 3698.0, 3696.0, 3696.50),  # 20: stop
    ])
    m = _const_atr_machine(df)
    for j in range(len(df)):
        m.step(j)
    assert len(m.trades) == 1
    tr = m.trades[0]
    assert tr["exit"] == "stop"
    assert tr["be_sl"] is None
    assert tr["r_gross"] == pytest.approx(-1.0)
    assert tr["r_net"] == pytest.approx(-1.0 - SPREAD / 4.5, abs=5e-4)


def test_be_arms_on_fill_bar_when_bar_already_moved():
    # Bar 17 places; the fill bar 18 itself runs to entry +
    # $5.00 (above +0.5 ATR, below TP): BE is armed AT the
    # fill, and the next bar's retrace to entry + $1.00 exits
    # at BE.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),   # 17: place
        (3700.50, 3706.50, 3700.0, 3704.0),  # 18: fill + arm
        (3701.20, 3702.0, 3701.0, 3701.50),  # 19: BE exit
    ])
    m = _const_atr_machine(df)
    for j in range(len(df)):
        m.step(j)
    assert len(m.trades) == 1
    tr = m.trades[0]
    assert tr["exit"] == "breakeven"
    assert tr["be_sl"] == pytest.approx(ENTRY + 2 * POINT)
    assert tr["r_gross"] == pytest.approx(0.0)


# ---------------------------------------------------------------- expiry


def test_pending_expires_with_zone_lifetime():
    # The pending is placed at bar 17 and never fills (price
    # stays above entry - spread); the zone's wall time passes
    # 5h at bar 36 (mid candle bar 15 + 21 bars — expiry is
    # strictly greater than 20 bars).  The follow-on bars sit
    # at 3704 (low 3702.0, above the fill threshold) and form
    # no second gap off the NEW bar.
    df = _gap_frame([(3704.0, 3706.0, 3702.0, 3704.0)] * 25)
    res = _stream(df)
    assert res["trades"] == []
    assert len(res["cancelled"]) == 1
    assert res["cancelled"][0]["placed_idx"] == PLACE
    assert res["cancelled"][0]["cancel_idx"] == MID + 21


def test_zone_mitigated_by_midpoint_cross_before_placement():
    # Bar 17's low crosses the zone midpoint (3700.25) in the
    # same bar the zone is admitted: mitigated before placement.
    df = _gap_frame([
        (3700.10, 3700.30, 3700.00, 3700.10),  # 17: mid cross
        _flat(3710.0),
        _flat(3710.0),
    ])
    res = _stream(df)
    assert res["placements"] == []
    assert res["trades"] == []


def test_placed_zone_never_mitigated():
    # Big-gap bearish shape: the pending is placed at bar 17;
    # bar 18's high crosses the zone midpoint (3698.50) without
    # reaching the fill threshold (3698.74) — the placed zone
    # is NOT mitigated (port quirk), and the pending then
    # expires on wall time only, at bar 36.
    df = _bear_big_gap_frame([
        (3698.00, 3698.20, 3697.80, 3698.00),  # 17: place
        (3698.40, 3698.60, 3698.20, 3698.40),  # 18: mid cross
    ] + [(3698.00, 3698.20, 3697.80, 3698.00)] * 25)
    res = _stream(df)
    assert len(res["placements"]) == 1
    assert len(res["cancelled"]) == 1
    assert res["cancelled"][0]["reason"] == "wall_time"
    assert res["cancelled"][0]["cancel_idx"] == MID + 21


# ---------------------------------------------------------------- floor legs


def test_candidates_floor_legs_match_signal_atr():
    # A filled trade's signal carries the placement-bar Wilder
    # ATR and the floor legs computed from it; the invalidation
    # leg is 4.50 / ATR, the target leg 6.75 / ATR.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),  # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3704.0, 3709.0, 3704.0, 3708.0),   # 19: TP
    ])
    pb = FVGEdgeM15Playbook()
    cands = pb.candidates(_ctx(df))
    assert len(cands) == 1
    sig = cands[0].outcome.signal
    _, h, l, c = _arrays(df)
    atr = atr_series(h, l, c)
    assert sig.atr == pytest.approx(float(atr[PLACE]))
    assert cands[0].context["floor_inv_x"] == pytest.approx(
        4.5 / sig.atr, abs=5e-4)
    assert cands[0].context["floor_tgt_x"] == pytest.approx(
        6.75 / sig.atr, abs=5e-4)


def test_check_live_signal_rejects_wrong_geometry():
    pb = FVGEdgeM15Playbook()
    df = _gap_frame([(3702.0, 3706.0, 3702.0, 3704.0)])
    ctx = _ctx(df)

    def sig(**over):
        kw = {"index": PLACE, "timestamp": df.index[PLACE],
              "direction": 1, "score": 60.0, "kind": "fvg_edge_m15",
              "entry_zone": (ENTRY, ENTRY), "entry_ref": ENTRY,
              "invalidation": STOP, "targets": [TARGET], "atr": 8.0}
        kw.update(over)
        return GoldenSignal(**kw)

    good_ctx = {"entry": ENTRY, "stop": STOP, "target": TARGET,
                "direction": 1, "zone_top": 3700.500,
                "zone_bottom": 3700.000}
    assert pb.check_live_signal(sig(), ctx, good_ctx)[0] is True
    bad_stop = {**good_ctx, "stop": 3690.00}
    assert pb.check_live_signal(sig(), ctx, bad_stop)[0] is False
    bad_tp = {**good_ctx, "target": 3720.00}
    assert pb.check_live_signal(sig(), ctx, bad_tp)[0] is False
    bad_entry = {**good_ctx, "entry": 3705.00}
    assert pb.check_live_signal(sig(), ctx, bad_entry)[0] is False


# ---------------------------------------------------------------- live/batch parity


def test_live_signal_matches_batch_trades():
    # The incremental live path steps the same machine as the
    # batch stream: after feeding the whole frame bar by bar,
    # its closed trades equal the batch run's.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),   # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3704.0, 3707.50, 3704.0, 3706.0),  # 19: arm BE
        (3701.20, 3702.0, 3701.0, 3701.50),  # 20: BE exit
        _flat(3710.0),
    ])
    pb = FVGEdgeM15Playbook()
    for t in range(len(df)):
        pb.live_signal([], t, df)
    live_trades = pb._machine.trades
    batch = _stream(df)
    assert len(live_trades) == len(batch["trades"]) == 1
    lt, bt = live_trades[0], batch["trades"][0]
    assert (lt["fill_idx"], lt["exit_idx"], lt["exit"], lt["r_net"]) == \
        (bt["fill_idx"], bt["exit_idx"], bt["exit"], bt["r_net"])


def test_state_roundtrip_restores_pending():
    # Export mid-run (pending live, no fill yet), import into a
    # fresh playbook, continue: the zone is NOT re-placed and
    # the pending still fills on the same bar and TPs.
    df = _gap_frame([
        (3702.0, 3706.0, 3702.0, 3704.0),  # 17: place
        (3700.50, 3703.0, 3700.0, 3701.0),  # 18: fill
        (3704.0, 3709.0, 3704.0, 3708.0),   # 19: TP
    ])
    pb = FVGEdgeM15Playbook()
    pb.live_signal([], PLACE, df.iloc[:PLACE + 1])  # through placement
    assert pb._machine.pending is not None
    state = pb.export_state()
    pb2 = FVGEdgeM15Playbook()
    pb2.import_state(state)
    pb2.live_signal([], PLACE + 2, df.iloc[:PLACE + 3])
    assert pb2._machine.pending is None
    assert len(pb2._machine.trades) == 1
    assert pb2._machine.trades[0]["exit"] == "target"
    # No duplicate placement across the restart: exactly one
    # zone carries an order.
    placed = [z for z in pb2._machine.zones if z.order_placed]
    assert len(placed) == 1
