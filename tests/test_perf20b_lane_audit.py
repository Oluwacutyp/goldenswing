"""perf20 slice B parity pins: faster paths, identical verdicts.

- validity rejudge exact-plain fast path vs the original
  forged-input path (differential, incl. duplicates, force,
  age, dead-terminal, history tail copy, learned weights).
- Secret-free sufficient pre-check never leaks past the
  real regex; Evidence junk still canonicalizes.
- signal_sanity normalize/secret caches: pure functions of
  stored text, table fold == genexpr reference.
- Roster _bias content-keyed prep == per-candidate original
  (EMA prefix identity, freshness, mutation rescans).
- Hierarchy spacing verdict cache: mislabelled frames still
  refuse, repeat scans identical.
- Reader _plain_evidence exact gate == reconstruction;
  junk/subclass/mutated evidence still canonicalizes.
- QM _validity module cache stays patch-visible; _clamp
  exact-float identity.
"""
import copy
import math
import random

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import validity as V
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import signal_sanity as SS
from goldenswing.playbooks.base import EngineContext, _bounded_facts
from goldenswing.playbooks.qm_m5 import _clamp, _rejudge_setup
from goldenswing.reader import state as RS
from goldenswing.reader.reader import MarketReader

_RNG = random.Random(20261220)
_NAMES = ["age", "level_integrity", "distance_approach",
          "structure", "invalidation_breach",
          "opposing_displacement", "rescore",
          "bias_alignment", "session", "unknown",
          "zone_consumption"]
_DETAILS = ["", "head/QM structure intact",
            "123 bars since head (evidence only)",
            "neckline 1.23 ATR away",
            "close beyond head — structure dead",
            "unrealized +0.42R"]


def _case(hist_len):
    evs = []
    for _ in range(_RNG.randrange(0, 7)):
        name = _RNG.choice(_NAMES)
        if name == "age":
            evs.append(V.Evidence(name, 0.0,
                                  _RNG.choice(_DETAILS), 0.0))
        else:
            evs.append(V.Evidence(
                name, round(_RNG.uniform(-1, 1), 6),
                _RNG.choice(_DETAILS),
                _RNG.choice([0.0, 0.0, -4.0, 2.5, -0.3])))
    state = V.ValidityState(
        prior=_RNG.choice([0.58, 0.65, 0.62, 0.05, 0.95,
                           1.5, -0.2]),
        log_odds=_RNG.choice([None, 0.0, 2.9, -2.9, 0.3,
                              -0.62, 5.0]),
        bars_judged=_RNG.choice([0, 5, 10 ** 9, 200]))
    state.history = [
        {"bars_judged": i, "conviction": 0.5, "alive": True,
         "top_mover": "structure"} for i in range(hist_len)]
    weights = V.EvidenceWeights()
    if _RNG.random() < 0.5:
        weights.weights["structure"] = _RNG.choice(
            [0.05, 4.0, 2.37, 10.0])
        weights.weights["rescore"] = 0.5
    return state, evs, weights


def _snap(state, verdict):
    return (state.prior, state.log_odds, state.bars_judged,
            [(e.name, e.value, e.detail, e.force)
             for e in state.last_evidence],
            state.last_movers, state.history,
            verdict.conviction, verdict.alive,
            verdict.movers,
            [(e.name, e.value, e.detail, e.force)
             for e in verdict.evidence],
            verdict.detail)


def test_rejudge_exact_matches_original(monkeypatch):
    for _ in range(600):
        hist = _RNG.choice([0, 3, 199, 200, 250])
        s1, e1, w1 = _case(hist)
        s2, e2, w2 = copy.deepcopy((s1, e1, w1))
        v1 = V.rejudge(s1, e1, w1)
        monkeypatch.setattr(V, "_rejudge_exact",
                            lambda *a: None)
        v2 = V.rejudge(s2, e2, w2)
        monkeypatch.undo()
        assert _snap(s1, v1) == _snap(s2, v2)
        # Copies, never aliases of the caller's evidence.
        assert all(a is not b for a, b in
                   zip(v1.evidence, e1))


