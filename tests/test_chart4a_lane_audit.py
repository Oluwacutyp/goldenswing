"""Chart round4 slice A: degenerate fail-closed audit.

engine / artifact / _mpl / structure: bool-as-price (incl.
np.bool_ and pandas boolean/string/category dtypes), fabricated
levels/labels/sources, lookahead annotations, symlink
write-through (scratch only), invalid-JSON records, mpl
mathtext/control-char injection, unsorted/duplicate clocks.
"""
import json
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import structure as S

NAN, INF = float("nan"), float("inf")


def frame(n=30, base=2000.0, freq="1h", start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 1,
         "volume": 10.0}, index=idx)


def state(n=30):
    return NS(index=n - 1, timestamp=frame(n).index[-1],
              range_high=None, range_low=None, close=2029.0,
              active_fvgs=[], active_obs=[], pools_above=[],
              pools_below=[], recent_swing_highs=[],
              recent_swing_lows=[], features=None, trend="up",
              vol_regime="normal", session="london")


# ------------------------------------------------------------ bool prices
def test_np_bool_and_bool_string_category_dtypes_never_prices():
    for mod in (E, A, S):
        assert mod._fin(np.bool_(True)) is None
    assert E._direction(np.bool_(True)) == 0
    assert E._window(np.bool_(True), 120) == 120
    assert S._count(np.bool_(True), 2) == 2
    for make in (
            lambda: pd.array([True] * 5, dtype="boolean"),
            lambda: pd.array(["2000"] * 5, dtype="string"),
            lambda: pd.Categorical([2000.0] * 5),
            lambda: pd.array([2000 + 1j] * 5)):
        f = frame(5)
        for col in ("open", "high", "low", "close"):
            f[col] = make()
        assert not E._frame_usable(f)
        assert A._sound_bounds(f) is None
        with pytest.raises(ValueError):
            S._frame(f)


def test_unsorted_duplicate_nat_clock_not_usable():
    f = frame(10)
    assert not E._frame_usable(f.iloc[::-1])          # lookahead order
    dup = frame(10)
    dup.index = [dup.index[0]] * 10
    assert not E._frame_usable(dup)
    nat = frame(10)
    nat.index = list(nat.index[:9]) + [pd.NaT]
    assert not E._frame_usable(nat)


def test_text_strips_controls_and_surrogates():
    for mod in (E, A):
        out = mod._text("a\nb\rc\x00d\x7f\ud800e", 256)
        assert "\n" not in out and "\r" not in out
        assert "\x00" not in out and "\ud800" not in out
        out.encode("utf-8")  # strict-encodable


# ------------------------------------------------------------ engine
def test_annotation_total_bounded_score_no_fabricated_lines():
    sig = NS(direction=1, entry_ref=2000, invalidation=2010,  # wrong side
             targets=[2010], entry_zone=(1999, 2001),
             kind="k\nEntry 1", score=1e14,
             factors=["x\nSTOP 1", 42], atr=5)  # no is_golden attr
    lines = E._annotation_lines(NS(timestamp="t"), sig,
                                NS(line=lambda: 123), "X\nY", None)
    assert all(isinstance(x, str) for x in lines)
    joined = "\n".join(lines)
    assert "100000000000000" not in joined
    assert "score unavailable" in joined
    assert not any("Risk dist" in x for x in lines)  # wrong-side stop
    assert lines[1].count("\n") == 0


def test_render_mpl_future_zone_and_mathtext_and_fig_leak():
    st = state()
    st.active_fvgs = [NS(top=2035, bottom=2030, created_at=10 ** 6,
                         direction=1, midpoint=2032)]
    sig = NS(direction=1, entry_ref=2020, invalidation=2010,
             targets=[2040], entry_zone=None, kind="k$\\alpha$",
             score=80, factors=["$\\frac{1}{2}$ and $x"], atr=5,
             is_golden=False)
    png = E._render_mpl(frame(), st, sig)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # sound bar only AFTER the signal bar: raise, leak no figure
    f = frame()
    f.loc[f.index[:29], ["open", "high", "low", "close"]] = np.nan
    before = len(_mpl.plt().get_fignums())
    with pytest.raises(ValueError):
        E._render_mpl(f, NS(**{**vars(state()), "index": 5}), None)
    assert len(_mpl.plt().get_fignums()) == before
    # one flat bar: no singular ylim warning-as-error path, renders
    f1 = frame(1)
    f1.loc[:, ["open", "high", "low", "close"]] = 2000.0
    assert E._render_mpl(f1, NS(**{**vars(state(1)), "index": 0}),
                         None)[:4] == b"\x89PNG"


