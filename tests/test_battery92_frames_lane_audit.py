"""Battery92 frames slice: load_frames CSV re-parse repetition.

batch08 stalled in test_gs_audit_p0::
test_acceptance_still_passes_on_second_run_same_journal ->
acceptance.run_acceptance_cycle -> intelligence.data.load_frames
-> _load_oanda -> pandas read_csv (ABRT in batch08.log).  Every
load_frames re-read and re-parsed the same H1/M15/M5 OANDA csvs
plus the M1 month csvs from scratch: an acceptance cycle loads
frames twice (warm + later), the second-run test runs the cycle
twice, and every setup/test repeating load_frames paid the full
parse again (~3.1s of the ~5.5s load on the real files).

The fix is a content-keyed cache of the parsed, sound-bars frame
per csv file, keyed by (kind, path, mtime_ns, size, sha256 of the
exact bytes read through the checked fd).  The now/closed filter
and the post-filter verdicts (gold scale, filename granularity,
interior hole) still run on every call, so a forming bar enters
exactly when it closes and no verdict is frozen.  Every return
is a deep copy: mutating a served frame never reaches the cache.
Parse failures are never cached; post-filter verdicts are
re-judged on every call.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from goldenswing.intelligence import data as I

TREE = Path(__file__).resolve().parent.parent
M1_DIR = Path("/home/hatch/workspace/gs-vertical-slice-verify/data")
IDX = pd.date_range("2026-01-05", periods=60, freq="1h", tz="UTC")


def _counting_read_csv(monkeypatch):
    real = pd.read_csv
    calls = []

    def counting(*args, **kw):
        calls.append(args)
        return real(*args, **kw)

    monkeypatch.setattr(pd, "read_csv", counting)
    return calls


def _oanda_csv(path, price=2000.0, idx=IDX):
    rows = ["ts,open,high,low,close,volume"]
    rows += [
        f"{t.isoformat()},{price},{price + 1},{price - 1},"
        f"{price + 0.5},10" for t in idx]
    path.write_text("\n".join(rows))
    return path


def _m1_csv(dirpath, price=2000.0):
    idx = pd.date_range("2026-01-05", periods=180, freq="1min",
                        tz="UTC")
    rows = ["timestamp,open,high,low,close"]
    rows += [
        f"{int(t.timestamp() * 1000)},{price},{price + 1},"
        f"{price - 1},{price + 0.5}" for t in idx]
    p = dirpath / "xauusd_bid_m1_2026_01.csv"
    p.write_text("\n".join(rows))
    return p


def test_oanda_repeat_served_from_cache_exact_and_isolated(
        tmp_path, monkeypatch):
    p = _oanda_csv(tmp_path / "oanda_h1.csv")
    calls = _counting_read_csv(monkeypatch)
    first = I._load_oanda(p)
    assert len(calls) == 1
    second = I._load_oanda(p)
    assert len(calls) == 1, "repeat load re-parsed the csv"
    assert_frame_equal(first, second, check_exact=True)
    # Copy-out isolation: writing into a served frame must not
    # reach the cache or any later serve.
    first.iloc[0, first.columns.get_loc("close")] = 9999.0
    third = I._load_oanda(p)
    assert len(calls) == 1
    assert third["close"].iloc[0] == 2000.5
    assert_frame_equal(second, third, check_exact=True)


def test_oanda_content_change_same_size_and_mtime_reparses(
        tmp_path, monkeypatch):
    p = _oanda_csv(tmp_path / "oanda_h1.csv")
    calls = _counting_read_csv(monkeypatch)
    assert I._load_oanda(p)["close"].iloc[0] == 2000.5
    before = p.stat()
    # Same byte length, mtime restored: only the content hash
    # can tell this apart from the cached file.
    _oanda_csv(p, price=3000.0)
    assert p.stat().st_size == before.st_size
    os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns))
    out = I._load_oanda(p)
    assert len(calls) == 2, "changed bytes served from cache"
    assert out["close"].iloc[0] == 3000.5
    # mtime alone is part of the key: a touch re-parses, and
    # the verdict/frame stay exact.
    os.utime(p, ns=(before.st_atime_ns,
                     before.st_mtime_ns + 1_000_000_000))
    again = I._load_oanda(p)
    assert len(calls) == 3
    assert_frame_equal(out, again, check_exact=True)


def test_oanda_failures_never_cached_and_no_stale_success(
        tmp_path):
    p = _oanda_csv(tmp_path / "oanda_h1.csv", price=1.08)
    for _ in range(2):
        with pytest.raises(ValueError, match="foreign-scale"):
            I._load_oanda(p)
    # The parse may be cached, the verdict may not: both
    # raises above were re-judged, and fixing the bytes (same
    # path) serves while re-breaking them refuses again.
    _oanda_csv(p, price=2000.0)
    assert len(I._load_oanda(p)) == 60
    _oanda_csv(p, price=1.08)
    with pytest.raises(ValueError, match="foreign-scale"):
        I._load_oanda(p)


def test_oanda_parse_failure_never_cached(tmp_path, monkeypatch):
    p = tmp_path / "oanda_h1.csv"
    p.write_text("ts,open,high,low,close\n"
                 "2026-01-05T00:00:00+00:00,1,2,1,2\n")
    calls = _counting_read_csv(monkeypatch)
    for _ in range(2):
        with pytest.raises(ValueError):
            I._load_oanda(p)
    assert len(calls) == 2, "a parse refusal was cached"
    _oanda_csv(p)
    assert len(I._load_oanda(p)) == 60


def test_oanda_now_filter_not_frozen_by_cache(
        tmp_path, monkeypatch):
    # 60 closed H1 bars plus bars opening after the fake now:
    # the forming/future bars are absent at the first now and
    # present once time passes their close, from the same cache
    # entry (no re-parse).
    idx = pd.date_range("2026-01-05", periods=64, freq="1h",
                        tz="UTC")
    p = _oanda_csv(tmp_path / "oanda_h1.csv", idx=idx)
    calls = _counting_read_csv(monkeypatch)
    monkeypatch.setattr(
        I, "_now_utc",
        lambda: pd.Timestamp("2026-01-07T12:00:00Z"),
        raising=False)
    first = I._load_oanda(p)
    assert len(first) == 60
    monkeypatch.setattr(
        I, "_now_utc",
        lambda: pd.Timestamp("2026-01-08T00:00:00Z"),
        raising=False)
    second = I._load_oanda(p)
    assert len(second) == 64
    assert len(calls) == 1, "now-filter advance re-parsed"


def test_oanda_link_dress_still_refused_after_cache(
        tmp_path, monkeypatch):
    p = _oanda_csv(tmp_path / "oanda_h1.csv")
    assert len(I._load_oanda(p)) == 60
    link = tmp_path / "link_h1.csv"
    link.symlink_to(p)
    with pytest.raises(ValueError, match="symlink|symbolic"):
        I._load_oanda(link)
    # A hardlink appearing after the cache warmed: the checked
    # fd read still runs before any cache serve.
    hard = tmp_path / "hard_h1.csv"
    os.link(p, hard)
    with pytest.raises(ValueError, match="not a regular"):
        I._load_oanda(p)


def test_m1_repeat_window_and_isolation(tmp_path, monkeypatch):
    _m1_csv(tmp_path)
    calls = _counting_read_csv(monkeypatch)
    start = pd.Timestamp("2026-01-05T00:00:00Z")
    end = pd.Timestamp("2026-01-05T03:00:00Z")
    first = I._load_m1(tmp_path, start, end)
    assert len(calls) == 1
    second = I._load_m1(tmp_path, start, end)
    assert len(calls) == 1, "repeat M1 load re-parsed the csv"
    assert_frame_equal(first, second, check_exact=True)
    first.iloc[0, first.columns.get_loc("close")] = 9999.0
    third = I._load_m1(tmp_path, start, end)
    assert third["close"].iloc[0] == 2000.5
    # A different window is judged from the same cached month
    # file, exactly.
    narrow = I._load_m1(
        tmp_path, start, pd.Timestamp("2026-01-05T01:00:00Z"))
    assert len(calls) == 1
    assert len(narrow) == 61
    assert_frame_equal(
        narrow, second.loc[:narrow.index[-1]], check_exact=True)


def test_m1_content_change_same_size_and_mtime_reparses(
        tmp_path, monkeypatch):
    p = _m1_csv(tmp_path)
    calls = _counting_read_csv(monkeypatch)
    start = pd.Timestamp("2026-01-05T00:00:00Z")
    end = pd.Timestamp("2026-01-05T03:00:00Z")
    assert I._load_m1(tmp_path, start, end)[
        "close"].iloc[0] == 2000.5
    before = p.stat()
    _m1_csv(tmp_path, price=3000.0)
    assert p.stat().st_size == before.st_size
    os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns))
    out = I._load_m1(tmp_path, start, end)
    assert len(calls) == 2, "changed M1 bytes served stale"
    assert out["close"].iloc[0] == 3000.5


def test_cache_is_bounded(tmp_path):
    for i in range(24):
        p = _oanda_csv(tmp_path / f"oanda_{i}_h1.csv",
                       price=2000.0 + i)
        assert len(I._load_oanda(p)) == 60
    assert len(I._CSV_FRAME_CACHE) <= 16


@pytest.mark.skipif(not M1_DIR.is_dir(),
                    reason="real M1 month files absent")
def test_load_frames_repeat_no_reparse_exact_isolated(
        monkeypatch):
    as_of = pd.Timestamp("2026-09-09T18:00:00Z")
    first = I.load_frames(as_of, data_dir=TREE / "data",
                          m1_dir=M1_DIR)
    calls = _counting_read_csv(monkeypatch)
    second = I.load_frames(as_of, data_dir=TREE / "data",
                           m1_dir=M1_DIR)
    assert calls == [], (
        f"repeat load_frames re-parsed {len(calls)} csvs")
    assert set(second) == set(first) == set(I.NINE_TFS)
    for tf in I.NINE_TFS:
        assert_frame_equal(first[tf], second[tf],
                           check_exact=True)
    first["H1"].iloc[0, first["H1"].columns.get_loc(
        "close")] = 9999.0
    third = I.load_frames(as_of, data_dir=TREE / "data",
                          m1_dir=M1_DIR)
    assert calls == []
    assert third["H1"]["close"].iloc[0] == \
        second["H1"]["close"].iloc[0]