def test_rejudge_junk_shapes_keep_original_verdicts():
    w = V.EvidenceWeights()
    # Forged evidence value: sanitized, never support.
    ev = V.Evidence("structure", 0.5, "clean", 0.0)
    object.__setattr__(ev, "value", float("nan"))
    state = V.ValidityState(prior=0.6, log_odds=0.0)
    verdict = V.rejudge(state, [ev], w)
    assert verdict.movers[0]["value"] == 0.0
    # Generator evidence still consumed.
    state = V.ValidityState(prior=0.6, log_odds=0.0)
    verdict = V.rejudge(
        state,
        (V.Evidence("invalidation_breach", -1.0, "dead",
                    force=-4.0) for _ in range(1)), w)
    assert not verdict.alive
    # Respelled age cannot argue.
    ev = V.Evidence("age_bars", 1.0, "ttl", -4.0)
    assert (ev.name, ev.value, ev.force) == ("age", 0.0, 0.0)


def test_secret_free_never_leaks():
    words = ["password", "token", "structure", "api_key",
             "basic", "sk-abc", "a" * 40,
             "0123456789abcdef" * 3,
             "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig",
             "hello", "neckline", "1.23", "ATR", "=",
             "session", "begin",
             "QUJDREVGR0hJSktMTU5PUA==", "xoxb-123",
             "AKIAIOSFODNN7EXAMPLE", "clean", "detail"]
    for _ in range(4000):
        detail = " ".join(
            _RNG.choice(words)
            for _ in range(_RNG.randrange(1, 5)))
        if V._secret_free(detail):
            assert not V._SECRET_RE.search(detail), detail
    # Honest QM details take the fast path.
    for detail in _DETAILS:
        assert V._secret_free(detail)


def test_evidence_junk_canonicalizes():
    ev = V.Evidence("structure", 2.0, "password hunter2",
                    99.0)
    assert ev.value == 1.0 and ev.force == 10.0
    assert "hunter2" not in ev.detail
    ev = V.Evidence("unknown_thing", float("nan"), "a" * 600,
                    float("inf"))
    assert ev.value == 0.0 and ev.force == 0.0
    assert len(ev.detail) <= 500


def test_normalize_key_table_matches_reference():
    leet = str.maketrans({"0": "o", "1": "i", "3": "e",
                          "4": "a", "5": "s", "7": "t",
                          "@": "a", "$": "s"})
    samples = ["direction", "Direction", "direc_tion",
               "directi0n", "entry-ref", "QM_M5_HIER",
               "a b.c/d", "t@ken", "pa$$word", "x" * 300,
               "directi%6fn", "ｄirection", ""]
    for sample in samples:
        got = SS.normalize_key(sample)
        if sample.isascii() and not any(
                ch in sample for ch in "%&\\="):
            want = "".join(
                ch for ch in sample.lower().translate(leet)
                if ch.isalnum())
            assert got == want, sample
        # Cached second read identical.
        assert SS.normalize_key(sample) == got
    assert SS.normalize_key(None) is None
    assert SS.normalize_key(b"direction") == "direction"


def test_secret_caches_consistent():
    for text in ["token=abc12345", "structure intact",
                 "qm_m5_hier_m1 long @ 3300.00",
                 "bearer abcdefghij", "neckline 1.23 ATR"]:
        assert SS.secret_shaped(text) == \
            SS.secret_shaped(text)
    assert SS.secret_shaped("token=abc12345")
    assert not SS.secret_shaped("structure intact")
    for key in ["token", "auth_token_value", "direction",
                "my_secret", "entry", "secretary"]:
        assert SS.secret_fact_key(key) == \
            SS.secret_fact_key(key)
    assert SS.secret_fact_key("token_value")
    assert SS.secret_fact_key("my_token")
    assert not SS.secret_fact_key("direction")
    assert not SS.secret_fact_key("secretary")


def test_bounded_facts_control_text():
    assert _bounded_facts({"render": "line one\nline two\tok"})
    assert not _bounded_facts({"render": "bad\x01text"})
    assert not _bounded_facts({"render": "bad\x7ftext"})
    assert not _bounded_facts({"token": "abc12345"})


