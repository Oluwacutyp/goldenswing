"""Chart round9 slice A: render-core degenerate audit, deeper.

New shapes past rounds 1-8: spaced/separator/double-encoded and
glued secret assignments, URL-userinfo and Digest-response
credentials, leet/separated claim instruments, non-datetime and
descending frame clocks, a state timestamp that disagrees with
the drawn bar, rank/ATR/fib boundary dressing, factor-count
truncation, freshness healthy-over-ancient on the mpl rung,
provenance-stamp claim vocab, shared-theme mutation, invisible
hex-alpha patches/labels, PNG text chunks that hide secrets
under innocent keys / bad CRCs / oversize, stamp-field cap
dropping provenance, epsilon breaks/sweeps, volatility window=1
fabricated normal, clamped range position, as-of complex /
conflicting-duplicate / stale-carried study values, all-NaN
studies claiming presence, far-scale trend-geometry and
volume-profile levels, future/secret source ids, and artifact
record truncation hiding refused dissent.
"""
import struct
import zlib
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl, tiles
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import safe_json as SJ
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S
from goldenswing.charts import studies as ST

SECRET = "s3cr3tvalue123456"


def frame(n=30, base=2000.0, freq="1h", start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 1,
         "volume": 10.0}, index=idx)


def state(n=30, **kw):
    d = {"index": n - 1, "timestamp": frame(n).index[-1],
         "range_high": None, "range_low": None, "close": 2029.0,
         "active_fvgs": [], "active_obs": [], "pools_above": [],
         "pools_below": [], "recent_swing_highs": [],
         "recent_swing_lows": [], "features": None, "trend": "up",
         "vol_regime": "normal", "session": "london"}
    d.update(kw)
    return NS(**d)


class FakeAx:
    def __init__(self):
        self.texts = []
        self.patches = []
        self.spans = []
        self.lines = []

    def text(self, x, y, s, **kw):
        self.texts.append((x, y, s, kw))

    def add_patch(self, p):
        self.patches.append(p)

    def axhspan(self, a, b, **kw):
        self.spans.append((a, b, kw))

    def axvspan(self, a, b, **kw):
        self.spans.append((a, b, kw))

    def axhline(self, y, **kw):
        self.lines.append((y, kw))

    def axvline(self, x, **kw):
        self.lines.append((x, kw))

    def plot(self, *a, **kw):
        self.lines.append((a, kw))

    def get_xaxis_transform(self):
        return None


# ------------------------------------------------------------- safe_json
def test_secret_spaced_separator_encoded_glued_shapes():
    shapes = [
        f"t o k e n = {SECRET}", f"pass-word={SECRET}",
        f"pass.word={SECRET}", f"api--key={SECRET}",
        f"api__key={SECRET}", f"token%253D{SECRET}",
        f"token&equals;{SECRET}", f"X-Api-Key {SECRET}",
        f"refresh-token {SECRET}", f"access token {SECRET}",
        f"secret key = {SECRET}", f"password is {SECRET}",
        f"https://user:{SECRET}@example.com/x",
        f"mysql://root:{SECRET}@localhost/db",
        ("Authorization: Digest username=admin, "
         f'response="{SECRET}abcdef"'),
        f"token_value={SECRET}", f"auth_token_value={SECRET}",
        f"token123={SECRET}", f"mysecret={SECRET}",
        f"secret123={SECRET}", f"pwd={SECRET}",
        f"csrf={SECRET}", f"encryption_key={SECRET}",
        f"master_key={SECRET}", f"ssh_key={SECRET}",
        f"deploy_key={SECRET}", f"license_key={SECRET}",
        f"seed: {SECRET}", f"otp code {SECRET}",
        f"verification code: {SECRET}",
    ]
    for shape in shapes:
        out = SJ.dumps_strict({"label": shape})
        assert SECRET not in out, shape
        assert SECRET not in E._text(shape, 512), shape
    # honest text still rides
    assert "42" in SJ.dumps_strict({"label": "token_count=42"})
    assert "london" in SJ.dumps_strict({"label": "session=london"})
    assert "bert" in SJ.dumps_strict({"label": "tokenizer=bert"})
    assert "example.com" in SJ.dumps_strict(
        {"label": "https://example.com/path"})
    assert "banana" in SJ.dumps_strict({"label": "monkey=banana"})


