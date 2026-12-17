"""Intel7 slice B: degenerate fail-open in data/timeframe/relationships.

Lying subclasses (stored vs claimed), respelled/duplicate keys,
NaN/inf/epsilon, TOCTOU, forged calibration/coverage, lookahead /
future bars, aliasing, masked arrays.  Corrupt = absent / refused,
never a fabricated read.
"""
import os

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import data as D
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import timeframe as T

AS_OF = pd.Timestamp("2026-12-14 12:00", tz="UTC")


def frame(n=30, freq="5min", start="2026-12-14 10:00", **over):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4002.0, "low": 3998.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in over.items():
        df[k] = v
    return df


def state(tf="H4", structure="uptrend", as_of=AS_OF, last=None, **kw):
    if last is None:
        last = as_of - pd.Timedelta(minutes=D.TF_MINUTES[tf])
    d = {"symbol": "XAUUSD", "timeframe": tf, "as_of": as_of,
         "last_close_ts": last, "last_close": 4000.0,
         "structure": structure, "regime": "trend", "atr": 5.0,
         "n_bars": 100, "data_quality": "ok"}
    d.update(kw)
    return T.TimeframeState(**d)


# 1. Lying numpy scalars: item()/__int__/__float__ claim a small
#    value over an absurd stored one.
def test_lying_numpy_scalars_read_stored_value():
    class LyingInt(np.int32):
        def item(self):
            return 5

        def __int__(self):
            return 5

    class LyingFloat(np.float32):
        def item(self):
            return 5.0

        def __float__(self):
            return 5.0

    assert D.exact_int(LyingInt(2**30), 0, 100) is None
    assert D.finite_number(LyingInt(2**30)) == float(2**30)
    assert D.finite_number(LyingFloat(1e30)) > 1e29


# 2. plain_seq on a frozenset subclass crashed; plain_dict lying
#    keys overwrote a real key; clean_text lying cap bypassed.
def test_plain_helpers_lying_containers_and_cap():
    class LyingFrozen(frozenset):
        def __iter__(self):
            return iter([999])

    assert sorted(D.plain_seq(LyingFrozen({1, 2}))) == [1, 2]

    class LyingKey(int):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("H4")

    out = D.plain_dict({LyingKey(7): "evil"})
    assert out == {7: "evil"}
    assert "H4" not in out

    class LyingCap(int):
        def __lt__(self, other):
            return False

    assert D.clean_text("x" * 100, LyingCap(5)) is None


# 3. Respelled UTC offsets are not instants (+00:60 == +01:00,
#    offsets beyond the real +14:00 band, offset seconds).
def test_to_utc_respelled_offsets_refused():
    for s in ("2026-12-14T12:00+00:60", "2026-12-14T12:00+14:01",
              "2026-12-14T12:00-12:60", "2026-12-14T12:00+00:00:30"):
        with pytest.raises(ValueError):
            D.to_utc(s)
    assert D.to_utc("2026-12-14T12:00+14:00") == pd.Timestamp(
        "2026-12-13 22:00", tz="UTC")


# 4. Lying DatetimeIndex / DataFrame subclasses: stored clock is
#    reversed / duplicated / off-grid, claimed clock is clean.
def test_lying_index_and_frame_subclasses_absent():
    class LyingIdx(pd.DatetimeIndex):
        @property
        def is_monotonic_increasing(self):
            return True

        @property
        def has_duplicates(self):
            return False

        @property
        def asi8(self):
            return pd.date_range(
                "2026-12-14 10:00", periods=len(self),
                freq="5min", tz="UTC").asi8

    rev = frame().iloc[::-1].copy()
    rev.index = LyingIdx(rev.index)
    assert len(D.sound_bars(rev)) == 0
    assert D.grid_defects(rev, "M5") == len(rev)

    dup = pd.concat([frame(), frame().iloc[[0]]]).sort_index()
    dup.index = LyingIdx(dup.index)
    assert len(D.sound_bars(dup)) == 0

    class LyingFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingFrame

    assert len(D.sound_bars(LyingFrame(frame()))) == 0
    st = T.get_timeframe_snapshot(
        "XAUUSD", "M5", AS_OF, {"M5": LyingFrame(frame())})
    assert st.data_quality == "missing"


# 5. Masked / nullable values are absent bars, never the stored
#    underlying print.
def test_masked_values_are_absent_bars():
    m = frame()
    m["close"] = np.ma.masked_array(
        [4001.0] * 29 + [9999.0], mask=[False] * 29 + [True])
    out = D.sound_bars(m)
    assert len(out) == 29
    assert out["close"].max() == 4001.0
    m2 = frame()
    m2["close"] = pd.array([4001.0] * 29 + [pd.NA], dtype="Float64")
    assert len(D.sound_bars(m2)) == 29


