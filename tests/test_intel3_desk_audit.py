"""Intel3 desk audit: overflow/inf/geometry/flood/render seams are
fail-closed — unknown is absent/HIGH, never zero/flat/LOW/live."""
import json
import math
import time
import zipfile

import pandas as pd
import pytest

from goldenswing.alerts.desk_bundle import build_desk_bundle, desk_bundle_name
from goldenswing.charts.desk import ticker_line
from goldenswing.charts.desk_web import render_desk_web
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
    size_for_trade,
)
from goldenswing.execution.desks import (
    DeskState,
    daily_loss_state,
    desk_risk_cap,
    effective_max_hold_secs,
    evaluate_desk,
    liquidity_levels,
    manage_positions,
)

HUGE = 10 ** 400
INF = math.inf


def _prop(**kw):
    base = {"playbook": "qm_m5", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0,
            "invalidation": "close below 4290"}
    base.update(kw)
    return DeskProposal(**base)


def _state(**kw):
    s = {"bias": 1, "regime_confidence": 0.9,
         "volatility": {"atr": 10.0},
         "phase": {"range_high": 4400.0, "range_low": 4200.0},
         "swings": {"confirmed_low": {"price": 4280.0},
                    "confirmed_high": {"price": 4350.0}},
         "momentum": {"velocity_atr": 1.0},
         "last_structure_event": {"kind": "bos", "direction": 1},
         "last_close": "2026-12-13T00:00:00Z"}
    s.update(kw)
    return s


def _sit(**over):
    per = {tf: _state() for tf in
           ("D1", "H4", "H2", "H1", "M15", "M5", "M1")}
    per.update(over)
    return {"per_tf": per}


# ---------------------------------------------------------- 1/2 overflow+inf
@pytest.mark.parametrize("kw", [
    {"entry": HUGE}, {"stop": HUGE}, {"tp1": HUGE},
    {"direction": HUGE},
    {"open_positions": HUGE}, {"consecutive_losses": HUGE},
    {"entry": 1.7e308, "stop": 1.0, "tp1": 1.79e308},
])
def test_huge_proposal_high_reject_no_crash(kw):
    p = _prop(**kw)
    assert classify_trade_risk(p).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(p).decision == "REJECT"
    assert p.tp1_r() in (None, 0.0) or math.isfinite(p.tp1_r())


def test_huge_attainable_high_not_low():
    # Risk class is not a restriction: HIGH, recorded, proposed.
    assert classify_trade_risk(
        _prop(attainable_r=HUGE)).risk_class == "HIGH"


def test_inf_tp1_r_not_low():
    p = _prop(entry=4300.0, stop=4300.0 - 1e-320, tp1=4320.0)
    assert classify_trade_risk(p).risk_class == "HIGH"


def test_size_inf_and_huge_zero():
    assert size_for_trade(balance=1e308, risk_pct=1.0,
                          entry=4300.0, stop=4299.999999) == 0.0
    assert size_for_trade(balance=HUGE, risk_pct=0.01,
                          entry=4300.0, stop=4290.0) == 0.0
    assert size_for_trade(balance="10000", risk_pct=0.01,
                          entry=4300.0, stop=4290.0) == 0.0


def test_ledger_outcome_sums_never_inf():
    led = OpportunityLedger()
    for r in (1e308, 1e308, HUGE, INF):
        led.record_outcome("x", "LOW", r)
    st = led.stats()
    assert st["unknown_outcomes"] == 4 and st["closed"] == 0
    assert math.isfinite(st["expectancy"])


def test_record_huge_geometry_not_bricking(tmp_path):
    path = tmp_path / "led.jsonl"
    led = OpportunityLedger(path)
    led.record(_prop(entry=HUGE), "REJECT", "x", "HIGH")
    restored = OpportunityLedger(path)  # no crash, counts survive
    assert restored.stats()["evaluated"] == 1
    assert restored.stats()["rejected"] == 1
    assert restored.review_missed_bars([(1e12, 9999.0, 1.0)]) == []


