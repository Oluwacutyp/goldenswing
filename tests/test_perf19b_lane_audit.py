"""perf19 slice B parity pins: faster paths, identical verdicts.

- _registry_setups content-key cache (kind "registry"): the QM
  hierarchy trio shares one base scan; key recomputed every call
  so df/aux/c/end/spread/threshold mutation rescans; copy-out;
  unhashable frames compute fresh, never cached.
- Roster inner-candidate cache: deepcopy in/out, so a caller
  mutating a returned candidate cannot poison the store;
  non-empty ctx.states (fvg_midline reads them) computes fresh.
- _frame_sound end fast path: exact-Timestamp asi8 compare,
  junk/naive/mixed-tz ends keep the original verdict.
"""
import threading

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks.base import Candidate, EngineContext
from goldenswing.playbooks.qm_m5 import QMM5Playbook


class _FakeBase:
    """Counting base playbook: registry cache logic without a
    real QM scan (and without monkeypatching a pinned seam)."""

    live_threshold = 0.0
    scans = 0

    def candidates(self, ctx):
        type(self).scans += 1
        return [_cand("qm_m5", ctx.df["close"].iloc[350])]


class _RegA(H.QmM5HierM1Playbook):
    base_cls = _FakeBase


class _RegB(H.QmM5HierM5BosPlaybook):
    base_cls = _FakeBase


class _RegC(H.QmM5HierRetestPlaybook):
    base_cls = _FakeBase

_TFS = (("M1", "1min"), ("M5", "5min"), ("M15", "15min"),
        ("H1", "1h"), ("H4", "4h"), ("D1", "1D"))


def _frame(n=400, freq="5min", end="2026-06-01", base=3000.0,
           step=0.5):
    close = base + step * np.arange(n) \
        + np.sin(np.arange(n) / 9.0)
    return pd.DataFrame({
        "time": pd.date_range(end=end, periods=n, freq=freq,
                              tz="UTC"),
        "open": close - step / 2, "high": close + 1.0,
        "low": close - 1.0, "close": close,
        "volume": np.full(n, 100.0),
        "tick_volume": np.full(n, 100.0)})


def _cand(playbook, entry, index=350):
    sig = GoldenSignal(
        index=index, timestamp=pd.Timestamp("2026-06-01",
                                            tz="UTC"),
        direction=1, score=1.0, kind=playbook,
        entry_ref=float(entry), invalidation=float(entry) - 10.0,
        targets=[float(entry) + 20.0], atr=5.0,
        factors=["qm_level"], live_context={"nested": {"x": [1]}})
    return Candidate(
        playbook=playbook,
        outcome=Outcome(signal=sig, entry_index=index,
                        exit_index=index + 10,
                        exit_reason="timeout", r_net=1.0,
                        hold_bars=10),
        base_score=1.0, thesis="t",
        context={"nested": {"x": [1]}})


def _fr():
    return {tf: H._prep_frame(tf, H._norm(_frame(freq=freq)))
            for tf, freq in _TFS}


@pytest.fixture(autouse=True)
def _clear_caches():
    H._PREP_CACHE.clear()
    cache = getattr(RE, "_ROSTER_CACHE", None)
    if cache is not None:
        cache.clear()
    yield
    H._PREP_CACHE.clear()
    if cache is not None:
        cache.clear()


def test_registry_trio_shares_one_scan():
    # the real trio differs only in trigger approach; the base
    # scan inputs the cache keys on are identical
    trio = (H.QmM5HierM1Playbook, H.QmM5HierM5BosPlaybook,
            H.QmM5HierRetestPlaybook)
    assert {(c.base_cls, c.base_tf, c.base_route)
            for c in trio} == {(QMM5Playbook, "M5", "")}
    _FakeBase.scans = 0
    fr = _fr()
    H._PREP_CACHE.clear()
    outs = [cls()._registry_setups(fr) for cls in (
        _RegA, _RegB, _RegC)]
    assert _FakeBase.scans == 1
    assert outs[0] == outs[1] == outs[2]
    assert len(outs[0]) == 1
    # copy-out: poisoning a returned list cannot reach the store
    outs[0].append(("poison",))
    again = _RegA()._registry_setups(fr)
    assert _FakeBase.scans == 1 and again == outs[1]