def _frame(n, freq, seed=7, end="2026-06-01"):
    rng = np.random.default_rng(seed)
    close = 3300 + rng.normal(0, 1, n).cumsum() \
        + 40 * np.sin(np.arange(n) / 300.0)
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    return pd.DataFrame({
        "time": pd.date_range(end=end, periods=n, freq=freq,
                              tz="UTC"),
        "open": open_,
        "high": np.maximum(open_, close) + 0.6,
        "low": np.minimum(open_, close) - 0.6,
        "close": close,
        "volume": np.full(n, 100.0),
        "tick_volume": np.full(n, 100.0)})


def _bias_reference(tf, frame_df, when, direction):
    """The pre-perf20b per-candidate _bias, verbatim shape."""
    from goldenswing.playbooks.base import sound_ohlc_frame
    d = direction
    if not RE._spacing_ok(tf, frame_df) \
            or not sound_ohlc_frame(frame_df):
        return False
    times = pd.DatetimeIndex(frame_df["time"])
    if (times.tz is None) != (when.tzinfo is None):
        return False
    end = times + pd.Timedelta(minutes=RE._TF_MIN[tf])
    i = int(end.searchsorted(when, side="right")) - 1
    if i < 200:
        return False
    age_min = (when - end[i]).total_seconds() / 60
    if not 0 <= age_min <= RE._TF_MIN[tf] + 96 * 60:
        return False
    close = frame_df["close"].to_numpy(float)
    if not np.isfinite(close[:i + 1]).all():
        return False
    ema = pd.Series(close[:i + 1]).ewm(
        span=200, adjust=False).mean().iloc[-1]
    return bool(np.isfinite(ema) and (close[i] - ema) * d > 0)


def test_roster_bias_prep_matches_reference():
    pb = object.__new__(RE._RosterHierBase)
    for tf, n, freq in (("H4", 800, "4h"), ("D1", 400, "1D")):
        frame = _frame(n, freq)
        for when in (pd.Timestamp("2026-06-01", tz="UTC"),
                     pd.Timestamp("2026-05-20", tz="UTC"),
                     pd.Timestamp("2026-06-20", tz="UTC"),
                     pd.Timestamp("2026-01-01", tz="UTC")):
            for d in (1, -1):
                assert pb._bias(frame, when, d, tf=tf) == \
                    _bias_reference(tf, frame, when, d)
        # Mutation rescans: content key misses, verdict
        # follows the mutated frame.
        mutated = frame.copy()
        mutated.loc[mutated.index[-1], "close"] += 500.0
        mutated.loc[mutated.index[-1], "high"] += 500.0
        when = pd.Timestamp("2026-06-01", tz="UTC")
        assert pb._bias(mutated, when, 1, tf=tf) == \
            _bias_reference(tf, mutated, when, 1)
    # Mislabelled spacing refuses.
    pb2 = object.__new__(RE._RosterHierBase)
    assert not pb2._bias(_frame(800, "1h"),
                         pd.Timestamp("2026-06-01", tz="UTC"),
                         1, tf="H4")


def _hier_scan(cls, frames):
    pb = cls()
    pb.set_frames(m5_df=frames["M5"], h1_df=frames["H1"],
                  h4_df=frames["H4"], d1_df=frames["D1"],
                  m15_df=frames["M15"], m1_df=frames["M1"])
    ctx = EngineContext(df=frames["M5"], states=[],
                        years=1.0, instrument="XAUUSD")
    return [(c.playbook, c.entry_index, c.exit_index,
             c.outcome.r_net, c.thesis)
            for c in pb.candidates(ctx)]


