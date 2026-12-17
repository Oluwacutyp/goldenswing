"""Reader round8 slice C: forged/lying/aliased/TOCTOU shapes.

Rounds 2-7 hardened values; round 8 hunts identity and time:
the same frame/read object aliased across TFs faking agreement,
a read whose own tf field contradicts its dict key, flipping
getters read more than once per verdict, evil list iteration,
numpy-bool/string dress, forged decimal-module classes, absurd
zone geometry voting, a junk confluence clock skipping staleness,
and the composed CoW/read-only startup path (owner live
2026-12-17 "assignment destination is read-only").
"""
from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.live.chart_read import READER_TFS, ChartRead, atr_of, read_chart
from goldenswing.live.reader_surface import (
    measure_reader_on_frames,
    reader_surface_model,
    render_reader_text,
)
from goldenswing.live.tf_reader import SetupValidity, TFReader


def _frame(n=200, freq="h", start="2026-11-01", seed=1):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    base = 3700 + np.sin(np.arange(n) / 9.0 + seed) * 15 \
        + np.arange(n) * 0.05
    return pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1, "volume": 100.0}, index=idx)


def _readonly(df):
    df = df.copy()
    for c in df.columns:
        arr = df[c].to_numpy(dtype=float).copy()
        arr.flags.writeable = False
        df[c] = arr
    return df


# ---------------------------------------------------------- aliasing

def test_aliased_frame_object_votes_once():
    frame = _frame()
    reader = TFReader({tf: frame for tf in READER_TFS})
    summary = reader.summary()
    assert summary["per_tf"]["D1"]["available"] is True
    assert summary["per_tf"]["H1"]["available"] is False
    assert sum(summary["votes"].values()) == 1
    assert "H1 missing" in summary["line"]


def test_aliased_read_object_votes_once():
    read = {"bias": 1}
    agree = TFReader().tf_agreement(
        {tf: read for tf in READER_TFS}, 1)
    assert agree["agree"] == ["D1"]
    assert "H1" in agree["missing"]


def test_read_tf_field_contradicting_key_is_missing():
    agree = TFReader().tf_agreement(
        {"D1": ChartRead(tf="M1", bias=1),
         "H4": {"tf": "M1", "bias": 1},
         "H1": ChartRead(tf="H1", bias=1)}, 1)
    assert agree["agree"] == ["H1"]
    assert "D1" in agree["missing"] and "H4" in agree["missing"]


def test_surface_aliased_and_mismatched_reads():
    read = {"bias": 1, "phase": "trend"}
    model = reader_surface_model(
        {"chart_reads": {tf: read for tf in READER_TFS}},
        direction=1)
    assert "1 agree (D1)" in model["verdict_line"]
    model = reader_surface_model(
        {"chart_reads": {"H4": ChartRead(tf="M1", bias=1)}},
        direction=1)
    assert "0 agree" in model["verdict_line"]
    assert "9 missing" in model["verdict_line"]


def test_respelled_tf_keys_are_missing_not_guessed():
    frame = _frame()
    reader = TFReader({"h1": frame, " H1": frame,
                       "H1\x00": frame, "Ｈ1": frame})
    assert reader.summary()["available"] is False


# ------------------------------------------------------------- TOCTOU

class _Flip:
    def __init__(self):
        self.n = 0
        self.phase = "trend"
        self.poc = None
        self.ote_band = None
        self.bars_count = 100
        self.displacement = "absent"
        self.acceptance = "absent"

    @property
    def bias(self):
        self.n += 1
        return 1 if self.n % 2 else -1


def test_surface_flipping_bias_is_read_once():
    model = reader_surface_model(
        {"chart_reads": {"D1": _Flip(), "H4": _Flip(),
                         "H1": _Flip()}}, direction=0)
    rows = {r["tf"]: r for r in model["rows"]}
    # Headline, counts and rows must tell one story.
    assert "3 agree" in model["verdict_line"]
    assert all(rows[tf]["state"] == "agree"
               and rows[tf]["bias_word"] == "long"
               for tf in ("D1", "H4", "H1"))


