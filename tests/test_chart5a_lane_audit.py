"""Chart round5 slice A: degenerate fail-closed audit.

engine / structure / artifact / screenshot / _mpl: forged and
lying subclasses, respelled labels, duplicate/respelled bars and
levels, lookahead markers, wrong-side geometry, fabricated
R/labels, bidi/mathtext injection, symlink/hardlink/FIFO
write-through (scratch only), artifact PASS forgery, cyclic /
huge structures, caller aliasing.
"""
import json
import os
import struct
import threading
import zlib
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S

NAN, INF = float("nan"), float("inf")
AS_OF = "2026-01-06T00:00:00+00:00"
SIG_ID = f"signal:a:{AS_OF}"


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


# ------------------------------------------------------- lying scalars
class EvilFloat:
    def __float__(self):
        return 2000.0


class EvilEq:
    def __int__(self):
        return 1

    def __eq__(self, other):
        return True

    def __hash__(self):
        return 1


class FloatSub(float):
    def __float__(self):
        return 2000.0


class EvilStr(str):
    def __iter__(self):
        return iter("INJECTED")

    def __getitem__(self, key):
        return "INJECTED"


def test_lying_subclasses_never_mint_prices_or_directions():
    for mod in (E, A, S):
        assert mod._fin(EvilFloat()) is None
        assert mod._fin(FloatSub(NAN)) is None
        assert mod._fin(Decimal("2000.5")) == 2000.5
        assert mod._fin(np.float64(2000.5)) == 2000.5
        assert mod._fin(np.int64(2000)) == 2000.0
        assert mod._fin(10 ** 400) is None
    assert E._direction(EvilEq()) == 0
    assert A._direction(EvilEq()) == 0
    assert E._window(EvilEq(), 120) == 120
    assert S._count(EvilEq(), 2) == 2
    assert E._direction(Decimal(1)) == 1
    assert E._direction(1.0) == 1
    for mod in (E, A, S):
        assert mod._text(EvilStr("clean"), 64) == ""


def test_text_strips_bidi_zero_width_and_respellings():
    for mod in (E, A, S):
        out = mod._text("ENTRY\u202e9999\u200b x\u2028STOP\ufeff", 256)
        for ch in ("\u202e", "\u200b", "\u2028", "\ufeff"):
            assert ch not in out
        # fullwidth respelling canonicalizes, never a second label
        assert mod._text("Ｈ１ ＭＡＪＯＲ", 64) == "H1 MAJOR"
    z = NS(level=2000, tier="ＭＡＪＯＲ", side="ｓｕｐｐｏｒｔ",
           tf="Ｈ１", swing_ts="2026-01-05T00:00:00+00:00")
    out = E.zones_to_study_dicts([z], 2000, None)
    assert out[0]["side"] == "support"
    assert out[0]["tier"] == "MAJOR" and out[0]["tf"] == "H1"


def test_mpl_patch_negative_and_junk_kwargs_refused():
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), -5, 1)
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), 1, -5)
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), EvilFloat(), 1)
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), 1, 1, alpha=NAN)
    with pytest.raises((ValueError, TypeError)):
        _mpl.rect((0, 0), 1, 1, linewidth=INF)
    assert _mpl.rect((0, 0), 1, 2).get_width() == 1


# ------------------------------------------------------------ engine
def test_swing_labels_dedupe_and_cap():
    pts = [NS(index=5, price=9999.0), NS(index=5, price=1.0),
           NS(index=3, price=2000.0)]
    out = E._swing_labels(pts, "high")
    assert [p[0] for p in out] == [3, 5]
    many = [NS(index=i, price=2000.0 + i) for i in range(5000)]
    assert len(E._swing_labels(many, "high")) <= 2000


def test_classic_render_fabricated_overlays_absent():
    clean = E._render_mpl(frame(), state(), None)
    st = state()
    st.recent_swing_highs = [NS(index=10, price=2099.0)]  # never printed
    st.pools_above = [NS(price=1500.0, strength=3)]       # below close
    st.pools_below = [NS(price=2500.0, strength=3)]       # above close
    st.active_fvgs = [NS(top=2030.0, bottom=2030.0, created_at=5,
                         direction=1, midpoint=2030.0)]  # zero-height
    st.active_obs = [NS(top=2035.0, bottom=2030.0, created_at=5,
                        direction=1, midpoint=9999.0)]   # mid outside
    assert E._render_mpl(frame(), st, None) == clean