def test_registry_mutation_rescans(monkeypatch):
    _FakeBase.scans = 0
    pb = _RegA()
    fr = _fr()
    H._PREP_CACHE.clear()
    pb._registry_setups(fr)
    pb._registry_setups(fr)
    assert _FakeBase.scans == 1

    fr["M5"].df.loc[fr["M5"].df.index[-1], "close"] += 0.5
    pb._registry_setups(fr)
    assert _FakeBase.scans == 2  # df content

    fr["M5"].df.loc[fr["M5"].df.index[-1], "volume"] += 1.0
    pb._registry_setups(fr)
    assert _FakeBase.scans == 3  # aux column (full hash)

    # perf23b read set: _FakeBase has no set_frames, so the
    # uncached scan never reads H4 — mutating it must NOT
    # rescan (the old pin predates the read-set narrowing).
    fr["H4"].df.loc[fr["H4"].df.index[-1], "close"] += 0.5
    pb._registry_setups(fr)
    assert _FakeBase.scans == 3  # unread frame: cache stands

    fr["M5"].c = fr["M5"].c.copy()
    fr["M5"].c[350] += 5.0
    out = pb._registry_setups(fr)
    assert _FakeBase.scans == 4  # forged c array
    assert out[0][3] == fr["M5"].c[350]

    fr["M5"].end = fr["M5"].end.copy()
    fr["M5"].end[350] += pd.Timedelta(minutes=5)
    out = pb._registry_setups(fr)
    assert _FakeBase.scans == 5  # forged end array
    assert out[0][0] == fr["M5"].end[350]

    _RegA(spread=0.5)._registry_setups(fr)
    assert _FakeBase.scans == 6  # spread (friction input)

    monkeypatch.setattr(_FakeBase, "live_threshold", 0.5)
    pb._registry_setups(fr)
    assert _FakeBase.scans == 7  # base threshold


def test_registry_unhashable_computes_fresh():
    _FakeBase.scans = 0
    fr = _fr()
    H._PREP_CACHE.clear()
    fr["M5"].df["junk"] = [[1]] * len(fr["M5"].df)
    pb = _RegA()
    assert len(pb._registry_setups(fr)) == 1
    assert len(pb._registry_setups(fr)) == 1
    assert _FakeBase.scans == 2  # unhashable: fresh, never cached


def _roster_pb(monkeypatch, scans):
    class FakeInner:
        def candidates(self, ctx):
            scans[0] += 1
            return [_cand("qm_m5", ctx.df["close"].iloc[350])]

    monkeypatch.setattr(RE.QmM5HierPlaybook, "roster_cls",
                        property(lambda self: FakeInner))
    pb = RE.QmM5HierPlaybook()
    pb.set_frames(
        m5_df=_frame(freq="5min"), h1_df=_frame(freq="1h"),
        h4_df=_frame(freq="4h"), d1_df=_frame(freq="1D"),
        m15_df=_frame(freq="15min"), m1_df=_frame(freq="1min"))
    return pb


def _ctx(**kw):
    df = _frame(freq="5min")
    df = df.set_index("time", drop=False)
    return EngineContext(df=df, states=[], years=0.0,
                         instrument="XAUUSD", **kw)