def test_secret_keys_new_compounds():
    for key in ("csrf", "xsrf", "encryption_key", "master_key",
                "ssh_key", "deploy_key", "license_key",
                "wallet_seed", "seed", "session_hash",
                "verification_code"):
        out = SJ.dumps_strict({key: SECRET, "label": "ENTRY"})
        assert SECRET not in out, key
        assert "ENTRY" in out
    assert "42" in SJ.dumps_strict({"token_count": 42})


def test_clean_bars_invalid_volume_absent_not_zero():
    bars = [{"time": 1700000000, "open": 2000, "high": 2002,
             "low": 1998, "close": 2001, "volume": -5}]
    out = SJ.clean_bar_dicts(bars)
    assert len(out) == 1
    assert out[0].get("volume") != 0.0  # absent, not fabricated 0
    bars[0]["volume"] = 12
    assert SJ.clean_bar_dicts(bars)[0]["volume"] == 12.0


# ---------------------------------------------------------------- engine
def test_instrument_leet_separated_claim_unknown():
    for bad in ("T4KEUSD", "L1VEUSD", "S1GNAL", "TA.KE", "5ELLUSD",
                "P4SS", "T-AKE", "BUYUSD"):
        assert E._instrument(bad) == "UNKNOWN", bad
    assert E._instrument("XAUUSD") == "XAUUSD"
    assert E._instrument("XAUUSDm") == "XAUUSDM"
    assert E._instrument("EURUSD") == "EURUSD"


def test_frame_usable_needs_real_ascending_clock():
    f = frame()
    assert E._frame_usable(f)
    g = frame()
    g.index = pd.RangeIndex(len(g))
    assert not E._frame_usable(g)
    g = frame()
    g.index = ["2099-01-01"] * len(g)
    assert not E._frame_usable(g)
    g = frame()
    g.index = np.arange(len(g), 0, -1)
    assert not E._frame_usable(g)
    g = frame()
    g.index = g.index[::-1]
    assert not E._frame_usable(g)


def test_state_timestamp_must_match_drawn_bar(monkeypatch):
    seen = []
    orig = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)), orig(x, cap))[1])
    st = state(timestamp=pd.Timestamp("2099-01-01", tz="UTC"))
    E._render_mpl(frame(), st, None)
    joined = "\n".join(seen)
    assert "2099" not in joined
    assert "2026-01-06" in joined  # the drawn bar's own time


def test_boundary_dressing_rank_atr_fib():
    line = E.ForecastNote(rank_pct=0.04).line()
    assert "top 100" not in line, line
    line = E.ForecastNote(rank_pct=99.04).line()
    assert "top 1.0%" not in line and "top 1%" not in line, line
    sig = NS(direction=1, entry_ref=2010.0, invalidation=2000.0,
             targets=[2030.0], entry_zone=None, kind="k",
             score=50, factors=[], atr=10 / 1.4999,
             is_golden=False)
    lines = E._annotation_lines(state(), sig, None, "XAUUSD", None)
    assert not any("1.50x ATR" in x for x in lines), lines
    ax = FakeAx()
    specs = E._mt5_fib(ax, 10, [(0.9996, 2005.0), (0.0004, 1995.0)],
                       None, E._THEMES["classic"])
    texts = [s["text"] for s in specs]
    assert not any(t.strip() in ("1.000", "0.000") for t in texts), texts
    # honest values still print
    assert "top 50%" in E.ForecastNote(rank_pct=50.0).line()


