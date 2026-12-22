"""Playbooks round12 slice B: paul/killzone/judas/turtle/
inversion/auction/session/narrative/market-maker/sweep
degenerate emission, fail-closed.

Failing-first on base 2eace63: plain-English secret synonyms
(seed/recovery/backup/verification/security/auth/login/
one-time code, pass phrases, plurals, compound and reversed
vocabulary, reversed strings) leaked through every slice
gate in facts and thesis/factors; nested/wrapper dicts and
JSON-wrapper text carried recovery_code/pin past the key
scan; triple encoding (base64^3, rot13 of base64^2, hex of
base64) outran the two-deep decoder; plural/synonym/compound
fact twins (entries/entry_price beside entry, directions,
scores, sessions) rode beside the exact facts; auction/
session/narrative facts were unbound to the signal clock
(future/stale/junk probe_ts, day_key, bar_ts, zone stamps)
and nested levels foreign to entry scale; killzone ladder/
absorption nested facts forged beside honest geometry and
score/index/timestamp facts never read; epsilon risk booked
astronomical R (killzone ladder simulate, inversion family
measurement, narrative ladder), epsilon ATR made absorption
and armed records meaningless, epsilon targets emitted;
huge ints crashed _fin copies and helpers across the slice;
restored state incoherent with the processed cursor /
foreign frozen ranges / absurd epochs retained; TF-mislabel
and stale-clock frames read as evidence (inversion gate on
M15 bars, mm gen_triggers hourly + stale as-of, sweep-reclaim
stale H1 bias, turtle asia/H4 helpers and inversion HTF bias
on M15, narrative M15-as-H4 / foreign-scale HTF leg);
_context extra overwrote family/value; htf_gate fresh
allowed formed == inversion.  Honest producer shapes still
emit and pass their own gates (sweep_index/session_* fields
included); killzone far entry rests as a named limit, never
a market entry; Paul setups additive; registry stays 139.
"""
import base64
import codecs
import copy
import typing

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
from goldenswing.playbooks import sweep_reversal as SR
from goldenswing.playbooks import turtle_soup as TS
from goldenswing.playbooks.base import EngineContext

H = 10 ** 400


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


