"""Playbooks round11 slice B: killzone/judas/inversion/turtle/
sweep/market-maker/auction/session/narrative/paul degenerate
emission, fail-closed.

Failing-first on base 92aaeda: credential phrases with word
separators / bare token labels / provider shapes leaked through
secret_text and respelled twin fact keys rode beside the real
facts in every slice gate; auction/session/narrative facts were
not bound to entry scale, exact types or direction (foreign
value/asia/zone, zero bars/outside-closes, float state, opposite
sweep/narrative direction, zero displacement); formation frames
accepted a mislabelled clock; inversion accepted formed ==
inversion and stale retests past zone max age, turtle a stop
inside the sweep extreme and a sweep level that was not the
20-bar extreme; restored killzone arms carried breakouts 1000
bars after arming and pullbacks through the opposite edge,
engines restored foreign block/asia scales beside honest arms,
judas/turtle records accepted sweep closes beyond the level,
trigger bars outside their windows and armed chains past the
confirm window, epsilon-twin pending/registry records double
counted; paul's gate never read score/atr/index/timestamp;
sweep-reclaim simulate booked astronomical R on epsilon risk,
pre-warmup indices and a callback subclass, detect read a
mislabelled bias clock; market-maker pools duplicated on
epsilon twins and kind/side incoherence, as-of/gen_pools read
mislabelled clocks, run_cell booked entries off the bar close
and sub-ATR risk, forged Context arrays of mismatched lengths
verified.  Honest setups still emit and pass their own gates;
registry stays 139, setup types additive only.
"""
import copy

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
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks import session_range as SRG
from goldenswing.playbooks import sweep_reclaim as SRC
from goldenswing.playbooks import turtle_soup as TS
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.live_band import facts_secret_free, secret_text

SECRETS = ["api key abc123", "token=abc123456", "secret=abc123456",
           "passwd abc123", "bearer-abc123456",
           "private key abc123", "access token abc123",
           "auth-token-abc123", "credential abc123",
           "hf_abcdefghijklmnopqrstuvwxyz",
           "ghp_abcdefghijklmnopqrstuvwxyz0123",
           "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature"]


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


# ------------------------------------------------- secret / twins
def test_secret_variants_and_twin_fact_keys():
    for text in SECRETS:
        assert secret_text(text), text
        assert not facts_secret_free({"note": text}), text
        assert not facts_secret_free({"note": text.encode()}), text
    assert not secret_text("close back inside value")
    assert not secret_text("london session open drive")
    assert facts_secret_free({"entry": 1.0, "session": "london"})
    for facts in ({"entry": 1.0, "Entry": 2.0},
                  {"session": "london", "Session": "off"},
                  {"zone": {"level": 1.0, "Level": 2.0}},
                  {"token_id": "x"}, {"auth_token": "x"},
                  {"credential_id": "x"}):
        assert not facts_secret_free(facts), facts


def test_killzone_judas_twin_and_secret_facts():
    for cls, rows in ((KZ.KillzoneOpenPlaybook, KZ_ROWS),
                      (JS.JudasSwingPlaybook, JU_ROWS)):
        df = _rows_df(rows)
        ctx = _ctx(df.copy())
        cands = cls().candidates(ctx)
        assert len(cands) == 1, cls.name
        cand = cands[0]
        assert cls().check_context(cand, ctx) == (True, "")
        sig, facts = cand.outcome.signal, cand.context
        twin = {"Session": "off"} if cls.name == "killzone_open" \
            else {"Sweep_idx": 0}
        for extra in (twin, {"Breakout_idx": 0}
                      if cls.name == "killzone_open"
                      else {"Sweep_session": "off"},
                      {"note": "api key abc123"},
                      {"note": "token=abc123456"}):
            bad = dict(copy.deepcopy(facts), **extra)
            assert cls().check_live_signal(
                sig, ctx, context=bad)[0] is False, (cls.name, extra)


