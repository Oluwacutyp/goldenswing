"""Census round6 slice A audit: degenerate/fail-closed shapes in
census_reads, census_evidence, unregistered_reads.

New shapes only (prior rounds fixed bare sections, junk coercion,
exact-duplicate producer rows, cache identity): content-free ROWS
inside sound sections, lying subclasses (stored != claimed),
respelled/homoglyph/zero-width duplicate keys, epsilon/huge
ranges, forged PASS/ready/available evidence, TOCTOU flipping
properties and mutation during validation, junk containers
raising mid-iteration, duplicate rows double-counted, stale/
future stamps, identity spoofing (kind/direction/name/clock),
and exception-text injection into rendered lines.
"""
import copy

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import unregistered_reads as ur
from goldenswing.execution.census_reads import census_reads
from goldenswing.live import census_evidence as ce

INF = float("inf")


def _frame(n=200, start="2026-01-01", freq="15min", seed=3,
           base=4000.0):
    rng = np.random.default_rng(seed)
    close = base + np.cumsum(rng.normal(0, 1.0, n))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": close + 1.0, "low": close - 1.0,
         "close": close}, index=idx)


def _snapshot():
    return {
        "status": "recorded", "frame": "M15",
        "bar_ts": "2026-01-01 10:00:00+00:00",
        "chart_patterns": {"status": "recorded", "active": [],
                           "event": None},
        "premium_discount": {
            "status": "recorded", "zone": "discount", "eq": 100.0,
            "range_high": 110.0, "range_low": 90.0,
            "ote_low": 95.0, "ote_high": 97.0, "ote_50": 100.0,
            "allowed_direction": 1, "detail": "EQ 100"},
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": {"status": "recorded", "count": 0,
                              "freshest": []},
        "relative_strength": {"status": "unavailable",
                              "reason": "no peer"},
        "candles": {"status": "recorded",
                    "engulfing": {"direction": 0}, "taxonomy": []},
    }


_PATTERN = {"kind": "double_bottom", "direction": 1,
            "status": "active", "neckline": 100.0,
            "extreme": 95.0, "target": 105.0,
            "formed_bar_ts": "2026-01-01 09:00:00+00:00"}
_BLOCK = {"kind": "breaker", "direction": 1, "top": 110.0,
          "bottom": 100.0, "level": 105.0,
          "bar_ts": "2026-01-01 09:00:00+00:00"}
_TAX = {"name": "hammer", "direction": 1, "bars_ago": 0,
        "bar_index": 99,
        "bar_ts": "2026-01-01 10:00:00+00:00"}


def _rs(**over):
    rs = {"status": "recorded", "frame": "H1",
          "dollar": {"available": True, "trend": 1,
                     "percentile": 50.0, "ratio": 2.0},
          "silver": {"available": False, "trend": None,
                     "percentile": None, "ratio": None},
          "score": 1.0}
    rs.update(over)
    return rs


# ------------------------------------------------------- census_reads