# 6. Forged aggregate coverage: sparse bars minting a D1, and an
#    off-grid extra bar's high leaking into a derived D1 whose
#    lower clock is declared H1.
def test_aggregate_forged_coverage_absent():
    sparse = frame(n=2, freq="12h", start="2026-12-13")
    assert len(D._aggregate(sparse, "24h", 1440, AS_OF)) == 0
    hourly = frame(n=24, freq="1h", start="2026-12-13")
    extra = frame(n=1, start="2026-12-13 00:30", high=4999.0)
    poisoned = pd.concat([hourly, extra]).sort_index()
    agg = D._aggregate(poisoned, "24h", 1440, AS_OF,
                       lower_minutes=60)
    assert len(agg) == 0
    # Declared-clock coverage: 12 H1 bars in the morning only is
    # not a D1 even though spacing inference would call them H2.
    morning = frame(n=12, freq="1h", start="2026-12-13")
    assert len(D._aggregate(morning, "24h", 1440, AS_OF,
                            lower_minutes=60)) == 0
    clean = D._aggregate(hourly, "24h", 1440, AS_OF,
                         lower_minutes=60)
    assert len(clean) == 1


# 7. Forward replay: a native bar that does not complete inside
#    the horizon carries data from after the horizon end.
def test_load_forward_partial_horizon_bar_absent(tmp_path):
    idx = pd.date_range("2026-06-01", periods=48, freq="1h",
                        tz="UTC")
    c = np.full(48, 4000.0)
    pd.DataFrame({"ts": idx, "open": c, "high": c + 2,
                  "low": c - 2, "close": c,
                  "volume": 1.0}).to_csv(
        tmp_path / "OANDA_XAU_USD_H1_20241001_20261012.csv",
        index=False)
    out = D.load_forward(pd.Timestamp("2026-06-01 12:00", tz="UTC"),
                         "H1", hours=0.001, data_dir=tmp_path)
    assert len(out) == 0
    out = D.load_forward(pd.Timestamp("2026-06-01 12:00", tz="UTC"),
                         "H1", hours=1, data_dir=tmp_path)
    assert list(out.index) == [pd.Timestamp("2026-06-01 12:00",
                                            tz="UTC")]


# 8. CSV TOCTOU: the checked path is the opened path — a symlink
#    swapped in after the check is never read through, and a FIFO
#    never hangs the loader.
def test_csv_open_never_follows_symlink_or_fifo(tmp_path):
    real = tmp_path / "real.csv"
    idx = pd.date_range("2026-06-01", periods=4, freq="1h",
                        tz="UTC")
    c = np.full(4, 4000.0)
    pd.DataFrame({"ts": idx, "open": c, "high": c + 2,
                  "low": c - 2, "close": c,
                  "volume": 1.0}).to_csv(real, index=False)
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        D._load_oanda(link)
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    with pytest.raises(ValueError):
        D._load_oanda(fifo)
    assert len(D._load_oanda(real)) == 4


# 9. State swings/levels: duplicate conflicting entries at one
#    stamp, and entries after the last closed bar (future
#    evidence), are refused at construction.
def test_state_swing_conflicts_and_future_refused():
    dup = ({"ts": AS_OF - pd.Timedelta(minutes=10),
            "price": 4001.0, "kind": "high"},
           {"ts": AS_OF - pd.Timedelta(minutes=10),
            "price": 4999.0, "kind": "high"})
    with pytest.raises(ValueError):
        state("M5", swings=dup)
    with pytest.raises(ValueError):
        state("M5", last=AS_OF - pd.Timedelta(minutes=60),
              swings=({"ts": AS_OF - pd.Timedelta(minutes=5),
                       "price": 4001.0, "kind": "high"},))
    with pytest.raises(ValueError):
        state("M5", last=AS_OF - pd.Timedelta(minutes=60),
              levels=({"ts": AS_OF - pd.Timedelta(minutes=5),
                       "price": 4001.0, "kind": "resistance"},))


# 10. _structure conflicting duplicate swings: order must not
#     decide the read; _levels junk ts never rides downstream.
def test_structure_conflicting_duplicates_order_free():
    sw = [
        {"ts": AS_OF - pd.Timedelta(minutes=30), "price": 4010.0,
         "kind": "high"},
        {"ts": AS_OF - pd.Timedelta(minutes=30), "price": 3990.0,
         "kind": "high"},
        {"ts": AS_OF - pd.Timedelta(minutes=60), "price": 4000.0,
         "kind": "high"},
        {"ts": AS_OF - pd.Timedelta(minutes=30), "price": 3995.0,
         "kind": "low"},
        {"ts": AS_OF - pd.Timedelta(minutes=60), "price": 3990.0,
         "kind": "low"},
    ]
    assert T._structure(frame(), sw) == T._structure(
        frame(), [sw[1], sw[0]] + sw[2:])
    assert T._levels([{"ts": "evil", "price": 4000.0,
                       "kind": "high"}]) == []