def test_future_timestamp_never_clamps_to_last_bar():
    f = frame()
    future = f.index[-1].timestamp() + 365 * 86400
    assert E._ts_to_pos(f.index, future) is None
    assert A._containing_bar_ts(f, future) is None
    inside = f.index[-1].timestamp() + 1800  # within the last H1 bar
    assert E._ts_to_pos(f.index, inside) == len(f) - 1


def test_annotation_lying_timestamp_and_forecast():
    evil_ts = NS(strftime=lambda fmt: "2999-01-01\nSTOP 1 $\\alpha$")
    lines = E._annotation_lines(
        NS(timestamp=evil_ts, trend="up", vol_regime="n",
           session="s"), None, None, "XAUUSD", None)
    assert "2999" not in "\n".join(lines)
    sig = NS(direction=1, entry_ref=2010, invalidation=2000,
             targets=[2030], entry_zone=(2010, 2010), kind="k",
             score=80, factors=[], atr=5, is_golden=False)
    lines = E._annotation_lines(
        NS(timestamp="2026-01-06"), sig,
        NS(line=lambda: "x\u202e" * 100000), "XAUUSD", None)
    assert all(len(x) <= 600 for x in lines)
    assert "\u202e" not in "\n".join(lines)
    assert "zone 2,010.0–2,010.0" not in "\n".join(lines)