@pytest.mark.parametrize("mutate", [
    # Content-free / forged rows inside sound sections.
    lambda s: s["chart_patterns"].update(active=[{}]),
    lambda s: s["chart_patterns"].update(active=[{}, {}, {}]),
    lambda s: s["chart_patterns"].update(event={}),
    lambda s: s["chart_patterns"].update(active=[
        {**_PATTERN, "kind": "double_top"}]),  # direction lies
    lambda s: s["chart_patterns"].update(active=[
        {**_PATTERN, "status": "PASS"}]),
    lambda s: s["chart_patterns"].update(active=[
        {**_PATTERN, "neckline": -5.0}]),
    lambda s: s["chart_patterns"].update(active=[
        {**_PATTERN,
         "formed_bar_ts": "2999-01-01 00:00:00+00:00"}]),
    lambda s: s["chart_patterns"].update(
        active=[dict(_PATTERN), dict(_PATTERN)]),  # double count
    lambda s: s["breaker_blocks"].update(count=3,
                                         freshest=[{}, {}, {}]),
    lambda s: s["breaker_blocks"].update(
        count=2, freshest=[dict(_BLOCK), dict(_BLOCK)]),
    lambda s: s["breaker_blocks"].update(count=1, freshest=[
        {**_BLOCK, "kind": "bullish_ob"}]),  # wrong family
    lambda s: s["mitigation_blocks"].update(count=1, freshest=[
        {**_BLOCK, "kind": "bearish_ob"}]),  # direction lies
    lambda s: s["breaker_blocks"].update(count=1, freshest=[
        {**_BLOCK, "top": 90.0}]),  # top below bottom
    lambda s: s["breaker_blocks"].update(count=1, freshest=[
        {**_BLOCK, "level": 999.0}]),  # level outside band
    lambda s: s["breaker_blocks"].update(count=1, freshest=[
        {**_BLOCK, "bar_ts": "2026-01-02 00:00:00+00:00"}]),
    lambda s: s["breaker_blocks"].update(count=1.0),
    lambda s: s["candles"].update(taxonomy=[{}]),
    lambda s: s["candles"].update(
        taxonomy=[dict(_TAX), dict(_TAX)]),
    lambda s: s["candles"].update(taxonomy=[
        {**_TAX, "name": "hаmmer"}]),  # Cyrillic homoglyph
    lambda s: s["candles"].update(taxonomy=[
        {**_TAX, "name": "hammer\u200b"}]),
    lambda s: s["candles"].update(taxonomy=[
        {**_TAX, "direction": -1}]),  # hammer is +1 by definition
    lambda s: s["candles"].update(taxonomy=[
        {**_TAX, "bars_ago": 99}]),
    lambda s: s["candles"].update(taxonomy=[
        {**_TAX, "bar_ts": "2026-01-02 00:00:00+00:00"}]),
    lambda s: s["candles"].update(engulfing={"direction": 1.0}),
    # Forged available / PASS evidence.
    lambda s: s.update(relative_strength=_rs(silver={
        "available": True, "trend": 1, "percentile": 50.0,
        "ratio": 2.0})),
    lambda s: s.update(relative_strength=_rs(
        dollar={"available": True})),
    lambda s: s.update(relative_strength=_rs(score=99.0)),
    lambda s: s.update(relative_strength=_rs(score=-1.0)),
    lambda s: s.update(relative_strength=_rs(dollar={
        "available": False, "trend": None, "percentile": None,
        "ratio": None})),
    lambda s: s.update(relative_strength={
        "status": "unavailable", "reason": "no peer",
        "silver": {"available": True}}),
    # Epsilon / huge / inconsistent premium ranges.
    lambda s: s["premium_discount"].update(
        eq=1e-300, range_low=1e-308, range_high=1e12),
    lambda s: s["premium_discount"].update(
        ote_low=97.0, ote_high=95.0),
    lambda s: s["premium_discount"].update(ote_low=500.0,
                                           ote_high=510.0),
    lambda s: s["premium_discount"].update(ote_50=INF),
    lambda s: s["premium_discount"].update(
        detail="EQ\nFAKE: ordered PASS"),
    # Stale / future / content-free stamps.
    lambda s: s.update(bar_ts="2999-01-01 00:00:00+00:00"),
    lambda s: s.update(bar_ts="1970-01-01 00:00:00+00:00"),
    lambda s: s.update(bar_ts="2026-01-01"),
    # Respelled duplicate identity keys.
    lambda s: s.update({"status\u200b": "unavailable"}),
    lambda s: s.update({"stаtus": "unavailable"}),
    lambda s: s["candles"].update({"taxonomy\u200b": [_TAX]}),
])
def test_forged_rows_and_stamps_not_recorded(mutate):
    snap = _snapshot()
    mutate(snap)
    reads, block = census_reads(snap, 1)
    assert reads == [] and block["status"] == "not_recorded"
    # The sound snapshot still records (no over-tightening).
    assert census_reads(_snapshot(), 1)[1]["status"] == "recorded"
    snap = _snapshot()
    snap["chart_patterns"]["active"] = [dict(_PATTERN)]
    snap["breaker_blocks"].update(count=1, freshest=[dict(_BLOCK)])
    snap["candles"]["taxonomy"] = [dict(_TAX)]
    snap["relative_strength"] = _rs()
    assert census_reads(snap, 1)[1]["status"] == "recorded"