def test_factors_count_is_true_total():
    sig = NS(direction=1, entry_ref=2010.0, invalidation=2000.0,
             targets=[2030.0], entry_zone=None, kind="k",
             score=50, factors=[f"f{i}" for i in range(1000)],
             atr=5.0, is_golden=False)
    lines = E._annotation_lines(state(), sig, None, "XAUUSD", None)
    assert any("+992 more" in x for x in lines), lines[-3:]


def test_freshness_healthy_over_ancient_is_stale():
    old = {"H1": {"last_bar": "2020-01-01T00:00:00+00:00",
                  "quality": "healthy"}}
    out = E._fresh_str("H1", old)
    assert "healthy" not in out and "ok" not in out.split("data ")[-1]
    nostamp = {"H1": {"quality": "healthy"}}
    assert "healthy" not in E._fresh_str("H1", nostamp)
    recent = {"H1": {"last_bar": pd.Timestamp.now(
        tz="UTC").isoformat(), "quality": "healthy"}}
    assert "data healthy" in E._fresh_str("H1", recent)


def test_provenance_stamp_claim_vocab_whitelisted():
    clocks = NS(management_tf="TAKE", context_tf="LIVE",
                entry_tf="M15", formation_tf="SIGNAL",
                source="TAKE LIVE", context_hold=False)
    ctx = NS(studies=[NS(kind="TAKE", pane="price",
                         clock_tf="LIVE", label="x")])
    prov = E._chart_provenance(clocks, ctx, None, style="roles")
    stamps = E._provenance_stamps(prov)
    joined = " ".join(stamps.values())
    for word in ("TAKE", "LIVE", "SIGNAL"):
        assert word not in joined, joined
    assert "M15" in joined


def test_role_scaffold_theme_is_a_copy():
    fig, _ax, _axv, theme = E._role_scaffold("t", "h")
    try:
        theme["bg"] = "#ff0000"
        theme["text"] = "#ff0000"
    finally:
        E._mpl().close(fig)
    assert E._THEMES["classic"]["bg"] != "#ff0000"
    fig, _ax, _axv, theme2 = E._role_scaffold("t", "h")
    try:
        assert theme2["bg"] != "#ff0000"
    finally:
        E._mpl().close(fig)


def test_edge_label_invisible_colour_and_tiny_size():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    ax.set_ylim(1990, 2030)
    fig.canvas.draw()
    E._mt5_edge_labels(ax, 10, [
        {"value": 2010.0, "text": " ENTRY 2010 ",
         "color": "#ff000000", "size": 1}])
    texts = [t for t in ax.texts if "ENTRY" in t.get_text()]
    plt.close(fig)
    assert texts
    assert texts[0].get_color() != "#ff000000"
    assert texts[0].get_fontsize() >= 7


def test_zone_swing_ts_future_not_provenance():
    zones = [NS(level=2005.0, side="support", tf="H1",
                tier="MAJOR",
                swing_ts=pd.Timestamp("2099-01-01", tz="UTC"))]
    out = E.zones_to_study_dicts(zones, 2010.0, None)
    assert out and "2099" not in out[0]["swing_ts"]


# ------------------------------------------------------------------ _mpl
def test_patch_transparent_hex_and_invisible_edge_refused():
    for kw in ({"facecolor": "#ff000000"},
               {"facecolor": "#f000"},
               {"facecolor": "none", "edgecolor": "#00000000"},
               {"facecolor": "none", "edgecolor": "red",
                "linewidth": 0},
               {"facecolor": "none", "edgecolor": "red",
                "linestyle": "none"},
               {"alpha": 1e-9},
               {"boxstyle": "round,pad=999999"},
               {"boxstyle": "round,pad=1.2.3"},
               {"dashes": (0, 0)}):
        with pytest.raises(ValueError):
            if "boxstyle" in kw:
                _mpl.fancy_box((0, 0), 1, 1, **kw)
            else:
                _mpl.rect((0, 0), 1, 1, **kw)
    # honest patches still construct
    _mpl.rect((0, 0), 1, 1, facecolor="#26a69a", alpha=0.5)
    _mpl.rect((0, 0), 1, 1, facecolor="none", edgecolor="red",
              linewidth=1.0)


