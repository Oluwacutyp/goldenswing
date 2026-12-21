"""Chart round6 slice A: render-core degenerate audit, deeper.

Flipping (TOCTOU) signal fields, homoglyph respellings, epsilon /
denormal geometry minting R/ATR claims, future fill clamped onto
the last bar, ancestor-symlink write-through (scratch only),
measure_workspace losing dropped-bar adjacency, breaks/sweeps
before swing confirmation, forged fib/zone labels and panel
geometry minting a review PASS, duplicate PNG provenance keys.
"""
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl, tiles
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S

NAN, INF = float("nan"), float("inf")
AS_OF = "2026-01-06T00:00:00+00:00"
SIG_ID = f"signal:a:{AS_OF}"


def frame(n=30, base=2000.0, freq="1h"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq, tz="UTC")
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


def lc(**kw):
    d = {"direction": 1, "entry_ref": 2010.0,
         "structural_stop": 2000.0, "targets": [2030.0],
         "entry_zone": None, "fill_price": 2010.0,
         "fill_ts": frame().index[-1].timestamp(),
         "initial_broker_stop": 2000.0,
         "current_broker_stop": None, "partials": [],
         "stop_events": [], "exit_price": None, "exit_ts": None,
         "state": "open", "ticket": 1, "volume": 0.01,
         "exit_reason": ""}
    d.update(kw)
    return NS(**d)


# ------------------------------------------------------------- tiles/_mpl
def test_tiles_reversed_geometry_and_text_injection():
    plt = _mpl.plt()
    fig, ax = plt.subplots()
    try:
        tiles.tile(ax, 0, 0, -1, 0.1)          # must not crash
        tiles.tile(ax, NAN, 0, 0.1, 0.1)
        tiles.drawdown_bar(ax, x0=0.9, x1=0.1, y=0.5, h=0.05,
                           drawdown=0.1, limit=0.15, halted=False)
        tiles.target_bar(ax, x0=0.9, x1=0.1, y=0.2, h=0.05, pct=50)
        tiles.tile_label(ax, 0, 1, "A\u202eB $\\alpha$\nTAKE")
        tiles.unavailable(ax, 0.5, 0.5, "x\u200b$\\beta$\n9999")
        texts = [t.get_text() for t in ax.texts]
        assert not any("\u202e" in t or "\u200b" in t or "\n" in t
                       for t in texts)
        import re
        # every $ is escaped: caller text cannot enter mathtext
        assert not any(re.search(r"(?<!\\)\$", t) for t in texts)
    finally:
        plt.close(fig)


def test_mpl_patch_angle_and_color_geometry_refused():
    for fn in (lambda: _mpl.rect((0, 0), 1, 1, NAN),
               lambda: _mpl.rect((0, 0), 1, 1, angle=INF),
               lambda: _mpl.fancy_box((0, 0), 1, 1,
                                      mutation_aspect=NAN),
               lambda: _mpl.rect((0, 0), 1, 1,
                                 facecolor=(NAN, 0, 0, 1)),
               lambda: _mpl.rect((0, 0), 1, 1,
                                 edgecolor=(2.0, 0, 0))):
        with pytest.raises((ValueError, TypeError)):
            fn()
    assert _mpl.rect((0, 0), 1, 1, 30).get_angle() == 30


# ----------------------------------------------------------------- engine
def test_homoglyph_respellings_canonicalize():
    for mod in (E, A, S):
        # Cyrillic IE/TE are not a second ENTRY/TARGET label;
        # a homoglyph TAKE canonicalizes then scrubs as the
        # claim word it is (chart10), never a second label
        assert mod._text("ЕNTRY ТARGET", 64) == "ENTRY TARGET"
        assert mod._text("ТAKE", 64) == ""