def test_restore_huge_lines_skipped(tmp_path):
    path = tmp_path / "led.jsonl"
    rows = [
        {"type": "desk_ledger_entry", "entry_id": "a", "playbook": "x",
         "direction": 1, "entry": HUGE, "stop": 9, "tp1": 12,
         "decision": "REJECT", "risk_class": "LOW", "ts": 1000},
        {"type": "desk_ledger_entry", "entry_id": "b", "playbook": "x",
         "direction": 1, "entry": 10, "stop": 9, "tp1": 12,
         "decision": "REJECT", "risk_class": "LOW", "ts": HUGE},
        {"type": "desk_ledger_outcome", "outcome_id": "o",
         "playbook": "x", "risk_class": "LOW", "r": HUGE,
         "result": "win"},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    led = OpportunityLedger(path)
    assert led.stats()["closed"] == 0
    # huge-ts entry may be retained only as never-judgeable
    assert led.review_missed_bars([(1e12, 13.0, 9.5)]) == []


# ---------------------------------------------------------- 3/4/5 gates
def test_swing_spread_gate():
    ev = evaluate_desk("swing", situation=_sit(), price=4300.0,
                       spread=10000.0, utc_hour=10)
    assert ev.plan is None and "spread" in ev.reason
    ok = evaluate_desk("swing", situation=_sit(), price=4300.0,
                       spread=0.24, utc_hour=10)
    assert ok.plan is not None


def test_lower_tf_false_string_holds():
    dec = ConsolidatedDesk().evaluate(_prop(
        lower_tf_measured=True, lower_tf_confirmed="false"))
    assert dec.decision == "HOLD"
    dec = ConsolidatedDesk().evaluate(_prop(
        lower_tf_measured="false", lower_tf_confirmed=False))
    assert dec.decision == "HOLD"  # judgment4: junk measured flag fails closed


@pytest.mark.parametrize("kw", [
    {"tp1": 4320.0, "tp2": 4310.0},          # inverted ladder
    {"tp1": None, "tp2": 4330.0},            # None-first ladder
    {"tp1": 4320.0, "tp2": None, "tp3": 4340.0},
    {"tp1": 4320.0, "tp2": 4320.0},          # equal rung
    {"direction": -1, "stop": 4310.0, "tp1": 4280.0, "tp2": 4290.0},
])
def test_ladder_geometry_rejected(kw):
    assert ConsolidatedDesk().evaluate(_prop(**kw)).decision == "REJECT"
    assert classify_trade_risk(_prop(**kw)).risk_class == "HIGH"


def _setup(**kw):
    base = {"setup_id": "s", "playbook": "ob", "direction": 1,
            "entry": 4300.0, "invalidation": 4290.0,
            "broker_stop": 4285.0, "target": 4340.0,
            "ob_top": 4310.0, "ob_bottom": 4290.0, "atr": 10.0}
    base.update(kw)
    return SetupLifecycle(**base)


@pytest.mark.parametrize("kw", [
    {"target": 4290.0}, {"invalidation": 4310.0},
    {"broker_stop": 4310.0}, {"ob_top": 4280.0, "ob_bottom": 4310.0},
    {"entry": HUGE}, {"target": HUGE},
    {"direction": -1},  # long geometry, short direction
])
def test_setup_wrong_side_refused(kw):
    with pytest.raises(ValueError):
        _setup(**kw)


def test_setup_outcome_r_never_inf():
    try:
        s = _setup(entry=4300.0, invalidation=4299.0,
                   broker_stop=4300.0 - 1e-9, target=1e308,
                   ob_bottom=4299.0)
    except ValueError:
        return  # refused at construction: also fail-closed
    out = s.trade_outcome(
        [{"low": 4295.0, "high": 1e308, "close": 4345.0}])
    assert math.isfinite(out["r"])


# ---------------------------------------------------------- 6 manage
def test_manage_ticket_dedupe_future():
    rows = [
        {"desk": "swing", "dir": 1, "opened": 0},               # no ticket
        {"ticket": 1, "desk": "swing", "dir": 1, "opened": 0},
        {"ticket": 1, "desk": "swing", "dir": 1, "opened": 0},  # dup
        {"ticket": 2, "desk": "swing", "dir": 1, "opened": 10 ** 9},
        {"ticket": [3], "desk": "swing", "dir": 1, "opened": 0},
        {"ticket": 4, "desk": "swing", "dir": 1, "opened": HUGE},
    ]
    acts = manage_positions(rows, anchor_side=-1, now=100000.0)
    assert [a["ticket"] for a in acts] == [1]


# ---------------------------------------------------------- 7 ledger restore
def test_restore_forged_vocabulary_geometry(tmp_path):
    path = tmp_path / "led.jsonl"
    good = {"type": "desk_ledger_entry", "entry_id": "g",
            "playbook": "x", "direction": 1, "entry": 10, "stop": 9,
            "tp1": 12, "decision": "REJECT", "risk_class": "LOW",
            "ts": 1000}
    rows = [dict(good, entry_id="1", decision="PROPOSE_MAYBE"),
            dict(good, entry_id="2", risk_class="TINY"),
            dict(good, entry_id="3", stop=11),       # wrong side
            dict(good, entry_id="4", tp1=9.5),       # wrong side
            dict(good, entry_id="5", ts=None),
            dict(good, entry_id="6", ts=INF),
            {"type": "desk_ledger_outcome", "outcome_id": "o1",
             "playbook": "x", "risk_class": "TINY", "r": 5,
             "result": "win"},
            {"type": "desk_ledger_outcome", "outcome_id": "o2",
             "playbook": "x", "risk_class": "LOW", "r": -5,
             "result": "win"},                        # inconsistent
            {"type": "desk_ledger_outcome", "outcome_id": "o3",
             "playbook": "x", "risk_class": "LOW", "r": 5,
             "result": "jackpot"}]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    led = OpportunityLedger(path)
    assert led.stats()["closed"] == 0
    assert led.review_missed_bars([(1e12, 13.0, 9.5)]) == []
    assert led.stats()["missed"] == 0


def test_ledger_path_junk_named(tmp_path):
    with pytest.raises((ValueError, TypeError)):
        OpportunityLedger(123)
    with pytest.raises((ValueError, OSError)):
        OpportunityLedger(tmp_path)  # a directory, not a file


# ---------------------------------------------------------- 8/9 perf + flood
def test_review_not_quadratic():
    led = OpportunityLedger()
    for i in range(50):
        e = led.record(_prop(playbook=f"p{i}"), "REJECT", "x", "LOW")
        e.ts = 0.0
    bars = [(float(i + 1), 4310.0, 4295.0) for i in range(200_000)]
    t0 = time.monotonic()
    assert led.review_missed_bars(bars) == []
    assert time.monotonic() - t0 < 5.0
    highs = [4310.0] * 200_000
    lows = [4295.0] * 200_000
    t0 = time.monotonic()
    led.review_missed(highs, lows)
    assert time.monotonic() - t0 < 5.0


def test_aggregate_flood_capped():
    led = OpportunityLedger()
    for i in range(3000):
        led.record_outcome(f"playbook-{i}-" + "x" * 500, "LOW", 1.0)
    st = led.stats()
    assert len(st["by_playbook"]) <= 513
    assert all(len(k) <= 128 for k in st["by_playbook"])
    assert st["closed"] == 3000


# ---------------------------------------------------------- 10 bundle
def test_bundle_validation(tmp_path):
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day="2026-11-09",
                          png=5, caption="c")
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day="2026-11-09",
                          png="notpng", caption="c")
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day=None,
                          png=b"\x89PNG", caption="c")
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day="../../etc/x",
                          png=b"\x89PNG", caption="c")
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day="x" * 500,
                          png=b"\x89PNG", caption="c")
    with pytest.raises((ValueError, TypeError)):
        desk_bundle_name("../2026-11-09")
    assert list(tmp_path.iterdir()) == []


