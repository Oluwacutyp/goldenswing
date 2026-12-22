"""Reader12c intel audit: new fail-open doors past rounds 1-11.

Secret synonyms (seed/pin/recovery/otp/totp/backup/verification
codes) and plain-English dress ("the password for the account
is ...", "token value is ...", bare "token <value>"), nested
escaped-JSON and double-entity separators; gold prices under
GLD/IAU/SLV/SPY/QQQ/SOL/XRP symbols; foreign OHLC extremes
(high/low/open only) and mid-tape scale splices inside the gold
band minting ok snapshot/situation/chart/playbook reads and
fabricated simulate stop/target exits; bundle forming/off-grid/
spliced frames, epsilon-aliased frames and sub-tick duplicate
setup geometry; swings copied as levels minting alignment;
epsilon candidate twins minting votes; plain-English horizon
twins ("half an hour", "1h30m", "about 30 min") as second
identities or impossible theses.  Honest controls still pass,
composed and under CoW.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import timeframe as T
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import SimulatedOutcome, simulate_setup
from goldenswing.intelligence.situation import situation_from_slice

AS = pd.Timestamp("2026-01-01T10:00:00Z")
SECRET = "Ab3" + "dEf6hIjKlMnOpQrStUvWx"
RM = TimeframeRoleMap(
    context_tf="H4", formation_tf="M5", refinement_tf="M15",
    trigger_tf="M5", entry_tf="M5", management_tf="M5",
    invalidation_tf="M5", expected_horizon="30m")


def frame(prices, start="2026-01-01T05:00:00Z", freq="5min",
          hi=None, lo=None, op=None):
    idx = pd.date_range(start, periods=len(prices), freq=freq,
                        tz="UTC")
    p = np.asarray(prices, dtype=float)
    return pd.DataFrame(
        {"open": p if op is None else op,
         "high": p + 2 if hi is None else hi,
         "low": p - 2 if lo is None else lo,
         "close": p + 1, "volume": 1.0}, index=idx)


BASE = [3900.0 + i * 0.5 for i in range(60)]


def state(tf="M5", close=3900.0, atr=2.0, swings=(), levels=(),
          n_bars=100):
    last = {"H4": "2026-01-01T04:00:00Z",
            "M5": "2026-01-01T09:55:00Z"}[tf]
    return T.TimeframeState(
        symbol="XAUUSD", timeframe=tf, as_of=AS,
        last_close_ts=pd.Timestamp(last), last_close=close,
        structure="uptrend", regime="trend", atr=atr,
        swings=swings, levels=levels, n_bars=n_bars,
        data_quality="ok")


def kinds(states):
    return [r.kind for r in
            R.explain_relationships(states).relationships]


def test_secret_synonyms_and_plain_english_redacted():
    for txt in (
            f"seed = {SECRET}", f"pin = {SECRET}",
            "PIN: 123456", f"pin code: {SECRET}",
            f"recovery code = {SECRET}", f"recovery = {SECRET}",
            f"recovery key: {SECRET}",
            f"recovery phrase: {SECRET}",
            f"backup code: {SECRET}",
            f"one-time code: {SECRET}",
            f"one-time pin: {SECRET}",
            f"verification code: {SECRET}",
            f"security code: {SECRET}",
            f"access code: {SECRET}",
            f"login code: {SECRET}", f"reset code: {SECRET}",
            f"2fa code: {SECRET}", f"totp: {SECRET}",
            f"otp code: {SECRET}", f"seed words: {SECRET}",
            f"mnemonic phrase: {SECRET}",
            f"wallet seed: {SECRET}", f"sessionid={SECRET}",
            f"webhook url: https://example.com/{SECRET}",
            f"the password for the account is {SECRET}",
            f"password for MT5 is {SECRET}",
            f"my token value is {SECRET}",
            f"api key value: {SECRET}",
            f"token value = {SECRET}",
            f"password value is {SECRET}",
            f"secret value: {SECRET}",
            f"here is the token {SECRET}",
            f"token is: {SECRET}", "password -- " + SECRET,
            f"token {SECRET} end", f"password {SECRET}",
            '{\\"token\\": \\"' + SECRET + '\\"}',
            f"token&amp;#61;{SECRET}",
            f"token&amp;amp;#61;{SECRET}"):
        assert SECRET not in D.redact_secrets(txt), txt
        out = D.safe_text(txt, 4000)
        assert out is None or SECRET not in out, txt
    assert "123456" not in D.redact_secrets("PIN: 123456")
    # Honest prose mentioning the words is not a credential.
    for ok in ("seed planted in spring", "pin the level at 3900",
               "recovery rally after CPI", "token count rose",
               "password policy updated",
               "security code review done",
               "verification code path refactored",
               "access code review", "otp count rose"):
        assert D.redact_secrets(ok) == ok, ok


def test_gold_under_etf_index_crypto_symbols():
    for sym in ("GLD", "IAU", "SLV", "SPY", "QQQ", "IWM",
                "SOLUSD", "XRPUSD", "ADAUSD", "DOGEUSD",
                "LTCUSD", "USO"):
        assert not D.symbol_scale_ok(sym, 3900.0), sym
    assert D.symbol_scale_ok("GLD", 390.0)
    assert D.symbol_scale_ok("IAU", 78.0)
    assert D.symbol_scale_ok("SPY", 690.0)
    assert D.symbol_scale_ok("XAUUSD", 3900.0)
    snap = T.get_timeframe_snapshot(
        "GLD", "M5", AS, frames={"M5": frame(BASE)})
    assert snap.data_quality == "gap"


def test_foreign_extremes_snapshot_situation_chart_gap():
    p = np.asarray(BASE)
    hi = p + 2
    hi[-20:] = 100000.0
    lo = p - 2
    lo[-20:] = 10.0
    op = p.copy()
    op[-20:] = 1.08
    lo2 = p - 2
    lo2[-20:] = 1.0
    for f in (frame(BASE, hi=hi), frame(BASE, lo=lo),
              frame(BASE, op=op, lo=lo2)):
        snap = T.get_timeframe_snapshot(
            "XAUUSD", "M5", AS, frames={"M5": f})
        assert snap.data_quality == "gap", snap
        sit = situation_from_slice({}, {"M5": f}, AS)["per_tf"]
        assert sit["M5"]["data_quality"] == "gap", sit
    honest_state = T.get_timeframe_snapshot(
        "XAUUSD", "M5", AS, frames={"M5": frame(BASE)})
    assert honest_state.data_quality == "ok"
    spec = C.build_chart_spec(
        "XAUUSD", "M5", AS, frame(BASE, hi=hi), honest_state, [])
    assert spec.stale and not spec.candles
    # An FX-scale frame with sound geometry is not gold tape
    # for the situation either.
    idx = pd.date_range(end="2026-01-01T09:55:00Z", periods=60,
                        freq="5min", tz="UTC")
    b = 1.08 + np.sin(np.arange(60) / 5) * 0.001
    fx = pd.DataFrame(
        {"open": b, "high": b + 0.001, "low": b - 0.001,
         "close": b, "volume": 1.0}, index=idx)
    sit = situation_from_slice({}, {"M5": fx}, AS)["per_tf"]
    assert sit["M5"]["data_quality"] == "gap", sit


def test_mid_tape_scale_splice_is_gap_everywhere():
    splices = (
        [390.0 + i * 0.05 for i in range(30)]
        + [3900.0 + i * 0.5 for i in range(30)],
        [1950.0 + i * 0.25 for i in range(30)]
        + [3900.0 + i * 0.5 for i in range(30)],
        BASE[:30] + [8000.0 + i for i in range(30)])
    for prices in splices:
        f = frame(prices)
        snap = T.get_timeframe_snapshot(
            "XAUUSD", "M5", AS, frames={"M5": f})
        assert snap.data_quality == "gap", snap
        sit = situation_from_slice({}, {"M5": f}, AS)["per_tf"]
        assert sit["M5"]["data_quality"] == "gap", sit
        health = P._frame_health(f, f, "M5", AS)
        assert health is not None, prices[:2]
    # A strong honest move (10% across the window, no jump)
    # still reads ok.
    honest = frame([3900.0 * (1.0016 ** i) for i in range(60)])
    snap = T.get_timeframe_snapshot(
        "XAUUSD", "M5", AS, frames={"M5": honest})
    assert snap.data_quality == "ok", snap


def test_foreign_extreme_replay_mints_no_outcome():
    setup = Setup(
        setup_id="s1", playbook="qm_m5", playbook_version="v1",
        direction=1, entry=3900.0, stop=3890.0,
        targets=[3920.0], role_map=P.role_map_for("qm_m5"),
        formed_ts=pd.Timestamp("2026-01-01T09:00:00Z"))
    closed = {"M5": frame([3905.0] * 12,
                          start="2026-01-01T09:00:00Z")}
    lo = np.full(12, 3903.0)
    lo[0] = 3899.0
    lo[2] = 1.0
    with pytest.raises(ValueError):
        simulate_setup(
            setup, AS, closed,
            forward=frame([3905.0] * 12,
                          start="2026-01-01T10:00:00Z", lo=lo))
    hi = np.full(12, 3907.0)
    hi[2] = 100000.0
    lo2 = np.full(12, 3903.0)
    lo2[0] = 3899.0
    with pytest.raises(ValueError):
        simulate_setup(
            setup, AS, closed,
            forward=frame([3905.0] * 12,
                          start="2026-01-01T10:00:00Z",
                          hi=hi, lo=lo2))
    honest = simulate_setup(
        setup, AS, closed,
        forward=frame([3905.0] * 12,
                      start="2026-01-01T10:00:00Z", lo=lo2))
    assert honest.filled and honest.exit == "expired"


def _bundle(**kw):
    setup = Setup(
        setup_id="s1", playbook="qm_m5", playbook_version="v1",
        direction=1, entry=3900.0, stop=3890.0,
        targets=[3920.0], role_map=RM,
        formed_ts=AS - pd.Timedelta(minutes=30))
    args = {"symbol": "XAUUSD", "as_of": AS,
            "feed_snapshot_id": "f", "charts": {},
            "thesis": B.Thesis("a", "b", "c", "d"),
            "role_map": RM, "strategy_version": "v",
            "setup": setup,
            "relationships": SimpleNamespace(
                as_dict=lambda: {"x": 1}),
            "states": {}, "frames": {},
            "outcome": SimulatedOutcome(
                False, None, None, "expired", None, None, None),
            "setups": []}
    args.update(kw)
    return B.Bundle(**args)


def test_bundle_forming_spliced_aliased_frames_refused():
    honest = frame(BASE)
    assert _bundle(frames={"M5": honest}).run_record()
    # Forming bar: opens 09:55, as_of inside its window.
    with pytest.raises(ValueError):
        _bundle(as_of=pd.Timestamp("2026-01-01T09:57:00Z"),
                frames={"M5": honest})
    # Off-grid bars filed as M5.
    off = frame(BASE, start="2026-01-01T05:03:00Z")
    with pytest.raises(ValueError):
        _bundle(frames={"M5": off})
    # Mid-tape splice inside the gold band.
    splice = frame([390.0 + i * 0.05 for i in range(30)]
                   + [3900.0 + i * 0.5 for i in range(30)])
    with pytest.raises(ValueError):
        _bundle(frames={"M5": splice})
    # Epsilon-aliased copy under a second clock.
    with pytest.raises(ValueError):
        _bundle(frames={"M5": honest, "M15": honest + 1e-9})


def test_bundle_record_synonym_keys_and_subtick_geometry():
    for key in ("recovery_code", "pin", "seed", "otp", "totp",
                "backup_code", "verification_code",
                "security_code", "seed_words", "wallet_seed"):
        assert B._clean_record_value({key: SECRET}) is None, key
        assert B._clean_record_value(
            {"nested": {key: SECRET}}) is None, key
    # Honest keys merely containing the letters stay.
    assert B._clean_record_value({"mapping": "ok"}) == \
        {"mapping": "ok"}
    assert B._clean_record_value({"seedling": "ok"}) == \
        {"seedling": "ok"}
    rec = {"playbook": "qm_m5", "direction": 1, "entry": 3900.0,
           "stop": 3890.0, "targets": [3920.0],
           "formed_ts": "2026-01-01T09:30:00+00:00",
           "role_map": RM.as_dict()}
    twin = {**rec, "playbook": "other_pb", "entry": 3900.001,
            "stop": 3890.001, "targets": [3920.001]}
    with pytest.raises(ValueError):
        _bundle(setups=[rec, twin])
    distinct = {**rec, "playbook": "other_pb", "entry": 3910.0,
                "stop": 3900.0, "targets": [3930.0]}
    assert _bundle(setups=[rec, distinct]).run_record()[
        "n_setups"] == 2


def test_swings_copied_as_levels_mint_no_alignment():
    sw = ({"ts": pd.Timestamp("2025-12-31T12:00:00Z"),
           "price": 3910.0, "kind": "high"},
          {"ts": pd.Timestamp("2025-12-31T08:00:00Z"),
           "price": 3890.0, "kind": "low"})
    lv = tuple(
        {"ts": s["ts"], "price": s["price"],
         "kind": "resistance" if s["kind"] == "high"
         else "support"} for s in sw)
    assert kinds({"H4": state("H4", swings=sw),
                  "M5": state("M5", levels=lv)}) == \
        ["stale_or_missing"]
    assert kinds({"H4": state("H4", levels=lv),
                  "M5": state("M5", swings=sw)}) == \
        ["stale_or_missing"]
    diff_lv = tuple({**x, "price": x["price"] + 3} for x in lv)
    assert kinds({"H4": state("H4", swings=sw, n_bars=90),
                  "M5": state("M5", levels=diff_lv)}) == \
        ["sequence"]


def test_epsilon_candidate_twins_mint_no_votes():
    def cand(entry):
        sig = SimpleNamespace(
            timestamp=pd.Timestamp("2026-01-01T09:55:00Z"),
            direction=1, entry_ref=entry,
            invalidation=entry - 10, targets=[entry + 20],
            index=0)
        return SimpleNamespace(
            outcome=SimpleNamespace(signal=sig))

    trig = frame([3905.0], start="2026-01-01T09:55:00Z")
    assert len(P._distinct_candidates(
        [cand(3900.0), cand(3900.001), cand(3900.009)],
        trig)) == 1
    assert len(P._distinct_candidates(
        [cand(3900.0), cand(3901.0)], trig)) == 2


def test_plain_english_horizon_one_identity():
    def horizon(text):
        return TimeframeRoleMap(
            context_tf="H4", formation_tf="M5",
            refinement_tf=None, trigger_tf="M5", entry_tf="M5",
            management_tf="M5", invalidation_tf="M5",
            expected_horizon=text).expected_horizon

    for text, want in (
            ("half an hour", "30m"), ("an hour", "60m"),
            ("two hours", "120m"), ("1h30m", "90m"),
            ("1h 30m", "90m"), ("30min-2h", "30-120 min"),
            ("30m-120m", "30-120 min"),
            ("30-120", "30-120 min"),
            ("about 30 min", "30m"),
            ("90 mins approx", "90m"),
            ("30 minutes or so", "30m"),
            ("1 week", "10080m"), ("+30m", "30m")):
        assert horizon(text) == want, text
    for bad in ("about 0 min", "approx 100000d",
                "half a minute", "0 weeks", "2-1h"):
        with pytest.raises(ValueError):
            horizon(bad)
    # Registered free-text horizons stay as declared.
    assert P.role_map_for("qm_m5").expected_horizon == \
        "M5 scalp, 30-120 min"
    assert horizon("multi-day") == "multi-day"


def test_chart_spec_splice_candles_refused():
    candles = []
    prices = [390.0] * 30 + [3900.0] * 30
    idx = pd.date_range(end="2026-01-01T09:55:00Z", periods=60,
                        freq="5min", tz="UTC")
    for ts, p in zip(idx, prices, strict=True):
        candles.append(
            {"ts": ts.isoformat(), "open": p, "high": p + 2,
             "low": p - 2, "close": p + 1, "volume": 1.0})
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=AS, candles=candles)
    honest = [dict(c, open=3900.0, high=3902.0, low=3898.0,
                   close=3901.0) for c in candles]
    assert C.ChartSpec(
        timeframe="M5", as_of=AS, candles=honest).candles


def test_composed_cow_honest_path_unchanged():
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range(end="2026-01-01T09:55:00Z",
                            periods=120, freq="5min", tz="UTC")
        b = 3900 + np.sin(np.arange(120) / 6) * 5 + \
            np.arange(120) * 0.05
        f = pd.DataFrame(
            {"open": b, "high": b + 1.5, "low": b - 1.5,
             "close": b + 0.5, "volume": 1.0}, index=idx)
        before = f.copy(deep=True)
        snap = T.get_timeframe_snapshot(
            "XAUUSD", "M5", AS, frames={"M5": f})
        assert snap.data_quality == "ok"
        sit = situation_from_slice({}, {"M5": f}, AS)
        assert sit["per_tf"]["M5"]["data_quality"] == "ok"
        spec = C.build_chart_spec("XAUUSD", "M5", AS, f, snap, [])
        assert spec.candles and not spec.stale
        assert f.equals(before)