def test_features_misaligned_or_negative_never_crash_or_draw():
    f = frame(200)
    st = state(200)
    st.close = float(f["close"].iloc[-1])
    clean = E._render_mpl(f, st, None)
    feat = [NS(ichimoku=NS(cloud_top=-5.0, cloud_bottom=-9.0),
               bollinger=NS(upper=-1.0, mid=-2.0, lower=-3.0))
            for _ in range(120)]  # window-length, not frame-length
    assert E._render_mpl(f, st, None, features=feat) == clean
    assert _mpl.plt().get_fignums() == []  # no leaked figures


class _FlipSignal:
    direction = 1
    invalidation = 2000.0
    targets = (2030.0,)
    entry_zone = None
    kind = "k"
    score = 99.6
    factors = ()
    atr = 5e-324          # denormal: risk/atr overflowed to inf
    is_golden = False

    def __init__(self):
        self.reads = 0

    @property
    def entry_ref(self):
        self.reads += 1
        return 2010.0 if self.reads == 1 else 2999.0


def test_annotation_flipping_entry_and_denormal_atr():
    lines = E._annotation_lines(state(), _FlipSignal(), None,
                                "XAUUSD", None)
    joined = "\n".join(lines)
    assert "Entry 2,010.0" in joined
    assert "inf" not in joined
    assert "score 100" not in joined  # 99.6 never mints a 100


def test_ts_to_pos_next_bar_open_is_not_last_bar():
    f = frame()
    assert E._ts_to_pos(
        f.index, f.index[-1].timestamp() + 3600) is None
    assert E._ts_to_pos(
        f.index, f.index[-1].timestamp() + 3599) == len(f) - 1


def test_future_fill_not_clamped_onto_last_bar():
    kw = {"instrument": "X", "tf_label": "H1", "playbook": "p",
          "score_line": "s"}
    at_last = E._render_role_trade(frame(), lc(), **kw)
    future = E._render_role_trade(
        frame(),
        lc(fill_ts=frame().index[-1].timestamp() + 365 * 86400),
        **kw)
    assert future != at_last  # marker/span not drawn on last bar
    entry = E._render_role_entry(
        frame(), NS(studies=(), entry_zone=None, zone_kind="",
                    formation_ts=None, first_touch_ts=None,
                    trigger_label="TRIG", overlays=(),
                    qm_pattern=None, reason_lines=()),
        lc(fill_ts=frame().index[-1].timestamp() + 365 * 86400),
        instrument="X", tf_label="H1", playbook="p", score_line="s")
    assert entry[:4] == b"\x89PNG"


def test_render_to_file_ancestor_symlink_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    linkdir = tmp_path / "linkdir"
    os.symlink(real, linkdir)
    orig = E.render
    E.render = lambda *a, **k: b"PNGDATA"
    try:
        with pytest.raises((ValueError, OSError)):
            E.render_to_file(linkdir / "chart.png", None, None)
        assert not (real / "chart.png").exists()
        out = real / "ok.png"
        assert E.render_to_file(out, None, None) == str(out)
        assert out.read_bytes() == b"PNGDATA"
    finally:
        E.render = orig


def test_role_unavailable_tf_mathtext_escaped():
    png = E._role_unavailable("t", "h", "$\\alpha$\u202e")
    assert png[:4] == b"\x89PNG"  # renders, escaped (no crash)


def test_clean_lc_state_whitelist_and_event_dedupe():
    ts = frame().index[-1].timestamp()
    ev = NS(ts=ts, level=2005.0, reason="x")
    cleaned = E._clean_lc(lc(
        state="TAKE CLOSED", volume=-3.0,
        stop_events=[ev, ev],
        partials=[NS(ts=ts, price=2020.0, volume=-1.0, reason="")]))
    assert cleaned.state == "planned"
    assert cleaned.volume is None
    assert len(cleaned.stop_events) == 1
    assert cleaned.partials[0].volume is None


def test_inverted_entry_zone_absent():
    assert E._zone_pair((2050.0, 2040.0)) is None
    assert E._zone_pair((2040.0, 2050.0)) == (2040.0, 2050.0)