def test_roster_inner_cache_and_deepcopy(monkeypatch):
    scans = [0]
    pb = _roster_pb(monkeypatch, scans)
    out1 = pb.candidates(_ctx())
    assert scans[0] == 1 and len(out1) == 1
    # downstream mutation of the emitted candidate
    out1[0].outcome.signal.targets.append(1.0)
    out1[0].context["nested"]["x"].append(99)
    out2 = pb.candidates(_ctx())
    assert scans[0] == 1 and len(out2) == 1
    assert out2[0].outcome.signal.targets == [
        out2[0].outcome.signal.entry_ref + 20.0]
    assert out2[0].context["nested"]["x"] == [1]
    assert out2[0] is not out1[0]

    # ctx content mutation rescans
    ctx = _ctx()
    ctx.df.loc[ctx.df.index[-1], "volume"] += 1.0
    pb.candidates(ctx)
    assert scans[0] == 2
    # threaded-frame mutation rescans
    pb._h4.loc[pb._h4.index[-1], "close"] += 0.5
    pb.candidates(_ctx())
    assert scans[0] == 3
    # non-empty states are an inner input (fvg_midline): fresh
    ctx = _ctx()
    ctx.states = [object()]
    pb.candidates(ctx)
    pb.candidates(ctx)
    assert scans[0] == 5


def test_roster_deepcopy_store_isolated():
    inner = [_cand("qm_m5", 3200.0)]
    calls = [0]

    def build():
        calls[0] += 1
        return inner

    first = RE._roster_inner_cached(("k",), build)
    first[0].outcome.signal.targets.append(1.0)
    first[0].context["nested"]["x"].append(99)
    second = RE._roster_inner_cached(("k",), build)
    assert calls[0] == 1
    assert second[0].outcome.signal.targets == [3220.0]
    assert second[0].context["nested"]["x"] == [1]
    second[0].outcome.signal.live_context["nested"]["x"] \
        .append(7)
    third = RE._roster_inner_cached(("k",), build)
    assert third[0].outcome.signal.live_context == {
        "nested": {"x": [1]}}
    # junk inner shapes are never cached
    junk = RE._roster_inner_cached(("j",), lambda: "nope")
    assert junk == "nope"
    assert ("j",) not in RE._ROSTER_CACHE
    # uncopyable inner: fresh original, nothing stored
    bad = [_cand("qm_m5", 3200.0)]
    bad[0].context["lock"] = threading.Lock()
    out = RE._roster_inner_cached(("b",), lambda: bad)
    assert out is bad


def test_frame_sound_end_fast_path_parity():
    df = H._norm(_frame(freq="15min"))
    f = H._F("M15", df)
    assert H._frame_sound(f, "M15") is True

    def variant(end):
        g = H._F("M15", df)
        g.end = end
        return H._frame_sound(g, "M15")

    end = f.end.copy()
    end[10] += pd.Timedelta(minutes=15)
    assert variant(end) is False  # mutated end
    assert variant(list(f.end)) is True  # list of Timestamps
    assert variant(tuple(f.end)) is True
    assert variant(pd.DatetimeIndex(f.end)) is True
    # naive ends with the same wall stamps are NOT the aware ends
    naive = np.array([t.tz_localize(None) for t in f.end],
                     dtype=object)
    assert variant(naive) is False
    # same instants in another tz ARE equal (original verdict)
    berlin = np.array([t.tz_convert("Europe/Berlin")
                       for t in f.end], dtype=object)
    assert variant(berlin) is True
    # mixed tz, same instants: original object equality
    mixed = list(f.end)
    mixed[3] = mixed[3].tz_convert("Europe/Berlin")
    assert variant(np.array(mixed, dtype=object)) is True
    # junk ends fall back to the original verdict
    assert variant(np.array(["x"] * len(f.end),
                            dtype=object)) is False
    nat = list(f.end)
    nat[3] = pd.NaT
    assert variant(np.array(nat, dtype=object)) is False
    assert variant(f.end[:-1]) is False  # short end
    assert variant("junk") is False

    class SubStamp(pd.Timestamp):
        pass

    sub = np.array([SubStamp(t) for t in f.end], dtype=object)
    assert variant(sub) is True  # subclass: original path

    # naive frame: datetime64 end, original path
    naive_df = _frame(freq="15min")
    naive_df["time"] = naive_df["time"].dt.tz_localize(None)
    g = H._F("M15", H._norm(naive_df))
    assert H._frame_sound(g, "M15") is True
    g.end = g.end.copy()
    g.end[10] += np.timedelta64(15, "m")
    assert H._frame_sound(g, "M15") is False