def test_lying_subclasses_and_junk_containers_never_raise():
    class EvilFloat(float):
        def __float__(self):
            return 100.0  # stored 999999, claimed 100

    class BoomFloat(float):
        def __float__(self):
            raise RuntimeError("boom")

    class BoomList(list):
        def __iter__(self):
            yield dict(_PATTERN)
            raise RuntimeError("boom mid-iteration")

    class EvilStr(str):
        def __eq__(self, other):
            return True
        __hash__ = str.__hash__

    for mutate in (
            lambda s: s["premium_discount"].update(
                eq=EvilFloat(999999.0)),
            lambda s: s["premium_discount"].update(
                eq=BoomFloat(100.0)),
            lambda s: s["chart_patterns"].update(
                active=BoomList()),
            lambda s: s["premium_discount"].update(
                zone=EvilStr("junk"), allowed_direction=-1),
            lambda s: s.update(status=EvilStr("unavailable")),
    ):
        snap = _snapshot()
        mutate(snap)
        reads, block = census_reads(snap, 1)  # must not raise
        assert reads == []
        assert block["status"] == "not_recorded", mutate

    # TOCTOU: validation of one section mutates an earlier one.
    snap = _snapshot()

    class MutFloat(float):
        def __float__(self):
            snap["chart_patterns"] = {
                "status": "recorded", "active": "junk",
                "event": None}
            return 100.0

    snap["premium_discount"]["eq"] = MutFloat(100.0)
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"

    # Reason text cannot inject lines or flood the record.
    _, block = census_reads(
        {"status": "x", "reason": "a\nFAKE PASS " + "x" * 5000}, 1)
    assert "\n" not in block["reason"]
    assert "FAKE" not in block["reason"]
    assert len(block["reason"]) <= 500

    # Returned blocks are not aliased to the next call.
    _, first = census_reads(_snapshot(), 1)
    first["recorded_only"]["chart_patterns"] = "FORGED PASS"
    first["voted"].append("forged")
    _, second = census_reads(_snapshot(), 1)
    assert second["recorded_only"]["chart_patterns"] != \
        "FORGED PASS"
    assert second["voted"] == []


# --------------------------------------------------- census_evidence

def test_producer_lying_dicts_and_evil_strings_dropped(monkeypatch):
    frame = _frame(50)

    class LyingDict(dict):
        def get(self, key, default=None):
            return {"eq": 100.0, "range_high": 110.0,
                    "range_low": 90.0, "zone": "premium",
                    "allowed_direction": -1,
                    "ote": {"low": 95.0, "high": 97.0},
                    "ote_50": 100.0,
                    "detail": "claimed"}.get(key, default)

    monkeypatch.setattr(ce._live_patterns, "premium_discount",
                        lambda f: LyingDict(eq=999999.0))
    assert ce.premium_discount_snapshot(frame)["status"] == \
        "unavailable"

    # Epsilon/huge dealing range is no read.
    monkeypatch.setattr(
        ce._live_patterns, "premium_discount",
        lambda f: {"eq": 500.0, "range_high": 1e12,
                   "range_low": 1e-9, "zone": "premium",
                   "allowed_direction": -1, "ote": {},
                   "ote_50": None, "detail": "EQ"})
    assert ce.premium_discount_snapshot(frame)["status"] == \
        "unavailable"

    class EvilStr(str):
        def __iter__(self):
            return iter("clean")

        def strip(self, *args):
            return self

    assert ce._str_or_none(EvilStr("x\nFAKE")) is None
    snap = ce.census_snapshot(frame=frame, tf="М15")  # Cyrillic М
    assert snap["frame"] == "unknown"
    snap = ce.census_snapshot(frame=frame, tf="PASS")
    assert snap["frame"] == "unknown"

    # Block/taxonomy rows from lying dicts are dropped, not read.
    monkeypatch.setattr(ce._live_patterns, "breaker_blocks",
                        lambda f: [LyingDict(kind="breaker")])
    out, _ = ce.blocks_snapshot(frame)
    assert out["count"] == 0
    monkeypatch.setattr(ce, "detect_named_patterns",
                        lambda f, window=10: [LyingDict()])
    assert ce._taxonomy(frame) == []


