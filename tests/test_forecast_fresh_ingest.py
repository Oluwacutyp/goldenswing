"""Fresh-data ingestion: readiness is earned, never assumed.

A synthetic full stack with warmup history, fresh rows, full
spread and agreeing closes is ready for remeasure (and still
not live). Stale/gapped/no-history stacks, zero fresh rows,
partial/zero spread, a forming trailing bar, cross-timeframe
disagreement and a stale audit age each block by name; corrupt
frames and naive clocks fail closed.
"""
import hashlib
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import ingest
from goldenswing.forecast.fresh_pipeline import FRESH_START

NOW = FRESH_START + pd.Timedelta(days=9)
IDENTITY = {
    "terminal_build": 4755, "server": "FixtureServer-Demo",
    "login": 12345678, "environment": "demo",
    "currency": "USD", "symbol": "XAUUSDm",
    "digits": 3, "point": 0.001}
IDENTITY_KEY = "i" * 40

HISTORY = pd.Timedelta(days=90)


def _price(close_times):
    hours = (close_times - FRESH_START).total_seconds() / 3600
    return 2000.0 + 10.0 * np.sin(hours / 24.0) + hours * 0.01


def _frame(tf, minutes, bars, start=None, spread=240.0):
    if start is None:
        start = FRESH_START - HISTORY
    idx = pd.date_range(start, periods=bars,
                        freq=pd.Timedelta(minutes=minutes))
    close = _price(idx + pd.Timedelta(minutes=minutes))
    frame = pd.DataFrame(
        {"open": close, "high": close, "low": close,
         "close": close, "volume": 1.0}, index=idx)
    if spread is not None:
        frame["spread"] = spread
    return frame


def _stack(**overrides):
    # 90d history + 200 fresh H1 hours on every timeframe.
    frames = {
        "M5": _frame("M5", 5, 28320),
        "M15": _frame("M15", 15, 9440),
        "H1": _frame("H1", 60, 2360),
        "H4": _frame("H4", 240, 590),
        "D1": _frame("D1", 1440, 99),
    }
    frames.update(overrides)
    return frames


def _verified_sources(tmp_path):
    paths = {}
    for tf in ingest.MTF_TFS:
        path = tmp_path / f"mt5-{tf}-x.csv"
        path.write_bytes(f"time,close\n2026-12-12,{tf}\n".encode())
        paths[tf] = path
    return ingest.source_manifest(paths), paths


def test_ready_stack_is_ready_but_never_live(tmp_path):
    sources, paths = _verified_sources(tmp_path)
    m = ingest.audit_frames(
        _stack(), sources, now=NOW, source_paths=paths,
        identity=IDENTITY, identity_key=IDENTITY_KEY)
    assert m["sources_verified"] is True
    assert m["identity_bound"] is True
    assert m["ready_for_remeasure"] is True, m["blockers"]
    assert m["blockers"] == []
    assert m["live_allowed"] is False
    assert m["fresh_h1_rows"] == 200
    assert m["potential_complete_blocks"] == 1
    assert m["train_rows_before_first_block"] >= 300
    assert m["cross_timeframe_closes"]["total_mismatches"] == 0
    assert len(m["manifest_hash"]) == 64