# ------------------------------------------- auction/session/narr
def _auction_ctx(entry=4000.0):
    return {
        "family": "auction_value", "hypothesis": "value_acceptance",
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


def test_auction_session_fact_binding():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = AV.AuctionValueAcceptancePlaybook()
    sig = _sig(df, pb.name, score=64.0)
    sig.live_context = _auction_ctx()
    assert pb.check_live_signal(sig, ctx) == (True, "")
    for mut in ("twin", "bars0", "outside0", "outside_neg",
                "hold_float", "value_far", "extreme_far",
                "migration_secret", "probe_secret"):
        bad = _sig(df, pb.name, score=64.0)
        bad.live_context = copy.deepcopy(_auction_ctx())
        f = bad.live_context
        if mut == "twin":
            f["Family"] = "x"
            f["value"]["Poc"] = 40.0
        elif mut == "bars0":
            f["value"]["bars"] = 0
        elif mut == "outside0":
            f["probe"]["outside_closes"] = 0
        elif mut == "outside_neg":
            f["probe"]["outside_closes"] = -5
        elif mut == "hold_float":
            f["expected_hold_bars"] = 16.0
        elif mut == "value_far":
            f["value"].update(poc=6000.0, vah=6005.0, val=5995.0)
        elif mut == "extreme_far":
            f["probe"]["extreme_price"] = 6000.0
        elif mut == "migration_secret":
            f["value"]["migration"] = "api key abc123"
        else:
            f["probe"]["ref"] = {"note": "token=abc123456"}
        assert pb.check_live_signal(bad, ctx)[0] is False, mut
    sp = SRG.SessionOpeningBreakoutPlaybook()
    sig = _sig(df, sp.name, score=64.0)
    sig.live_context = _session_ctx()
    assert sp.check_live_signal(sig, ctx) == (True, "")
    for mut in ("twin", "asia_bars0", "asia_far", "range_far",
                "day_secret"):
        bad = _sig(df, sp.name, score=64.0)
        bad.live_context = copy.deepcopy(_session_ctx())
        f = bad.live_context
        if mut == "twin":
            f["Day"] = {}
        elif mut == "asia_bars0":
            f["day"]["asia"]["bars"] = 0
        elif mut == "asia_far":
            f["day"]["asia"].update(high=6001.0, low=5999.0,
                                    mid=6000.0, width=2.0)
        elif mut == "range_far":
            f["day"]["range"].update(high=6002.0, low=5998.0,
                                     width=4.0, mid=6000.0)
        else:
            f["day"]["day_key"] = "api key abc123"
        assert sp.check_live_signal(bad, ctx)[0] is False, mut
    # Mislabelled formation clock is absent, never read as H1.
    m15 = _frame(freq="15min")
    for cls in (AV.AuctionValueAcceptancePlaybook,
                SRG.SessionOpeningBreakoutPlaybook):
        p = cls()
        p.set_formation(m15, "H1")
        assert p._formation_frame is None, cls.name
        p.set_formation(df, "H1")
        assert p._formation_frame is not None, cls.name


def test_narrative_fact_binding():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = NAR.NarrativePlaybook()
    facts = {"narrative_state": 5, "narrative": "ENTRY LONG",
             "zone": {"level": 4000.0},
             "sweep": {"wick": 3990.0, "edge": 4000.0},
             "displacement": {"valid": True, "move_atr": 2.0},
             "confirm": {"decision": "confirm"}}
    sig = _sig(df, "narrative", score=70.0)
    sig.live_context = copy.deepcopy(facts)
    assert pb.check_live_signal(sig, ctx) == (True, "")
    for mut in ("twin", "state_float", "text_short", "text_secret",
                "zone_far", "sweep_dir", "sweep_wick_far",
                "sweep_wick_side", "disp_zero"):
        bad = _sig(df, "narrative", score=70.0)
        bad.live_context = copy.deepcopy(facts)
        f = bad.live_context
        if mut == "twin":
            f["Zone"] = {"level": 40.0}
        elif mut == "state_float":
            f["narrative_state"] = 5.0
        elif mut == "text_short":
            f["narrative"] = "ENTRY SHORT"
        elif mut == "text_secret":
            f["narrative"] = "api key abc123"
        elif mut == "zone_far":
            f["zone"] = {"level": 6000.0}
        elif mut == "sweep_dir":
            f["sweep"] = {"direction": -1, "wick": 3990.0,
                          "edge": 4000.0}
        elif mut == "sweep_wick_far":
            f["sweep"] = {"wick": 40.0, "edge": 4000.0}
        elif mut == "sweep_wick_side":
            f["sweep"] = {"wick": 4010.0, "edge": 4000.0}
        else:
            f["displacement"]["move_atr"] = 0.0
        assert pb.check_live_signal(bad, ctx)[0] is False, mut


# ------------------------------------------ inversion / turtle
def _inv_turtle_frame():
    df = _frame(n=40, base=100.0)
    df.loc[df.index[15], ["open", "high", "low", "close"]] = \
        [100.0, 100.5, 98.5, 99.0]
    df.loc[df.index[20], ["open", "high", "low", "close"]] = \
        [99.5, 101.0, 99.0, 100.0]
    return df


def test_inversion_expiry_and_twin_facts():
    df = _inv_turtle_frame()
    ctx = _ctx(df.copy())
    sig = _sig(df, "inversion", score=60.0, direction=-1, index=20,
               invalidation=102.0, targets=[96.25], atr=2.0)
    facts = {"direction": -1, "entry": 100.0, "stop": 102.5,
             "invalidation": 102.0, "target": 96.25, "atr": 2.0,
             "zone_top": 102.0, "zone_bottom": 100.0,
             "zone_formed_idx": 10, "inversion_idx": 15,
             "retest_idx": 20}
    pb = INV.InversionPlaybook()
    assert pb.check_live_signal(sig, ctx, context=facts) == (True, "")
    for mut in ("formed_eq_inv", "twin", "secret"):
        bad = copy.deepcopy(facts)
        if mut == "formed_eq_inv":
            bad["zone_formed_idx"] = 15
        elif mut == "twin":
            bad["Zone_top"] = 40.0
        else:
            bad["note"] = "api key abc123"
        assert pb.check_live_signal(
            sig, ctx, context=bad)[0] is False, mut
    # Retest past the zone's 100-bar max age is a stale zone.
    df2 = _frame(n=160, base=100.0)
    df2.loc[df2.index[15], ["open", "high", "low", "close"]] = \
        [100.0, 100.5, 98.5, 99.0]
    df2.loc[df2.index[150], ["open", "high", "low", "close"]] = \
        [99.5, 101.0, 99.0, 100.0]
    sig2 = _sig(df2, "inversion", score=60.0, direction=-1,
                index=150, invalidation=102.0, targets=[96.25],
                atr=2.0)
    stale = dict(facts, retest_idx=150)
    assert pb.check_live_signal(
        sig2, _ctx(df2.copy()), context=stale)[0] is False


def test_turtle_stop_and_sweep_level_binding():
    df = _inv_turtle_frame()
    df.loc[df.index[10], ["open", "high", "low", "close"]] = \
        [102.0, 103.5, 101.0, 101.5]
    df.loc[df.index[12], ["open", "high", "low", "close"]] = \
        [101.5, 102.0, 100.5, 101.0]
    ctx = _ctx(df.copy())
    sig = _sig(df, "turtle_soup", score=60.0, direction=-1,
               index=20, invalidation=102.0, targets=[94.0], atr=2.0)
    facts = {"direction": -1, "entry": 100.0, "stop": 104.0,
             "invalidation": 102.0, "target": 94.0, "atr": 2.0,
             "sweep_idx": 10, "trigger_idx": 12, "confirm_idx": 15,
             "retest_idx": 20, "fvg_formed_idx": 14,
             "fvg_top": 102.0, "fvg_bottom": 100.0,
             "sweep_level": 102.5, "sweep_extreme": 103.5}
    pb = TS.TurtleSoupPlaybook()
    assert pb.check_live_signal(sig, ctx, context=facts) == (True, "")
    bad = dict(facts, stop=103.0, target=95.5)
    sig2 = copy.deepcopy(sig)
    sig2.targets = [95.5]
    assert pb.check_live_signal(
        sig2, ctx, context=bad)[0] is False  # stop inside extreme
    assert pb.check_live_signal(
        sig, ctx, context=dict(facts, Fvg_top=40.0))[0] is False
    # Sweep level is the prior 20-bar extreme it claims to be.
    df2 = _frame(n=60, base=100.0)
    df2.loc[df2.index[30], ["open", "high", "low", "close"]] = \
        [102.0, 103.5, 101.0, 101.5]
    df2.loc[df2.index[32], ["open", "high", "low", "close"]] = \
        [101.5, 102.0, 100.5, 101.0]
    df2.loc[df2.index[35], ["open", "high", "low", "close"]] = \
        [100.0, 100.5, 98.5, 99.0]
    df2.loc[df2.index[40], ["open", "high", "low", "close"]] = \
        [99.5, 101.0, 99.0, 100.0]
    sig3 = _sig(df2, "turtle_soup", score=60.0, direction=-1,
                index=40, invalidation=102.0, targets=[94.0],
                atr=2.0)
    facts3 = dict(facts, sweep_idx=30, trigger_idx=32,
                  confirm_idx=35, retest_idx=40, fvg_formed_idx=34)
    # Prior-20 high is 101.0, not the claimed 102.5 level.
    assert pb.check_live_signal(
        sig3, _ctx(df2.copy()), context=facts3)[0] is False


# ------------------------------------------------ restored state
def test_restored_killzone_arm_and_engine_scale():
    arm = {"session": "london", "pre_low": 100.0,
           "pre_high": 102.0, "armed_idx": 14,
           "breakout": {"direction": 1, "edge": 102.0, "idx": 14},
           "pullback": 101.8}
    assert KZ._restored_armed(arm, "london") is not None
    assert KZ._restored_armed(
        dict(arm, breakout={"direction": 1, "edge": 102.0,
                            "idx": 1014}), "london") is None
    assert KZ._restored_armed(
        dict(arm, pullback=99.0), "london") is None
    eng = KZ._Engine.from_dict({
        "block_session": "london", "block_high": 100000.0,
        "block_low": 99999.0, "armed": arm,
        "last_epoch": 1700000000.0})
    assert eng.armed is None and eng.block_high == float("-inf")
    eng = KZ._Engine.from_dict({
        "block_session": "london", "block_high": 102.0,
        "block_low": 100.0, "armed": arm,
        "last_epoch": 1700000000.0, "note": "api key abc123"})
    assert eng.armed is None


def _sweep_base():
    return {"sweep_idx": 14, "direction": -1, "phase": "swept",
            "sweep_level": 102.0, "sweep_high": 103.5,
            "sweep_low": 101.0, "sweep_close": 101.5,
            "sweep_open": 101.0, "sweep_extreme": 103.5,
            "opp_extreme": 101.0, "trigger_level": 101.5,
            "expiry_bar": 19}


def test_restored_sweep_records_windows_and_close():
    base = _sweep_base()
    for mod, extra in ((JS, {"sweep_session": "london"}), (TS, {})):
        assert mod.SweepRecord.from_dict(dict(base, **extra))
        bads = [
            dict(base, **extra, sweep_close=103.0,
                 trigger_level=103.0),
            dict(base, **extra, phase="triggered", trigger_idx=10,
                 expiry_bar=24),
            dict(base, **extra, phase="triggered", trigger_idx=30,
                 expiry_bar=24),
        ]
        armed = dict(base, **extra, phase="armed", trigger_idx=20,
                     confirm_idx=30, entry=102.0, stop=104.0,
                     invalidation=103.5, target=99.0, atr=2.0,
                     expiry_bar=42)
        if mod is TS:
            armed.update(fvg_top=103.5, fvg_bottom=102.0,
                         fvg_formed_idx=25)
        bads.append(armed)
        for bad in bads:
            try:
                mod.SweepRecord.from_dict(bad)
            except (TypeError, ValueError):
                pass
            else:
                raise AssertionError((mod.__name__, bad["phase"]))


def test_restored_engines_twin_and_foreign_scale():
    base = _sweep_base()
    rec = dict(base, sweep_session="london")
    twin = dict(rec, sweep_idx=15, expiry_bar=20,
                sweep_level=102.0000001)
    eng = JS._Engine.from_dict({
        "pending": {"14": rec, "15": twin},
        "asia_high": 102.0, "asia_low": 100.0,
        "asia_session": "london", "frozen_asia": [102.0, 100.0],
        "last_epoch": 1700000000.0})
    assert list(eng.pending) == [14]
    eng = JS._Engine.from_dict({
        "pending": {}, "asia_high": 100000.0, "asia_low": 1.0,
        "asia_session": "off", "frozen_asia": [102.0, 100.0],
        "last_epoch": 1700000000.0})
    assert eng.asia_high is None and eng.asia_low is None
    eng = TS._Engine.from_dict({
        "pending": {"14": base,
                    "15": dict(base, sweep_idx=15, expiry_bar=20,
                               sweep_level=102.0000001)},
        "tracker": None})
    assert list(eng.pending) == [14]
    eng = INV._Engine.from_dict({
        "registry": {
            "10": {"top": 102.0, "bottom": 100.0, "direction": 1,
                   "formed_idx": 10, "state": "inverted",
                   "inversion_idx": 20},
            "11": {"top": 102.0000001, "bottom": 100.0000001,
                   "direction": 1, "formed_idx": 11,
                   "state": "inverted", "inversion_idx": 20}},
        "consumed": [], "tracker": None})
    assert list(eng.registry) == [10]


# ------------------------------------------------------------ paul
def test_paul_gate_score_bar_and_twin_binding():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = PS.RbsHaHierPlaybook()
    facts = {"entry": 4000.0, "stop": 3995.0, "target": 4007.5,
             "direction": 1, "score": 60.0,
             "score_kind": "sleeve_placeholder",
             "rbs_ha_hier": {"trigger": "paul_rbs", "bias": "ha",
                             "ltf_trigger": "ha_m5"}}
    sig = _sig(df, "rbs_ha_hier", score=60.0, targets=[4007.5])
    assert pb.check_live_signal(sig, ctx, context=facts) == (True, "")
    for mut in ("score0", "score999", "atr0", "index_future",
                "stamp_none", "factor_secret", "twin_ev",
                "score_fact"):
        bad = _sig(df, "rbs_ha_hier", score=60.0, targets=[4007.5])
        bad_facts = copy.deepcopy(facts)
        if mut == "score0":
            bad.score = 0.0
        elif mut == "score999":
            bad.score = 999.0
        elif mut == "atr0":
            bad.atr = 0.0
        elif mut == "index_future":
            bad.index = 9999
        elif mut == "stamp_none":
            bad.timestamp = None
        elif mut == "factor_secret":
            bad.factors = ["api key abc123"]
        elif mut == "twin_ev":
            bad_facts["rbs_ha_hier"]["Trigger"] = "x"
        else:
            bad_facts["score"] = 1.0
        assert pb.check_live_signal(
            bad, ctx, context=bad_facts)[0] is False, mut


# --------------------------------------------------- sweep reclaim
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


def test_sweep_reclaim_simulate_and_clock_forgery():
    df = _reclaim_frame()
    sigs = SRC.detect(df, None, bias=False)
    assert len(sigs) == 1
    sig = sigs[0]
    assert SRC.simulate(df, sig) != 0.0
    bad = copy.copy(sig)
    bad.stop = sig.entry + 1e-7
    bad.target = sig.entry - 1.5e-7
    assert SRC.simulate(df, bad) == 0.0  # epsilon risk
    bad = copy.copy(sig)
    bad.index = 10
    bad.entry = float(df.close.iloc[10])
    bad.stop, bad.target = bad.entry + 5.0, bad.entry - 10.0
    bad.level, bad.extreme = bad.entry + 1.0, bad.entry + 2.0
    assert SRC.simulate(df, bad) == 0.0  # pre-warmup index
    bad = copy.copy(sig)
    bad.components = dict(sig.components, condition=0.0,
                          cleanliness=0.0)
    bad.score = sum(bad.components.values())
    bad.grade = SRC._grade(bad.score)
    assert SRC.simulate(df, bad) == 0.0  # producer arithmetic

    class Evil(SRC.ReclaimSignal):
        @property
        def entry(self):
            self._n = getattr(self, "_n", 0) + 1
            return sig.entry if self._n < 4 else sig.entry - 100.0

        @entry.setter
        def entry(self, value):
            pass

    evil = Evil(sig.index, sig.direction, sig.entry, sig.stop,
                sig.target, sig.level, sig.extreme, sig.score,
                sig.grade, dict(sig.components))
    assert SRC.simulate(df, evil) == 0.0  # callback subclass
    # Mislabelled clocks: H1 bias frame on M15 spacing, and an
    # M15 scan frame on H1 spacing, are absent.
    h1 = df.iloc[::4].copy()
    assert SRC.detect(df, h1, bias=True)
    assert SRC.detect(df, df.copy(), bias=True) == []
    hourly = df.iloc[::4].copy()
    assert SRC.detect(hourly, None, bias=False) == []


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


def test_market_maker_clock_pool_context_forgery():
    m15 = _mm_frame()
    h1 = _mm_frame(150, freq="1h")
    vals = np.arange(len(h1), dtype=float)
    assert np.isfinite(MM.asof_series(
        h1, vals, "H1", m15["time"])[-1])
    mislabelled = _mm_frame(150, freq="15min")
    out = MM.asof_series(mislabelled, vals, "H1", m15["time"])
    assert not np.isfinite(out).any()
    pools = MM.gen_pools(m15, m15.iloc[::96].copy())
    assert pools
    hourly_d1 = _mm_frame(200, freq="1h")
    assert all(p.kind not in ("pdh", "pdl")
               for p in MM.gen_pools(m15, hourly_d1))
    snapped = MM._snapshot_pools(
        [MM.Pool(4000.0, 1, 10, "pdh"),
         MM.Pool(4000.0000001, 1, 10, "pdh"),
         MM.Pool(4000.0, -1, 10, "pdh"),
         MM.Pool(3990.0, 1, 10, "pdl")], 600)
    assert snapped == [MM.Pool(4000.0, 1, 10, "pdh")]
    from goldenswing.playbooks.owner_method import Trigger
    close = float(m15["close"].iloc[300])
    honest = Trigger("ob_retest", 300, 1, close, close - 5.0,
                     close + 7.5)
    stats, trades = MM.run_cell(m15, [honest])
    assert stats["n"] == len(trades) == 1
    off_close = Trigger("ob_retest", 300, 1, close + 1.0,
                        close - 4.0, close + 8.5)
    assert MM.run_cell(m15, [off_close]) == ({"n": 0}, [])
    tiny_risk = Trigger("ob_retest", 300, 1, close, close - 0.01,
                        close + 0.015)
    assert MM.run_cell(m15, [tiny_risk]) == ({"n": 0}, [])
    bad_ctx = MM.Context(
        bias=np.ones(600, dtype=int),
        keylevel=np.ones(599, dtype=bool), struct={},
        bos_by_bar={0: [1, 1], -1: [1]},
        dealing_mid=np.full(600, 4000.0),
        bias_htf=np.ones(600, dtype=int))
    assert bad_ctx.ok(m15, 10, 1) is False
    assert bad_ctx.ok_seq(m15, 10, 1) is False
    assert bad_ctx.struct_ok(0, 1) is False


def test_registry_139_and_setup_types_unchanged():
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in ("killzone_open", "judas_swing", "inversion",
                 "turtle_soup", "sweep_reversal",
                 "auction_value_acceptance", "session_asia_sweep",
                 "narrative", "rbs_ha_hier", "left_shoulder_h4_m1",
                 "fresh_level_h4",
                 "left_shoulder_retest_counter_m1"):
        assert name in EXECUTE_PLAYBOOK_NAMES