def test_render_to_file_refuses_symlink_scratch_only(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL")
    link = tmp_path / "link.png"
    os.symlink(victim, link)
    orig = E.render
    E.render = lambda *a, **k: b"PNGDATA"
    try:
        with pytest.raises((ValueError, OSError)):
            E.render_to_file(link, None, None)
        assert victim.read_text() == "ORIGINAL"
        out = tmp_path / "ok.png"
        assert E.render_to_file(out, None, None) == str(out)
        assert out.read_bytes() == b"PNGDATA"
        with pytest.raises((ValueError, OSError)):
            E.render_to_file("", None, None)
        with pytest.raises((ValueError, OSError)):
            E.render_to_file(b"bytes.png", None, None)
    finally:
        E.render = orig


def test_mt5_trade_levels_derives_risk_wrong_side_no_2r():
    fig, ax = _mpl.plt().subplots()
    try:
        specs = E._mt5_trade_levels(
            ax, 10, entry=2000, stop=2100, broker_stop=2200,
            targets=[2010], direction=1, risk=999999,
            fill_price=2000, theme=E._THEMES["classic"])
        assert not any("2R" in s["text"] for s in specs)
        specs = E._mt5_trade_levels(
            ax, 10, entry=2000, stop=1990, broker_stop=None,
            targets=[2010], direction=1, risk=999999,
            fill_price=None, theme=E._THEMES["classic"])
        two_r = [s for s in specs if "2R" in s["text"]]
        assert two_r and two_r[0]["value"] == 2020.0
    finally:
        _mpl.plt().close(fig)


def test_mt5_expected_path_and_edge_labels_fail_closed():
    fig, ax = _mpl.plt().subplots()
    try:
        theme = E._THEMES["classic"]
        for path in (
                {"target_price": 2000, "points": [
                    {"bar": 10 ** 400, "price": 2000},
                    {"bar": None, "price": 2000}]},
                {"target_price": 9999, "points": [   # future/unsorted
                    {"bar": 500, "price": 2000},
                    {"bar": -50, "price": 2001},
                    {"bar": None, "price": 2002}]},
                {"target_price": 2005, "points": [   # target mismatch
                    {"bar": 1, "price": 2000},
                    {"bar": None, "price": 2002}]}):
            assert E._mt5_expected_path(ax, 10, 0, path, theme) == []
        assert E._mt5_expected_path(ax, "junk", 0, {}, theme) == []
        assert E._mt5_session_range(
            ax, "junk", 0, {"top": 2010, "bottom": 2000,
                            "start_bar": 0, "end_bar": 2},
            theme) == []
        # junk color must not crash the label pass
        ax.set_ylim(1900, 2100)
        E._mt5_edge_labels(ax, 10, [{"value": 2000, "text": "x$y",
                                     "color": "notacolor!!",
                                     "size": 9}])
        fig.canvas.draw()
    finally:
        _mpl.plt().close(fig)


def test_zones_to_study_dicts_swing_ts_validated():
    z = NS(level=2000, tier="MAJOR", side="support", tf="H1",
           swing_ts=NS(isoformat=lambda: "</script><script>x"))
    out = E.zones_to_study_dicts([z], 2000, None)
    assert out[0]["swing_ts"] == ""
    z2 = NS(level=2000, tier="MAJOR", side="support", tf="H1",
            swing_ts="2026-01-05T00:00:00+00:00")
    assert E.zones_to_study_dicts([z2], 2000, None)[0]["swing_ts"] \
        .startswith("2026-01-05")


def test_mpl_rect_rejects_nonfinite():
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, NAN), INF, 1)
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), "wide", 1)
    assert _mpl.rect((0, 0), 1, 2).get_width() == 1


def test_ema_reseeds_after_corrupt_bar():
    vals = np.array([2000.0, 2001.0, NAN, 2010.0, 2011.0])
    out = E._ema(vals, 3)
    assert np.isnan(out[2])
    assert np.isfinite(out[3]) and np.isfinite(out[4])


