"""Cache-identity lane audit (2026-12-13).

The recycling class, everywhere it shipped: caches keyed by
id() (a dead object's id recycles into a different object) or
by a weak fingerprint (length + last stamp / edge prices — a
different interior on the same edges collides), plus bar
indices taken from len(frame) on capped frames (the length
pins at the cap, so the index reads the same value on every
later close).  Every test here failed on the base commit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def _frame(n=60, interior=0.0, start="2026-01-01", tz="UTC"):
    idx = pd.date_range(start, periods=n, freq="h", tz=tz)
    c = np.full(n, 100.0)
    c[10:-10] += interior
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c,
         "volume": np.ones(n)}, index=idx)


# ------------------------------------------------------- seam
def test_frame_content_key_distinguishes_interior_and_tz():
    from goldenswing.frame_identity import frame_content_key
    a, b = _frame(), _frame(interior=50.0)
    assert frame_content_key(a) != frame_content_key(b)
    assert frame_content_key(a) == frame_content_key(_frame())
    naive = _frame(tz=None)
    assert frame_content_key(a) != frame_content_key(naive)
    assert frame_content_key(None) is None
    assert frame_content_key(a, columns=("nope",)) is None
    # NaN content hashes stably (no per-call leak key).
    nan_f = _frame()
    nan_f.iloc[-1, nan_f.columns.get_loc("close")] = np.nan
    assert frame_content_key(nan_f) == frame_content_key(nan_f.copy())


# ------------------------------------------------- market states
def test_market_states_revised_interior_refeaturizes(monkeypatch):
    import goldenswing.features as feats
    from goldenswing.intelligence import playbooks as ip
    calls = []
    monkeypatch.setattr(
        feats, "read_and_featurize",
        lambda f, x: calls.append(float(f["close"].iloc[30]))
        or [len(calls)])
    ip._MARKET_STATES_CACHE.clear()
    a = ip.market_states_for("H1", _frame())
    # Same tf / length / last stamp, different interior: the
    # old key served a's states for b.
    b = ip.market_states_for("H1", _frame(interior=50.0))
    assert b is not a and calls == [100.0, 150.0]
    # Identical content still hits (one featurization shared) —
    # but returns a COPY: mutating it must not poison the cache
    # (intel3 probe: clearing the returned list emptied it).
    again = ip.market_states_for("H1", _frame())
    assert again == a and again is not a and calls == [100.0, 150.0]
    again.clear()
    assert ip.market_states_for("H1", _frame()) == a
    # Bounded: one entry per close must not pile forever.
    for i in range(20):
        ip.market_states_for(
            "H1", _frame(start=f"2026-03-{i + 1:02d}"))
    assert len(ip._MARKET_STATES_CACHE) <= ip._MARKET_STATES_CACHE_MAX


# ------------------------------------------------------ FrameAtr
def test_frame_atr_same_edges_different_interior():
    from goldenswing.live.atr import FrameAtr, atr_series
    n = 60
    h, l, c = np.full(n, 101.0), np.full(n, 99.0), np.full(n, 100.0)
    h2, l2, c2 = h.copy(), l.copy(), c.copy()
    h2[10:-1] += 50
    l2[10:-1] += 50
    c2[10:-1] += 50
    fa = FrameAtr()
    assert fa.at(h, l, c, 40) == pytest.approx(2.0)
    # Edge fingerprint identical; interior is not.
    assert fa.at(h2, l2, c2, 40) == pytest.approx(
        atr_series(h2, l2, c2)[40])
    # Explicit n never rewrites the constructor default.
    fa.at(h, l, c, 40, n=5)
    assert fa.n == 14
    assert fa.at(h, l, c, 40) == pytest.approx(2.0)


# -------------------------------------------------- ob_definitions
def test_ob_cache_content_key_bounded_no_nan_leak():
    from goldenswing.playbooks import ob_definitions as ob
    ob._DF_CACHE.clear()
    ob._M5_CACHE.clear()

    def obframe(interior=0.0):
        n = 60
        c = np.full(n, 100.0)
        c[10:-10] += interior
        return pd.DataFrame({
            "time": pd.date_range("2026-01-01", periods=n, freq="h"),
            "open": c, "high": c + 1, "low": c - 1, "close": c})

    setup = {"direction": 1, "top": 101.0, "bottom": 99.0,
             "mid": 100.0, "formed": 20, "atr": 1.0}
    r1 = ob.simulate_setup(obframe(), dict(setup))["r"]
    hot = obframe()
    # Interior move within the instrument's scale
    # (battery78): a +500 splice is a foreign-scale gap
    # bar and the sim refuses it whole (pinned below);
    # cache identity only needs a different interior.
    hot.loc[25:40, ["open", "high", "low", "close"]] += 5.0
    r2 = ob.simulate_setup(hot, dict(setup))["r"]
    assert r1 != r2  # same edges, different interior, different sim
    nan_df = obframe()
    nan_df.loc[nan_df.index[-1], "close"] = np.nan
    for _ in range(5):
        # play9b: a corrupt frame is refused before caching, so
        # the NaN edge neither leaks nor enters the cache at all.
        assert ob.simulate_setup(nan_df, dict(setup)) is None
    assert len(ob._DF_CACHE) == 2
    foreign = obframe()
    foreign.loc[25:40, ["open", "high", "low", "close"]] += 500.0
    assert ob.simulate_setup(foreign, dict(setup)) is None
    for i in range(40):
        ob.simulate_setup(obframe(float(i + 1)), dict(setup))
    assert len(ob._DF_CACHE) <= ob._CACHE_MAX


# ------------------------------------------------ unregistered
def test_unregistered_other_tf_change_not_stale_and_no_crash():
    from goldenswing.execution import unregistered_reads as ur
    ur._CACHE.clear()
    frames = {"M15": _frame(500), "H1": _frame(100)}
    first = ur.unregistered_lines(frames)
    assert "H1 ?" in first[0]
    # M15 length + last close unchanged; H1 now readable.  The
    # old key served the first lines forever.
    frames2 = {"M15": _frame(500), "H1": _frame(500)}
    assert "H1 flat" in ur.unregistered_lines(frames2)[0]
    # A frame without a close column degrades, never crashes.
    bad = {"M15": pd.DataFrame({"open": [1.0]})}
    lines = ur.unregistered_lines(bad)
    assert lines and "nothing read" in lines[1]


# ------------------------------------------------- stack sequence
def test_stack_seq_counts_past_the_cap():
    from goldenswing.live.hierarchy import FRAME_CAPS, TimeframeStack
    cap = FRAME_CAPS["H1"]
    st = TimeframeStack.from_frames({"H1": _frame(cap)})
    assert st.bar_seq("H1") == cap
    start = pd.Timestamp("2026-01-01", tz="UTC")
    for i in range(3):
        st.append("H1", _frame(
            1, start=start + pd.Timedelta(hours=cap + i)))
    assert len(st.frames["H1"]) == cap  # length pinned…
    assert st.bar_seq("H1") == cap + 3  # …sequence is not
    # Rejected replays do not advance the sequence.
    st.append("H1", _frame(1, start=start))
    assert st.bar_seq("H1") == cap + 3


def test_runner_bar_indices_move_past_the_cap():
    from goldenswing.execution.mt5_runner import MT5Runner
    from goldenswing.live.hierarchy import FRAME_CAPS, TimeframeStack
    cap = FRAME_CAPS["H1"]
    runner = object.__new__(MT5Runner)
    runner._stack = TimeframeStack.from_frames({"H1": _frame(cap)})
    assert runner._current_h1_bar() == cap
    assert runner._mgmt_bar_now("H1") == cap - 1
    start = pd.Timestamp("2026-01-01", tz="UTC")
    runner._stack.append(
        "H1", _frame(1, start=start + pd.Timedelta(hours=cap)))
    # Length still cap; the bar index moved — management due
    # checks and ages see the new close.
    assert runner._current_h1_bar() == cap + 1
    assert runner._mgmt_bar_now("H1") == cap


# ------------------------------------------------- scan / census
def test_scan_states_revised_interior_refeaturizes(monkeypatch):
    from goldenswing.execution import mt5_runner as mr
    calls = []
    monkeypatch.setattr(
        mr, "read_and_featurize",
        lambda f, x: calls.append(float(f["close"].iloc[30]))
        or [len(calls)])
    runner = object.__new__(mr.MT5Runner)
    runner._scan_states_cache = {}
    a = runner._scan_states(_frame(), "H1")
    # Identical content hits (one entry per clock by design).
    assert runner._scan_states(_frame(), "H1") is a
    b = runner._scan_states(_frame(interior=50.0), "H1")
    assert b is not a and calls == [100.0, 150.0]


# --------------------------------------------------------- zones
def test_bos_memo_keyed_by_snapshot_identity():
    from goldenswing.live.zones import ZoneStore
    store = object.__new__(ZoneStore)
    store._bos_cache = {}
    m15_a = _frame(80)
    m15_b = _frame(80, interior=500.0)
    ts = m15_a.index[-1]
    ra = store._bos(m15_a, 1, ts)
    rb = store._bos(m15_b, 1, ts)
    # Whatever the verdicts, each snapshot computed its own:
    # two memo entries, not one shared by (direction, ts).
    entries = [k for k in store._bos_cache
               if isinstance(k, tuple)]
    assert len(entries) == 2
    assert store._bos(m15_a, 1, ts) == ra
    assert store._bos(m15_b, 1, ts) == rb


def test_zone_key_memo_validates_raw_fields():
    from goldenswing.live.zones import StructuralZone
    z = StructuralZone(tf="H1", side="support", level=100.0, top=101.0,
             bottom=99.0, score=1.0, tier="MAJOR", status="active",
             touches=0, displacement_atr=1.0, confluence=False,
             liquidity=False, round_number=False, weak_break=False,
             swing_ts=pd.Timestamp("2026-01-01", tz="UTC"),
             volume_ratio=None, atr=1.0)
    k1 = z.key
    assert z.key == k1
    z.swing_ts = pd.Timestamp("2026-02-01", tz="UTC")
    assert z.key != k1 and "2026-02-01" in z.key[2]


# ---------------------------------------------- hierarchy prep
def test_hierarchy_prep_tz_and_mutation_isolation():
    from goldenswing.playbooks import hierarchy as hier
    hier._PREP_CACHE.clear()

    def norm(interior=0.0, tz="UTC"):
        n = 60
        c = np.full(n, 100.0)
        c[10:-10] += interior
        return pd.DataFrame({
            "time": pd.date_range("2026-01-01", periods=n,
                                  freq="h", tz=tz),
            "open": c, "high": c + 1, "low": c - 1, "close": c})

    aware = hier._prep_frame("H1", norm())
    naive = hier._prep_frame("H1", norm(tz=None))
    assert naive is not aware  # tz is part of the identity
    df = norm()
    prep = hier._prep_frame("H1", df)
    df.loc[30, "close"] = 9999.0  # in-place edit after caching
    assert prep.c[30] == 100.0  # cached arrays are copies
    assert hier._prep_frame("H1", norm()) is prep


# ---------------------------------------------------- misc seams
def test_index_ns_cached_array_is_read_only():
    from goldenswing.live.trend_momentum import _index_ns
    idx = pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC")
    ns = _index_ns(idx)
    assert ns is not None and not ns.flags.writeable
    assert _index_ns(idx) is ns


def test_panel_geometry_sub_must_be_bool():
    from goldenswing.charts.artifact import panel_geometry
    with pytest.raises(TypeError):
        panel_geometry(sub="false")