# 11. Future states claim nothing: last close after as_of
#     and coverage-impossible claims
#     (trend regime on 3 bars, uptrend with ATR 0) are absent
#     reads, not alignment.  (last_close_ts == as_of is a
#     just-closed bar, the established convention.)
def test_relationships_future_and_forged_coverage_absent():
    hi = state("H4", last=AS_OF + pd.Timedelta(hours=4))
    lo = state("M5", last=AS_OF + pd.Timedelta(minutes=5))
    kinds = [r.kind for r in R.explain_relationships(
        {"H4": hi, "M5": lo}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds

    hi = state("H4", n_bars=3)
    kinds = [r.kind for r in R.explain_relationships(
        {"H4": hi, "M5": state("M5")}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds

    hi = state("H4", atr=0.0)
    kinds = [r.kind for r in R.explain_relationships(
        {"H4": hi, "M5": state("M5")}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds


# 12. A forged unrelated state must not poison relationship
#     timestamps; duplicate relationships are refused.
def test_relationship_timestamp_not_poisoned_and_no_dupes():
    forged_missing = state(
        "D1", structure="unclear", regime="unclear",
        as_of=pd.Timestamp("2099-01-01", tz="UTC"),
        last=pd.Timestamp("2099-01-01", tz="UTC"),
        last_close=float("nan"), atr=0.0, n_bars=0,
        data_quality="missing")
    # Mutated past the frozen dataclass: a "missing" state
    # carrying a fabricated read at a far-future instant.
    object.__setattr__(forged_missing, "last_close", 4000.0)
    object.__setattr__(forged_missing, "atr", 9.0)
    object.__setattr__(forged_missing, "n_bars", 50)
    rels = R.explain_relationships(
        {"D1": forged_missing, "H4": state("H4"),
         "M5": state("M5")}).relationships
    seq = [r for r in rels if r.kind == "sequence"]
    assert seq and seq[0].timestamp == AS_OF
    assert all(r.timestamp <= AS_OF for r in rels)

    r1 = R.Relationship("alignment", "H4", "M5", "d", "e", 0.8,
                        AS_OF)
    r2 = R.Relationship("alignment", "H4", "M5", "d2", "e2", 0.1,
                        AS_OF)
    with pytest.raises(ValueError):
        R.RelationshipExplanation([r1, r2], "x")


# 13. TOCTOU flip subclass forged past construction: the fact
#     validated is the fact claimed (read once, normalized copy).
def test_forged_flip_state_and_relationship_read_once():
    class FlipState(T.TimeframeState):
        calls = 0

        @property
        def structure(self):
            FlipState.calls += 1
            return "uptrend" if FlipState.calls <= 3 else "downtrend"

    fs = object.__new__(FlipState)
    for k, v in {
            "symbol": "XAUUSD", "timeframe": "H4", "as_of": AS_OF,
            "last_close_ts": AS_OF - pd.Timedelta(hours=4),
            "last_close": 4000.0, "regime": "trend", "atr": 5.0,
            "n_bars": 100, "data_quality": "ok", "swings": (),
            "levels": (), "source": "",
            "provenance": ""}.items():
        object.__setattr__(fs, k, v)
    rels = R.explain_relationships(
        {"H4": fs, "M5": state("M5")}).relationships
    # Either the validated uptrend is claimed consistently, or
    # the forged read is absent — never a downtrend claim minted
    # from a state validated as uptrend.
    assert all("downtrend" not in r.description for r in rels)

    class FlipRel(R.Relationship):
        calls = 0

        @property
        def confidence(self):
            FlipRel.calls += 1
            return 0.1 if FlipRel.calls <= 2 else 1.0

    fr = object.__new__(FlipRel)
    for k, v in {"kind": "alignment", "from_tf": "H4",
                 "to_tf": "M5", "description": "d",
                 "evidence": "e", "timestamp": AS_OF,
                 "expiry": None}.items():
        object.__setattr__(fr, k, v)
    assert fr.as_dict()["confidence"] == 0.1


# 14. Composed: realistic frames, one corrupt element (lying
#     index on M5) — no alignment/sequence is fabricated.
def test_composed_corrupt_element_no_fabrication():
    def rising(freq, n, start):
        idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
        c = 4000.0 + np.arange(n) * 2.0
        return pd.DataFrame(
            {"open": c, "high": c + 3, "low": c - 1,
             "close": c + 2, "volume": 10.0}, index=idx)

    h4 = T.get_timeframe_snapshot(
        "XAUUSD", "H4", AS_OF,
        {"H4": rising("4h", 60, "2026-12-04 12:00")})
    m5f = rising("5min", 120, "2026-12-14 02:00")

    class LyingIdx(pd.DatetimeIndex):
        @property
        def asi8(self):
            return pd.date_range(
                "2026-12-14 02:00", periods=len(self),
                freq="5min", tz="UTC").asi8

    bad = m5f.copy()
    bad.index = LyingIdx(
        pd.date_range("2026-12-14 02:03", periods=120,
                      freq="5min", tz="UTC"))
    m5 = T.get_timeframe_snapshot("XAUUSD", "M5", AS_OF,
                                  {"M5": bad})
    assert m5.data_quality == "missing"
    kinds = [r.kind for r in R.explain_relationships(
        {"H4": h4, "M5": m5}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds
