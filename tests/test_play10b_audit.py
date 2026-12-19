"""Playbooks round10 slice B: killzone/judas/inversion/turtle/
sweep-reclaim/sweep-reversal/market-maker/auction/session/
live-band/narrative degenerate emission, fail-closed.

Failing-first on base 3c25278: auction/session/narrative live
gates accepted any instrument/kind/score with no setup facts;
inversion/turtle facts never tied entry/invalidation to the
zone/FVG they claimed; killzone/judas facts were not bound to
their target/stop/ATR or to the bars they named; live_band
journalled secret-labelled kinds/factors/context and inverted
or foreign entry zones; restored armed/sweep/zone records
accepted respelled twins, secret extras, foreign-scale widths
and phase dressing (a swept record carrying frozen entry
levels); auction/session situation zones coerced string levels,
ignored inverted zones, copied secret ids/opening types, and
their signal constructors minted wrong-side geometry;
narrative frames accepted subclasses/duplicate bars/respelled
twin columns and a forged ENTRY state scored/emitted at a
foreign zone level and a future index; market-maker as-of
reads used unsorted/duplicate clocks and string values, pools
and run_cell carried secret kinds; sweep-reclaim duplicated
its clock, read a respelled twin column and a foreign-scale
H1 bias, and simulate() booked R for incoherent signals;
inversion HTF/family helpers crashed or double-counted.
Honest setups still emit and pass their own gates; registry
stays 139, setup types additive only.
"""
import copy
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import auction_value as AV
from goldenswing.playbooks import inversion as INV
from goldenswing.playbooks import judas_swing as JS
from goldenswing.playbooks import killzone_open as KZ
from goldenswing.playbooks import market_maker as MM
from goldenswing.playbooks import narrative as NAR
from goldenswing.playbooks import session_range as SRG
from goldenswing.playbooks import sweep_reclaim as SRC
from goldenswing.playbooks import turtle_soup as TS
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.live_band import live_band_ok
from goldenswing.playbooks.sweep_reversal import SweepReversalPlaybook, strict_band_ok

SECRET = "api_key=sk-live-1234567890"


def _frame(n=60, base=4000.0, freq="1h", start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"time": idx, "open": base, "high": base + 1.0,
         "low": base - 1.0, "close": base, "volume": 100.0},
        index=idx)


def _ctx(df, instrument="XAUUSD"):
    return EngineContext(df=df, states=[], years=1.0,
                         instrument=instrument)