# -------------------------------------------------------------- structure
def test_measure_workspace_no_adjacency_across_dropped_bar():
    idx = pd.date_range("2026-01-05", periods=4, freq="1D", tz="UTC")
    f = pd.DataFrame(
        {"open": [100, 100, 100, 120], "high": [101, 101, 101, 121],
         "low": [99, 99, 99, 119], "close": [100, 100, 100, 120]},
        index=idx)
    f.loc[idx[2], ["open", "high", "low", "close"]] = NAN
    assert S.measure_workspace(f)["fvgs"] == []


def test_break_sweep_not_before_swing_confirmation():
    f = frame(12)
    # close jumps above the swing high on the very next bar,
    # before a right=2 fractal could be known
    f.iloc[6, f.columns.get_loc("close")] = 2100.0
    f.iloc[6, f.columns.get_loc("high")] = 2101.0
    f.iloc[6, f.columns.get_loc("open")] = 2099.0
    f.iloc[6, f.columns.get_loc("low")] = 2098.0
    sw = [S.SwingPoint(5, f.index[5], float(f["high"].iloc[5]),
                       "high")]
    assert all(b["bar"] >= 7 for b in S.detect_breaks(f, sw))
    assert all(s["bar"] >= 7 for s in S.detect_liquidity(f, sw))


# --------------------------------------------------------------- artifact
def _record(objects, panels=None, provenance=None):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=objects, refused=[],
        provenance=provenance or {"commit": "abc"}, renderer="r",
        panels=panels or [{"role": "trade", "tf": "H1",
                           "ylim": [1900, 2100], "height_px": 500,
                           "frame_start": "", "frame_end": ""}])


def _base_objects():
    return [
        {"kind": "trade-level", "role": "entry", "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": 2000.0,
         "label": " ENTRY 2,000.0 ", "source_obs_id": SIG_ID,
         "source_kind": "signal", "edge_label": True},
        {"kind": "trade-level", "role": "stop", "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": 1990.0,
         "label": " STOP 1,990.0 ", "source_obs_id": SIG_ID,
         "source_kind": "signal", "edge_label": True}]


SIGNAL = {"entry": 2000, "stop": 1990, "direction": 1, "targets": []}


def _verdict(rec):
    return A.review_chart(rec, frames={"H1": frame()}, signal=SIGNAL)


def test_review_forged_fib_label_and_panel_geometry():
    ts = frame().index[5].isoformat()
    objs = _base_objects() + [{
        "kind": "fib-level", "role": "fib", "panel": "trade",
        "tf": "H1", "ts": ts, "price": 2099.0,
        "label": " TAKE 9999 ", "source_obs_id": f"bar:H1:{ts}",
        "source_kind": "bar", "edge_label": True}]
    assert _verdict(_record(objs))["verdict"] == "REJECT"
    wide = [{"role": "trade", "tf": "H1", "ylim": [0, 100000],
             "height_px": 100000, "frame_start": "2999-01-01",
             "frame_end": "x"}]
    assert _verdict(_record(_base_objects(),
                            panels=wide))["verdict"] == "REJECT"


def test_review_marker_and_swing_labels_whitelisted():
    ts = frame().index[5].isoformat()
    for kind, role, price in (("marker", "formed", None),
                              ("swing-marker", "swing",
                               float(frame()["high"].iloc[5]))):
        objs = _base_objects() + [{
            "kind": kind, "role": role, "panel": "trade",
            "tf": "H1", "ts": ts, "price": price,
            "label": " TAKE 9999 ",
            "source_obs_id": f"bar:H1:{ts}", "source_kind": "bar",
            "edge_label": False}]
        assert _verdict(_record(objs))["verdict"] == "REJECT", kind


def test_review_provenance_must_be_bounded_form():
    rec = _record(_base_objects(),
                  provenance={"commit": "abc", "blob": "x" * 5000})
    # builder bounds it; a hand-inflated provenance with a
    # recomputed hash is not the builder's record
    rec["provenance"] = {"commit": "abc", "blob": "x" * 5000}
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec)["verdict"] == "REJECT"