def test_bundle_stats_strict_json(tmp_path):
    zp, family = build_desk_bundle(
        out_dir=tmp_path, day="2026-11-09", png=bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c6360000200000500017a5eab3f0000000049454e44ae426082"),
        caption="cap",
        stats={"pnl": float("nan"), "equity": INF, "trades": "7",
               "win_rate": 500, "currency": ["USD"],
               "halted": "false"})
    # halted="false" is not a bool: unknown reads None, never a
    # fabricated False (scripts4a doctrine, pinned there too).
    assert family["stats"]["halted"] is None
    assert family["stats"]["pnl"] is None
    assert family["stats"]["trades"] is None
    with zipfile.ZipFile(zp) as zf:
        raw = zf.read("manifest.json").decode()
    assert "NaN" not in raw and "Infinity" not in raw
    json.loads(raw)


# ---------------------------------------------------------- 11 render
def test_desk_web_unknown_not_zero_or_absurd():
    page = render_desk_web({"expectancy": -1e308,
                            "participation_rate": 5.0})
    assert "No closed trades yet" not in page
    assert "500%" not in page and "-100%" not in page
    assert "1" * 50 not in page
    page = render_desk_web({"closed": 2.9, "expectancy": 0.5,
                            "by_playbook": {"x": {
                                "closed": 2.9, "expectancy": 1e308,
                                "win_rate": 5.0}}})
    assert "500%" not in page and "1" * 50 not in page
    page = render_desk_web({"closed": "3", "expectancy": b"0.5"})
    assert "Desk expectancy" not in page