def _sig(df, kind, score=70.0, direction=1, index=None, **kw):
    index = len(df) - 1 if index is None else index
    entry = float(df["close"].iloc[index])
    d = direction
    sig = GoldenSignal(
        index=index, timestamp=df.index[index], direction=d,
        score=score, kind=kind, factors=["honest_factor"],
        entry_zone=(entry, entry), entry_ref=entry,
        invalidation=entry - 5.0 * d,
        targets=[entry + 10.0 * d], atr=5.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


def _rows_df(rows, start="2026-01-04 17:00"):
    idx = pd.date_range(start, periods=len(rows), freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows],
         "high": [r[1] for r in rows],
         "low": [r[2] for r in rows],
         "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)}, index=idx)


KZ_ROWS = ([(101.0, 102.0, 100.0, 101.0)] * 14 + [
    (101.0, 103.5, 101.0, 103.0),
    (103.0, 103.0, 101.8, 102.5),
    (102.5, 104.0, 102.0, 103.5),
    (103.5, 105.0, 103.0, 104.5)])
JU_ROWS = ([(101.0, 102.0, 100.0, 101.0)] * 14 + [
    (101.0, 103.5, 101.0, 101.5),
    (101.5, 101.5, 100.0, 100.5),
    (100.5, 101.0, 99.0, 99.5),
    (99.5, 102.5, 99.0, 101.0),
    (101.0, 101.5, 98.0, 99.0)])


# ------------------------------------------------------- live band
def test_live_band_secret_respelled_and_zone_forgery():
    df = _frame()
    ctx = _ctx(df.copy())
    honest = _sig(df, "sweep_reversal")
    assert live_band_ok(honest, ctx) == (True, "")
    assert strict_band_ok(honest, ctx) == (True, "")
    for kind in (SECRET, "password=hunter2", "Bearer abc123456",
                 "kind with spaces", "ＫＩＮＤ", "kind/name",
                 "kind:name", "_kind", "9kind"):
        sig = _sig(df, kind)
        assert live_band_ok(sig, ctx)[0] is False, kind
        assert strict_band_ok(sig, ctx)[0] is False, kind
    sig = _sig(df, "sweep_reversal", factors=[SECRET])
    assert live_band_ok(sig, ctx)[0] is False
    sig = _sig(df, "sweep_reversal", factors="honest")
    assert live_band_ok(sig, ctx)[0] is False
    sig = _sig(df, "sweep_reversal")
    sig.live_context = {"api_key": "sk-live-123"}
    assert live_band_ok(sig, ctx)[0] is False
    entry = float(df["close"].iloc[-1])
    for zone in ((entry + 5, entry - 5), (40.0, 41.0),
                 (entry + 100, entry + 101), "zone", (entry,)):
        sig = _sig(df, "sweep_reversal", entry_zone=zone)
        assert live_band_ok(sig, ctx)[0] is False, zone
    sig = _sig(df, "sweep_reversal", sweep_index=len(df) + 5)
    assert live_band_ok(sig, ctx)[0] is False
    # Respelled twin column beside the real close: a second,
    # contradictory price fact the exact reader would ignore.
    twin = df.copy()
    twin["Close"] = 40.0
    assert live_band_ok(honest, _ctx(twin))[0] is False
    # Boundary dressing: entry_near_bar must be an exact bool,
    # a falsy string/0 must not skip the entry-vs-bar check.
    far = _sig(df, "sweep_reversal", entry_ref=entry + 150.0,
               entry_zone=(entry + 150.0, entry + 150.0),
               invalidation=entry + 145.0,
               targets=[entry + 160.0])
    for junk in (0, "", "no", None, 1):
        assert strict_band_ok(far, ctx,
                              entry_near_bar=junk)[0] is False


def test_sweep_reversal_kind_score_sweep_coherence():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = SweepReversalPlaybook()
    honest = _sig(df, "sweep_reversal", sweep_index=len(df) - 3)
    assert pb.check_live_signal(honest, ctx) == (True, "")
    cont = _sig(df, "continuation", sweep_index=None)
    assert pb.check_live_signal(cont, ctx) == (True, "")
    for sig in (_sig(df, "turtle_soup", sweep_index=len(df) - 3),
                _sig(df, "sweep_reversal", score=34.9,
                     sweep_index=len(df) - 3),
                _sig(df, "sweep_reversal", sweep_index=None),
                _sig(df, "sweep_reversal",
                     sweep_index=len(df) - 30),
                _sig(df, "continuation",
                     sweep_index=len(df) - 3)):
        assert pb.check_live_signal(sig, ctx)[0] is False, sig.kind
    eur = _ctx(df.copy(), instrument="EURUSD")
    assert pb.check_live_signal(honest, eur)[0] is False


# ------------------------------------------- auction/session/narrative
def _auction_ctx(entry=4000.0):
    return {
        "family": "auction_value",
        "hypothesis": "value_acceptance",
        "formation_tf": "H1", "trigger_tf": "M15",
        "entry_tf": "M15", "expected_hold_bars": 16,
        "situation_id": "sit-1", "volume_basis": "tick_volume",
        "value": {"poc": entry, "vah": entry + 5.0,
                  "val": entry - 5.0, "day_key": "2026-01-05",
                  "bars": 10, "volume_basis": "tick_volume",
                  "migration": None},
        "probe": {"probe_ts": "2026-01-05", "extreme_price": entry,
                  "ref": {}, "outside_closes": 2},
        "invalidation_terms": ["close back inside"]}


def _session_ctx(entry=4000.0):
    return {
        "family": "session_range",
        "hypothesis": "opening_range_breakout",
        "formation_tf": "H1", "trigger_tf": "M15",
        "entry_tf": "M15", "situation_id": None,
        "opening_type": "open_drive",
        "day": {"day_key": "2026-01-05",
                "range": {"high": entry + 2.0, "low": entry - 2.0,
                          "width": 4.0, "mid": entry,
                          "bar_ts": "2026-01-05"},
                "asia": {"high": entry + 1.0, "low": entry - 1.0,
                         "mid": entry, "width": 2.0, "bars": 7}},
        "invalidation_terms": ["close back inside"]}


def test_auction_session_narrative_live_gate_facts():
    df = _frame()
    ctx = _ctx(df.copy())
    eur = _ctx(df.copy(), instrument="EURUSD")
    cases = [
        (AV.AuctionValueAcceptancePlaybook(), _auction_ctx(), 64.0),
        (SRG.SessionOpeningBreakoutPlaybook(), _session_ctx(), 64.0),
    ]
    for pb, facts, score in cases:
        sig = _sig(df, pb.name, score=score)
        sig.live_context = copy.deepcopy(facts)
        assert pb.check_live_signal(sig, ctx) == (True, ""), pb.name
        assert pb.check_live_signal(sig, eur)[0] is False
        for mut in ("kind", "score", "nofacts", "hypothesis",
                    "foreign", "secret"):
            bad = _sig(df, pb.name, score=score)
            bad.live_context = copy.deepcopy(facts)
            if mut == "kind":
                bad.kind = "session_opening_breakout" \
                    if pb.name.startswith("auction") \
                    else "auction_value_acceptance"
            elif mut == "score":
                bad.score = 10.0
            elif mut == "nofacts":
                bad.live_context = {}
            elif mut == "hypothesis":
                bad.live_context["hypothesis"] = "value_rejection" \
                    if pb.name.startswith("auction") \
                    else "asia_range_play"
            elif mut == "foreign":
                if pb.name.startswith("auction"):
                    bad.live_context["value"].update(
                        poc=40.0, vah=41.0, val=39.0)
                else:
                    bad.live_context["day"]["range"].update(
                        high=41.0, low=39.0, width=2.0, mid=40.0)
            else:
                bad.live_context["situation_id"] = SECRET
            assert pb.check_live_signal(bad, ctx)[0] is False, \
                (pb.name, mut)
    # Narrative: complete-chain facts or nothing.
    pb = NAR.NarrativePlaybook()
    facts = {"narrative_state": 5, "narrative": "ENTRY LONG",
             "zone": {"level": 4000.0},
             "sweep": {"wick": 3990.0, "edge": 4000.0},
             "displacement": {"valid": True, "move_atr": 2.0},
             "confirm": {"decision": "confirm"}}
    sig = _sig(df, "narrative", score=70.0)
    sig.live_context = copy.deepcopy(facts)
    assert pb.check_live_signal(sig, ctx) == (True, "")
    assert pb.check_live_signal(sig, eur)[0] is False
    for mut in ("kind", "score", "state", "zone", "secret"):
        bad = _sig(df, "narrative", score=70.0)
        bad.live_context = copy.deepcopy(facts)
        if mut == "kind":
            bad.kind = "auction_value_acceptance"
        elif mut == "score":
            bad.score = 59.9
        elif mut == "state":
            bad.live_context["narrative_state"] = 4
        elif mut == "zone":
            bad.live_context["zone"] = {"level": 40.0}
        else:
            bad.live_context["zone"] = {"level": 4000.0,
                                        "api_key": "x"}
        assert pb.check_live_signal(bad, ctx)[0] is False, mut


def test_auction_session_situation_and_signal_constructors():
    pb = AV.AuctionValueAcceptancePlaybook()
    pb.set_situation({
        "situation_id": SECRET,
        "location": {"zones_above": [
            {"bottom": "4010", "top": 4020.0},
            {"bottom": 4010.0, "top": 4005.0},
            {"bottom": 1000000.0, "top": 1000010.0},
            {"bottom": 4020.0, "top": 4030.0}]}})
    assert pb._next_zone(4000.0, 1) == 4020.0
    assert pb._situation_id() is None
    assert AV._value_block(
        {"status": "ok", "poc": "40", "vah": 39.0, "val": 41.0,
         "day_key": SECRET, "bars": "x",
         "volume_basis": "secret", "migration": SECRET}) is None
    good = AV._value_block(
        {"status": "ok", "poc": 4000.0, "vah": 4005.0,
         "val": 3995.0, "day_key": "2026-01-05", "bars": 10,
         "volume_basis": "tick_volume", "migration": None})
    assert good["poc"] == 4000.0
    sp = SRG.SessionOpeningBreakoutPlaybook()
    sp.set_situation({
        "situation_id": SECRET,
        "regime": {"day": {"opening_type": SECRET}},
        "location": {"zones_above": [
            {"bottom": "4010", "top": 4020.0},
            {"bottom": 4020.0, "top": 4030.0}]}})
    assert sp._zone_beyond(4000.0, 1) == 4020.0
    assert sp._opening_type() is None
    assert sp._situation_id() is None
    assert SRG._range_block(
        {"high": 41.0, "low": 39.0, "width": 99.0, "mid": 1.0,
         "ts": SECRET}) is None
    assert SRG._asia_block(
        {"high": "41", "low": 39.0, "mid": 40.0, "width": 2.0,
         "bars": 7}) is None
    # Respelled formation clock: the frame is absent, never
    # silently read on the default clock.
    df = _frame()
    for tf in ("h1", " H1", "H1 ", "Ｈ１", "H4", "M15"):
        p = AV.AuctionValueAcceptancePlaybook()
        p.set_formation(df, tf)
        assert p._formation_frame is None, tf
        q = SRG.SessionOpeningBreakoutPlaybook()
        q.set_formation(df, tf)
        assert q._formation_frame is None, tf
    p = AV.AuctionValueAcceptancePlaybook()
    p.set_formation(df, "H1")
    assert p._formation_frame is not None
    # Signal constructors mint nothing from forged geometry.
    forged = {"index": "x", "timestamp": SECRET, "direction": 1,
                  "score": 999.0, "factors": [SECRET],
                  "entry_ref": "4000", "entry_zone": (4010.0, 3990.0),
                  "invalidation": 4010.0, "targets": [3990.0], "atr": -5.0,
                  "context": {"api_key": "x"}}
    assert pb._signal(**forged) is None
    assert sp._signal(**forged) is None
    honest = {"index": 10, "timestamp": df.index[10], "direction": 1,
                  "score": 64.0, "factors": ["honest"],
                  "entry_ref": 4000.0, "entry_zone": (3999.0, 4001.0),
                  "invalidation": 3995.0, "targets": [4010.0], "atr": 5.0,
                  "context": {"family": "x"}}
    assert pb._signal(**honest) is not None
    assert sp._signal(**honest) is not None


# -------------------------------------- killzone / judas coherence
def test_killzone_judas_honest_and_forged_facts():
    for cls, rows, t in ((KZ.KillzoneOpenPlaybook, KZ_ROWS, 15),
                         (JS.JudasSwingPlaybook, JU_ROWS, 17)):
        df = _rows_df(rows)
        ctx = _ctx(df.copy())
        cands = cls().candidates(ctx)
        assert len(cands) == 1, cls.name
        cand = cands[0]
        assert cls().check_context(cand, ctx) == (True, "")
        sig = cand.outcome.signal
        facts = copy.deepcopy(cand.context)
        for mut in ("kind", "score", "target", "atr", "secret",
                    "bar"):
            bad_facts = copy.deepcopy(facts)
            bad = copy.deepcopy(sig)
            if mut == "kind":
                bad.kind = "judas_swing" \
                    if cls.name == "killzone_open" \
                    else "killzone_open"
            elif mut == "score":
                bad.score = 61.0
            elif mut == "target":
                bad_facts["target"] = bad_facts["entry"] + \
                    100.0 * bad_facts["direction"]
            elif mut == "atr":
                bad_facts["atr"] = bad_facts["atr"] * 10.0
            elif mut == "secret":
                bad_facts["api_key"] = "x"
            else:
                key = "breakout_idx" if cls.name == "killzone_open" \
                    else "sweep_idx"
                bad_facts[key] = 3
                if cls.name == "judas_swing":
                    bad_facts["trigger_idx"] = 4
                    bad_facts["confirm_idx"] = 5
                    bad_facts["retest_idx"] = t
            assert cls().check_live_signal(
                bad, ctx, context=bad_facts)[0] is False, \
                (cls.name, mut)


def test_killzone_ladder_absorption_structural_forgery():
    lad = KZ.declare_nina_ladder(entry=100.0, stop=99.0,
                                 direction=1,
                                 levels_ahead=[102.5, 102.5])
    assert lad.tp1 == 102.5
    for levels in (["102.5"], [100000.0], (x for x in [102.5]),
                   [102.5, "x"], [float("nan")]):
        lad = KZ.declare_nina_ladder(entry=100.0, stop=99.0,
                                     direction=1,
                                     levels_ahead=levels)
        assert lad.tp1 is None, levels
    o = np.full(60, 100.0)
    h = np.full(60, 103.0)
    lo = np.full(60, 99.5)
    c = np.full(60, 102.0)
    good_legs = [{"role": "tp1", "price": 101.5, "fraction": 0.5},
                 {"role": "tp2", "price": 102.5, "fraction": 0.25},
                 {"role": "runner", "price": 103.5,
                  "fraction": 0.25}]
    assert KZ.simulate_ladder_exit(
        1, 100.0, 99.0, 98.0, NS(legs=good_legs),
        o, h, lo, c, 1) is not None
    for legs in (good_legs + [dict(good_legs[2])],
                 [dict(good_legs[0], api_key="x")],
                 [{"role": "tp1", "price": 101.5,
                   "fraction": 0.9}],
                 [{"role": "tp1", "price": 100000.0,
                   "fraction": 0.5}]):
        assert KZ.simulate_ladder_exit(
            1, 100.0, 99.0, 98.0, NS(legs=legs),
            o, h, lo, c, 1) is None, legs
    # Impossible bar in the walk voids the outcome.
    assert KZ.simulate_ladder_exit(
        1, 100.0, 99.0, 98.0, NS(legs=good_legs),
        o, h, lo, np.full(60, 200.0), 1) is None
    v = np.full(21, 1000.0)
    v[-1] = 4000.0
    read = KZ.absorption_read(o[:21], h[:21], lo[:21], c[:21],
                              v, 20, 99.0, 1, 1.0)
    assert read["read"] == "absorbed"
    for direction, level, atr in ((True, 99.0, 1.0),
                                  (1, 40.0, 1.0),
                                  (1, 99.0, 1e9)):
        read = KZ.absorption_read(o[:21], h[:21], lo[:21],
                                  c[:21], v, 20, level,
                                  direction, atr)
        assert read["read"] == "unavailable", (direction, level)
    hh = np.array([100., 101, 102, 103, 102, 101, 100, 101,
                   102, 103.])
    assert KZ.structural_levels_ahead(hh, hh - 2, 100.0, 1, 9)
    assert KZ.structural_levels_ahead(hh, hh - 2, 100.0,
                                      True, 9) == []
    assert KZ.structural_levels_ahead(hh, hh - 2, 40.0, 1, 9) \
        == []


def test_restored_records_phase_and_twin_forgery():
    arm = {"session": "london", "pre_low": 100.0,
           "pre_high": 102.0, "armed_idx": 14,
           "breakout": {"direction": 1, "edge": 102.0, "idx": 14},
           "pullback": 101.8}
    assert KZ._restored_armed(arm, "london") is not None
    for mut in (dict(arm, Direction=-1), dict(arm, api_key="x"),
                dict(arm, pre_low=1.0), dict(arm, pullback=1.0),
                dict(arm, armed_idx=10 ** 7,
                     breakout={"direction": 1, "edge": 102.0,
                               "idx": 10 ** 7})):
        assert KZ._restored_armed(mut, "london") is None, mut
    base = {"sweep_idx": 14, "direction": -1, "phase": "swept",
                "sweep_level": 102.0, "sweep_high": 103.5,
                "sweep_low": 101.0, "sweep_close": 101.5,
                "sweep_open": 101.0, "sweep_extreme": 103.5,
                "opp_extreme": 101.0, "trigger_level": 101.5,
                "expiry_bar": 19}
    for mod, extra in ((JS, {"sweep_session": "london"}),
                       (TS, {})):
        assert mod.SweepRecord.from_dict(
            dict(base, **extra)) is not None
        for mut in ({"entry": 40.0, "stop": 104.0, "target": 90.0},
                    {"Direction": 1}, {"api_key": "x"},
                    {"expiry_bar": 999}):
            try:
                mod.SweepRecord.from_dict(
                    dict(base, **extra, **mut))
            except (TypeError, ValueError):
                pass
            else:
                raise AssertionError((mod.__name__, mut))
    armed = dict(base, phase="armed", trigger_idx=15,
                 confirm_idx=16, entry=102.0, stop=104.0,
                 invalidation=103.5, target=90.0, atr=2.0,
                 expiry_bar=28, sweep_session="london")
    try:
        JS.SweepRecord.from_dict(armed)  # target is not 1.5R
    except ValueError:
        pass
    else:
        raise AssertionError("judas armed target dressing")
    zone = {"top": 102.0, "bottom": 100.0, "direction": 1,
            "formed_idx": 10, "state": "inverted",
            "inversion_idx": 20}
    assert INV._restored_zone("10", zone) is not None
    for mut in (dict(zone, Direction=-1), dict(zone, api_key="x"),
                dict(zone, top=100000.0),
                dict(zone, top=100.0000001)):
        assert INV._restored_zone("10", mut) is None, mut


# ----------------------------------------- inversion / turtle zones
def test_inversion_turtle_zone_coherence():
    df = _frame(n=30, base=100.0)
    df.loc[df.index[15], ["open", "high", "low", "close"]] = \
        [100.0, 100.5, 98.5, 99.0]
    df.loc[df.index[20], ["open", "high", "low", "close"]] = \
        [99.5, 101.0, 99.0, 100.0]
    ctx = _ctx(df.copy())
    sig = _sig(df, "inversion", score=60.0, direction=-1,
               index=20, invalidation=102.0, targets=[96.25],
               atr=2.0)
    facts = {"direction": -1, "entry": 100.0, "stop": 102.5,
             "invalidation": 102.0, "target": 96.25, "atr": 2.0,
             "zone_top": 102.0, "zone_bottom": 100.0,
             "zone_formed_idx": 10, "inversion_idx": 15,
             "retest_idx": 20}
    pb = INV.InversionPlaybook()
    assert pb.check_live_signal(sig, ctx, context=facts) == \
        (True, "")
    for mut in ("nozone", "foreign", "entry", "kind", "score"):
        bad_facts = copy.deepcopy(facts)
        bad = copy.deepcopy(sig)
        if mut == "nozone":
            bad_facts.pop("zone_top")
            bad_facts.pop("zone_bottom")
        elif mut == "foreign":
            bad_facts.update(zone_top=41.0, zone_bottom=40.0)
        elif mut == "entry":
            bad_facts["entry"] = 101.0
        elif mut == "kind":
            bad.kind = "turtle_soup"
        else:
            bad.score = 61.0
        assert pb.check_live_signal(
            bad, ctx, context=bad_facts)[0] is False, mut
    # Turtle: entry is the FVG near edge, invalidation far edge.
    df.loc[df.index[10], ["open", "high", "low", "close"]] = \
        [102.0, 103.5, 101.0, 101.5]
    df.loc[df.index[12], ["open", "high", "low", "close"]] = \
        [101.5, 102.0, 100.5, 101.0]
    ctx = _ctx(df.copy())
    sig = _sig(df, "turtle_soup", score=60.0, direction=-1,
               index=20, invalidation=102.0, targets=[94.0],
               atr=2.0)
    facts = {"direction": -1, "entry": 100.0, "stop": 104.0,
             "invalidation": 102.0, "target": 94.0, "atr": 2.0,
             "sweep_idx": 10, "trigger_idx": 12,
             "confirm_idx": 15, "retest_idx": 20,
             "fvg_formed_idx": 14, "fvg_top": 102.0,
             "fvg_bottom": 100.0, "sweep_level": 102.5,
             "sweep_extreme": 103.5}
    pb = TS.TurtleSoupPlaybook()
    assert pb.check_live_signal(sig, ctx, context=facts) == \
        (True, "")
    for mut in ("nofvg", "foreign", "entry", "sweep"):
        bad_facts = copy.deepcopy(facts)
        if mut == "nofvg":
            bad_facts.pop("fvg_top")
        elif mut == "foreign":
            bad_facts.update(fvg_top=41.0, fvg_bottom=40.0)
        elif mut == "entry":
            bad_facts["entry"] = 101.0
        else:
            bad_facts.update(sweep_level=40.0,
                             sweep_extreme=41.0)
        assert pb.check_live_signal(
            sig, ctx, context=bad_facts)[0] is False, mut


def test_inversion_htf_and_family_helpers():
    df = _frame(n=600, base=100.0)
    d1, h4 = INV.htf_bias_context(df)
    assert len(d1) == len(h4) == 600
    for bad in ("x", None, df.assign(
            close=df["close"].astype(str)),
            df.set_axis(pd.DatetimeIndex(
                [df.index[0]] * len(df)))):
        d1, h4 = INV.htf_bias_context(bad)
        assert len(d1) == len(h4) == 0, type(bad)
    cand = NS(context={"entry": 100.0, "stop": 98.0,
                       "direction": 1},
              entry_index=10, exit_index=20)
    meas = INV.family_measurement(df, [cand, cand, cand])
    assert meas["trades"] == 1  # aliased duplicate is one trade
    corrupt = df.copy()
    corrupt.loc[corrupt.index[15], "high"] = np.nan
    assert INV.family_measurement(corrupt, [cand])["trades"] == 0
    assert INV.family_measurement("x", [cand])["trades"] == 0


# ------------------------------------------------------- narrative
def test_narrative_frame_state_and_signal_forgery():
    df = _frame(n=50, freq="15min")
    assert NAR._valid_frame(df)
    assert not NAR._valid_frame(df.set_axis(pd.DatetimeIndex(
        [df.index[0]] * len(df))))
    twin = df.copy()
    twin["Close"] = 40.0
    assert not NAR._valid_frame(twin)

    class Sub(pd.DataFrame):
        @property
        def _constructor(self):
            return Sub
    assert not NAR._valid_frame(Sub(df))
    assert list(NAR._clean_frames(
        {"h4": df, "H4 ": df, "Ｈ４": df, "H4": df}).keys()) \
        == ["H4"]
    from goldenswing.live.narrative import ENTRY, NarrativeState
    st = NarrativeState()
    st.state = ENTRY
    st.direction = 1
    st.zone = {"level": 4000.0}
    st.sweep = {"wick": 3990.0, "edge": 4000.0}
    st.displacement = {"valid": True, "move_atr": 2.0}
    st.confirm = {"decision": "confirm"}
    st.freshness = {"effective_score": 50.0}
    st.entry = {"price": 4000.0, "stop": 3990.0,
                "targets": [4020.0, 4040.0, 4060.0], "atr": 5.0}
    assert NAR.chain_score(st) >= 60.0
    sig = NAR._signal_from_state(st, df, index=49)
    assert sig is not None and sig.index == 49
    assert NAR._signal_from_state(st, df, index=999) is None
    for mut in ("foreign", "secret", "epsilon", "targets"):
        bad = copy.deepcopy(st)
        if mut == "foreign":
            bad.zone = {"level": 40.0}
        elif mut == "secret":
            bad.zone = {"level": 4000.0, "api_key": "x"}
        elif mut == "epsilon":
            bad.entry = dict(bad.entry, stop=3999.999999)
        else:
            bad.entry = dict(
                bad.entry,
                targets=[4020.0] * 40)
        assert NAR._signal_from_state(bad, df, index=49) is None, \
            mut
    # Caller mutation after emission must not rewrite the signal.
    sig.live_context["zone"]["level"] = 40.0
    assert st.zone["level"] == 4000.0


# ---------------------------------------------------- market maker
def _mm_frame(n=600, base=4000.0, freq="15min", seed=3):
    rng = np.random.default_rng(seed)
    c = base + np.cumsum(rng.normal(0, 2, n))
    o = np.roll(c, 1)
    o[0] = c[0]
    return pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=n, freq=freq),
         "open": o, "high": np.maximum(o, c) + 1.0,
         "low": np.minimum(o, c) - 1.0, "close": c})