def test_stale_non_h1_timeframes_block():
    old = FRESH_START - pd.Timedelta(days=100)
    frames = _stack(
        M5=_frame("M5", 5, 2400, start=old),
        M15=_frame("M15", 15, 800, start=old),
        H4=_frame("H4", 240, 200, start=old),
        D1=_frame("D1", 1440, 90, start=old))
    m = ingest.audit_frames(frames, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert m["potential_complete_blocks"] == 0
    for tf in ("M5", "M15", "H4", "D1"):
        assert f"no_fresh_rows:{tf}" in m["blockers"]
        assert f"stale_timeframe:{tf}" in m["blockers"]


def test_holed_fresh_h1_blocks():
    h1 = _stack()["H1"]
    hole = (h1.index >= FRESH_START + pd.Timedelta(hours=50)) & (
        h1.index < FRESH_START + pd.Timedelta(hours=50 + 720))
    # Extend the tail so 200 fresh rows remain after the hole.
    tail = _frame("H1", 60, 720,
                  start=FRESH_START + pd.Timedelta(hours=200))
    holed = pd.concat([h1[~hole], tail])
    m = ingest.audit_frames(
        _stack(H1=holed),
        now=FRESH_START + pd.Timedelta(days=39))
    assert m["ready_for_remeasure"] is False
    assert "fresh_gap:H1" in m["blockers"]


def test_no_warmup_history_blocks():
    frames = {
        "M5": _frame("M5", 5, 2400, start=FRESH_START),
        "M15": _frame("M15", 15, 800, start=FRESH_START),
        "H1": _frame("H1", 60, 200, start=FRESH_START),
        "H4": _frame("H4", 240, 50, start=FRESH_START),
        "D1": _frame("D1", 1440, 8, start=FRESH_START),
    }
    m = ingest.audit_frames(frames, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert m["potential_complete_blocks"] == 0
    assert any(b.startswith("insufficient_warmup_history:")
               for b in m["blockers"])


def test_stale_stack_age_blocks():
    m = ingest.audit_frames(
        _stack(), now=NOW + pd.Timedelta(days=365))
    assert m["ready_for_remeasure"] is False
    assert any(b.startswith("stale_stack_age:")
               for b in m["blockers"])


def test_zero_fresh_rows_blocks_by_name():
    old = FRESH_START - pd.Timedelta(days=30)
    frames = {tf: _frame(tf, ingest.TF_MINUTES[tf], 200, start=old)
              for tf in ("M5", "M15", "H1", "H4", "D1")}
    m = ingest.audit_frames(frames, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert "zero_fresh_h1_rows" in m["blockers"]
    assert m["potential_complete_blocks"] == 0


def test_partial_spread_and_missing_tf_block():
    h1 = _stack()["H1"].copy()
    h1.loc[h1.index[:10], "spread"] = np.nan
    frames = _stack(H1=h1)
    del frames["D1"]
    m = ingest.audit_frames(frames, now=NOW)
    assert "spread_partial:H1" in m["blockers"]
    assert "missing_timeframes:D1" in m["blockers"]


def test_zero_spread_blocks_and_extra_tf_ignored():
    frames = _stack()
    for frame in frames.values():
        frame["spread"] = 0.0
    frames["M30"] = _frame("M30", 30, 100, spread=None)
    m = ingest.audit_frames(frames, now=NOW)
    assert "spread_zero:H1" in m["blockers"]
    assert "spread_absent:M30" not in m["blockers"]
    assert m["ignored_timeframes"] == ["M30"]


def test_forming_trailing_bar_blocks():
    m = ingest.audit_frames(
        _stack(), now=FRESH_START + pd.Timedelta(hours=199,
                                                 minutes=30))
    assert "trailing_bar_forming:H1" in m["blockers"]
    assert m["ready_for_remeasure"] is False


def test_cross_mismatch_blocks_and_hash_binds_magnitude():
    def shifted(amount):
        h1 = _stack()["H1"].copy()
        row = h1.index[2200]
        h1.loc[row, ["open", "high", "low", "close"]] += amount
        return ingest.audit_frames(_stack(H1=h1), now=NOW)
    small, large = shifted(5.0), shifted(500.0)
    assert "cross_timeframe_close_mismatch" in small["blockers"]
    assert small["cross_timeframe_closes"]["total_mismatches"] > 0
    assert small["manifest_hash"] != large["manifest_hash"]


def test_corrupt_frame_and_naive_clock_fail_closed():
    h1 = _stack()["H1"].copy()
    h1.loc[h1.index[100], "close"] = np.nan
    with pytest.raises(ValueError):
        ingest.audit_frames(_stack(H1=h1), now=NOW)
    with pytest.raises(ValueError):
        ingest.audit_frames(
            _stack(), now=pd.Timestamp("2026-12-21"))
    naive = _stack()
    naive["H1"] = naive["H1"].tz_localize(None)
    with pytest.raises(ValueError):
        ingest.audit_frames(naive, now=NOW)


def test_source_manifest_hashes_bytes_no_absolute_path(tmp_path):
    path = tmp_path / "mt5-H1-x.csv"
    path.write_bytes(b"time,close\n2026-12-12,2000\n")
    [entry] = ingest.source_manifest({"H1": path})
    assert entry["sha256"] == hashlib.sha256(
        path.read_bytes()).hexdigest()
    assert entry["bytes"] == len(path.read_bytes())
    assert entry["path"] == "mt5-H1-x.csv"
    link = tmp_path / "link.csv"
    link.symlink_to(path)
    with pytest.raises(OSError):
        ingest.source_manifest({"H1": link})
    with pytest.raises(ValueError):
        ingest.audit_frames(_stack(), [{
            "timeframe": "H1", "path": "/etc/passwd",
            "sha256": "0" * 64, "bytes": 1}], now=NOW)


def _script_module(name):
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        name, root / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_loader_hash_binds_parsed_bytes(tmp_path):
    export = tmp_path / "export"
    export.mkdir()
    originals = {}
    for tf, minutes in ingest.TF_MINUTES.items():
        idx = pd.date_range(
            "2026-12-01", periods=12, tz="UTC",
            freq=pd.Timedelta(minutes=minutes))
        frame = pd.DataFrame({
            "time": idx.strftime("%Y-%m-%d %H:%M:%S+00:00"),
            "open": 2000.0, "high": 2001.0, "low": 1999.0,
            "close": 2000.5, "volume": 1.0, "spread": 0.3})
        path = export / f"mt5-{tf}-x.csv"
        frame.to_csv(path, index=False)
        originals[tf] = path.read_bytes()
    module = _script_module("forecast_fresh_pipeline")
    _frames, sources = module.load_frames_with_sources(export)
    # MT5 keeps writing after the load: the manifest must still
    # name the bytes that were parsed, not the new file.
    (export / "mt5-H1-x.csv").write_bytes(b"swapped")
    by_tf = {s["timeframe"]: s for s in sources}
    assert by_tf["H1"]["sha256"] == hashlib.sha256(
        originals["H1"]).hexdigest()
    assert by_tf["H1"]["bytes"] == len(originals["H1"])


def test_out_refuses_input_alias_and_symlink(tmp_path):
    module = _script_module("forecast_fresh_ingest")
    source = tmp_path / "mt5-H1-x.csv"
    source.write_text("time,close\n", encoding="utf-8")
    with pytest.raises(ValueError):
        module._write_out(source, "{}", [source])
    assert source.read_text(encoding="utf-8") == "time,close\n"
    link = tmp_path / "out.json"
    link.symlink_to(source)
    with pytest.raises(ValueError):
        module._write_out(link, "{}", [source])
    ok = tmp_path / "manifest.json"
    module._write_out(ok, "{}\n", [source])
    assert ok.read_text(encoding="utf-8") == "{}\n"


def test_sources_absent_forged_and_unrederived_block(tmp_path):
    frames = _stack()
    absent = ingest.audit_frames(frames, now=NOW)
    assert absent["ready_for_remeasure"] is False
    assert absent["sources_verified"] is False
    assert "sources_absent" in absent["blockers"]
    forged = [{"timeframe": tf, "path": f"mt5-{tf}-x.csv",
               "sha256": "0" * 64, "bytes": 10}
              for tf in ingest.MTF_TFS]
    m = ingest.audit_frames(frames, forged, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert any(b.startswith(
        "sources_unverified:zero_hash_or_empty")
        for b in m["blockers"])
    # Complete non-zero hashes still do not verify by shape.
    sources, paths = _verified_sources(tmp_path)
    m = ingest.audit_frames(frames, sources, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert "sources_unverified:not_rederived" in m["blockers"]
    # Re-derivation mismatch (file swapped after hashing).
    paths["H1"].write_bytes(b"swapped-after-hash")
    m = ingest.audit_frames(
        frames, sources, now=NOW, source_paths=paths)
    assert m["ready_for_remeasure"] is False
    assert any(b.startswith("sources_unverified:mismatch")
               for b in m["blockers"])
    # Incomplete set blocks even with paths for what exists.
    m = ingest.audit_frames(
        frames, sources[:2], now=NOW,
        source_paths={tf: paths[tf] for tf in ("M5", "M15")})
    assert any(b.startswith("sources_unverified:incomplete")
               for b in m["blockers"])
    assert m["live_allowed"] is False


def test_zero_fraction_and_epsilon_spread_block():
    h1 = _stack()["H1"].copy()
    half = len(h1) // 2
    h1.iloc[:half, h1.columns.get_loc("spread")] = 0.0
    m = ingest.audit_frames(_stack(H1=h1), now=NOW)
    assert m["ready_for_remeasure"] is False
    assert "spread_partial:H1" in m["blockers"]
    assert any(b.startswith("spread_zero_fraction:H1:")
               for b in m["blockers"])
    eps = _stack()["H1"].copy()
    eps["spread"] = 1e-12
    m = ingest.audit_frames(_stack(H1=eps), now=NOW)
    assert m["ready_for_remeasure"] is False
    assert "spread_below_floor:H1" in m["blockers"]
    assert "spread_partial:H1" in m["blockers"]


def test_shifted_m5_has_no_common_closes_and_blocks():
    m5 = _stack()["M5"].copy()
    m5.index = m5.index + pd.Timedelta(minutes=2)
    m = ingest.audit_frames(_stack(M5=m5), now=NOW)
    assert m["ready_for_remeasure"] is False
    assert any(b.startswith(
        "cross_timeframe_no_common_closes:M5/")
        for b in m["blockers"]), m["blockers"]
    pairs = {pair["pair"]: pair for pair in
             m["cross_timeframe_closes"]["pairs"]}
    assert pairs["M5/H1"]["common_close_instants"] == 0
    assert "M5/H1" in m["cross_timeframe_closes"][
        "pairs_without_common_closes"]


def test_nan_volume_fails_closed():
    for col in ("volume", "tick_volume"):
        h1 = _stack()["H1"].copy()
        h1[col] = 1.0
        h1.iloc[10, h1.columns.get_loc(col)] = np.nan
        with pytest.raises(ValueError):
            ingest.audit_frames(_stack(H1=h1), now=NOW)


def test_cadence_is_index_resolution_independent():
    # Newer pandas defaults to us-resolution indexes; asi8
    # units follow resolution and read M5 as 0.005min.
    frames = {tf: frame.set_axis(
        frame.index.as_unit("us")) for tf, frame in
        _stack().items()}
    m = ingest.audit_frames(frames, now=NOW)
    assert not any(b.startswith(("cadence_mismatch",
                                 "dense_cadence"))
                   for b in m["blockers"]), m["blockers"]
    assert m["frames"]["M5"]["median_cadence_minutes"] == 5.0
    assert m["frames"]["H1"]["median_cadence_minutes"] == 60.0
    module = _script_module("forecast_fresh_pipeline")
    module._check_cadence(frames["M5"], "M5", "mt5-M5-x.csv")


@pytest.mark.parametrize("script", [
    "forecast_fresh_ingest", "forecast_fresh_remeasure"])
def test_out_allowlist_new_json_only(tmp_path, script):
    module = _script_module(script)
    for name in ("ci.yml", "config.yaml", "README.md",
                 "pyproject.toml", "code.py", "data.csv",
                 "manifest.jsonl", "manifest"):
        target = tmp_path / name
        with pytest.raises(ValueError):
            module._write_out(target, "{}", [])
        assert not target.exists()
    existing = tmp_path / "evidence.json"
    existing.write_text('{"committed": true}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        module._write_out(existing, "{}", [])
    assert existing.read_text(encoding="utf-8") == \
        '{"committed": true}\n'
    ok = tmp_path / "fresh-manifest.json"
    module._write_out(ok, "{}\n", [])
    assert ok.read_text(encoding="utf-8") == "{}\n"


def test_fractional_spread_points_block(tmp_path):
    # MT5 bar spread is integral points; 0.5-point dressing
    # with a bound identity blocks by name.
    sources, paths = _verified_sources(tmp_path)
    frames = _stack()
    for frame in frames.values():
        frame["spread"] = 0.5
    m = ingest.audit_frames(
        frames, sources, now=NOW, source_paths=paths,
        identity=IDENTITY, identity_key=IDENTITY_KEY)
    assert m["ready_for_remeasure"] is False
    assert "spread_not_integral_points:H1" in m["blockers"]