def _rows_df(rows, start="2026-01-04 17:00", freq="h"):
    idx = pd.date_range(start, periods=len(rows), freq=freq,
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


def _b64(s):
    return base64.b64encode(s.encode()).decode()


SECRETS = [
    "seed alpha123456", "seed=alpha123456",
    "recovery phrase alpha bravo charlie",
    "recovery code 12345678", "backup code 12345678",
    "verification code 123456", "security code 1234",
    "auth code 123456", "login code 123456",
    "one time code 123456", "one-time-code 123456",
    "pass phrases abc123456", "passphrases abc123456",
    "pins 1234", "pin number 1234", "otp number 123456",
    "seeds alpha bravo", "private seed alpha123",
    "wallet seed alpha bravo", "secret phrase alpha bravo",
    "key phrase alpha123456", "code phrase alpha123456",
    "key api abc123456", "token access abc123456",
    "phrase seed alpha bravo", "phrase pass abc123456",
    "code pin 1234", "code otp 123456",
    "code recovery 12345678", "key private abc123456",
    "dees=alpha123456", "nip=1234", "pto=123456",
    "yrevocer=abc123456", "esahpssap=abc123456",
    "passwords abc123456", "api keys abc123456",
    "access keys abc123456", "secret keys abc123456",
    "private keys abc123456", "credentials are abc123456",
    '{"a":{"b":{"seed":"alpha bravo charlie"}}}',
    '{"wrapper":{"recovery_code":"12345678"}}',
    _b64(_b64(_b64("token=abc123456789"))),
    codecs.encode(_b64(_b64("token=abc123456789")), "rot_13"),
    _b64("seed phrase alpha bravo").encode().hex(),
    _b64(_b64("seed phrase alpha bravo").encode().hex()),
]
HONEST_PROSE = [
    "pin bar rejection at london open",
    "seed of the move was asia sweep",
    "recovery toward value area high",
    "backup level below asia low",
    "one time frame alignment",
    "key level swept and reclaimed",
    "verification close inside value",
    "pass through the zone",
]


def _kz_cand():
    df = _rows_df(KZ_ROWS)
    ctx = _ctx(df.copy())
    cand = KZ.KillzoneOpenPlaybook().candidates(ctx)[0]
    return df, ctx, cand


# ------------------------------------------------- secret / twins
def test_secret_synonyms_wrapper_triple_and_twins_killzone():
    _df, ctx, cand = _kz_cand()
    sig, facts = cand.outcome.signal, cand.context
    assert KZ.KillzoneOpenPlaybook().check_live_signal(
        sig, ctx, context=copy.deepcopy(facts)) == (True, "")
    for text in SECRETS:
        bad = dict(copy.deepcopy(facts), note=text)
        assert KZ.KillzoneOpenPlaybook().check_live_signal(
            sig, ctx, context=bad)[0] is False, text
    for extra in ({"wrapper": {"recovery_code": "12345678"}},
                  {"a": {"b": {"c": {"seed": "alpha bravo"}}}},
                  {"items": [{"pin": "1234"}]},
                  {"seed": "alpha"}, {"recovery_code": "12345678"},
                  {"backup_codes": "x"}, {"verification_code": "1"},
                  {"entries": 1.0}, {"entry_price": 1.0},
                  {"price_entry": 1.0}, {"stops": 1.0},
                  {"stop_loss": 1.0}, {"directions": -1},
                  {"sessions": "off"}, {"score": 999.0},
                  {"index": 0}, {"timestamp": "2099-01-01"},
                  {"note": H}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert KZ.KillzoneOpenPlaybook().check_live_signal(
            sig, ctx, context=bad)[0] is False, extra
    # Honest prose and honest fields still pass (battery76).
    for text in HONEST_PROSE:
        ok_facts = dict(copy.deepcopy(facts), note=text)
        assert KZ.KillzoneOpenPlaybook().check_live_signal(
            sig, ctx, context=ok_facts) == (True, ""), text
    # Nested ladder/absorption forged beside honest geometry.
    for extra in (
            {"ladder": {"tp1": 1.0, "tp2": 2.0, "runner": None,
                        "legs": [], "fractions": [0.5, 0.25, 0.25]}},
            {"absorption": {"volume_ratio": 1e9,
                            "rejection_atr": 1e9, "body_atr": 0.0,
                            "score": 2, "read": "absorbed"}},
            {"floor_repair": {"invalidation_orig": 1.0,
                              "invalidation_structural": 2.0,
                              "source": "structural_level"}}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert KZ.KillzoneOpenPlaybook().check_live_signal(
            sig, ctx, context=bad)[0] is False, extra


def test_killzone_far_entry_rests_named_limit_never_market():
    # Owner shape: SHORT entry 3719.9 vs price 3668 / zone
    # 3667.9-3671.5 is a resting limit, never a taken market
    # entry at the broken edge.
    _df, ctx, cand = _kz_cand()
    sig = copy.deepcopy(cand.outcome.signal)
    facts = copy.deepcopy(cand.context)
    # Same 51.9-point displacement on this fixture's scale.
    facts["entry"] = facts["pre_high"] + 51.9
    facts["target"] = facts["entry"] + 10.0
    facts["stop"] = facts["entry"] - 5.0
    facts["invalidation"] = facts["entry"] - 4.0
    sig.entry_ref = facts["entry"]
    sig.invalidation = facts["invalidation"]
    sig.targets = [facts["target"]]
    sig.live_context = copy.deepcopy(facts)
    ok, reason = KZ.KillzoneOpenPlaybook().check_live_signal(
        sig, ctx, context=facts)
    assert ok is False and "limit" in reason


def test_judas_secret_twin_and_nested_forgery():
    df = _rows_df(JU_ROWS)
    ctx = _ctx(df.copy())
    cand = JS.JudasSwingPlaybook().candidates(ctx)[0]
    sig, facts = cand.outcome.signal, cand.context
    assert JS.JudasSwingPlaybook().check_live_signal(
        sig, ctx, context=copy.deepcopy(facts)) == (True, "")
    for extra in ({"note": "seed alpha bravo charlie"},
                  {"wrapper": {"otp_code": "123456"}},
                  {"sweep_levels": 1.0}, {"entry_price": 1.0},
                  {"ladder": {"tp1": 1.0, "tp2": 2.0,
                              "runner": None, "legs": [],
                              "fractions": [0.5, 0.25, 0.25]}},
                  {"absorption": {"volume_ratio": None,
                                  "rejection_atr": 1e9,
                                  "body_atr": 0.0, "score": 2,
                                  "read": "absorbed"}}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert JS.JudasSwingPlaybook().check_live_signal(
            sig, ctx, context=bad)[0] is False, extra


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


def test_auction_session_clock_scale_and_extra_overwrite():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = AV.AuctionValueAcceptancePlaybook()
    sig = _sig(df, pb.name, score=64.0)
    sig.live_context = _auction_ctx()
    assert pb.check_live_signal(sig, ctx) == (True, "")
    muts = [
        lambda f: f["probe"].update(probe_ts="2099-01-01"),
        lambda f: f["probe"].update(probe_ts="1999-01-01"),
        lambda f: f["probe"].update(probe_ts="not-a-date"),
        lambda f: f["value"].update(day_key="2099-01-01"),
        lambda f: f["value"].update(day_key="1999-01-01"),
        lambda f: f["value"].update(bars=100000),
        lambda f: f["value"].update(migration={"level": 40.0}),
        lambda f: f["probe"].update(
            ref={"level": 40.0, "ts": "2099-01-01"}),
        lambda f: f.update(note="recovery phrase alpha bravo"),
        lambda f: f.update(wrapper={"seed": "alpha"}),
        lambda f: f["value"].update(pocs=40.0),
        lambda f: f.update(score=999.0),
    ]
    for mut in muts:
        bad = _sig(df, pb.name, score=64.0)
        bad.live_context = copy.deepcopy(_auction_ctx())
        mut(bad.live_context)
        assert pb.check_live_signal(bad, ctx)[0] is False, mut
    seq = {"probe_ts": "2026-01-05", "extreme_price": 4000.0,
           "ref": {}, "outside_closes": 1}
    state = {"status": "ok", "poc": 4000.0, "vah": 4005.0,
             "val": 3995.0, "day_key": "2026-01-05", "bars": 10,
             "volume_basis": "tick_volume", "migration": None}
    made = pb._context(
        hypothesis="value_acceptance", seq=seq, state=state,
        terms=[], extra={"family": "evil", "value": {"poc": 40.0},
                         "note": "seed alpha bravo"})
    assert made["family"] == "auction_value"
    assert made["value"]["poc"] == 4000.0
    assert "note" not in made
    assert pb._signal(
        index=1, timestamp=df.index[1], direction=1, score=64.0,
        factors=["x"], entry_ref=4000.0,
        entry_zone=(4000.0, 4000.0), invalidation=3995.0,
        targets=[4000.0001], atr=5.0, context={}) is None
    assert pb._signal(
        index=1, timestamp=df.index[1], direction=1, score=64.0,
        factors=["seed alpha bravo"], entry_ref=4000.0,
        entry_zone=(4000.0, 4000.0), invalidation=3995.0,
        targets=[4010.0], atr=5.0, context={}) is None

    sp = SRG.SessionOpeningBreakoutPlaybook()
    sig = _sig(df, sp.name, score=64.0)
    sig.live_context = _session_ctx()
    assert sp.check_live_signal(sig, ctx) == (True, "")
    muts = [
        lambda f: f["day"].update(day_key="2099-01-01"),
        lambda f: f["day"].update(day_key="1999-01-01"),
        lambda f: f["day"]["range"].update(bar_ts="2099-01-01"),
        lambda f: f["day"]["range"].update(bar_ts="junk"),
        lambda f: f["day"]["asia"].update(bars=100000),
        lambda f: f["day"].update(
            opened_outside_value="seed alpha bravo"),
        lambda f: f["day"].update(prior_value={"poc": 40.0}),
        lambda f: f.update(note="otp code 123456"),
        lambda f: f["day"].update(ranges={}),
    ]
    for mut in muts:
        bad = _sig(df, sp.name, score=64.0)
        bad.live_context = copy.deepcopy(_session_ctx())
        mut(bad.live_context)
        assert sp.check_live_signal(bad, ctx)[0] is False, mut
    day = {"day_key": "2026-01-05", "ib": None, "asia": None,
           "opened_outside_value": None, "prior_value": None}
    made = sp._context(
        hypothesis="opening_range_breakout", day=day, terms=[],
        extra={"family": "evil", "day": {"day_key": "2099-01-01"}})
    assert made["family"] == "session_range"
    assert made["day"]["day_key"] == "2026-01-05"
    assert sp._signal(
        index=1, timestamp=df.index[1], direction=1, score=64.0,
        factors=["x"], entry_ref=4000.0,
        entry_zone=(4000.0, 4000.0), invalidation=3995.0,
        targets=[4000.0001], atr=5.0, context={}) is None
    # Huge cost is a refusal, never a crash (formation threaded).
    sp.set_formation(df, "H1")
    try:
        sp.candidates(_ctx(_frame(freq="15min")), cost=H)
    except ValueError:
        pass
    else:
        raise AssertionError("huge cost accepted")


def test_narrative_clock_scale_secret_and_frames():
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
    muts = [
        lambda f: f["zone"].update(ts="2099-01-01"),
        lambda f: f["zone"].update(other_level=40.0),
        lambda f: f["sweep"].update(level=40.0),
        lambda f: f.update(
            narrative="ENTRY LONG seed alpha bravo"),
        lambda f: f.update(wrapper={"recovery_code": "12345678"}),
        lambda f: f["zone"].update(levels=40.0),
        lambda f: f.update(score=999.0),
    ]
    for mut in muts:
        bad = _sig(df, "narrative", score=70.0)
        bad.live_context = copy.deepcopy(facts)
        mut(bad.live_context)
        assert pb.check_live_signal(bad, ctx)[0] is False, mut
    # Mislabelled / foreign-scale HTF legs are absent.
    assert "H4" not in NAR._frames_from(
        df, threaded={"H4": _frame(freq="15min")})
    assert "H4" in NAR._frames_from(
        df, threaded={"H4": _frame(freq="4h")})
    frames = NAR._frames_from(
        df, threaded={"H4": _frame(base=40.0, freq="4h")})
    assert "H4" not in frames
    # Epsilon-risk ladder books no astronomical R.
    sig2 = _sig(df, "narrative", score=70.0, index=10,
                invalidation=3999.9999,
                targets=[4000.01, 4000.02, 4000.03])
    assert NAR._simulate_state5_ladder(df, sig2) is None


# ------------------------------------------ inversion / turtle
def _inv_turtle_frame(freq="h"):
    df = _frame(n=40, base=100.0, freq=freq)
    df.loc[df.index[15], ["open", "high", "low", "close"]] = \
        [100.0, 100.5, 98.5, 99.0]
    df.loc[df.index[20], ["open", "high", "low", "close"]] = \
        [99.5, 101.0, 99.0, 100.0]
    return df


def test_inversion_turtle_tf_epsilon_and_helpers():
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
    for extra in ({"note": "seed alpha bravo"},
                  {"zone_tops": 40.0}, {"entries": 40.0},
                  {"floor_repair": {
                      "invalidation_orig": 1.0,
                      "invalidation_structural": 2.0,
                      "source": "structural_level"}}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert pb.check_live_signal(
            sig, ctx, context=bad)[0] is False, extra
    # M15-spaced bars are not the H1 inversion clock.
    df15 = _inv_turtle_frame(freq="15min")
    sig15 = _sig(df15, "inversion", score=60.0, direction=-1,
                 index=20, invalidation=102.0, targets=[96.25],
                 atr=2.0)
    assert pb.check_live_signal(
        sig15, _ctx(df15.copy()), context=facts)[0] is False
    assert INV.htf_gate(
        {"direction": 1, "zone_formed_idx": 10,
         "inversion_idx": 10}, 1, 1, mode="fresh") is False
    d1, h4 = INV.htf_bias_context(_frame(freq="15min"))
    assert not d1.any() and not h4.any()
    cand = type("C", (), {
        "context": {"entry": 4000.0, "stop": 3999.9999,
                    "direction": 1},
        "entry_index": 10, "exit_index": 20})()
    assert INV.family_measurement(_frame(), [cand])["trades"] == 0
    cand.context = {"entry": H, "stop": 3995.0, "direction": 1}
    assert INV.family_measurement(_frame(), [cand])["trades"] == 0
    # Turtle helpers: huge ints refuse, M15 is not H1 evidence.
    assert TS.level_gate(
        {"fvg_top": H, "fvg_bottom": 4000.0, "confirm_idx": 10},
        4000.0, 3990.0, [], mode="session", atr=5.0) is False
    assert TS.level_gate(
        {"fvg_top": 4010.0, "fvg_bottom": 4000.0,
         "confirm_idx": 10}, H, 3990.0, [(1, H)],
        mode="either", atr=5.0) is False
    hi, lo = TS.asia_pool_context(_rows_df(KZ_ROWS, freq="15min"))
    assert all(v is None for v in hi + lo)
    assert TS.h4_swing_levels(_frame(freq="15min")) == []


# ------------------------------------------------ restored state
def _sweep_base():
    return {"sweep_idx": 14, "direction": -1, "phase": "swept",
            "sweep_level": 102.0, "sweep_high": 103.5,
            "sweep_low": 101.0, "sweep_close": 101.5,
            "sweep_open": 101.0, "sweep_extreme": 103.5,
            "opp_extreme": 101.0, "trigger_level": 101.5,
            "expiry_bar": 19}


def test_restored_coherence_caps_and_epsilon_records():
    rec = dict(_sweep_base(), sweep_session="london")
    pb = JS.JudasSwingPlaybook()
    pb.import_state({
        "processed": 0,
        "engine": {"pending": {"14": rec}, "asia_high": 102.0,
                   "asia_low": 100.0, "asia_session": "london",
                   "frozen_asia": [40.0, 39.0],
                   "last_epoch": 99999999999.0}})
    assert pb._engine.pending == {}
    assert pb._engine.frozen_asia is None
    assert pb._engine._last_epoch is None
    # Epsilon-ATR armed records are not frozen geometry.
    for mod, extra in ((JS, {"sweep_session": "london"}), (TS, {})):
        armed = dict(_sweep_base(), **extra, phase="armed",
                     trigger_idx=16, confirm_idx=18, entry=102.0,
                     stop=103.50000025, invalidation=103.5,
                     target=99.75, atr=1e-6, expiry_bar=30)
        if mod is TS:
            armed.update(fvg_top=103.5, fvg_bottom=102.0,
                         fvg_formed_idx=17)
        try:
            mod.SweepRecord.from_dict(armed)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError(mod.__name__)
        bad = dict(_sweep_base(), **extra,
                   note="seed alpha bravo")
        try:
            mod.SweepRecord.from_dict(bad)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError(mod.__name__)
    eng = KZ._Engine.from_dict({
        "block_session": "london", "block_high": 1e300,
        "block_low": None, "armed": None, "last_epoch": 1e300})
    assert eng.block_high == float("-inf")
    assert eng._last_epoch is None
    eng = INV._Engine.from_dict({
        "registry": {}, "consumed": list(range(4000)),
        "tracker": None})
    assert len(eng.consumed) <= 512
    # Pending rosters are capped at honest machine size.
    many = {}
    for i in range(100):
        r = dict(rec, sweep_idx=i, expiry_bar=i + 5,
                 sweep_level=102.0 + i, sweep_high=103.5 + i,
                 sweep_low=101.0 + i, sweep_close=101.5 + i,
                 sweep_open=101.0 + i, sweep_extreme=103.5 + i,
                 opp_extreme=101.0 + i, trigger_level=101.5 + i)
        many[str(i)] = r
    eng = JS._Engine.from_dict({
        "pending": many, "asia_high": None, "asia_low": None,
        "asia_session": None, "frozen_asia": None,
        "last_epoch": None})
    assert len(eng.pending) <= 64


# ------------------------------------------------------------ paul
def test_paul_secret_twin_epsilon_and_additive():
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
    for extra in ({"note": "seed alpha bravo charlie"},
                  {"wrapper": {"recovery_code": "12345678"}},
                  {"scores": 999.0}, {"entries": 40.0}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert pb.check_live_signal(
            sig, ctx, context=bad)[0] is False, extra
    bad = _sig(df, "rbs_ha_hier", score=60.0, targets=[4007.5],
               factors=["recovery phrase alpha bravo"])
    assert pb.check_live_signal(bad, ctx, context=facts)[0] is False
    stamp = pd.Timestamp("2026-01-05", tz="UTC")
    assert PS._setup_ok(stamp, 1, 3999.9999, 4000.0) is False
    assert PS._setup_ok(stamp, H, 3995.0, 4000.0) is False
    assert PS._setup_ok(stamp, 1, H, 4000.0) is False
    for name in ("rbs_ha_hier", "left_shoulder_h4_m1",
                 "fresh_level_h4",
                 "left_shoulder_retest_counter_m1"):
        assert name in EXECUTE_PLAYBOOK_NAMES


# --------------------------------------------------- sweep family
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


def test_sweep_reclaim_stale_bias_epsilon_and_huge():
    df = _reclaim_frame()
    sigs = SRC.detect(df, None, bias=False)
    assert len(sigs) == 1 and SRC.simulate(df, sigs[0]) != 0.0
    h1 = df.iloc[::4].copy()
    assert SRC.detect(df, h1, bias=True)
    stale = h1.copy()
    stale["time"] = pd.date_range(
        "2020-01-01", periods=len(stale), freq="1h", tz="UTC")
    assert SRC.detect(df, stale, bias=True) == []
    assert SRC.detect(df, None, bias=False, stop_atr=1e-9) == []
    assert SRC.detect(df, None, depth_min=H) == []
    assert SRC.simulate(df, sigs[0], spread=H) == 0.0
    bad = copy.copy(sigs[0])
    bad.entry = H
    assert SRC.simulate(df, bad) == 0.0


def test_sweep_reversal_secret_facts_and_factors():
    df = _frame()
    ctx = _ctx(df.copy())
    pb = SR.SweepReversalPlaybook()
    sig = _sig(df, "sweep_reversal", score=70.0, sweep_index=58)
    assert pb.check_live_signal(sig, ctx) == (True, "")
    bad = _sig(df, "sweep_reversal", score=70.0, sweep_index=58,
               factors=["seed alpha bravo charlie"])
    assert pb.check_live_signal(bad, ctx)[0] is False
    for context in ({"note": "recovery code 12345678"},
                    {"wrapper": {"pin": "1234"}},
                    {"sweep_index": 58, "sweep": 0},
                    {"session": "london", "sessions": "off"}):
        assert pb.check_live_signal(
            sig, ctx, context=context)[0] is False, context
    # Honest sweep_index/session fields alone still pass.
    assert pb.check_live_signal(
        sig, ctx, context={"sweep_index": 58,
                           "session": "london",
                           "session_open": "london"}) == (True, "")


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


def test_market_maker_stale_clock_epsilon_and_huge():
    m15 = _mm_frame()
    h1 = _mm_frame(150, freq="1h")
    vals = np.arange(len(h1), dtype=float)
    assert np.isfinite(MM.asof_series(
        h1, vals, "H1", m15["time"])[-1])
    stale = h1.copy()
    stale["time"] = pd.date_range(
        "2020-01-01", periods=len(stale), freq="1h")
    out = MM.asof_series(stale, vals, "H1", m15["time"])
    assert not np.isfinite(out).any()
    assert MM.gen_triggers(_mm_frame(600, freq="1h")) == []
    assert MM.stats([H]) == {"n": 0}
    assert MM.run_cell(m15, [], spread=H) == ({"n": 0}, [])
    from goldenswing.playbooks.owner_method import Trigger
    close = float(m15["close"].iloc[300])
    honest = Trigger("ob_retest", 300, 1, close, close - 5.0,
                     close + 7.5)
    assert MM.run_cell(m15, [honest])[0]["n"] == 1
    huge = Trigger("ob_retest", 300, 1, H, close - 5.0,
                   close + 7.5)
    assert MM.run_cell(m15, [huge]) == ({"n": 0}, [])
    # Epsilon-ATR frame: risk a billionth of entry books no R.
    flat = _mm_frame()
    flat[["open", "high", "low", "close"]] = [
        4000.0, 4000.001, 3999.999, 4000.0]
    eps = Trigger("ob_retest", 300, 1, 4000.0, 3999.999,
                  4000.0015)
    assert MM.run_cell(flat, [eps]) == ({"n": 0}, [])
    # Forged dealing_mid scale is not premium/discount evidence.
    bad_ctx = MM.Context(
        bias=np.ones(600, dtype=int),
        keylevel=np.ones(600, dtype=bool), struct={},
        bos_by_bar={300: [1]},
        dealing_mid=np.full(600, -4000.0),
        bias_htf=np.ones(600, dtype=int))
    assert bad_ctx.ok(m15, 300, 1) is False


def test_killzone_epsilon_simulate_absorption_and_huge():
    n = 60
    o = np.full(n, 4000.0)
    h = np.full(n, 4010.0)
    lo = np.full(n, 3999.0)
    c = np.full(n, 4005.0)

    class Ladder:
        legs: typing.ClassVar = [
            {"role": "tp1", "price": 4010.0, "fraction": 0.5}]

    assert KZ.simulate_ladder_exit(
        1, 4000.0, 3999.9999, 3999.9999, Ladder(),
        o, h, lo, c, 10) is None
    assert KZ.simulate_ladder_exit(
        1, H, 3995.0, 3995.0, Ladder(), o, h, lo, c, 10) is None
    read = KZ.absorption_read(
        o, h, lo, c, np.full(n, 100.0), 10, 4000.0, 1, 1e-9)
    assert read["read"] == "unavailable" and read["score"] is None
    read = KZ.absorption_read(
        o, h, lo, c, np.full(n, 100.0), 10, H, 1, 5.0)
    assert read["read"] == "unavailable"
    assert KZ.declare_nina_ladder(
        entry=H, stop=3995.0, direction=1).tp1 is None
    assert KZ.structural_levels_ahead(h, lo, H, 1, 10) == []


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
