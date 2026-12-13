"""Charts lane audit: one corrupt value must never blank a surface.

Every page embeds its model as JSON the browser JSON.parse()s
(role pages, signal view, study/bento, signal web) or as a JS
literal (reader). Python's json.dumps default emits bare
NaN/Infinity tokens — invalid JSON — so a single NaN bar, NaN
entry or inf target made JSON.parse throw and the whole chart
rendered blank. Duplicate/unsorted bar timestamps likewise
reached Lightweight Charts, whose setData requires ascending
unique times. Reader/signal-web embedded their model with no
<, >, & escaping, so a string could break out of the script
block. The fix is one shared seam (charts.safe_json) plus
bar cleaning at construction on every surface.
"""
from __future__ import annotations

import html as _html
import json
import math
import re

import numpy as np
import pandas as pd

EVIL = "</script><script>alert(1)</script>"


def _frame(n=80, start="2026-12-01", freq="15min", base=4200.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    close = base + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": close - 0.2, "high": close + 1.0,
         "low": close - 1.0, "close": close,
         "volume": np.full(n, 100.0)},
        index=idx)


def _frames():
    return {"H1": _frame(80, freq="h"), "M15": _frame(80),
            "M5": _frame(80, freq="5min")}


def _strict_json(page: str, block_id: str):
    m = re.search(
        rf'<script[^>]*id="{block_id}"[^>]*>(.*?)</script>',
        page, re.DOTALL)
    assert m, f"no {block_id} JSON block"
    # Python json is lenient about NaN/Infinity; forbid the
    # tokens the way a browser's JSON.parse does.
    def _reject(tok):
        raise ValueError(f"non-JSON token {tok}")
    return json.loads(m.group(1), parse_constant=_reject)


def _lc(**kw):
    from goldenswing.charts.signal_model import LifecycleStudy
    d = {"direction": 1, "entry_ref": 4240.0,
             "structural_stop": 4230.0, "targets": (4260.0,)}
    d.update(kw)
    return LifecycleStudy(**d)


def _signal_view(frames, **kw):
    from goldenswing.charts.signal_view import build_signal_view_html
    d = {"frames": frames, "entry": 4240.0, "stop": 4230.0,
             "targets": [4260.0], "direction": 1, "playbook": "probe",
             "verdict": {"entry_clock": "M15"}, "zone": None,
             "nearby_zones": [], "fib_levels": None, "fib_range": None,
             "ote_band": None, "fib_info": None, "alert_id": "p1"}
    d.update(kw)
    return build_signal_view_html(**d)


def _bad_frames():
    frames = _frames()
    frames["M15"].iloc[-5, frames["M15"].columns.get_loc("close")] = np.nan
    frames["M15"].iloc[-5, frames["M15"].columns.get_loc("high")] = np.inf
    return frames


def test_role_pages_survive_nan_bar_and_inf_target():
    from goldenswing.charts.tv_page import build_role_pages
    pages = build_role_pages(frames=_bad_frames(),
                             lifecycle=_lc(targets=(float("inf"),)),
                             playbook="probe")
    for page in pages:
        cfg = _strict_json(page, "chart-cfg")
        times = [b["time"] for b in cfg["bars"]]
        assert times == sorted(set(times))
        assert all(math.isfinite(b[k]) for b in cfg["bars"]
                   for k in ("open", "high", "low", "close"))


def test_role_pages_dedupe_and_sort_bars():
    from goldenswing.charts.tv_page import build_role_pages
    frames = _frames()
    frames["M15"] = pd.concat([frames["M15"],
                               frames["M15"].iloc[[-1]]])
    frames["M5"] = frames["M5"].iloc[::-1]
    pages = build_role_pages(frames=frames, lifecycle=_lc(),
                             playbook="probe")
    for page in pages:
        cfg = _strict_json(page, "chart-cfg")
        times = [b["time"] for b in cfg["bars"]]
        assert times == sorted(set(times)), times[-3:]


def test_signal_view_survives_nan_bar_and_nan_entry():
    page = _signal_view(_bad_frames(), entry=float("nan"))
    data = _strict_json(page, "signal-data")
    for panel in data["tfs"].values():
        ts = [b[0] for b in panel["bars"]]
        assert ts == sorted(set(ts))
        assert all(math.isfinite(v) for b in panel["bars"]
                   for v in b[1:5])


def test_signal_web_model_strict_and_no_breakout():
    import copy

    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    model = build_signal_web_model(frames=_frames(), candidates=[],
                                   symbol=EVIL)
    model = copy.deepcopy(model)
    model["summary"]["profit_factor"] = float("inf")
    model["summary"]["expectancy"] = float("nan")
    model["verdict"] = EVIL
    page = build_signal_web_page(model)
    _strict_json(page, "sw-model")
    assert EVIL not in page


def test_reader_page_no_breakout_and_strict_model(tmp_path):
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    model = build_reader_chart_model(
        frames=_bad_frames(), reads={}, entry_clock="M15",
        entry=float("nan"), playbook=EVIL)
    times = [b["time"] for b in model["bars"]]
    assert times == sorted(set(times))
    assert all(math.isfinite(b["close"]) for b in model["bars"])
    assert all(math.isfinite(p["value"]) for p in model["rsi"])
    path = build_reader_chart_page(model, path=tmp_path / "r.html")
    page = path.read_text(encoding="utf-8")
    assert EVIL not in page
    m = re.search(r"window\.__READER_MODEL = (.*?);\n"
                  r"buildReaderChart", page, re.DOTALL)
    assert m
    json.loads(m.group(1),
               parse_constant=lambda t: (_ for _ in ()).throw(
                   ValueError(t)))


def test_desk_web_payload_strict_json():
    from goldenswing.charts.desk_web import render_desk_web
    page = render_desk_web(
        {"evaluated": 10, "proposed": 2, "taken": 1, "missed": 3,
         "justified": 2, "expectancy": float("nan"),
         "by_playbook": {"x": {"expectancy": float("inf"),
                               "n": 1}}})
    m = re.search(r'id="stats">(.*?)</span>', page, re.DOTALL)
    payload = json.loads(
        _html.unescape(m.group(1)),
        parse_constant=lambda t: (_ for _ in ()).throw(
            ValueError(t)))
    assert payload["expectancy"] is None


def test_terminal_rows_clean_and_strict():
    from goldenswing.charts.safe_json import dumps_strict
    from goldenswing.charts.terminal_server import bars_to_rows
    frame = _bad_frames()["M15"]
    frame = pd.concat([frame, frame.iloc[[-1]]])
    rows = bars_to_rows(frame)
    ts = [r[0] for r in rows]
    assert ts == sorted(set(ts))
    assert all(math.isfinite(v) for r in rows for v in r[1:5])
    json.loads(dumps_strict({"x": float("nan"), "y": [float("inf")]}),
               parse_constant=lambda t: (_ for _ in ()).throw(
                   ValueError(t)))


def test_safe_json_sanitizes_nested_and_numpy():
    from goldenswing.charts.safe_json import dumps_for_html
    out = dumps_for_html({"a": [float("nan"), np.float64("inf"),
                                np.int64(3)], "b": EVIL})
    assert EVIL not in out
    data = json.loads(out,
                      parse_constant=lambda t: (_ for _ in ()).throw(
                          ValueError(t)))
    assert data == {"a": [None, None, 3], "b": EVIL}