def test_summary_flipping_phase_is_read_once():
    class FlipPhase:
        bias = 1
        bias_detail = "x"
        n = 0

        @property
        def phase(self):
            type(self).n += 1
            return "trend" if type(self).n % 2 else "range"

    reader = TFReader({"H1": _frame()})
    reader.read_all = lambda **kw: {"H1": FlipPhase()}
    entry = reader.summary()["per_tf"]["H1"]
    assert entry["phase"] in ("trend", "range")
    assert FlipPhase.n == 1


class _CountingList(list):
    def __init__(self, items):
        super().__init__(items)
        self.yielded = 0

    def __iter__(self):
        for item in list.__iter__(self):
            self.yielded += 1
            yield item


def test_evil_list_iteration_never_runs():
    pieces = _CountingList(["trendline:H1"] * 5000)
    out = TFReader().entry_source_decision(
        {"birth_tf": "H1", "direction": 1}, {},
        {"pieces": pieces, "zone": None})
    assert pieces.yielded == 0
    assert out["confluence_pieces"] == ["trendline:H1"] * 16
    surf_pieces = _CountingList(["fresh_zone"] * 5000)
    model = reader_surface_model(
        {"chart_reads": {"H1": {"bias": 1}},
         "confluence": {"pieces": surf_pieces,
                        "zone": {"top": 3710, "bottom": 3700,
                                 "tf": "H1"}}}, direction=1)
    assert surf_pieces.yielded == 0
    assert "zone is fresh" in model["confluence_line"]
    rows = _CountingList([{"tf": "H1", "bias_word": "long"}] * 5000)
    text = render_reader_text(
        {"available": True, "verdict_line": "v", "rows": rows})
    assert rows.yielded == 0 and "H1" in text


def test_evil_frame_len_and_dup_columns_fail_closed():
    class LenFrame(pd.DataFrame):
        _metadata: ClassVar[list] = []

        @property
        def _constructor(self):
            return LenFrame

        def __len__(self):
            raise ValueError("boom")

    assert read_chart(LenFrame(_frame()), tf="H1") is None
    assert atr_of(LenFrame(_frame())) is None

    class LyingColumns(pd.DataFrame):
        _metadata: ClassVar[list] = []

        @property
        def _constructor(self):
            return LyingColumns

        @property
        def columns(self):
            return pd.Index(
                ["open", "high", "low", "close", "volume"])

    df = _frame()
    dup = pd.concat([df, df[["close"]]], axis=1)
    assert read_chart(LyingColumns(dup), tf="H1") is None


def test_frame_poisoned_after_validation_is_frozen():
    honest = read_chart(_frame(), tf="H1")
    assert honest is not None

    class PoisonAfter(pd.DataFrame):
        _metadata: ClassVar[list] = []
        calls = 0

        @property
        def _constructor(self):
            return PoisonAfter

        def __getitem__(self, key):
            type(self).calls += 1
            series = super().__getitem__(key)
            if type(self).calls > 12 and key in (
                    "open", "high", "low", "close"):
                flipped = series.iloc[::-1]
                flipped.index = series.index
                return flipped
            return series

    read = read_chart(PoisonAfter(_frame()), tf="H1")
    assert read is not None
    assert read.bias == honest.bias
    assert read.poc == pytest.approx(honest.poc)


def test_evil_detail_object_cannot_crash_read(monkeypatch):
    from goldenswing.live import chart_read

    class Evil:
        def __bool__(self):
            return True

        def __str__(self):
            raise ValueError("boom")

    monkeypatch.setattr(
        chart_read, "evaluate_bias_detail",
        lambda frame, swing_n=3: {"bias": 1, "detail": Evil()})
    read = read_chart(_frame(), tf="H1")
    assert read is not None and read.bias_detail == ""


# ------------------------------------------------------ numeric dress

