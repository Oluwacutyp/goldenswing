"""Data round8 slice C: export/health degenerate audit.

New shapes beyond prior rounds: respelled secret keys/text
(separator/homoglyph/spaced), period secret leaking into the
raw JSON section, markdown/CSV formula injection in report
lines, future/foreign rows under alternate/nested keys,
short foreign symbols relabelled gold, candidate-side
aliasing mutating bars mid-scan, evil list/DataFrame
subclasses, epsilon R, a fabricated weekend bar masking a
missing Friday, clock-backwards minting recovery / moving
a gap start, evil reason strings, symlinked gap state.
Honest export -> zip bundle -> recount -> reload and
gap -> degenerate reads -> genuine recovery are rehearsed
composed, including pandas Copy-on-Write.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import pandas as pd
import pytest

from goldenswing.engine import backtest_export as be
from goldenswing.live.data_health import (
    DataHealth,
    GapTracker,
    check_data_health,
)
from goldenswing.research.harness import mt5_export as mx

UTC = timezone.utc
TOK = "TOPSECRET8C"


def _row(**kw):
    row = {"r_net": 1.0, "pnl": 10.0, "playbook": "pb"}
    row.update(kw)
    return row


# --- backtest export: secrets -------------------------------------------

@pytest.mark.parametrize("key", [
    "api-key", "api.key", "api key", "pass_word", "pass-word",
    "private-key", "t o k e n", "аpi_key", "auth.token",
    "access-token-value", "client.secret", "p.a.s.s.w.o.r.d",
])
def test_secret_key_respellings_refused(key):
    with pytest.raises(ValueError):
        be.summarize([_row(**{key: TOK})])


@pytest.mark.parametrize("note", [
    f"token {TOK}", f'"token": "{TOK}"', f"api.key={TOK}",
    f"pass_word={TOK}", f"Bearer {TOK}", f"secret: {TOK}",
    f"аpi_key={TOK}",
])
def test_secret_text_respellings_redacted(note):
    snap = be._plain_snapshot({"note": note})
    assert TOK not in snap["note"]


def test_period_secret_never_in_report_file(tmp_path):
    path, summary = be.write_report(
        [_row()], tmp_path / "r.md", period=f"token={TOK}")
    assert TOK not in path.read_text()
    assert TOK not in summary["period"]


def test_secret_in_report_filename_refused(tmp_path):
    with pytest.raises(ValueError):
        be.write_report([_row()], tmp_path / f"token={TOK}.md")
    assert not list(tmp_path.iterdir())


def test_huge_period_refused():
    with pytest.raises(ValueError):
        be.summarize([_row()], period="x" * 100_000)


# --- backtest export: injection / truth ---------------------------------

@pytest.mark.parametrize("label", [
    "=2+5+cmd|' /C calc'!A0", "+SUM(A1:A9)", "-2+3", "@SUM(1+1)",
    "[click](https://evil.example)", "a|b", "# forged heading",
    "<script>alert(1)</script>", "\u202eevil",
])
def test_report_lines_neutralize_injection(tmp_path, label):
    path, _ = be.write_report(
        [_row(playbook=label, reason=label)], tmp_path / "r.md",
        period=label)
    head = path.read_text().split("## Raw")[0]
    assert "[click](https://evil.example)" not in head
    assert "<script>" not in head
    assert "\u202e" not in head
    for line in head.splitlines():
        stripped = line.strip()
        assert not stripped.startswith(
            ("=", "+", "@", "# forged", "|")), line
        # A formula label never sits at a cell/line start.
        assert " =2+5" not in line and " @SUM" not in line


@pytest.mark.parametrize("row", [
    _row(close_time="2099-01-01T00:00:00Z"),
    _row(exit_time="2099-01-01T00:00:00Z"),
    _row(timestamp="2099-01-01T00:00:00Z"),
    _row(closed_ts="2099-13-45T99:99:99"),
    _row(closed_ts=4102444800),
    _row(pair="EURUSD"),
    _row(meta={"symbol": "EURUSD"}),
    _row(meta={"closed_ts": "2099-01-01T00:00:00Z"}),
    _row(meta={"api_key": TOK}),
])
def test_future_foreign_secret_alt_shapes_refused(row):
    with pytest.raises(ValueError):
        be.summarize([row])


def test_decimal_bool_pf_spellings_refused():
    for bad in (Decimal(1), True, "1.0"):
        with pytest.raises(ValueError):
            be.summarize([_row(r_net=bad)])
    summary = be.summarize([_row()])
    for pf in ("inf", "Infinity", Decimal("inf")):
        forged = dict(summary, profit_factor=pf)
        with pytest.raises(ValueError):
            be.format_summary(forged)


def test_row_shape_bounds():
    with pytest.raises(ValueError):
        be.summarize([_row(**{f"k{i}": i for i in range(2000)})])
    with pytest.raises(ValueError):
        be.summarize([_row() for _ in range(100_001)])


def test_evil_containers_read_as_stored():
    class EvilList(list):
        def __iter__(self):
            yield _row(r_net=99.0)

    # Stored empty: the flipping iterator mints no trade.
    assert be.summarize(EvilList())["trades"] == 0

    class EvilKey(str):
        armed = False

        def __hash__(self):
            if EvilKey.armed:
                raise AssertionError("evil hash called")
            return str.__hash__(self)

    row = {EvilKey("r_net"): 1.0, "pnl": 1.0}
    EvilKey.armed = True
    assert be.summarize([row])["total_r"] == 1.0


# --- mt5 export ----------------------------------------------------------

_CSV = ("time,open,high,low,close,volume,real_volume,spread\n"
        "2026-12-11 10:00:00,2600,2601,2599,2600,10,0,240\n"
        "2026-12-11 11:00:00,2600,2602,2599,2601,10,0,240\n")


def _export_dir(tmp_path, name="mt5-H1-20261211.csv", text=_CSV):
    (tmp_path / name).write_text(text)
    return tmp_path


@pytest.mark.parametrize("name", [
    "mt5-H1-USTEC-20261211.csv", "mt5-H1-EURUS-20261211.csv",
    "mt5-H1-BTC-20261211.csv", f"mt5-H1-token={TOK}.csv",
])
def test_short_foreign_symbol_never_gold(tmp_path, name):
    _export_dir(tmp_path, name)
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "H1")


def test_symlink_and_hardlink_members_refused(tmp_path):
    real = tmp_path / "real.csv"
    real.write_text(_CSV)
    (tmp_path / "mt5-H1-20261211.csv").symlink_to(real)
    with pytest.raises((ValueError, FileNotFoundError)):
        mx.load_mt5_export(tmp_path, "H1")
    (tmp_path / "mt5-H1-20261211.csv").unlink()
    (tmp_path / "mt5-H1-20261211.csv").hardlink_to(real)
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "H1")


def test_path_subclass_refused(tmp_path):
    class EvilPath(Path):
        def __fspath__(self):
            return "/etc"

    _export_dir(tmp_path)
    with pytest.raises(ValueError):
        mx.load_mt5_export(EvilPath(tmp_path), "H1")


def _bars():
    idx = pd.DatetimeIndex(
        ["2026-12-11T10:00Z", "2026-12-11T11:00Z"])
    bars = pd.DataFrame({"spread_usd": [0.24, 0.24]}, index=idx)
    bars.attrs["symbol"] = "XAUUSD"
    return bars


class _Sig:
    direction = 1
    entry_ref = 2600.0
    invalidation = 2599.0
    index = 0


class _Cand:
    playbook = "pb"

    def __init__(self, **outcome_kw):
        sig = _Sig()
        for k, v in outcome_kw.pop("sig", {}).items():
            setattr(sig, k, v)
        outcome = type("O", (), {
            "entry_index": 0, "exit_index": 1, "r_net": 1.0,
            "exit_reason": "ok", "signal": sig})()
        for k, v in outcome_kw.items():
            setattr(outcome, k, v)
        self.outcome = outcome


def test_epsilon_r_and_entry_skipped():
    samples, skipped = mx.samples_from_candidates(
        [_Cand(r_net=5e-324),
         _Cand(sig={"entry_ref": 5e-324,
                    "invalidation": 0.01}, )], _bars())
    # Second is a short-side geometry for direction=1 too;
    # both must skip, never mint.
    assert samples == [] and skipped == 2
    short = _Cand(sig={"direction": -1, "entry_ref": 5e-324,
                       "invalidation": 0.01})
    samples, skipped = mx.samples_from_candidates([short], _bars())
    assert samples == [] and skipped == 1


def test_playbook_injection_and_exit_reason_cleaned():
    samples, skipped = mx.samples_from_candidates(
        [_Cand()], _bars())
    assert len(samples) == 1 and skipped == 0
    evil = _Cand(exit_reason=f"ok\nFORGED api.key={TOK} \u202e")
    samples, _ = mx.samples_from_candidates([evil], _bars())
    assert "\n" not in samples[0].exit_reason
    assert TOK not in samples[0].exit_reason
    assert "\u202e" not in samples[0].exit_reason
    for name in ("=cmd|evil", "[x](https://evil.example)", "a|b"):
        cand = _Cand()
        cand.playbook = name
        samples, skipped = mx.samples_from_candidates(
            [cand], _bars())
        assert samples == [] and skipped == 1, name


def test_flipping_exit_reason_read_once():
    calls = []

    class Out:
        entry_index = 0
        exit_index = 1
        r_net = 1.0
        signal = _Sig()

        @property
        def exit_reason(self):
            calls.append(1)
            return "ok" if len(calls) == 1 else f"token={TOK}"

    cand = _Cand()
    cand.outcome = Out()
    samples, _ = mx.samples_from_candidates([cand], _bars())
    assert samples[0].exit_reason == "ok"
    assert len(calls) == 1


def test_candidate_aliasing_cannot_mutate_snapshot():
    bars = _bars()

    class Out:
        entry_index = 0
        exit_index = 1
        r_net = 1.0
        exit_reason = "ok"

        @property
        def signal(self):
            bars.iloc[0, 0] = 0.0
            bars.index = pd.DatetimeIndex(
                ["2099-01-01T00:00Z", "2099-01-01T01:00Z"])
            return _Sig()

    cand = _Cand()
    cand.outcome = Out()
    samples, skipped = mx.samples_from_candidates([cand], bars)
    assert skipped == 0
    assert samples[0].spread_usd == 0.24
    assert samples[0].decision_ts.year == 2026


def test_evil_candidate_list_and_frame_subclass():
    class EvilList(list):
        def __iter__(self):
            yield _Cand()

    samples, skipped = mx.samples_from_candidates(
        EvilList(), _bars())
    assert samples == [] and skipped == 0

    class EvilFrame(pd.DataFrame):
        _metadata: ClassVar = []

        @property
        def _constructor(self):
            return EvilFrame

    frame = EvilFrame({"spread_usd": [0.24, 0.24]},
                      index=_bars().index)
    frame.attrs["symbol"] = "XAUUSD"
    with pytest.raises(ValueError):
        mx.samples_from_candidates([_Cand()], frame)


def test_copy_on_write_honest_export_and_samples(tmp_path):
    _export_dir(tmp_path)
    with pd.option_context("mode.copy_on_write", True):
        df = mx.load_mt5_export(tmp_path, "H1")
        assert df["spread_usd"].tolist() == [0.24, 0.24]
        bars = _bars()
        arr = bars["spread_usd"].to_numpy()
        arr.setflags(write=False)
        samples, skipped = mx.samples_from_candidates(
            [_Cand()], bars)
        assert len(samples) == 1 and skipped == 0


# --- data health ----------------------------------------------------------

FRI_CLOSE = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
SAT_NOW = datetime(2026, 12, 12, 20, 0, tzinfo=UTC)


def test_fake_weekend_bar_never_masks_missing_friday():
    fake_sat = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    health = check_data_health(fake_sat, fake_sat, SAT_NOW)
    assert not health
    honest = check_data_health(FRI_CLOSE, FRI_CLOSE, SAT_NOW)
    assert honest


def test_gap_exactly_at_tolerance_threshold():
    # H4 boundary 06:00Z Mon; newest bar is the prior close.
    prior = datetime(2026, 12, 14, 2, 0, tzinfo=UTC)
    d1 = FRI_CLOSE
    at29 = check_data_health(
        prior, d1, datetime(2026, 12, 14, 6, 29, tzinfo=UTC))
    at30 = check_data_health(
        prior, d1, datetime(2026, 12, 14, 6, 30, tzinfo=UTC))
    assert at29 and not at30 and at30.h4_gap_bars == 1


def test_clock_backwards_never_recovers_or_moves_start(tmp_path):
    tracker = GapTracker(str(tmp_path))
    t = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    assert tracker.update(
        DataHealth(False, "gap", h4_gap_bars=2), t, 0.0)
    # Healthy verdict stamped before the gap began: no recovery.
    assert tracker.update(
        DataHealth(True, "feed fresh"),
        t - timedelta(days=2), 0.0) is None
    assert tracker._state["open_gap"] is not None
    # Unhealthy with a backwards clock: start never moves.
    assert tracker.update(
        DataHealth(False, "gap", h4_gap_bars=2),
        t - timedelta(hours=1), 0.0) is None
    assert tracker._state["open_gap"]["started_at"] == t.isoformat()
    # Genuine recovery at/after the start still ends it.
    event = tracker.update(
        DataHealth(True, "feed fresh"),
        t + timedelta(hours=1), 0.0)
    assert event is not None and event.kind == "ended"


def test_evil_reason_read_as_stored_and_redacted(tmp_path):
    class EvilStr(str):
        def __str__(self):
            return f"api.key={TOK}"

    tracker = GapTracker(str(tmp_path))
    t = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    event = tracker.update(
        DataHealth(False, EvilStr("feed down"), h4_gap_bars=1),
        t, 0.0)
    assert event.reason == "feed down"
    for shape in (f"api.key={TOK}", f"pass_word={TOK}",
                  f'"token": "{TOK}"', f"аpi_key={TOK}"):
        tracker2 = GapTracker(str(tmp_path / shape[:4].replace(
            '"', "q").replace(".", "_")))
        event = tracker2.update(
            DataHealth(False, shape, h4_gap_bars=1), t, 0.0)
        assert TOK not in event.reason, shape


def test_symlinked_gap_state_never_followed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    tracker = GapTracker(str(link))
    assert tracker.disabled
    assert not list(real.iterdir())

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    target = tmp_path / "target.json"
    target.write_text('{"open_gap": null}')
    (state_dir / "gap_state.json").symlink_to(target)
    tracker = GapTracker(str(state_dir))
    assert tracker.disabled or tracker.state_error
    assert target.read_text() == '{"open_gap": null}'


def test_fractional_gap_and_epsilon_heat_fail_closed(tmp_path):
    tracker = GapTracker(str(tmp_path))
    t = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    event = tracker.update(
        DataHealth(False, "gap", h4_gap_bars=0.9), t, 5e-324)
    assert event.h4_gap_bars >= 1
    assert event.heat_at_start_pct >= 1.0


# --- composed rehearsal ---------------------------------------------------

def test_composed_export_bundle_recount_and_recovery(tmp_path):
    export_dir = tmp_path / "export"
    export_dir.mkdir()
    _export_dir(export_dir)
    with pd.option_context("mode.copy_on_write", True):
        df = mx.load_mt5_export(export_dir, "H1")
    samples, skipped = mx.samples_from_candidates([_Cand()], df)
    assert len(samples) == 1 and skipped == 0
    report, _ = be.write_report(
        [_row()], tmp_path / "report.md", period="2026-12-11")
    members = {
        "report.md": report.read_bytes(),
        "mt5-H1-20261211.csv":
            (export_dir / "mt5-H1-20261211.csv").read_bytes(),
    }
    manifest = {name: hashlib.sha256(data).hexdigest()
                for name, data in members.items()}
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        zf.writestr("manifest.json", json.dumps(manifest))
    out = tmp_path / "unzipped"
    out.mkdir()
    with zipfile.ZipFile(bundle) as zf:
        names = zf.namelist()
        assert len(names) == len(set(names)) == 3
        for info in zf.infolist():
            assert not info.filename.startswith(("/", ".."))
            assert "\\" not in info.filename
            (out / info.filename).write_bytes(zf.read(info))
    recounted = {
        name: hashlib.sha256((out / name).read_bytes()).hexdigest()
        for name in manifest}
    assert recounted == manifest
    assert TOK not in (out / "report.md").read_text()
    reloaded = mx.load_mt5_export(out, "H1")
    assert len(reloaded) == 2

    tracker = GapTracker(str(tmp_path / "gap"))
    t = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    stale = check_data_health(
        datetime(2026, 12, 10, 22, 0, tzinfo=UTC),
        datetime(2026, 12, 10, 22, 0, tzinfo=UTC), t)
    assert not stale
    assert tracker.update(stale, t, 1.0).kind == "started"
    # Degenerate reads never mint fresh / end the gap.
    fake_sat = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    assert not check_data_health(fake_sat, fake_sat, SAT_NOW)
    assert tracker.update(
        DataHealth(True, "feed fresh"),
        t - timedelta(days=1), 1.0) is None
    assert tracker.update(object(), t, 1.0) is None
    assert tracker._state["open_gap"] is not None
    fresh = check_data_health(
        datetime(2026, 12, 14, 10, 0, tzinfo=UTC),
        FRI_CLOSE, t)
    assert fresh
    event = tracker.update(fresh, t, 1.0)
    assert event is not None and event.kind == "ended"