# ------------------------------------------------------------ structure
def test_fabricated_swing_never_mints_break_or_label():
    f = frame(30)
    fake = [S.SwingPoint(5, f.index[5], 1500.0, "high")]
    assert S.detect_breaks(f, fake) == []
    assert S.detect_liquidity(f, fake) == []
    wrong_ts = [S.SwingPoint(5, f.index[6], float(f["high"].iloc[5]),
                             "high")]
    assert S.detect_breaks(f, wrong_ts) == []
    assert S.label_swings(
        [S.SwingPoint(1, "</script>", 2000.0, "high")]) == []
    dup = [S.SwingPoint(1, f.index[1], 2005.0, "high"),
           S.SwingPoint(1, f.index[1], 9999.0, "high")]
    assert len(S.label_swings(dup)) == 1


def test_expected_path_requires_real_completed_session():
    f = frame(60, freq="1D")
    fake = [{"high": 9999.0, "low": 1.0, "end_bar": 59,
             "label_low": "Friday L"}]
    assert S.expected_path(f, fake) is None
    levels = S.session_levels(f, count=2)
    assert levels
    path = S.expected_path(f, levels)
    assert path["target_price"] == levels[-1]["low"]
    assert path["target_label"] == levels[-1]["label_low"]
    # absurd bar spacing must not overflow the projection
    # (spacing in the past: a 2100 bar is a future clock, a
    # named refusal since chart8a — pinned below, battery52)
    f2 = pd.DataFrame(
        {"open": [1, 1, 1], "high": [2, 2, 2], "low": [.5, .5, .5],
         "close": [1, 1, 1]},
        index=pd.to_datetime(
            ["1970-01-05", "1970-01-06", "2026-01-05"], utc=True))
    lvl = S.session_levels(f2, count=1)
    assert lvl
    assert S.expected_path(f2, lvl) is not None
    f3 = f2.copy()
    f3.index = pd.to_datetime(
        ["2026-01-05", "2026-01-06", "2100-01-01"], utc=True)
    with pytest.raises(ValueError, match="future"):
        S.session_levels(f3, count=1)


def test_volatility_and_mtf_unknown_when_unmeasurable():
    assert S.volatility_regime(frame(1))["regime"] == "unknown"
    flat = frame(20)
    flat.loc[:, ["open", "high", "low", "close"]] = 2000.0
    assert S.volatility_regime(flat)["regime"] == "unknown"
    assert S.mtf_state(frame(6), tf="H1\n</script>")["tf"] \
        .find("\n") == -1


# ------------------------------------------------------------ artifact
def test_attaining_bar_exact_and_typed():
    f = frame(10)
    assert A._attaining_bar(f, 1500.0, 0, 9) is None   # never printed
    assert A._fib_anchor_bar(f, (1000.0, 1500.0)) is None
    fs = frame(10)
    fs["high"] = ["3000"] * 10
    assert A._attaining_bar(fs, 3000.0, 0, 9) is None
    hi = float(f["high"].iloc[3])
    assert A._attaining_bar(f, hi, 0, 9) == 3


def test_build_record_strict_json_bounded():
    rec = A.build_artifact_record(
        chart_id="c", instrument="X", playbook="p", tf="H1",
        as_of="2026-01-01",
        objects=[{"kind": "trade-level", "role": "entry",
                  "panel": "trade", "tf": "H1", "ts": "2026-01-01",
                  "price": INF, "label": "</script>" * 200,
                  "source_obs_id": "signal:a:2026-01-01",
                  "source_kind": "signal", "edge_label": True,
                  "smuggled": {"x": "y" * 100000}}],
        refused=[{"kind": "k", "role": "r", "price": NAN,
                  "reason": "z" * 100000}],
        provenance={"commit": "abc", "nan": NAN,
                    "big": "y" * 100000},
        renderer="r", panels=[])
    raw = json.dumps(rec, allow_nan=False)
    assert "Infinity" not in raw and "NaN" not in raw
    assert len(raw) < 20000
    assert rec["objects"][0]["price"] is None
    assert "smuggled" not in rec["objects"][0]
    assert rec["record_sha"] == A.record_sha(rec)