def test_render_to_file_hardlink_fifo_scratch_only(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL")
    link = tmp_path / "link.png"
    os.link(victim, link)
    orig = E.render
    E.render = lambda *a, **k: b"PNGDATA"
    try:
        with pytest.raises((ValueError, OSError)):
            E.render_to_file(link, None, None)
        assert victim.read_text() == "ORIGINAL"
        fifo = tmp_path / "fifo.png"
        os.mkfifo(fifo)
        done = []
        t = threading.Thread(
            target=lambda: done.append(
                _try_render_to_file(fifo)), daemon=True)
        t.start()
        t.join(5)
        assert not t.is_alive(), "FIFO write blocked the chart path"
        assert done and isinstance(done[0], Exception)
        out = tmp_path / "ok.png"
        out.write_bytes(b"OLD")
        assert E.render_to_file(out, None, None) == str(out)
        assert out.read_bytes() == b"PNGDATA"
    finally:
        E.render = orig


def _try_render_to_file(path):
    try:
        return E.render_to_file(path, None, None)
    except Exception as exc:  # noqa: BLE001 - test probe
        return exc


def test_role_trade_junk_lifecycle_renders_not_crashes():
    f = frame()
    junk = lc(initial_broker_stop=INF,
              stop_events=[NS(ts=f.index[-1].timestamp(),
                              level="junk", reason="x"),
                           NS(ts=f.index[-1].timestamp(),
                              level=INF, reason="y")],
              partials=[NS(ts=f.index[-1].timestamp(),
                           price="junk", volume="junk")],
              exit_price="junk",
              exit_ts=f.index[-1].timestamp())
    png = E._render_role_trade(f, junk, instrument="X",
                               tf_label="H1", playbook="p",
                               score_line="s")
    assert png[:4] == b"\x89PNG"
    junk2 = lc(stop_events=(NS(ts=0, level=1, reason="x")
                            for _ in range(3)),
               partials={"a": 1})
    png = E._render_role_trade(f, junk2, instrument="X",
                               tf_label="H1", playbook="p",
                               score_line="s")
    assert png[:4] == b"\x89PNG"


def test_role_context_fabricated_structure_absent():
    f = frame()
    clean_ctx = NS(bias_d1=0, bias_h4=0, trigger="", studies=(),
                   zones=[], pools=[], htf_levels=[], swings=[],
                   structure_event=None)
    clean = E._render_role_context(
        f, clean_ctx, lc(), instrument="X", playbook="p",
        score_line="s")
    fab_ctx = NS(
        bias_d1=0, bias_h4=0, trigger="", studies=(), zones=[],
        pools=[(1500.0, "above", 3)], htf_levels=[],
        swings=[(10, 2099.0, "HH")],
        structure_event={"bar": 10, "level": 2099.0,
                         "kind": "bos", "direction": 1})
    ws = {"session_levels": [
              {"high": 2099.0, "low": 1500.0,
               "label_high": "Friday H", "label_low": "Friday L"}],
          "session_range": {"prior": {
              "top": 2099.0, "bottom": 1500.0, "start_bar": 0,
              "end_bar": 5, "label": "x"}},
          "expected_path": {
              "target_price": 2099.0, "target_label": "Friday L",
              "points": [{"bar": 0, "price": 1500.0},
                         {"bar": None, "price": 2099.0}]}}
    assert E._render_role_context(
        f, fab_ctx, lc(), instrument="X", playbook="p",
        score_line="s", workspace=ws) == clean


# ---------------------------------------------------------- structure
def test_structure_no_adjacency_across_dropped_corrupt_bar():
    idx = pd.date_range("2026-01-05", periods=4, freq="1D", tz="UTC")
    f = pd.DataFrame(
        {"open": [100, 100, 100, 120], "high": [101, 101, 101, 121],
         "low": [99, 99, 99, 119], "close": [100, 100, 100, 120]},
        index=idx)
    f.loc[idx[2], ["open", "high", "low", "close"]] = NAN
    # the gap spans a bar that never traded: not a 3-bar FVG
    assert S.detect_fvgs(f) == []


def test_structure_lying_timestamp_never_injects():
    class EvilTS(pd.Timestamp):
        def isoformat(self, *a, **k):
            return "</script>\n9999"

    out = S.label_swings([S.SwingPoint(
        1, EvilTS("2026-01-05", tz="UTC"), 2000.0, "high")])
    assert out and "</script>" not in out[0]["ts"]
    assert "\n" not in out[0]["ts"]
    assert "</script>" not in E._swing_ts_text(
        EvilTS("2026-01-05", tz="UTC"))


def test_expected_path_no_duplicate_points():
    f = frame(60, freq="1D")
    levels = S.session_levels(f, count=2)
    path = S.expected_path(f, levels)
    bars = [p["bar"] for p in path["points"] if p["bar"] is not None]
    assert len(bars) == len(set(bars))


# ----------------------------------------------------------- artifact
def _record(objects=None, panels=None, **kw):
    objs = objects if objects is not None else [
        {"kind": "trade-level", "role": "entry", "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": 2000.0,
         "label": " ENTRY 2,000.0 ", "source_obs_id": SIG_ID,
         "source_kind": "signal", "edge_label": True},
        {"kind": "trade-level", "role": "stop", "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": 1990.0,
         "label": " STOP 1,990.0 ", "source_obs_id": SIG_ID,
         "source_kind": "signal", "edge_label": True}]
    args = {"chart_id": "c", "instrument": "XAUUSD",
            "playbook": "p", "tf": "H1", "as_of": AS_OF,
            "objects": objs, "refused": [],
            "provenance": {"commit": "abc"}, "renderer": "r",
            "panels": panels if panels is not None else [
                {"role": "trade", "tf": "H1",
                 "ylim": [1900, 2100], "height_px": 500,
                 "frame_start": "", "frame_end": ""}]}
    args.update(kw)
    return A.build_artifact_record(**args)


SIGNAL = {"entry": 2000, "stop": 1990, "direction": 1, "targets": []}


def _verdict(rec, frames=None, signal=None):
    return A.review_chart(rec, frames=frames or {},
                          signal=SIGNAL if signal is None else signal)


def test_bounded_json_cyclic_branching_bounded():
    d = {}
    for i in range(6):
        d[str(i)] = d
    out = A._bounded_json(d)
    assert len(json.dumps(out)) < 20000
    rec = _record(provenance=d)
    assert len(json.dumps(rec, allow_nan=False)) < 30000
    assert rec["record_sha"] == A.record_sha(rec)


def test_review_exact_schema_no_extra_or_missing():
    assert _verdict(_record())["verdict"] == "PASS"
    for mutate in (
            lambda r: r.update(verdict="PASS", score=100),
            lambda r: r["objects"][0].update(smuggled="x"),
            lambda r: r["panels"][0].update(extra=1),
            lambda r: r.pop("chart_id"),
            lambda r: r.pop("instrument"),
            lambda r: r["objects"][0].pop("label"),
            lambda r: r["panels"][0].pop("frame_start")):
        rec = _record()
        mutate(rec)
        rec["record_sha"] = A.record_sha(rec)
        assert _verdict(rec)["verdict"] == "REJECT", mutate


def test_review_label_price_respellings():
    for lab in (" ENTRY 9999 ", " ENTRY ９，９９９．９ ",
                " ENTRY 9999.0 ", " ENTRY "):
        rec = _record()
        rec["objects"][0]["label"] = lab
        rec["record_sha"] = A.record_sha(rec)
        assert _verdict(rec)["verdict"] == "REJECT", lab
    # partial volume is not the price; the @ price is
    rec = _record()
    rec["objects"].append({
        "kind": "trade-level", "role": "partial", "panel": "trade",
        "tf": "H1", "ts": AS_OF, "price": 2005.0,
        "label": " PARTIAL 0.01 @ 2,005.0 ",
        "source_obs_id": "event:partial:1767657600.000",
        "source_kind": "event", "edge_label": True})
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec)["verdict"] == "PASS"