def test_collector_respelled_frame_keys_first_wins():
    good, evil = frame(), frame(base=9000.0)
    objs, _refused = A.collect_chart_objects(
        lifecycle=lc(entry_ref=2000.0, structural_stop=1990.0,
                     targets=[], fill_price=None, fill_ts=None,
                     initial_broker_stop=None),
        context=NS(zones=[], pools=[], htf_levels=[],
                   swings=[(5, float(good["high"].iloc[5]), "HH")],
                   structure_event=None, studies=()),
        frames={"H1": good, "Ｈ１": evil}, alert_id="a",
        as_of=AS_OF, style="roles", studies={})
    assert any(o.kind == "swing-marker" for o in objs)


def test_panels_blueprint_lying_window():
    class EvilEq:
        def __int__(self):
            return 1

        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    panels = A.panels_for_blueprint(
        frames={"H4": frame(), "H1": frame(), "M15": frame()},
        entry=2010, stop=2000, targets=[], window=EvilEq())
    # junk window falls back to the default 120, not a 1-bar view
    assert panels and panels[0]["ylim"][1] - panels[0]["ylim"][0] > 10


def test_stamp_chart_png_no_path_or_secret_metadata():
    png = E._render_mpl(frame(5), state(5), None)
    rec = _record(_base_objects(), provenance={
        "commit": "/home/owner/secret-token", "run_id": "a b/c"})
    out = A.stamp_chart_png(png, rec)
    text = SC.read_png_text(out)
    assert "secret" not in str(text) and "/home" not in str(text)


def test_png_pixel_diff_alpha_counts():
    import io as _io

    import matplotlib.image as mpimg
    rgba = np.zeros((4, 4, 4))
    rgba[..., 0] = 1.0
    rgba[..., 3] = 1.0
    buf1, buf2 = _io.BytesIO(), _io.BytesIO()
    mpimg.imsave(buf1, rgba)
    rgba[..., 3] = 0.0
    mpimg.imsave(buf2, rgba)
    diff = A.png_pixel_diff(buf1.getvalue(), buf2.getvalue())
    assert diff["mean_abs"] > 0


# ------------------------------------------------------------- screenshot
def test_stamp_png_duplicate_cleaned_keys_first_wins():
    png = E._render_mpl(frame(5), state(5), None)
    forged = SC.stamp_png_text(png, {"Chart-Record": "forged"})
    out = SC.stamp_png_text(forged, {"Chart-Record": "real",
                                     "Chart-Record ": "evil"})
    assert out.count(b"Chart-Record") == 1
    assert SC.read_png_text(out)["Chart-Record"] == "real"


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_passes_forged_cannot_mint():
    f = frame(60)
    sig = NS(direction=1, entry_ref=2050.0, invalidation=2040.0,
             targets=[2070.0], entry_zone=(2048.0, 2052.0),
             kind="qm", score=82, factors=["H1 BOS"], atr=4.0,
             is_golden=False)
    st = state(60)
    st.close = float(f["close"].iloc[-1])
    assert E._render_mpl(f, st, sig, style="signal")[:4] == b"\x89PNG"
    life = lc(entry_ref=2050.0, structural_stop=2040.0,
              targets=[2070.0], fill_price=None, fill_ts=None,
              initial_broker_stop=None, entry_zone=(2048.0, 2052.0))
    objs, refused = A.collect_chart_objects(
        lifecycle=life, context=None, frames={"H1": f},
        alert_id="a", as_of=AS_OF, style="roles", studies={})
    assert not refused
    rec = _record([o.as_dict() for o in objs])
    verdict = A.review_chart(
        rec, frames={"H1": f},
        signal={"entry": 2050, "stop": 2040, "direction": 1,
                "targets": [2070]})
    assert verdict["verdict"] == "PASS", verdict