def test_patch_fake_numpy_scalar_refused():
    class FakeNP:
        __module__ = "numpy"

        def __float__(self):
            return 5.0

    FakeNP.__name__ = "float64"
    with pytest.raises(ValueError):
        _mpl._finite_dim(FakeNP())
    assert _mpl._finite_dim(np.float64(5.0)) == 5.0


# ------------------------------------------------------------------ tiles
def test_tile_fill_never_touches_tick_before_reached():
    ax = FakeAx()
    tiles.drawdown_bar(ax, x0=0.0, x1=1.0, y=0.5, h=0.05,
                       drawdown=0.1499, limit=0.15, halted=False)
    widths = [p.get_width() for p in ax.patches]
    assert max(widths) == pytest.approx(1.0)  # track
    fill = [w for w in widths if w < 1.0]
    assert fill and fill[0] < 0.999
    ax = FakeAx()
    tiles.target_bar(ax, x0=0.0, x1=1.0, y=0.5, h=0.05, pct=99.99)
    widths = [p.get_width() for p in ax.patches]
    fill = [w for w in widths if w < 1.0]
    assert fill and fill[0] < 0.999
    # reached values may fill the track
    ax = FakeAx()
    tiles.target_bar(ax, x0=0.0, x1=1.0, y=0.5, h=0.05, pct=100.0)
    assert any(p.get_width() == pytest.approx(1.0)
               for p in ax.patches[1:])


# -------------------------------------------------------------- screenshot
def _chunk(t, data, crc_ok=True):
    crc = zlib.crc32(t + data) & 0xFFFFFFFF
    if not crc_ok:
        crc ^= 0xFF
    return struct.pack(">I", len(data)) + t + data \
        + struct.pack(">I", crc)


def _png(*extra):
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2,
                                       0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    return SC.PNG_SIGNATURE + ihdr + b"".join(extra) + idat \
        + _chunk(b"IEND", b"")


def test_stamp_drops_hidden_secret_and_forged_chunks():
    variants = [
        _chunk(b"tEXt", b"note\x00token=" + SECRET.encode()),
        _chunk(b"tEXt", b"Chart-Record\x00forged", crc_ok=False),
        _chunk(b"tEXt", b"api_key\x00" + SECRET.encode(),
               crc_ok=False),
        _chunk(b"tEXt", b"Chart-Record\x00" + b"x" * 70000),
        _chunk(b"iTXt", b"note\x00\x00\x00\x00\x00token="
               + SECRET.encode()),
        _chunk(b"zTXt", b"note\x00\x00" + zlib.compress(
            b"token=" + SECRET.encode())),
        _chunk(b"prVt", b"token=" + SECRET.encode()),
        _chunk(b"IHDR", struct.pack(">IIBBBBB", 999, 999, 8, 2,
                                     0, 0, 0)),
    ]
    for extra in variants:
        stamped = SC.stamp_png_text(_png(extra),
                                    {"Chart-Record": "real"})
        assert SECRET.encode() not in stamped
        assert b"forged" not in stamped
        assert b"x" * 70000 not in stamped
        assert stamped.count(b"IHDR") == 1
        assert SC.read_png_text(stamped)["Chart-Record"] == "real"
    # read-back never returns a secret value under an innocent key
    png = _png(_chunk(b"tEXt", b"note\x00token=" + SECRET.encode()))
    assert SECRET not in str(SC.read_png_text(png))


def test_stamp_field_cap_keeps_provenance():
    fields = {f"k{i}": f"v{i}" for i in range(40)}
    fields["Chart-Record"] = "real"
    fields["Renderer"] = "matplotlib-fallback"
    text = SC.read_png_text(SC.stamp_png_text(_png(), fields))
    assert text.get("Chart-Record") == "real"
    assert text.get("Renderer") == "matplotlib-fallback"