def test_review_canonical_target_roles_only():
    sig = {"entry": 2000, "stop": 1990, "direction": 1,
           "targets": [2010]}
    for role in ("target-01", "target-١", "target-+1"):
        rec = _record()
        rec["objects"].append(dict(
            rec["objects"][0], role=role, price=2010.0,
            label=" T1 2,010.0 "))
        rec["record_sha"] = A.record_sha(rec)
        assert _verdict(rec, signal=sig)["verdict"] == "REJECT", role


def test_review_signal_must_be_complete():
    for sig in ({"stop": 1990, "direction": 1, "targets": []},
                {"entry": 2000, "direction": 1, "targets": []},
                {"entry": 2000, "stop": 1990, "targets": []},
                {"entry": 2000, "stop": 1990, "direction": 1},
                {"entry": EvilFloat(), "stop": 1990,
                 "direction": 1, "targets": []}):
        assert _verdict(_record(), signal=sig)["verdict"] == "REJECT"


def test_review_source_kind_role_matrix_and_event_kind():
    # a pool cannot be signal-sourced; a swing cannot be
    # situation-sourced; a partial cannot ride a fill event
    rec = _record()
    rec["objects"].append({
        "kind": "pool", "role": "bsl", "panel": "trade", "tf": "H1",
        "ts": AS_OF, "price": 2050.0, "label": " BSL 2,050.0 x3",
        "source_obs_id": SIG_ID, "source_kind": "signal",
        "edge_label": True})
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec)["verdict"] == "REJECT"
    rec = _record()
    rec["objects"].append({
        "kind": "trade-level", "role": "partial", "panel": "trade",
        "tf": "H1", "ts": AS_OF, "price": 2005.0,
        "label": " PARTIAL 0.01 @ 2,005.0 ",
        "source_obs_id": "event:fill:1767657600.000",
        "source_kind": "event", "edge_label": True})
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec)["verdict"] == "REJECT"


def test_review_bar_sourced_swing_price_attested():
    f = frame()
    ts = f.index[5].isoformat()
    rec = _record()
    rec["objects"].append({
        "kind": "swing-marker", "role": "swing", "panel": "trade",
        "tf": "H1", "ts": ts, "price": 2099.0, "label": " HH ",
        "source_obs_id": f"bar:H1:{ts}", "source_kind": "bar",
        "edge_label": False})
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec, frames={"H1": f})["verdict"] == "REJECT"
    rec["objects"][-1]["price"] = float(f["high"].iloc[5])
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec, frames={"H1": f})["verdict"] == "PASS"


def test_review_entry_zone_label_and_price_honest():
    rec = _record()
    rec["objects"].append({
        "kind": "entry-zone", "role": "entry-zone", "panel": "trade",
        "tf": "H1", "ts": AS_OF, "price": 2050.0,
        "label": " ENTRY ZONE 1,000.0–9,999.0 ",
        "source_obs_id": SIG_ID, "source_kind": "signal",
        "edge_label": False})
    rec["record_sha"] = A.record_sha(rec)
    assert _verdict(rec)["verdict"] == "REJECT"


def test_collector_blueprint_wrong_side_stop_no_2r():
    bad = lc(direction=1, entry_ref=2000.0, structural_stop=2100.0,
             targets=[], fill_price=None, fill_ts=None,
             initial_broker_stop=None)
    objs, refused = A.collect_chart_objects(
        lifecycle=bad, context=None, frames={}, alert_id="a",
        as_of=AS_OF, style="blueprint", studies={})
    assert not any(o.role == "2r" for o in objs)
    assert refused  # wrong-side stop named, chart cannot PASS


def test_record_aliasing_caller_mutation():
    objs = [{"kind": "trade-level", "role": "entry",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2000.0, "label": " ENTRY 2,000.0 ",
             "source_obs_id": SIG_ID, "source_kind": "signal",
             "edge_label": True}]
    prov = {"commit": "abc", "nested": {"x": "y"}}
    panels = [{"role": "trade", "tf": "H1", "ylim": [1900, 2100],
               "height_px": 500, "frame_start": "", "frame_end": ""}]
    rec = _record(objects=objs, panels=panels, provenance=prov)
    sha = rec["record_sha"]
    objs[0]["price"] = 9999.0
    prov["nested"]["x"] = "tampered"
    panels[0]["ylim"][0] = 0
    assert rec["objects"][0]["price"] == 2000.0
    assert rec["provenance"]["nested"]["x"] == "y"
    assert rec["panels"][0]["ylim"][0] == 1900.0
    assert rec["record_sha"] == sha == A.record_sha(rec)