def test_taxonomy_direction_identity_and_junk_containers(
        monkeypatch):
    frame = _frame(50)
    hits = [
        {"name": "hammer", "direction": -1, "bar_index": 49,
         "bars_ago": 0},
        {"name": "doji", "direction": 1, "bar_index": 49,
         "bars_ago": 0},
        {"name": "shooting_star", "direction": -1,
         "bar_index": 49, "bars_ago": 0},
    ]
    monkeypatch.setattr(ce, "detect_named_patterns",
                        lambda f, window=10: hits)
    out = ce._taxonomy(frame)
    assert [(h["name"], h["direction"]) for h in out] == \
        [("shooting_star", -1)]

    class BoomList(list):
        def __iter__(self):
            yield hits[2]
            raise RuntimeError("boom")

    monkeypatch.setattr(ce, "detect_named_patterns",
                        lambda f, window=10: BoomList())
    # Census11b/12b deliberate gate (b79c stale half): a
    # junk container is unavailable (None), never a
    # recorded "no patterns" — BoomList yielded a
    # shooting_star before raising, and [] would drop
    # that dissent.  An honest empty roster is still [].
    assert ce._taxonomy(frame) is None
    assert ce.candles_snapshot(frame)["status"] == \
        "unavailable"
    monkeypatch.setattr(ce, "detect_named_patterns",
                        lambda f, window=10: [])
    assert ce._taxonomy(frame) == []

    # Junk detector containers degrade, never raise.
    monkeypatch.setattr(ce._feat_patterns, "compute",
                        lambda *a, **k: {"junk": 1})
    assert ce.chart_patterns_snapshot(frame, None)["status"] == \
        "unavailable"
    monkeypatch.setattr(ce._relstrength, "compute",
                        lambda *a, **k: (x for x in [1]))
    assert ce.relative_strength_snapshot(
        frame, frame, None)["status"] == "unavailable"
    monkeypatch.setattr(ce._live_patterns, "breaker_blocks",
                        lambda f: BoomList())
    out, _ = ce.blocks_snapshot(frame)
    assert out["status"] == "unavailable"

    # Exception class names cannot inject card lines.
    evil = type("E\nFAKE ordered", (RuntimeError,), {})

    def boom():
        raise evil("x")

    reason = ce._section(boom)["reason"]
    assert "\n" not in reason and "FAKE" not in reason


def test_rs_score_must_agree_with_peer_trend(monkeypatch):
    frame = _frame(50)

    class Peer:
        available = True
        trend = -1
        percentile = 50.0
        ratio = 2.0

    class State:
        dollar = Peer()
        silver = Peer()
        score = 1.0  # mean of available trends cannot be +1

    monkeypatch.setattr(ce._relstrength, "compute",
                        lambda *a, **k: [State()])
    out = ce.relative_strength_snapshot(frame, frame, None)
    assert out["status"] == "recorded"
    assert out["score"] is None


def test_unsound_frame_scales_clocks_and_engulfing(monkeypatch):
    frame = _frame(50)
    huge = frame.copy()
    huge.iloc[-1] = [5000.0, 1e12, 1e-9, 5000.0]
    # The forged-scale bar drops and the frame re-stamps to
    # the last sound bar — never read, never claimed current.
    sound = ce._sound_frame(huge)
    assert sound is not None
    assert sound.index[-1] == frame.index[-2]
    assert sound["close"].iloc[-1] < 10000
    epsilon = frame.copy()
    epsilon[["open", "high", "low", "close"]] = \
        [1e-9, 2e-9, 5e-10, 1e-9]
    assert ce._sound_frame(epsilon) is None
    assert ce._sound_frame(_frame(50, start="2200-01-01")) is None
    assert ce._sound_frame(_frame(50, start="1970-01-01")) is None
    # Two clocks that disagree: the stamp would be spoofed.
    shifted = frame.copy()
    shifted["time"] = pd.date_range(
        "2025-01-01", periods=len(frame), freq="15min", tz="UTC")
    assert ce._sound_frame(shifted) is None
    agreeing = frame.copy()
    agreeing["time"] = frame.index
    assert ce._sound_frame(agreeing) is not None
    # A DataFrame subclass can lie about its stored bars.
    class LyingFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingFrame

    assert ce._sound_frame(LyingFrame(frame)) is None
    # Engulfing in both directions at once is corrupt, not long.
    monkeypatch.setattr(ce, "_has_engulfing",
                        lambda *a, **k: True)
    out = ce.candles_snapshot(frame)
    assert out["engulfing"]["direction"] == 0


# ------------------------------------------------- unregistered reads

def _uframe(n=500, start="2026-01-01"):
    rng = np.random.default_rng(1)
    close = 4000.0 + np.cumsum(rng.normal(0, 1.0, n))
    return pd.DataFrame({
        "time": pd.date_range(start, periods=n, freq="15min",
                              tz="UTC"),
        "open": close, "high": close + 1.0, "low": close - 1.0,
        "close": close, "volume": 100.0})