def test_hierarchy_spacing_cache_and_repeat_parity():
    frames = {"M1": _frame(6000, "1min", seed=1),
              "M5": _frame(2600, "5min", seed=2),
              "M15": _frame(1200, "15min", seed=3),
              "H1": _frame(800, "1h", seed=4),
              "H4": _frame(400, "4h", seed=5),
              "D1": _frame(300, "1D", seed=6)}
    for cls in (H.QmM5HierM1Playbook, H.FibHierM1Playbook):
        first = _hier_scan(cls, frames)
        second = _hier_scan(cls, frames)
        assert first == second
    # Mislabelled H4 (actually H1 spacing) still refuses.
    bad = dict(frames)
    bad["H4"] = _frame(400, "1h", seed=5)
    pb = H.FibHierM1Playbook()
    pb.set_frames(m5_df=bad["M5"], h1_df=bad["H1"],
                  h4_df=bad["H4"], d1_df=bad["D1"],
                  m15_df=bad["M15"], m1_df=bad["M1"])
    ctx = EngineContext(df=bad["M5"], states=[], years=1.0,
                        instrument="XAUUSD")
    assert pb.candidates(ctx) == []
    assert "mislabelled" in (pb.last_error or "")


def test_plain_evidence_exact_and_junk():
    swing = RS.SwingPoint(price=3300.0, index=10,
                          confirmed_at=13, kind="high")
    assert RS._plain_evidence(swing, RS.SwingPoint) is swing
    pool = RS.LiquidityPool(price=3300.0, side="bsl",
                            strength=2, created_at=10)
    assert RS._plain_evidence(pool, RS.LiquidityPool) is pool
    # Mutated field re-canonicalizes, never rides exact.
    object.__setattr__(swing, "price", "junk")
    plain = RS._plain_evidence(swing, RS.SwingPoint)
    assert plain is not swing and math.isnan(plain.price)
    # Subclass instance reconstructs plain.
    class SubSwing(RS.SwingPoint):
        pass
    sub = SubSwing(price=3300.0, index=10, confirmed_at=13,
                   kind="high")
    plain = RS._plain_evidence(sub, RS.SwingPoint)
    assert type(plain) is RS.SwingPoint
    assert RS._plain_evidence("junk", RS.SwingPoint) is None
    assert RS._plain_evidence(pool, RS.SwingPoint) is None


def test_reader_repeat_identical():
    frame = _frame(600, "1h", seed=11).set_index("time")
    first = MarketReader().read(frame)
    second = MarketReader().read(frame)
    assert len(first) == len(second) == 600
    for a, b in zip(first[::97], second[::97]):
        assert (a.index, a.close, a.trend, a.bias,
                len(a.pools_above), len(a.active_fvgs),
                len(a.active_flips)) == \
               (b.index, b.close, b.trend, b.bias,
                len(b.pools_above), len(b.active_fvgs),
                len(b.active_flips))


def test_qm_clamp_and_validity_patch_visibility(monkeypatch):
    assert _clamp(0.5) == 0.5
    assert _clamp(2.0) == 1.0 and _clamp(-2.0) == -1.0
    assert _clamp(float("nan")) == 0.0
    assert _clamp(float("inf")) == 0.0

    class _Holder:
        def __init__(self):
            self.validity_log_odds = 0.1
            self.validity_bars = 3
            self.validity_movers = []

    seen = {}

    def fake_rejudge(state, evidence, weights):
        seen["called"] = True
        return V.rejudge.__wrapped__(state, evidence, weights) \
            if hasattr(V.rejudge, "__wrapped__") else \
            _real_rejudge(state, evidence, weights)

    _real_rejudge = V.rejudge
    monkeypatch.setattr(V, "rejudge", fake_rejudge)
    holder = _Holder()
    verdict = _rejudge_setup(
        holder, 0.58,
        [V.Evidence("structure", 0.5, "clean", 0.0)],
        V.EvidenceWeights())
    assert seen.get("called") and verdict.alive
    assert holder.validity_bars == 4


def test_validity_state_exact_ctor():
    state = V.ValidityState(prior=0.58, log_odds=None,
                            bars_judged=5)
    assert state.prior == 0.58
    assert state.log_odds == pytest.approx(
        math.log(0.58 / 0.42))
    assert state.bars_judged == 5
    assert state.history == [] and state.last_movers == []
    junk = V.ValidityState(prior=1.5, log_odds=float("nan"),
                           bars_judged=-3)
    assert junk.prior == 0.6 and junk.bars_judged == 0
    assert junk.log_odds == pytest.approx(
        math.log(0.6 / 0.4))
