"""Reader surfaces: one verdict-first plain-words model, every surface."""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.live.chart_read import READER_TFS
from goldenswing.live.reader_surface import (
    measure_reader_on_frames,
    reader_surface_model,
    render_reader_text,
)


def _frame(n=160, start=4200.0, step=0.6, seed=3):
    rng = np.random.default_rng(seed)
    close = start + np.cumsum(step + rng.normal(0, 1.2, n))
    idx = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame({
        "open": close - 0.3, "high": close + 1.5,
        "low": close - 1.5, "close": close,
        "volume": rng.integers(100, 900, n).astype(float)}, index=idx)


def _frames():
    return {tf: _frame(seed=i + 1) for i, tf in enumerate(READER_TFS)}


def test_absent_reader_is_named_never_invented():
    model = reader_surface_model(None, direction=1)
    assert model["available"] is False
    assert "no measurement" in model["verdict_line"]
    assert render_reader_text(model).startswith("reader: ")


def test_model_verdict_first_plain_words_no_jargon():
    data = measure_reader_on_frames(
        _frames(), direction=1, level=4260.0, stop=4245.0)
    model = reader_surface_model(data, direction=1, as_of="2026-12-11")
    assert model["available"] is True
    assert model["verdict_line"].startswith(
        ("Timeframes back the long", "Timeframes fight the long",
         "Timeframes are split on the long"))
    assert [r["tf"] for r in model["rows"]] == list(READER_TFS)
    text = render_reader_text(model)
    assert text.startswith("reader: Timeframes")
    for jargon in ("fib_flip:", "trendline:", "zone_intact=",
                   "majority 1"):
        assert jargon not in text
    assert "Validity:" in text and "Entry:" in text
    assert "as of 2026-12-11" in text


def test_missing_tf_is_missing_not_flat():
    frames = _frames()
    del frames["M3"]
    frames["M1"] = _frame(n=5)  # too short to read
    data = measure_reader_on_frames(frames, direction=1,
                                    level=4260.0, stop=4245.0)
    model = reader_surface_model(data, direction=1)
    by_tf = {r["tf"]: r for r in model["rows"]}
    assert by_tf["M3"]["state"] == "missing"
    assert by_tf["M3"]["bias_word"] == "no data"
    assert by_tf["M1"]["state"] == "missing"
    assert "missing" in model["verdict_line"]


def test_journal_dict_reads_render_the_same():
    data = measure_reader_on_frames(
        _frames(), direction=-1, level=4260.0, stop=4275.0)
    journal = dict(data)
    journal["chart_reads"] = {
        tf: (r.to_dict() if r is not None else None)
        for tf, r in data["chart_reads"].items()}
    live = reader_surface_model(data, direction=-1)
    from_journal = reader_surface_model(journal, direction=-1)
    assert from_journal["verdict_line"] == live["verdict_line"]
    assert [r["bias_word"] for r in from_journal["rows"]] == \
        [r["bias_word"] for r in live["rows"]]


def test_no_candidate_reads_against_majority_and_says_so():
    data = measure_reader_on_frames(_frames(), direction=0)
    model = reader_surface_model(data, direction=0)
    assert ("no candidate" in model["verdict_line"]
            or "no direction" in model["verdict_line"])


def test_signal_web_carries_reader_section_and_absence():
    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    frames = {"H1": _frame(), "M15": _frame(seed=9),
              "M30": _frame(seed=10), "H4": _frame(seed=11)}
    data = measure_reader_on_frames(_frames(), direction=1,
                                    level=4260.0, stop=4245.0)
    # Reader stamp inside the export window (frames end
    # 2026-12-07): web7b drops a reader dated after the export
    # as lookahead, so 2026-12-11 here was incoherent.
    reader = reader_surface_model(data, direction=1,
                                  as_of="2026-12-07")
    model = build_signal_web_model(frames=frames, candidates=[],
                                   reader=reader)
    page = build_signal_web_page(model)
    assert "What the reader sees" in page
    assert reader["verdict_line"] in page
    assert 'class="pillstate' in page
    bare = build_signal_web_page(
        build_signal_web_model(frames=frames, candidates=[]))
    assert "Reader: no measurement on this page." in bare


def test_reader_chart_page_names_the_evidence():
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    frames = _frames()
    data = measure_reader_on_frames(frames, direction=1,
                                    level=4260.0, stop=4245.0)
    reader = reader_surface_model(data, direction=1)
    model = build_reader_chart_model(
        frames=frames, reads=data["chart_reads"], entry_clock="H1",
        entry=4260.0, stop=4245.0, direction=1,
        reader_model=reader)
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        path = build_reader_chart_page(model,
                                       path=Path(td) / "r.html")
        page = path.read_text(encoding="utf-8")
    assert reader["verdict_line"] in page
    assert 'class="reader"' in page
    assert "Validity:" in page


def test_cli_on_export_shape(tmp_path, capsys):
    from goldenswing.live.reader_surface import main
    for tf in ("H1", "M15", "H4", "D1"):
        _frame(seed=hash(tf) % 97).to_csv(
            tmp_path / f"mt5-{tf}-20251201-20261211.csv",
            index_label="time")
    assert main(["--export", str(tmp_path), "--direction", "1",
                 "--level", "4260", "--stop", "4245"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("reader: Timeframes")
    assert "M3" in out  # missing TF named in the table
    assert main(["--export", str(tmp_path / "nope")]) == 1
