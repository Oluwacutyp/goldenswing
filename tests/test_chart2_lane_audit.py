"""Chart2 lane audit: degenerate render inputs never crash a
surface and never fabricate a value — junk entry/stop/targets/
direction/verdict/zone/fib, junk frames/freshness/context, and
absurd magnitudes (1e308) are absent, not drawn."""
from __future__ import annotations

import json
import math
import re

import numpy as np
import pandas as pd
import pytest

NAN, INF = float("nan"), float("inf")
JUNK = [NAN, INF, -INF, True, "x", 1e308, -1e308, None, [], {}]


def _frame(n=80, freq="15min"):
    idx = pd.date_range("2026-12-01", periods=n, freq=freq, tz="UTC")
    c = 4200 + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": c - 0.2, "high": c + 1, "low": c - 1, "close": c,
         "volume": np.full(n, 100.0)}, index=idx)


def _frames():
    return {"H1": _frame(80, "h"), "M15": _frame(),
            "M5": _frame(80, "5min")}


def _strict(page, block_id):
    m = re.search(rf'<script[^>]*id="{block_id}"[^>]*>(.*?)</script>',
                  page, re.DOTALL)
    assert m, f"no {block_id} block"
    return json.loads(
        m.group(1),
        parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))


def _sv(**kw):
    from goldenswing.charts.signal_view import build_signal_view_html
    d = {"frames": _frames(), "entry": 4240.0, "stop": 4230.0,
         "targets": [4260.0], "direction": 1, "playbook": "p",
         "verdict": {"entry_clock": "M15"}, "zone": None,
         "nearby_zones": [], "fib_levels": None, "fib_range": None,
         "ote_band": None, "fib_info": None, "alert_id": "p1"}
    d.update(kw)
    return build_signal_view_html(**d)


@pytest.mark.parametrize("junk", JUNK)
def test_signal_view_junk_scalars_absent(junk):
    page = _sv(entry=junk, stop=junk, targets=junk, direction=junk,
               score=junk, decision_score=junk, broker_stop=junk,
               fill_price=junk)
    meta = _strict(page, "signal-data")["meta"]
    assert meta["direction"] in (0, 1, -1)
    for key in ("entry", "stop", "score", "broker_stop", "fill"):
        v = meta[key]
        assert v is None or (math.isfinite(v) and abs(v) < 1e15), key
    assert all(math.isfinite(t) and abs(t) < 1e15
               for t in meta["targets"])
    assert "1e+308" not in page


@pytest.mark.parametrize("junk", JUNK)
def test_signal_view_junk_containers_absent(junk):
    page = _sv(verdict=junk, zone=junk, nearby_zones=junk,
               fib_levels=junk, fib_range=junk, ote_band=junk,
               fib_info=junk, qm_pattern=junk)
    data = _strict(page, "signal-data")
    assert data["zone"] is None
    assert data["nearby"] == []
    assert data["fib"]["levels"] == []


def test_signal_view_junk_frames_value_error_not_crash():
    with pytest.raises(ValueError):
        _sv(frames=None)
    with pytest.raises(ValueError):
        _sv(frames={"M15": "x", "H1": None, "M5": 123})
    page = _sv(frames={"M15": _frame(), "H1": "junk"})
    _strict(page, "signal-data")


def _lc(**kw):
    from goldenswing.charts.signal_model import LifecycleStudy
    d = {"direction": 1, "entry_ref": 4240.0,
         "structural_stop": 4230.0, "targets": (4260.0,)}
    d.update(kw)
    return LifecycleStudy(**d)


@pytest.mark.parametrize("junk", JUNK)
def test_role_pages_junk_freshness_context(junk):
    from goldenswing.charts.tv_page import build_role_pages
    pages = build_role_pages(frames=_frames(), lifecycle=_lc(),
                             playbook="p", freshness=junk,
                             context=junk)
    assert len(pages) == 3
    for page in pages:
        _strict(page, "chart-cfg")


def test_role_pages_junk_frames_unavailable_not_crash():
    from goldenswing.charts.tv_page import build_role_pages
    for frames in (None, "junk", {"M15": "x", "H1": None}):
        pages = build_role_pages(frames=frames, lifecycle=_lc(),
                                 playbook="p")
        assert len(pages) == 3


def test_absurd_magnitude_never_drawn():
    from goldenswing.charts.tv_page import build_role_pages
    pages = build_role_pages(
        frames=_frames(),
        lifecycle=_lc(entry_ref=1e308, structural_stop=1e308,
                      targets=(1e308,)),
        playbook="p")
    for page in pages:
        assert "1e+308" not in page
        cfg = _strict(page, "chart-cfg")
        assert all(math.isfinite(b[k]) and abs(b[k]) < 1e15
                   for b in cfg["bars"]
                   for k in ("open", "high", "low", "close"))


def test_huge_bar_dropped_not_drawn():
    frames = _frames()
    frames["M15"].iloc[-1, frames["M15"].columns.get_loc("close")] = 1e308
    page = _sv(frames=frames)
    data = _strict(page, "signal-data")
    closes = [b[4] for b in data["tfs"]["M15"]["bars"]]
    assert all(abs(c) < 1e15 for c in closes)


def test_unavailable_page_junk_text():
    from goldenswing.charts.tv_page import unavailable_page
    page = unavailable_page(instrument=None, playbook=None,
                            score_line=None, role_title=None,
                            tf_label=None)
    assert "None" not in page