def _clean_record():
    objs = [
        {"kind": "trade-level", "role": "entry", "panel": "trade",
         "tf": "H1", "ts": "2026-01-06T00:00:00+00:00",
         "price": 2000.0, "label": " ENTRY 2,000.0 ",
         "source_obs_id": "signal:a:2026-01-06T00:00:00+00:00",
         "source_kind": "signal", "edge_label": True},
        {"kind": "trade-level", "role": "stop", "panel": "trade",
         "tf": "H1", "ts": "2026-01-06T00:00:00+00:00",
         "price": 1990.0, "label": " STOP 1,990.0 ",
         "source_obs_id": "signal:a:2026-01-06T00:00:00+00:00",
         "source_kind": "signal", "edge_label": True}]
    return A.build_artifact_record(
        chart_id="c", instrument="X", playbook="p", tf="H1",
        as_of="2026-01-06T00:00:00+00:00", objects=objs, refused=[],
        provenance={}, renderer="r",
        panels=[{"role": "trade", "tf": "H1", "ylim": [1900, 2100],
                 "height_px": 500, "frame_start": "",
                 "frame_end": ""}])


SIG = {"entry": 2000, "stop": 1990, "direction": 1, "targets": []}


def test_review_requires_sha_signal_and_honest_label_ts():
    rec = _clean_record()
    assert A.review_chart(rec, frames={}, signal=SIG)["verdict"] \
        == "PASS"
    no_sha = dict(rec)
    del no_sha["record_sha"]
    assert A.review_chart(no_sha, frames={},
                          signal=SIG)["verdict"] == "REJECT"
    assert A.review_chart(rec, frames={},
                          signal=None)["verdict"] == "REJECT"
    assert A.review_chart(rec, frames={},
                          signal={})["verdict"] == "REJECT"
    # label claims a different price than the object sits at
    bad = _clean_record()
    bad["objects"][0]["label"] = " ENTRY 9,999.9 "
    bad["record_sha"] = A.record_sha(bad)
    assert A.review_chart(bad, frames={},
                          signal=SIG)["verdict"] == "REJECT"
    # lookahead: object timestamped after the record's as_of
    fut = _clean_record()
    fut["objects"][0]["ts"] = "2999-01-01T00:00:00+00:00"
    fut["record_sha"] = A.record_sha(fut)
    assert A.review_chart(fut, frames={},
                          signal=SIG)["verdict"] == "REJECT"


def test_collector_refuses_fabricated_sources_and_sides():
    lc = NS(direction=1, entry_ref=2000, structural_stop=1990,
            targets=[2010], entry_zone=None, fill_price="junk",
            fill_ts=None, initial_broker_stop=None,
            current_broker_stop=None, partials=[], stop_events=[],
            exit_price=None, exit_ts=None)
    ctx = NS(zones=[NS(top=1990, bottom=2010, created_bar=5,
                       kind="FVG", age_bars=True)],
             pools=[(2050, "sideways", 10 ** 14)],
             htf_levels=[], swings=[(10, 9999.0, "</script>")],
             structure_event={"bar": 10, "level": 9999,
                              "kind": "</script>", "direction": 1})
    objs, refused = A.collect_chart_objects(
        lifecycle=lc, context=ctx, frames={"H1": frame()},
        alert_id="a\nb", as_of="2026-01-06", situation_id="sit",
        style="blueprint",
        studies={"nearby": [{"level": 2060, "side": "junk",
                             "swing_ts": "</script>", "tf": "H1",
                             "tier": "MAJOR"}]})
    assert all(o.price is not None or o.kind == "marker"
               for o in objs)
    assert all(o.source_obs_id for o in objs)
    assert not any(o.role in ("ssl", "resistance") and o.price == 2050
                   for o in objs)
    assert not any(o.price == 9999.0 for o in objs)
    assert refused  # the junk was named, not silently sourced
    assert all("\n" not in o.source_obs_id for o in objs)


def test_png_pixel_diff_rejects_oversize_header():
    import struct
    ihdr = struct.pack(">IIBBBBB", 100000, 100000, 8, 2, 0, 0, 0)
    fake = (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
            + ihdr + b"\x00\x00\x00\x00")
    with pytest.raises(ValueError):
        A.png_pixel_diff(fake, fake)


def test_chart_object_sanitizes_on_construction():
    o = A.ChartObject(kind="trade-level", role="entry",
                      panel="trade", tf="H1", ts="t\nx", price=INF,
                      label="l" * 5000, source_obs_id="signal:a:t",
                      source_kind="signal", edge_label="yes")
    assert o.price is None and len(o.label) <= 512
    assert "\n" not in o.ts and o.edge_label is False