def test_png_pixel_diff_forged_ihdr_rejected():
    png = E._render_mpl(frame(5), state(5), None)
    assert A.png_pixel_diff(png, png)["mean_abs"] == 0.0
    bad = bytearray(png)
    bad[29] ^= 0xFF  # IHDR CRC
    with pytest.raises(ValueError):
        A.png_pixel_diff(bytes(bad), png)
    with pytest.raises(ValueError):
        A.png_pixel_diff(png[:-12], png)  # no IEND


# ---------------------------------------------------------- screenshot
def _png(w=1, h=1):
    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IEND", b""))


def test_stamp_and_read_png_forgery():
    png = _png()
    out = SC.stamp_png_text(png, {"Chart-Record": "abc",
                                  "Bad\x00Key": "v",
                                  "Evil": EvilStr("x"),
                                  "Big": 10 ** 400})
    text = SC.read_png_text(out)
    assert text.get("Chart-Record") == "abc"
    assert not any("\x00" in k or "Evil" in k or "Big" in k
                   for k in text)
    # a tEXt chunk claiming a huge length is not copied/read
    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
    forged = (png[:33] + chunk(b"tEXt", b"K\x00" + b"v" * 200000)
              + png[33:])
    assert SC.read_png_text(forged) == {}


def test_screenshot_wrong_geometry_or_truncated_rejected(
        tmp_path, monkeypatch):
    script = tmp_path / "fakebrowser.py"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import struct, sys, zlib\n"
        "out = [a.split('=',1)[1] for a in sys.argv"
        " if a.startswith('--screenshot=')][0]\n"
        "def chunk(t,d):\n"
        "    return (struct.pack('>I',len(d))+t+d+struct.pack("
        "'>I',zlib.crc32(t+d)&0xffffffff))\n"
        "ihdr = struct.pack('>IIBBBBB',10,10,8,2,0,0,0)\n"
        "png = b'\\x89PNG\\r\\n\\x1a\\n'+chunk(b'IHDR',ihdr)"
        "+chunk(b'IEND',b'')\n"
        "open(out,'wb').write(png)\n")
    script.chmod(0o755)
    monkeypatch.setattr(SC, "ensure_browser",
                        lambda: (str(script), "system"))
    # browser returned 10x10 for a 100x100 request: not the shot
    assert SC.screenshot_html("<p>x</p>", width=100,
                              height=100) is None
    assert SC.screenshot_html("<p>x</p>", width=EvilEq(),
                              height=100) is None


def test_find_browser_env_symlink_dir_refused(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    exe = real / "chrome"
    exe.write_text("x")
    linkdir = tmp_path / "linkdir"
    os.symlink(real, linkdir)
    monkeypatch.setenv("GS_CHART_BROWSER", str(linkdir / "chrome"))
    found = SC.find_browser()
    assert found is None or found[0] != str(linkdir / "chrome")


# ------------------------------------------------- composed live shape
def test_composed_live_shape_render_and_review():
    f = frame(60)
    sig = NS(direction=1, entry_ref=2050.0, invalidation=2040.0,
             targets=[2070.0, 2090.0], entry_zone=(2048.0, 2052.0),
             kind="qm", score=82, factors=["H1 BOS"],
             atr=4.0, is_golden=False)
    st = state(60)
    st.close = float(f["close"].iloc[-1])
    png = E._render_mpl(f, st, sig, style="signal")
    assert png[:4] == b"\x89PNG"
    life = lc(entry_ref=2050.0, structural_stop=2040.0,
              targets=[2070.0, 2090.0], fill_price=None,
              fill_ts=None, initial_broker_stop=None,
              entry_zone=(2048.0, 2052.0))
    objs, refused = A.collect_chart_objects(
        lifecycle=life, context=None, frames={"H1": f},
        alert_id="a", as_of=AS_OF, style="roles", studies={})
    assert not refused
    rec = _record(objects=[o.as_dict() for o in objs])
    verdict = A.review_chart(
        rec, frames={"H1": f},
        signal={"entry": 2050, "stop": 2040, "direction": 1,
                "targets": [2070, 2090]})
    assert verdict["verdict"] == "PASS", verdict