def test_unregistered_flipping_signal_snapshot_once(monkeypatch):
    import goldenswing.playbooks.sweep_reclaim as sw

    class Flip:
        """Good on first read of each field, forged after."""
        def __init__(self):
            self.reads = {}

        def _v(self, key, good, bad):
            self.reads[key] = self.reads.get(key, 0) + 1
            return good if self.reads[key] == 1 else bad

        @property
        def direction(self):
            return self._v("d", 1, -1)

        @property
        def grade(self):
            return self._v("g", "A+", "A+\nFAKE ordered")

        @property
        def score(self):
            return self._v("s", 88.0, INF)

        @property
        def index(self):
            return self._v("i", 490, 99999)

    monkeypatch.setattr(sw, "detect", lambda m, h: [Flip()])
    ur._CACHE.clear()
    line = ur.unregistered_lines({"M15": _uframe()})[1]
    assert "FAKE" not in line and "\n" not in line
    assert "inf" not in line and "-99" not in line
    assert "last long grade A+ score 88 9 M15 bars ago" in line

    # Exception text cannot inject /status lines.
    def boom(m, h):
        raise RuntimeError("x\nFAKE ordered PASS")

    monkeypatch.setattr(sw, "detect", boom)
    ur._CACHE.clear()
    line = ur.unregistered_lines({"M15": _uframe()})[1]
    assert "FAKE" not in line and "\n" not in line

    # Junk container from the detector is no read, not a crash
    # or a forged rendering.
    monkeypatch.setattr(sw, "detect",
                        lambda m, h: (x for x in [Flip()]))
    ur._CACHE.clear()
    line = ur.unregistered_lines({"M15": _uframe()})[1]
    assert "last long" not in line and "FAKE" not in line
    ur._CACHE.clear()


def test_unregistered_lying_frames_and_clocks():
    clean = _uframe()

    class LyingFrames(dict):
        def get(self, key, default=None):
            return clean  # stored empty, claimed full

    assert ur._tail(LyingFrames(), "M15") is None

    class EvilKey(str):
        def __eq__(self, other):
            return True
        __hash__ = str.__hash__

    assert ur._tail({EvilKey("M15\u200b"): clean}, "M15") is None
    assert ur._tail({"M15\u200b": clean}, "M15") is None
    assert ur._tail({"M15": clean}, "M15") is not None

    huge = _uframe()
    huge.iloc[-1, huge.columns.get_loc("high")] = 1e12
    huge.iloc[-1, huge.columns.get_loc("low")] = 1e-9
    assert ur._tail({"M15": huge}, "M15") is None
    assert ur._tail({"M15": _uframe(start="2200-01-01")},
                    "M15") is None
    # Epoch-second ints are not a clock (parse as 1970 ns).
    epoch = _uframe()
    epoch["time"] = range(1700000000, 1700000000 + len(epoch))
    assert ur._tail({"M15": epoch}, "M15") is None
    # Index clock and time column disagree.
    shifted = _uframe()
    shifted.index = pd.date_range(
        "2025-01-01", periods=len(shifted), freq="15min",
        tz="UTC")
    assert ur._tail({"M15": shifted}, "M15") is None

    class BoomIndex:
        def __index__(self):
            raise RuntimeError("boom")

    assert ur._exact_index(BoomIndex(), 10) is None
    with pytest.raises(TypeError):
        ur._dir_word(BoomIndex())


# ------------------------------------------------ composed rehearsal

def test_composed_snapshot_forgery_and_live_reads():
    frame = _frame(300)
    snap = ce.census_snapshot(frame=frame, tf="M15",
                              h1_frame=_frame(300, freq="1h"),
                              dxy_frame=None)
    assert snap["status"] == "recorded"
    reads, block = census_reads(copy.deepcopy(snap), 1)
    assert reads == [] and block["status"] == "recorded"
    # The same snapshot with one forged taxonomy row no longer
    # nets as recorded evidence.
    forged = copy.deepcopy(snap)
    forged["candles"]["taxonomy"] = [
        {"name": "hammer", "direction": -1, "bars_ago": 0}]
    assert census_reads(forged, 1)[1]["status"] == "not_recorded"
    ur._CACHE.clear()
    lines = ur.unregistered_lines({"M15": _uframe()})
    assert lines[0].startswith("owner-method bias")
    assert "read failed" not in " ".join(lines)
    assert all("\n" not in line for line in lines)