def test_market_maker_clock_pool_and_kind_forgery():
    m15 = _mm_frame()
    h1 = _mm_frame(150, freq="1h")
    vals = np.arange(len(h1), dtype=float)
    assert np.isfinite(MM.asof_series(
        h1, vals, "H1", m15["time"])[-1])
    for bad_h1, bad_vals in (
            (h1.iloc[::-1].reset_index(drop=True), vals),
            (h1.assign(time=h1["time"].iloc[0]), vals),
            (h1, vals.astype(str)),
            (h1, np.ones(len(h1), bool))):
        out = MM.asof_series(bad_h1, bad_vals, "H1", m15["time"])
        assert not np.isfinite(out).any()
    m5 = _mm_frame(1800, freq="5min")
    h4 = _mm_frame(40, freq="4h")
    ctx = MM.build_context(m15, m5, h1, h4)
    assert len(ctx.bias) == len(m15)
    dup = m15.assign(time=m15["time"].iloc[0])
    assert len(MM.build_context(dup, m5, h1, h4).bias) == 0
    unsorted = h1.iloc[::-1].reset_index(drop=True)
    assert len(MM.build_context(m15, m5, unsorted, h4).bias) == 0
    pools = MM.gen_pools(m15, m15.iloc[::96].copy())
    assert pools and all(
        p.kind in ("equal", "swing", "pdh", "pdl", "asia",
                   "london", "ny") for p in pools)
    foreign_d1 = _mm_frame(30, base=40.0, freq="1D")
    assert all(p.kind not in ("pdh", "pdl")
               for p in MM.gen_pools(m15, foreign_d1))
    from goldenswing.playbooks.owner_method import Trigger
    close = float(m15["close"].iloc[300])
    secret = Trigger(SECRET, 300, 1, close, close - 5.0,
                     close + 10.0)
    assert MM.run_cell(m15, [secret]) == ({"n": 0}, [])
    honest = Trigger("ob_retest", 300, 1, close, close - 5.0,
                     close + 10.0)
    stats, trades = MM.run_cell(m15, [honest, honest])
    assert stats["n"] == len(trades) == 1
    bad_ctx = MM.Context(
        bias=np.full(len(m15), 1.0),
        keylevel=np.full(len(m15), "yes", dtype=object),
        struct={}, bos_by_bar={0: [True]},
        dealing_mid=None, bias_htf=np.full(len(m15), 1.0))
    assert bad_ctx.ok(m15, 10, 1) is False
    assert bad_ctx.ok_seq(m15, 10, 1) is False
    assert bad_ctx.struct_ok(0, 1) is False