# --------------------------------------------------------------- structure
def test_epsilon_break_and_sweep_absent():
    idx = pd.date_range("2026-01-05", periods=10, freq="1h",
                        tz="UTC")
    f = pd.DataFrame(
        {"open": 2000.0, "high": 2002.0, "low": 1998.0,
         "close": 2001.0}, index=idx)
    f.iloc[2, 1] = 2010.0  # the swing high
    swing = [S.SwingPoint(2, f.index[2], float(f.high.iloc[2]),
                          "high")]
    g = f.copy()
    g.iloc[5, 3] = float(f.high.iloc[2]) + 1e-9
    g.iloc[5, 1] = g.iloc[5, 3] + 1
    assert S.detect_breaks(g, swing) == []
    g = f.copy()
    g.iloc[5, 1] = float(f.high.iloc[2]) + 1e-9
    g.iloc[5, 3] = float(f.high.iloc[2]) - 1
    assert S.detect_liquidity(g, swing) == []
    # a real break still records
    g = f.copy()
    g.iloc[5, 3] = float(f.high.iloc[2]) + 5
    g.iloc[5, 1] = g.iloc[5, 3] + 1
    assert S.detect_breaks(g, swing)


def test_volatility_window_one_no_fabricated_normal():
    out = S.volatility_regime(frame(60), period=14, window=1)
    assert out["regime"] == "unknown"
    out = S.volatility_regime(frame(60), period=1, window=50)
    assert out["regime"] == "unknown"
    assert S.volatility_regime(frame(60))["regime"] in (
        "normal", "expansion", "contraction")


def test_mtf_range_position_not_clamped_to_boundary():
    # prior session range far below the last close: position is
    # beyond the range, not dressed as exactly at its top
    idx = pd.date_range("2026-01-05", periods=144, freq="1h",
                        tz="UTC")
    c = np.concatenate([np.linspace(2000, 2010, 120),
                        np.linspace(2100, 2110, 24)])
    f = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                      "close": c + 1}, index=idx)
    out = S.mtf_state(f, tf="H1")
    assert out["available"]
    assert out["range_position"] is None \
        or out["range_position"] > 1.0


# ----------------------------------------------------------------- studies
def test_asof_complex_conflicting_stale_absent():
    idx = pd.date_range("2026-01-05", periods=3, freq="1h",
                        tz="UTC")
    out = ST.asof_align(idx, np.array([2000 + 5j, 2001 + 9j,
                                       2002 + 1j]), idx)
    assert np.isnan(out).all()
    dup_idx = pd.DatetimeIndex([idx[0], idx[0], idx[1]])
    out = ST.asof_align(dup_idx, np.array([2000.0, 9999.0, 2001.0]),
                        idx)
    assert np.isnan(out[0])  # conflicting duplicate: absent
    assert out[1] == 2001.0
    panel = pd.date_range("2026-03-01", periods=2, freq="1h",
                          tz="UTC")
    out = ST.asof_align(idx, np.array([2000.0, 2001.0, 2002.0]),
                        panel)
    assert np.isnan(out).all()  # weeks-stale carry is not current
    # honest alignment still works
    out = ST.asof_align(idx, np.array([2000.0, 2001.0, 2002.0]),
                        idx)
    assert list(out) == [2000.0, 2001.0, 2002.0]


def test_all_nan_study_is_absent_not_present():
    assert ST.study_series(frame(5), "bollinger") is None
    assert ST.study_series(frame(30), "bollinger") is not None


def test_trend_geometry_far_scale_levels_absent():
    out = ST.study_series(
        frame(30), "trend_geometry",
        {"levels": {"origin": 1.08, "extreme": 9999999.0}})
    assert out is None
    out = ST.study_series(
        frame(30), "trend_geometry",
        {"levels": {"origin": 1995.0, "extreme": 2035.0}})
    assert out is not None and len(out) == 2