def test_ticker_unknown_freshness_and_str_measurements():
    line = ticker_line({"symbol": "XAUUSD", "price": 4300.0,
                        "tick_state": "banana", "tick_age_s": 5,
                        "dxy": 100.0, "session": "london"})
    assert "freshness unknown" in line
    line = ticker_line({"symbol": "XAUUSD", "price": "4300",
                        "tick_state": "live", "dxy": b"100"})
    assert "4300" not in line and "DXY 100" not in line
    line = ticker_line({"price": HUGE, "tick_state": "live",
                        "tick_age_s": HUGE})
    assert "1" * 50 not in line
    line = ticker_line({"price": 4300.0, "tick_state": "stale",
                        "tick_age_s": 1e308})
    assert "1" * 50 not in line


def test_desk_risk_cap_exact_and_huge():
    assert desk_risk_cap("0.003", 0.02) == 0.0
    assert desk_risk_cap(b"0.003", 0.02) == 0.0
    assert desk_risk_cap(HUGE, 0.02) == 0.0
    assert daily_loss_state(HUGE)["halt"] is True
    assert len(daily_loss_state(-1e308)["reason"]) < 300
    assert effective_max_hold_secs("scalp", 1e308) == 900
    assert effective_max_hold_secs("scalp", HUGE) == 900


def test_range_pos_inf_not_rendered():
    sit = _sit(H2=_state(phase={"range_high": 4300.0000001,
                                "range_low": 4300.0}))
    ev = evaluate_desk("swing", situation=sit, price=1e308,
                       spread=0.1, utc_hour=10)
    assert ev.plan is None and len(ev.reason) < 300 and "inf" not in ev.reason


# ---------------------------------------------------------- 12 junk total
def test_junk_total_no_crash():
    assert classify_trade_risk(None).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(None).decision == "REJECT"
    led = OpportunityLedger()
    led.record(None, "REJECT", "x", "HIGH")
    assert led.stats()["evaluated"] == 1
    lc = TradeLifecycle(None)
    lc.advance("closed", r=HUGE)
    with pytest.raises(ValueError):
        evaluate_desk(["swing"], situation=_sit(), price=4300.0,
                      spread=0.1, utc_hour=10)
    ev = evaluate_desk("swing", situation=_sit(), price=HUGE,
                       spread=HUGE, utc_hour=10, as_of="junk")
    assert ev.plan is None
    st = DeskState("scalp")
    st.record_close(1e308, HUGE)
    st.record_close(-1.0, HUGE)
    assert math.isfinite(st.stats.sum_r)


def test_liquidity_dup_columns():
    frame = pd.DataFrame([[1.0, 2.0, 1.0, 2.0]] * 10,
                         columns=["high", "low", "high", "low"])
    assert liquidity_levels(frame) == ([], [])