def test_numpy_bool_and_string_dress_rejected():
    reader = TFReader()
    agree = reader.tf_agreement(
        {"H1": {"bias": np.bool_(True)}}, np.bool_(True))
    assert agree["majority"] == 0 and agree["agree"] == []
    assert reader.tf_agreement(
        {"H1": {"bias": 1}}, np.float64(1.0))["agree"] == []
    out = reader.confluence_read(
        {"H1": {"trendline_low": ((0, 3600.0), (5, 3650.0))}},
        direction=1,
        zone={"top": 3710, "bottom": 3700, "tf": "H1",
              "status": "active", "touches": np.bool_(True)})
    assert "fresh_zone" not in out["pieces"]
    out = reader.confluence_read(
        {}, direction=1,
        zone={"top": np.str_("3710"), "bottom": 3700, "tf": "H1",
              "touches": 0})
    assert out["zone"]["top"] is None
    validity = SetupValidity(
        setup_id="s", playbook="p", direction=np.bool_(True),
        reentry_attempts=np.bool_(True))
    assert validity.direction == 0
    assert validity.reentry_attempts == 0


def test_honest_numpy_and_decimal_accepted():
    reader = TFReader()
    assert reader.tf_agreement(
        {"H1": {"bias": np.int64(1)}}, np.int64(1))["agree"] == ["H1"]
    out = reader.confluence_read(
        {"H1": {"trendline_low": ((0, 3600.0), (5, 3650.0))}},
        direction=1,
        zone={"top": Decimal(3710), "bottom": Decimal(3700),
              "tf": "H1", "touches": np.int64(0)})
    assert out["direction"] == 1
    out = reader.confluence_read(
        {}, direction=1,
        zone={"top": Decimal("NaN"), "bottom": Decimal(3700),
              "tf": "H1", "touches": 0})
    assert out["zone"]["top"] is None


def test_forged_decimal_module_class_rejected():
    class Forged:
        __module__ = "decimal"

        def __float__(self):
            return 3710.0

    out = TFReader().confluence_read(
        {}, direction=1,
        zone={"top": Forged(), "bottom": 3700, "tf": "H1",
              "touches": 0})
    assert out["zone"]["top"] is None


# ------------------------------------------------- geometry and clock

def test_absurd_zone_geometry_cannot_vote():
    out = TFReader().confluence_read(
        {"H1": {"trendline_low": ((0, 3600.0), (5, 3650.0))}},
        direction=1,
        zone={"top": 1e12, "bottom": 3700, "tf": "H1",
              "status": "active", "touches": 0})
    assert out["direction"] == 0
    assert "fresh_zone" not in out["pieces"]
    validity = SetupValidity(
        setup_id="s", playbook="p", direction=1,
        zone_top=1e12, zone_bottom=3700, zone_tf="H1")
    assert validity.zone_top is None


def test_huge_atr_tolerance_capped():
    idx = pd.date_range("2026-11-01", periods=60, freq="h",
                        tz="UTC")
    wild = pd.DataFrame(
        {"open": 3700.0, "high": 4400.0, "low": 3000.0,
         "close": 3700.0, "volume": 100.0}, index=idx)
    out = TFReader({"H1": wild}).confluence_read(
        {"H1": {"poc": 3950.0}}, direction=1,
        zone={"top": 3710, "bottom": 3700, "tf": "H1",
              "touches": 0})
    assert not any(p.startswith("poc") for p in out["pieces"])
    assert out["direction"] == 0


def test_junk_confluence_clock_fails_closed():
    reads = {"H1": {
        "trendline_low": ((0, 3600.0), (5, 3650.0)),
        "last_bar_time": "2020-01-01T00:00:00+00:00"}}
    zone = {"top": 3710, "bottom": 3700, "tf": "H1",
            "touches": 0}
    for junk_now in ("not-a-clock", float("nan"), 12345, pd.NaT,
                     "9999-01-01T00:00:00+00:00"):
        out = TFReader().confluence_read(
            reads, direction=1, zone=zone, now=junk_now)
        assert out["stale"] == ["H1"], junk_now
        assert out["direction"] == 0