# ---------------------------------------------------- sweep reclaim
def _reclaim_frame():
    c = 2000 - np.arange(400) * 0.4
    o = np.roll(c, 1)
    o[0] = c[0]
    df = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=400,
                               freq="15min", tz="UTC"),
         "open": o, "high": np.maximum(o, c) + 0.5,
         "low": np.minimum(o, c) - 0.5, "close": c,
         "volume": 100.0})
    i = 390
    df.loc[i, ["high", "low", "close"]] = [
        df.close[i] + 6, df.close[i] - 1, df.close[i] + 4]
    lvl = df.high[i]
    df.loc[i + 6, ["open", "high", "low", "close"]] = [
        lvl - 2, lvl + 0.6, lvl - 2.5, lvl - 1.5]
    df.loc[i + 7, ["open", "high", "low", "close"]] = [
        lvl - 1.6, lvl - 1.2, lvl - 5.0, lvl - 4.8]
    return df


def test_sweep_reclaim_clock_scale_and_simulate_coherence():
    df = _reclaim_frame()
    sigs = SRC.detect(df, None, bias=False)
    assert len(sigs) == 1
    sig = sigs[0]
    assert SRC.simulate(df, sig) != 0.0
    dup = df.copy()
    dup["time"] = dup["time"].iloc[0]
    assert SRC.detect(dup, None, bias=False) == []
    twin = df.copy()
    twin["Close"] = 40.0
    assert SRC.detect(twin, None, bias=False) == []
    h1 = df.iloc[::4].copy()
    assert SRC.detect(df, h1, bias=True)
    foreign = h1.copy()
    for col in ("open", "high", "low", "close"):
        foreign[col] = foreign[col] / 50.0
    assert SRC.detect(df, foreign, bias=True) == []
    for mut in ("entry", "score", "grade", "level", "extreme",
                "components", "target"):
        bad = copy.copy(sig)
        if mut == "entry":
            bad.entry = sig.entry - 20.0
            bad.stop = bad.entry + 5.0
            bad.target = bad.entry - 10.0
        elif mut == "score":
            bad.score = 999.0
        elif mut == "grade":
            bad.grade = SECRET
        elif mut == "level":
            bad.level = 40.0
        elif mut == "extreme":
            bad.extreme = sig.entry - 50.0
        elif mut == "components":
            bad.components = {"api_key": "x"}
        else:
            bad.target = sig.entry - 100.0 * abs(
                sig.entry - sig.stop)
        assert SRC.simulate(df, bad) == 0.0, mut


def test_registry_139_and_setup_types_unchanged():
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in ("killzone_open", "judas_swing", "inversion",
                 "turtle_soup", "sweep_reversal",
                 "auction_value_acceptance",
                 "auction_value_rejection",
                 "auction_lvn_traversal",
                 "session_opening_breakout",
                 "session_opening_failure",
                 "session_drive_reversal",
                 "session_asia_sweep", "narrative"):
        assert name in EXECUTE_PLAYBOOK_NAMES
