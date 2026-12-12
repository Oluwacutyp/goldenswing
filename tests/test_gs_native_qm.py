"""NATIVE slice — qm_m5 / qm_d1 to the real-trader bar.

Failing-first: the ladder, floor, validity, circular-verdict and
market-fill tests FAIL on base ee37304 and pass after the slice
lands.  The friction-parity, anchor-parking and re-entry tests
guard S1 wiring that is already live — they prove the shared
mechanisms actually engage for the QM routes (the audit's
"verify that wiring is actually live" step).

1. qm_m5 ladder: the batch simulator executes the declared
   TP1/TP2 + runner ladder (50/25/25) instead of exiting in full
   at the neckline.
2. S1 R floor on the playbook gate: a touch whose neckline pays
   < 1.50R (the shared conservative-fallback floor) is dropped.
3. Validity: no bar-count expiry anywhere in the QM path —
   engine setups and batch holds are conviction re-judgment
   (age weight 0.0), and the live manager's declared horizon
   is evidence, never a clock exit.
4. qm_d1 circular verdict: the decision score reads the desk's
   real D1 bias from _live_setup, not the candidate's own
   direction.
5. Ladder execution through the order path: market fills AND
   pending fills thread the declared ladder tiers into the tick
   manager; the broker TP sits at the runner leg.
6. Re-entry: a QM placement parks the qm_level anchor; a hunted
   QM stop-out arms a re-entry slot on it.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.qm_d1 import D1_PARAMS
from goldenswing.playbooks.qm_m5 import (
    M5_PARAMS,
    QMM5Playbook,
    _simulate,
    _Touch,
)

# Same textbook series as test_qm_m5.py / test_qm_d1.py (bearish
# QM): head 100 (bar 10) -> neckline 89 (bar 17) -> failed rally
# to QM level 96 (bar 23) -> close below the neckline (bar 27) ->
# retracement touch of 96 (bar 31) -> neckline target 89 (bar 34).
BEARISH = [
    (90.0, 90.5, 89.5, 90.0),
    (90.0, 91.5, 89.5, 91.0),
    (91.0, 92.5, 90.5, 92.0),
    (92.0, 93.5, 91.5, 93.0),
    (93.0, 94.5, 92.5, 94.0),
    (94.0, 95.5, 93.5, 95.0),
    (95.0, 96.5, 94.5, 96.0),
    (96.0, 97.5, 95.5, 97.0),
    (97.0, 98.5, 96.5, 98.0),
    (98.0, 99.5, 97.5, 99.0),
    (99.0, 100.0, 99.0, 99.5),   # 10: HEAD high 100
    (99.5, 99.5, 99.0, 99.0),
    (99.0, 99.0, 98.0, 98.0),
    (98.0, 98.0, 97.0, 97.0),
    (97.0, 97.0, 96.0, 96.0),
    (96.0, 96.0, 95.0, 95.0),
    (95.0, 95.0, 94.0, 94.0),
    (94.0, 94.0, 89.0, 92.0),   # 17: NECKLINE low 89 (wick)
    (92.0, 92.0, 91.0, 91.0),
    (91.0, 92.0, 91.0, 92.0),
    (92.0, 93.0, 92.0, 93.0),
    (93.0, 94.0, 93.0, 94.0),
    (94.0, 95.0, 94.0, 95.0),
    (95.0, 96.0, 95.0, 95.5),   # 23: QM LEVEL high 96
    (95.5, 95.5, 95.0, 95.0),
    (95.0, 95.0, 94.0, 94.0),
    (94.0, 94.0, 92.0, 92.0),
    (92.0, 92.0, 88.5, 88.5),   # 27: BREAK close 88.5 < 89
    (89.5, 90.0, 89.5, 90.0),
    (90.0, 92.0, 90.0, 92.0),
    (92.0, 94.0, 92.0, 94.0),
    (94.0, 96.3, 94.0, 95.0),   # 31: TOUCH high 96.3 >= 96
    (95.0, 95.0, 94.0, 94.0),
    (94.0, 94.0, 92.0, 92.0),
    (92.0, 92.0, 88.5, 89.0),   # 34: TARGET low 88.5 <= 89
    (90.0, 90.0, 89.0, 89.0),
    (89.0, 89.0, 88.5, 88.5),
    (88.5, 88.5, 88.0, 88.0),
    (88.0, 88.0, 87.5, 87.5),
    (87.5, 87.5, 87.0, 87.0),
    (87.0, 87.0, 86.5, 86.5),
    (86.5, 86.5, 86.0, 86.0),
    (86.0, 86.0, 85.5, 85.5),
    (85.5, 85.5, 85.0, 85.0),
    (85.0, 85.0, 84.5, 84.5),
    (84.5, 84.5, 84.0, 84.0),
    (84.0, 84.0, 83.5, 83.5),
    (83.5, 83.5, 83.0, 83.0),
    (83.0, 83.0, 82.5, 82.5),
    (82.5, 82.5, 82.0, 82.0),
    (82.0, 82.0, 81.5, 81.5),
]


def _df(rows, freq="5min"):
    idx = pd.date_range("2026-01-01", periods=len(rows), freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)},
        index=idx,
    )


def _ctx(df):
    return EngineContext(df=df, states=[], years=1.0, instrument="XAUUSD")


def _arrays(df):
    return (df["open"].to_numpy(dtype=float),
            df["high"].to_numpy(dtype=float),
            df["low"].to_numpy(dtype=float),
            df["close"].to_numpy(dtype=float))


# ------------------------------------------------------- 1. the ladder
def test_qm_m5_ladder_banks_tp1_tp2_and_holds():
    """The textbook trade no longer exits in full at the neckline:
    TP1 (neckline, 1.58R) banks 50% at bar 34, TP2 (the next R
    rung, 2.58R) banks 25% at bar 44, and the runner's conviction
    validity holds to the frame end at bar 50 (close 81.5,
    ~3.28R) — blended ~2.26R, not the old 1.60R single-target
    exit, and no bar-count timeout books it."""
    df = _df(BEARISH)
    cands = QMM5Playbook().candidates(_ctx(df))
    assert len(cands) == 1
    c = cands[0]
    assert c.outcome.exit_reason == "data_end"
    assert c.outcome.exit_index == 50
    assert c.outcome.hold_bars == 19
    assert c.outcome.r_net == pytest.approx(2.26, abs=0.08)
    # The signal still names the neckline as its target — the
    # ladder banks through it, it does not move it.
    assert c.outcome.signal.targets == [pytest.approx(89.0)]


def test_qm_m5_ladder_bullish_mirror():
    df = _df([(200.0 - o, 200.0 - l, 200.0 - h, 200.0 - c)
              for (o, h, l, c) in BEARISH])
    cands = QMM5Playbook().candidates(_ctx(df))
    assert len(cands) == 1
    assert cands[0].outcome.exit_reason == "data_end"
    assert cands[0].outcome.exit_index == 50
    assert cands[0].outcome.hold_bars == 19
    assert cands[0].outcome.r_net == pytest.approx(2.26, abs=0.08)


def test_qm_m5_ladder_stop_kills_remainder_after_tp1():
    """A reversal after TP1 banks still stops the remainder at
    -1R: the ladder does not protect the runner from the stop."""
    rows = list(BEARISH)
    # After the TP1 touch (bar 34), price rallies straight back
    # through the head: the stop owns the remaining 50%.
    for i in range(35, 45):
        rows[i] = (100.0 + (i - 35), 101.0 + (i - 35),
                   100.0 + (i - 35), 100.5 + (i - 35))
    df = _df(rows)
    cands = QMM5Playbook().candidates(_ctx(df))
    assert len(cands) == 1
    c = cands[0]
    assert c.outcome.exit_reason == "stop"
    # 50% at TP1 1.60R, 50% at the stop -1.00R.
    assert c.outcome.r_net == pytest.approx(0.30, abs=0.08)


# ------------------------------------------------- 2. the S1 R floor
def test_qm_m5_sub_floor_touch_is_dropped():
    """A touch whose neckline pays 1.20R never becomes a trade:
    the playbook gate is the shared 1.50R floor now, not 1.0R."""
    assert M5_PARAMS.min_target_r == 1.50
    df = _df(BEARISH)
    o, h, l, c = _arrays(df)
    # Textbook touch geometry, neckline moved to pay 1.20R.
    touch = _Touch(direction=-1, touch_index=31, qm_level=96.0,
                   head=100.0, neckline=96.0 - 1.20 * 4.37,
                   break_index=27, p0_index=10, p1_index=17,
                   p2_index=23, atr=1.48,
                   min_target_r=M5_PARAMS.min_target_r)
    assert _simulate(touch, o, h, l, c) is None


def test_qm_m5_floor_touch_still_trades():
    """Control: the textbook touch (neckline ~1.60R) still
    clears the 1.50R gate — the floor refuses, never invents."""
    df = _df(BEARISH)
    o, h, l, c = _arrays(df)
    touch = _Touch(direction=-1, touch_index=31, qm_level=96.0,
                   head=100.0, neckline=89.0,
                   break_index=27, p0_index=10, p1_index=17,
                   p2_index=23, atr=1.48,
                   min_target_r=M5_PARAMS.min_target_r)
    assert _simulate(touch, o, h, l, c) is not None


# --------------------------------------------------- 3. validity, no clock
def test_qm_m5_batch_hold_is_conviction_not_clock():
    """No bar-count hold: flat bars after the touch hold
    conviction (progress evidence positive) and the trade runs
    to the frame end; the legacy clock shape still times out
    at touch + 24 in replay A/B mode only."""
    assert M5_PARAMS.max_hold_bars == 24
    # Flat bars after the touch: price hovers 94-95, never
    # reaches the 89 neckline, never threatens the stop.  The
    # frame is extended past touch + 24 so the timeout bar
    # itself is in-frame (the textbook frame ends at bar 52).
    rows = list(BEARISH[:32]) + [(94.5, 95.0, 94.0, 94.5)] * 30
    df = _df(rows)
    o, h, l, c = _arrays(df)
    touch = _Touch(direction=-1, touch_index=31, qm_level=96.0,
                   head=100.0, neckline=89.0,
                   break_index=27, p0_index=10, p1_index=17,
                   p2_index=23, atr=1.48,
                   max_hold_bars=M5_PARAMS.max_hold_bars)
    sim = _simulate(touch, o, h, l, c)
    assert sim is not None
    _, _, _, _, exit_idx, reason = sim
    assert reason == "data_end"
    assert exit_idx == len(c) - 1
    legacy = _Touch(direction=-1, touch_index=31, qm_level=96.0,
                    head=100.0, neckline=89.0,
                    break_index=27, p0_index=10, p1_index=17,
                    p2_index=23, atr=1.48,
                    max_hold_bars=M5_PARAMS.max_hold_bars,
                    clock_expiry=True)
    sim = _simulate(legacy, o, h, l, c)
    assert sim is not None
    assert sim[5] == "timeout" and sim[4] == 31 + 24


def test_qm_d1_batch_hold_is_conviction_not_clock():
    """D1 hold likewise: conviction validity, no 16-bar timeout
    outside legacy replay A/B mode."""
    assert D1_PARAMS.max_hold_bars == 16
    assert D1_PARAMS.min_target_r == 1.50
    df = _df(BEARISH, freq="1D")
    o, h, l, c = _arrays(df)
    o2, h2, l2, c2 = (a.copy() for a in (o, h, l, c))
    for k in range(32, len(c)):
        o2[k], h2[k], l2[k], c2[k] = 94.5, 95.0, 94.0, 94.5
    touch = _Touch(direction=-1, touch_index=31, qm_level=96.0,
                   head=100.0, neckline=89.0,
                   break_index=27, p0_index=10, p1_index=17,
                   p2_index=23, atr=1.48,
                   max_hold_bars=D1_PARAMS.max_hold_bars,
                   min_target_r=D1_PARAMS.min_target_r)
    sim = _simulate(touch, o2, h2, l2, c2)
    assert sim is not None
    _, _, _, _, exit_idx, reason = sim
    assert reason == "data_end"
    assert exit_idx == len(c2) - 1


def test_validity_horizon_does_not_clock_exit_qm_m5(tmp_path):
    """Owner 2026-12-12: reaching the declared horizon is
    evidence, never an exit by clock.  A qm_m5 position 30 M5
    bars in that HAS progressed (+0.5R) survives the pass."""
    from test_horizon_management import (
        _ctx as _hctx,
    )
    from test_horizon_management import (
        _open,
        _runner,
    )

    from goldenswing.execution.mt5_runner import management_block_for
    from goldenswing.live.management_profiles import profile_for

    runner = _runner(tmp_path)
    frames = runner._stack.frames
    m5_now = len(frames["M5"]) - 1
    pos = _open(runner, 21, playbook="qm_m5", targets=(2015.0,))
    pos.best_r = 0.5
    plan = management_block_for("qm_m5", SimpleNamespace(
        entry_ref=2000.0, invalidation=1990.0, direction=1,
        targets=[2015.0], atr=10.0))["management_plan"]
    runner._position_ctx = {
        21: _hctx(playbook="qm_m5", clock="M5",
                  entry_mgmt=m5_now - 30, last_mgmt=m5_now - 1,
                  profile=profile_for(style="scalp", clock_tf="M5"),
                  plan=plan),
    }
    closes: list = []
    runner._record_close = lambda t, p, r, s: closes.append((t, r))
    runner._manage_positions_bar_close({})
    assert runner.executor.positions() != []
    assert closes == []


def test_validity_horizon_does_not_clock_exit_qm_d1(tmp_path):
    """Same, on the D1 clock: 17 D1 bars in, past the declared
    horizon, with progress — no clock exit."""
    from test_horizon_management import (
        _ctx as _hctx,
    )
    from test_horizon_management import (
        _open,
        _runner,
    )

    from goldenswing.execution.mt5_runner import management_block_for
    from goldenswing.live.management_profiles import profile_for

    runner = _runner(tmp_path)
    frames = runner._stack.frames
    d1_now = len(frames["D1"]) - 1
    pos = _open(runner, 22, playbook="qm_d1", targets=(2060.0,))
    pos.best_r = 0.5
    plan = management_block_for("qm_d1", SimpleNamespace(
        entry_ref=2000.0, invalidation=1990.0, direction=1,
        targets=[2060.0], atr=10.0))["management_plan"]
    runner._position_ctx = {
        22: _hctx(playbook="qm_d1", clock="D1",
                  entry_mgmt=d1_now - 17, last_mgmt=d1_now - 1,
                  profile=profile_for(style="trend", clock_tf="D1"),
                  plan=plan),
    }
    closes: list = []
    runner._record_close = lambda t, p, r, s: closes.append((t, r))
    runner._manage_positions_bar_close({})
    assert runner.executor.positions() != []
    assert closes == []


def test_validity_expiry_does_not_fire_inside_window(tmp_path):
    """Control: 10 M5 bars in — inside the 24-bar window — the
    same position survives the pass."""
    from test_horizon_management import (
        _ctx as _hctx,
    )
    from test_horizon_management import (
        _open,
        _runner,
    )

    from goldenswing.execution.mt5_runner import management_block_for
    from goldenswing.live.management_profiles import profile_for

    runner = _runner(tmp_path)
    frames = runner._stack.frames
    m5_now = len(frames["M5"]) - 1
    pos = _open(runner, 21, playbook="qm_m5", targets=(2015.0,))
    pos.best_r = 0.5
    plan = management_block_for("qm_m5", SimpleNamespace(
        entry_ref=2000.0, invalidation=1990.0, direction=1,
        targets=[2015.0], atr=10.0))["management_plan"]
    runner._position_ctx = {
        21: _hctx(playbook="qm_m5", clock="M5",
                  entry_mgmt=m5_now - 10, last_mgmt=m5_now - 1,
                  profile=profile_for(style="scalp", clock_tf="M5"),
                  plan=plan),
    }
    runner._manage_positions_bar_close({})
    assert runner.executor.positions() != []


# ------------------------------------------- 4. qm_d1 circular verdict
def test_qm_d1_verdict_uses_desk_bias_not_own_direction(tmp_path):
    """The decision score's D1 bias is the desk's real bias from
    _live_setup — not the candidate's own direction.  Desk bias
    is LONG (+1) while the touch is SHORT (-1): the old code
    stamped bias_d1 = -1 (the candidate agreeing with itself);
    the fix stamps +1."""
    from goldenswing.execution.mt5_runner import MT5Runner as _Runner
    from goldenswing.execution.mt5_runner import MT5RunnerConfig

    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL")
    runner = _Runner(cfg)
    runner._live_setup = {"bias_d1": 1, "bias_h4": 0,
                          "h4_context": "", "regime": "range"}
    seen: dict = {}
    orig = MT5Runner._score_for

    def _spy(self, *a, **k):
        verdict = k.get("verdict") or {}
        if verdict.get("trigger") == "qm_d1":
            seen.update(verdict)
        return orig(self, *a, **k)

    runner._score_for = _spy.__get__(runner, MT5Runner)
    df = _df(BEARISH, freq="1D").iloc[:32]
    runner._run_qm_d1(df, {})
    assert seen.get("bias_d1") == 1
    assert seen.get("bias_h4") == 0
    assert seen.get("regime") == "range"
    assert seen.get("direction") == -1


# --------------------------------- 5. ladder through the order path
def _qm_sig(*, direction=1, entry=4260.0, stop=4245.0,
            target=4300.0, atr=10.0, kind="qm_m5"):
    sig = GoldenSignal(
        index=29, timestamp=None, direction=direction, score=60.0,
        kind=kind, factors=[kind],
        entry_zone=(entry, entry), entry_ref=entry,
        invalidation=stop, targets=[target], atr=atr)
    sig.live_context = {
        "touch_index": 29, "qm_level": entry, "head": 4230.0,
        "neckline": target, "break_index": 27,
        "p0_index": 10, "p1_index": 17, "p2_index": 23,
        "direction": direction, "target_r": 2.67,
        "tags": ["displacement_break"]}
    return sig


def test_qm_m5_market_fill_threads_ladder_tiers(tmp_path):
    """A market-filled qm_m5 order carries the declared ladder
    into the tick manager: TP1/TP2 tiers bank engine-side and
    the broker TP sits at the runner leg — not at TP1."""
    from test_judgment_thesis_revision import (
        _set_tick,
        _thesis_runner,
    )

    runner = _thesis_runner(tmp_path)
    sig = _qm_sig()
    _set_tick(runner, 4260.0)
    runner._last_tick = dict(runner._last_tick, bid=4260.0,
                             ask=4260.05)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="qm_m5"), sig, stats,
        verdict={"entry": 4260.0, "stop": 4245.0, "target": 4300.0,
                 "zone": None, "regime": "trend", "direction": 1},
        signal_ctx={"playbook": "qm_m5", "style_key": "scalp",
                    "style_bucket": "MICRO_SCALP", "floor": 0.0,
                    "entry_total": 70.0, "zone_d": None,
                    "clock_tf": "M5", "defended_stop": 4245.0})
    assert runner.executor.sent_kinds == ["market"]
    ladder = runner._position_ctx[9001]["ladder"]
    assert ladder["tp1"] == pytest.approx(4300.0)
    tiers = runner.tick_manager.ladder_tiers(9001)
    assert tiers == (
        (pytest.approx(ladder["legs"][0]["r_multiple"]), 0.50),
        (pytest.approx(ladder["legs"][1]["r_multiple"]), 0.25),
    )
    assert runner.executor._positions[0].tp == pytest.approx(
        ladder["runner"])


def test_qm_m5_pending_fill_threads_ladder_tiers(tmp_path):
    """A limit-placed qm_m5 order, filled later, carries the
    same declared ladder into the tick manager."""
    from test_mt5_order_selection import _runner, _verdict

    runner = _runner(tmp_path)
    sig = _qm_sig()
    stats: dict = {}
    # _place from test_mt5_order_selection hardcodes the
    # fvg_midline playbook name; the QM order places through
    # the same seam with its own name.
    runner._last_tick = {
        "time": pd.Timestamp("2026-10-14 12:00",
                             tz="UTC").to_pydatetime(),
        "mid": 4290.0, "bid": 4290.0, "ask": 4290.3,
        "tick_volume": 1, "real_volume": 0, "spread": 30}
    runner._place_live_order(
        SimpleNamespace(name="qm_m5"), sig, stats,
        verdict=_verdict(direction=1, bias_d1=1, bias_h4=1,
                         zone=None, entry=4290.0, stop=4245.0,
                         target=4300.0),
        entry_bar=29)
    assert len(runner._pending_orders) == 1
    ticket = next(iter(runner._pending_orders))
    assert runner.executor.fill_pending(ticket, 4260.0)
    runner._reconcile(4260.0, stats)
    assert stats["pending_filled"] == 1
    ladder = runner._position_ctx[ticket]["ladder"]
    assert ladder["tp1"] == pytest.approx(4300.0)
    tiers = runner.tick_manager.ladder_tiers(ticket)
    assert tiers == (
        (pytest.approx(ladder["legs"][0]["r_multiple"]), 0.50),
        (pytest.approx(ladder["legs"][1]["r_multiple"]), 0.25),
    )
    # The broker TP rides the executor's filled position
    # (the tick-manager TrackedPosition carries no tp).
    assert runner.executor._positions[0].tp == pytest.approx(
        ladder["runner"])


def test_qm_m5_friction_refusal_is_shared(tmp_path):
    """Friction parity: a wide spread refuses the qm_m5 order
    on the shared RULING 6 gate — the same gate qm_d1 meets
    through hard_line_check + the order path."""
    from test_judgment_thesis_revision import (
        _set_tick,
        _thesis_runner,
    )

    runner = _thesis_runner(tmp_path)
    sig = _qm_sig()
    _set_tick(runner, 4260.0)
    # Spread 2.0 on a 15-point stop: 0.133 > 0.10 — refused.
    runner._last_tick = dict(runner._last_tick, bid=4259.0,
                             ask=4261.0)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="qm_m5"), sig, stats,
        verdict={"entry": 4260.0, "stop": 4245.0, "target": 4300.0,
                 "zone": None, "regime": "trend", "direction": 1})
    assert runner.executor.sent_kinds == []
    assert stats.get("gate_friction", 0) == 1


# --------------------------------------------------- 6. re-entry
def test_qm_placement_parks_qm_level_anchor(tmp_path):
    """A qm_m5 placement parks the QM structural anchor (the
    qm_level/neckline band, M5 clock) on the position context —
    the re-entry hookup and the shared hold read it from there."""
    from test_judgment_thesis_revision import (
        _set_tick,
        _thesis_runner,
    )

    runner = _thesis_runner(tmp_path)
    sig = _qm_sig()
    _set_tick(runner, 4260.0)
    runner._last_tick = dict(runner._last_tick, bid=4260.0,
                             ask=4260.05)
    runner._place_live_order(
        SimpleNamespace(name="qm_m5"), sig, {},
        verdict={"entry": 4260.0, "stop": 4245.0, "target": 4300.0,
                 "zone": None, "regime": "trend", "direction": 1},
        signal_ctx={"playbook": "qm_m5", "style_key": "scalp",
                    "style_bucket": "MICRO_SCALP", "floor": 0.0,
                    "entry_total": 70.0, "zone_d": None,
                    "clock_tf": "M5", "defended_stop": 4245.0})
    anchor = runner._position_ctx[9001]["reentry_anchor"]
    assert anchor["kind"] == "qm_level"
    assert anchor["bottom"] == pytest.approx(4260.0)
    assert anchor["top"] == pytest.approx(4300.0)
    assert anchor["tf"] == "M5"


def test_qm_d1_placement_parks_qm_level_anchor(tmp_path):
    """Same for qm_d1: the anchor rides the D1 clock."""
    from test_judgment_thesis_revision import (
        _set_tick,
        _thesis_runner,
    )

    runner = _thesis_runner(tmp_path)
    sig = _qm_sig(kind="qm_d1")
    _set_tick(runner, 4260.0)
    runner._last_tick = dict(runner._last_tick, bid=4260.0,
                             ask=4260.05)
    runner._place_live_order(
        SimpleNamespace(name="qm_d1"), sig, {},
        verdict={"entry": 4260.0, "stop": 4245.0, "target": 4300.0,
                 "zone": None, "regime": "trend", "direction": 1},
        signal_ctx={"playbook": "qm_d1", "style_key": "qm_d1",
                    "style_bucket": "MACRO_SWING", "floor": 60.0,
                    "entry_total": 70.0, "zone_d": None,
                    "clock_tf": "D1", "defended_stop": 4245.0})
    anchor = runner._position_ctx[9001]["reentry_anchor"]
    assert anchor["kind"] == "qm_level"
    assert anchor["tf"] == "D1"


def test_qm_hunted_stopout_arms_reentry(tmp_path):
    """A hunted qm_m5 stop-out (wick beyond the stop, close back
    inside, QM anchor intact) parks for re-entry on the QM
    anchor — no zone_d needed — and re-arms on arrival."""
    from test_paul_reader import (
        _stack_all_frames,
        _test_runner,
        zigzag_frame,
    )

    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    m5 = zigzag_frame(freq="5min")
    # Last bar: wick to 4235 (below the 4245 stop), close back
    # at 4265 (inside, and above the anchor's 4260 far edge).
    m5.iloc[-1, m5.columns.get_loc("low")] = 4235.0
    m5.iloc[-1, m5.columns.get_loc("close")] = 4265.0
    m5.iloc[-2, m5.columns.get_loc("low")] = 4240.0
    m5.iloc[-2, m5.columns.get_loc("close")] = 4262.0
    runner._stack.frames["M5"] = m5
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-qm_m5-1", bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = {
        "playbook": "qm_m5", "zone_d": None,
        "reentry_anchor": {"top": 4300.0, "bottom": 4260.0,
                           "tf": "M5", "kind": "qm_level"},
        "invalidation": 4245.0, "clock_tf": "M5",
        "entry_total": 70.0}
    stats: dict = {"reconciled_closed": 0}
    runner._record_close(101, 4246.0, "stop", stats)
    book = runner._reentry_book
    assert book is not None and len(book.slots) == 1
    slot = book.slots[0]
    assert slot.parent_alert_id == "MT5-qm_m5-1"
    assert slot.anchor_kind == "qm_level"
    assert slot.hunt_wick == 4235.0
    runner._maintain_reentry_book(mid=4260.0)
    assert book.slots == []
    assert runner._reentry_attempts["MT5-qm_m5-1"] == 1
    rearmed = runner._setup_store.get("MT5-qm_m5-1-reentry-1")
    assert rearmed is not None
    assert rearmed.kind == "reentry"
    assert rearmed.entry_zone == [4260.0, 4300.0]