def test_future_and_nat_bar_times_are_stale():
    zone = {"top": 3710, "bottom": 3700, "tf": "H1",
            "touches": 0}
    now = pd.Timestamp("2026-12-17T00:00:00Z")
    for stamp in ("2027-06-01T00:00:00+00:00", "NaT", None):
        out = TFReader().confluence_read(
            {"H1": {"trendline_low": ((0, 3600.0), (5, 3650.0)),
                    "last_bar_time": stamp}},
            direction=1, zone=zone, now=now)
        assert out["stale"] == ["H1"], stamp


def test_evil_zone_bool_cannot_claim_intact():
    class EvilZone(dict):
        def __bool__(self):
            return False

        def __len__(self):
            return 0

    validity = TFReader().validity_for(
        {}, {}, direction=1,
        zone=EvilZone(top=float("nan"), bottom=3700, tf="H1"))
    assert validity.zone_intact is False


def test_entry_source_sanitizes_id_birth_and_zone():
    out = TFReader().entry_source_decision(
        {"setup_id": 10 ** 5000, "birth_tf": "h1 ",
         "direction": 1}, {},
        {"pieces": [], "zone": {"evil": object()}})
    assert out["setup_id"] is None or \
        len(str(out["setup_id"])) <= 128
    assert out["birth_tf"] == "unknown"
    assert out["decision"] == "wait"
    assert out["zone"] == {"top": None, "bottom": None,
                            "tf": None}


def test_float16_prices_are_corrupt_not_measured():
    frame = _frame().astype(
        {c: "float16" for c in ("open", "high", "low", "close")})
    assert read_chart(frame, tf="H1") is None


# ------------------------------------------------------------ surface

def test_forged_available_string_is_absent():
    text = render_reader_text(
        {"available": "false", "verdict_line": "FORGED"})
    assert "FORGED" not in text
    assert "no measurement" in text


def test_agreement_only_model_internally_consistent():
    model = reader_surface_model(
        {"chart_reads": {},
         "tf_agreement": {"majority": -1,
                          "agree": list(READER_TFS),
                          "conflict": [], "neutral": [],
                          "missing": []}}, direction=1)
    assert "fight" not in model["verdict_line"].split(":")[0] \
        or "back" in model["verdict_line"]
    assert "9 agree" in model["verdict_line"]
    model = reader_surface_model(
        {"chart_reads": {},
         "tf_agreement": {"majority": 1, "agree": ["H1"],
                          "conflict": [], "neutral": [],
                          "missing": []}}, direction=1)
    assert "8 missing" in model["verdict_line"]


# ------------------------------------------- CoW composed startup path

def test_composed_cow_readonly_startup_path():
    with pd.option_context("mode.copy_on_write", True):
        frames = {tf: _readonly(_frame(300, seed=i + 1))
                  for i, tf in enumerate(READER_TFS)}
        before = {tf: df.copy(deep=True)
                  for tf, df in frames.items()}
        data = measure_reader_on_frames(
            frames, direction=1, level=3710.0, stop=3690.0)
        assert all(r is not None
                   for r in data["chart_reads"].values())
        assert all(r.poc is not None
                   for r in data["chart_reads"].values())
        summary = TFReader(frames).summary()
        assert summary["available"] is True
        validity = TFReader(frames).validity_for(
            {"setup_id": "s", "playbook": "p"},
            data["chart_reads"], direction=1, entry=3710.0,
            stop=3690.0,
            zone={"top": 3710, "bottom": 3700, "tf": "H1"})
        assert validity.zone_intact in (True, False)
        for tf, df in frames.items():
            pd.testing.assert_frame_equal(df, before[tf])


def test_composed_cow_degenerate_readonly_named_missing():
    with pd.option_context("mode.copy_on_write", True):
        bad = _frame(300)
        bad.loc[bad.index[10], "close"] = np.inf
        frames = {"H1": _readonly(bad),
                  "M15": _readonly(_frame(300, seed=3))}
        data = measure_reader_on_frames(frames, direction=1)
        assert data["chart_reads"]["H1"] is None
        assert "H1" in data["tf_agreement"]["missing"]
        model = reader_surface_model(data, direction=1)
        assert "missing" in model["verdict_line"]
        assert atr_of(frames["H1"]) is None
