"""Parity: the Python engine's M1 -> H2/M3 aggregation vs the Rust core's
closed bars on the same real ticks (gs-core port, audit standard).

Reads the vendored real-tick excerpt (first 4h of the MT5 tick export,
2026-10-14), builds closed M1 bars in Python, aggregates to H2/M3 with
the repo's own ``_aggregate``, runs the Rust replay with ``--bars-out``,
and asserts exact OHLC + volume agreement on every closed M1/M3 bar
and every H2 bar Python's coverage gate admits (the fixture's first,
edge-truncated H2 bucket is refused by Python and closed partial by
Rust — that admission difference is pinned, not papered over).

The Rust binary is built on demand (``cargo build --release``) when it
is absent; the test skips only when no Rust toolchain is available AND
no binary exists. A missing ``gs-core/`` source dir is a hard failure,
not a skip — the port is the thing under test.
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.intelligence.data import _aggregate

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "ticks" / "xauusd_ticks_20261014_4h.csv"
GS_CORE = REPO_ROOT / "gs-core"


def _rust_binary() -> Path:
    env_bin = os.environ.get("GS_CORE_BIN")
    if env_bin:
        return Path(env_bin)
    cand = GS_CORE / "target" / "release" / "gs_core"
    if cand.is_file():
        return cand
    if not (GS_CORE / "Cargo.toml").is_file():
        pytest.fail("gs-core/ source missing — the Rust port is not in the repo")
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("no Rust toolchain and no prebuilt gs_core binary")
    proc = subprocess.run(
        [cargo, "build", "--release"], cwd=GS_CORE,
        capture_output=True, text=True, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    if cand.is_file():
        return cand
    pytest.skip("cargo build did not produce the gs_core binary")


def _m1_frame(path: Path) -> tuple[pd.DataFrame, pd.Timestamp]:
    """Closed M1 bars from a time-first tick CSV (time,bid,...).

    Returns (frame, last_tick_ts). The last (forming) M1 bar — whose
    window has not closed by the last tick — is dropped, exactly as
    the Rust TickBars holds it until a tick in the next minute.
    """
    bars: dict[datetime, list] = {}
    last_ts: datetime | None = None
    with open(path, newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        assert header[0] == "time" and header[1] == "bid", header
        for row in reader:
            ts = datetime.fromisoformat(row[0])
            bid = float(row[1])
            last_ts = ts
            minute = ts.replace(second=0, microsecond=0)
            cur = bars.get(minute)
            if cur is None:
                bars[minute] = [bid, bid, bid, bid, 1]
            else:
                cur[1] = max(cur[1], bid)
                cur[2] = min(cur[2], bid)
                cur[3] = bid
                cur[4] += 1
    assert last_ts is not None
    closed = {m: v for m, v in bars.items()
              if m + timedelta(minutes=1) <= last_ts}
    idx = pd.to_datetime(list(closed.keys()), utc=True)
    frame = pd.DataFrame(
        [v for v in closed.values()], index=idx,
        columns=["open", "high", "low", "close", "volume"])
    frame = frame.sort_index()
    return frame, pd.Timestamp(last_ts)


def _rust_bars(binary: Path, ticks: Path, out: Path) -> dict[str, list[tuple]]:
    proc = subprocess.run(
        [str(binary), "replay", str(ticks), "--bars-out", str(out)],
        capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 unreadable lines" in proc.stdout, proc.stdout
    got: dict[str, list[tuple]] = {}
    with open(out, newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            got.setdefault(row["tf"], []).append((
                int(row["epoch"]),
                float(row["open"]), float(row["high"]),
                float(row["low"]), float(row["close"]),
                float(row["tick_vol"])))
    return got


def _py_bars(frame: pd.DataFrame) -> list[tuple]:
    return [(
        int(ts.timestamp()),
        float(r.open), float(r.high), float(r.low), float(r.close),
        float(r.volume),
    ) for ts, r in frame.iterrows()]


def test_python_m1_h2_m3_matches_rust(tmp_path):
    m1, last_ts = _m1_frame(FIXTURE)
    as_of = pd.Timestamp(last_ts)
    h2 = _aggregate(m1, "2h", 120, as_of)
    m3 = _aggregate(m1, "3min", 3, as_of)
    # The window must actually exercise the aggregation: dozens of
    # M3 bars and a fully covered H2 bar, or the test proves
    # nothing.  The fixture starts 02:24, so the 02:00 H2 bucket
    # holds 96/120 M1 bars with its first bar 24 minutes into the
    # window — past the eighth-of-window edge (15 min) the Python
    # coverage gate allows (reader11c edge truncation, pinned in
    # test_reader11c_lane_audit).  Python therefore admits only
    # the fully covered 04:00 H2 bar; Rust closes partial buckets
    # (engine gap_closes_partial_bucket) and also emits 02:00.
    # Admission differs by design; OHLC on admitted bars must not.
    assert len(h2) == 1, len(h2)
    assert h2.index[0] == pd.Timestamp(
        "2026-10-14 04:00:00", tz="UTC")
    assert len(m3) >= 40, len(m3)
    assert len(m1) >= 200, len(m1)

    rust = _rust_bars(_rust_binary(), FIXTURE, tmp_path / "bars.csv")
    for tf, py in (("M1", m1), ("M3", m3)):
        got = rust.get(tf, [])
        want = _py_bars(py)
        assert len(got) == len(want), (tf, len(got), len(want))
        assert got == want, tf
    got_h2 = rust.get("H2", [])
    want_h2 = _py_bars(h2)
    # Exactly one extra Rust bar: the edge-truncated 02:00 bucket
    # Python refuses.  Every admitted bar matches exactly.
    assert len(got_h2) == len(want_h2) + 1, (
        len(got_h2), len(want_h2))
    assert got_h2[0][0] == int(pd.Timestamp(
        "2026-10-14 02:00:00", tz="UTC").timestamp())
    assert got_h2[1:] == want_h2