def test_volume_profile_degenerate_or_far_absent(monkeypatch):
    import goldenswing.live.developing_value as dv
    monkeypatch.setattr(
        dv, "current_developing",
        lambda f: {"poc": 2010.0, "vah": 2010.0, "val": 2010.0})
    assert ST.study_levels(frame(30), "volume_profile") is None
    monkeypatch.setattr(
        dv, "current_developing",
        lambda f: {"poc": 1.08, "vah": 1.09, "val": 1.07})
    assert ST.study_levels(frame(30), "volume_profile") is None
    monkeypatch.setattr(
        dv, "current_developing",
        lambda f: {"poc": 2010.0, "vah": 2020.0, "val": 2000.0})
    assert ST.study_levels(frame(30), "volume_profile") is not None


# ---------------------------------------------------------------- artifact
def test_source_ids_future_secret_claim_refused():
    assert A.bar_obs_id("H1", "2099-01-01T00:00:00+00:00") == ""
    assert A.event_obs_id("fill", 4102444800) == ""
    as_of = "2026-01-06T00:00:00+00:00"
    assert SECRET not in A.signal_obs_id(SECRET, as_of)
    assert "TAKE" not in A.signal_obs_id("TAKE-LIVE", as_of)
    assert SECRET not in A.situation_obs_id(SECRET)
    assert A.bar_obs_id("H1", as_of).startswith("bar:H1:")
    assert A.signal_obs_id("alert-1", as_of).startswith("signal:")


def test_record_truncation_never_hides_refused():
    refused = [{"kind": "k", "role": "r", "price": 1.0,
                "reason": "x"}] * 2001
    rec = A.build_artifact_record(
        chart_id="c", instrument="TAKE LIVE", playbook="p",
        tf="LIVE", as_of="now", objects=[], refused=refused,
        provenance={}, renderer="TAKE", panels=[])
    assert len(rec["refused"]) > 2000 or any(
        "truncat" in r["reason"] or "overflow" in r["reason"]
        for r in rec["refused"])
    assert rec["tf"] != "LIVE"
    assert "TAKE" not in rec["instrument"]
    assert rec["as_of"] != "now"


def test_record_sha_covers_beyond_bounded_caps():
    base = {"chart_id": "c", "provenance": {"note": "x" * 600}}
    other = {"chart_id": "c",
             "provenance": {"note": "x" * 600 + "DIFFERENT"}}
    assert A.record_sha(base) != A.record_sha(other)


def test_collect_clocks_tf_whitelisted():
    clocks = NS(management_tf="TAKE", context_tf="LIVE",
                entry_tf="SIGNAL", formation_tf="H1")
    lc = NS(direction=1, entry_ref=2010.0, structural_stop=2000.0,
            targets=[2030.0], entry_zone=None, fill_price=None,
            fill_ts=None, initial_broker_stop=None,
            current_broker_stop=None, partials=[],
            stop_events=[], exit_price=None, exit_ts=None,
            state="planned")
    objects, _refused = A.collect_chart_objects(
        lifecycle=lc, frames={"H1": frame()},
        alert_id="a", as_of="2026-01-06T00:00:00+00:00",
        clocks=clocks)
    for o in objects:
        assert o.tf in A._TIMEFRAMES, o


# --------------------------------------------------------------- composed
def test_composed_hostile_no_take_live_secret(monkeypatch):
    seen = []
    orig = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)), orig(x, cap))[1])
    sig = NS(direction=1, entry_ref=2010.0, invalidation=2000.0,
             targets=[2030.0], entry_zone=None,
             kind=f"password is {SECRET}", score=99.9,
             factors=[f"t o k e n = {SECRET}"],
             atr=4.0, is_golden=False)
    png = E._render_mpl(frame(), state(trend="TAKE"), sig,
                        instrument="T4KEUSD", timeframe="L1VE")
    joined = "\n".join(seen)
    assert SECRET not in joined
    assert "T4KE" not in joined
    stamped = SC.stamp_png_text(
        png, {"Chart-Record": "real", "csrf": SECRET,
              "Note": f"https://user:{SECRET}@example.com"})
    assert SECRET.encode() not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "real"
    # honest chart still renders
    honest = E._render_mpl(frame(), state(), None)
    assert honest[:8] == b"\x89PNG\r\n\x1a\n"
