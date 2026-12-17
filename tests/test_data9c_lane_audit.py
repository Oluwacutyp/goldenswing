"""Data round9 slice C: export/health degenerate audit.

New shapes beyond rounds 1-8: leet/diacritic/percent/entity-encoded
secret keys and text, secret-shaped values under innocent keys,
future/foreign rows under alternate keys and date spellings,
duplicate identity under respelled/alt id keys and aliased row
objects, breakeven summaries that must render, forged PnL geometry,
a corrupt future gap start minting a recovery record, symlinked
gap-state ancestors, leet-respelled gap-state keys, the MT5 loader
re-reading by path after its fd-pinned read (swap TOCTOU),
foreign-scale prices, and bars that do not sit on the claimed
timeframe grid.  Honest export -> report -> recount, MT5 load ->
samples, and gap -> recovery are rehearsed composed, including
pandas Copy-on-Write with caller frames byte-identical.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.engine import backtest_export as be
from goldenswing.live.data_health import DataHealth, GapTracker
from goldenswing.research.harness import mt5_export as mx

UTC = timezone.utc
TOK = "TOPSECRET9C123"


def _row(**kw):
    row = {"r_net": 1.0, "pnl": 10.0, "playbook": "pb"}
    row.update(kw)
    return row


# --- backtest export: secret respellings --------------------------------

@pytest.mark.parametrize("key", [
    "t0ken", "p@ssword", "s3cret", "api_k3y", "passphrase", "pwd",
    "signing_key", "access_key", "ssh_key", "master_key",
    "otp_code", "seed_phrase", "tökën", "pässword", "%74oken",
    "&#116;oken", "jwt", "mnemonic",
])
def test_secret_key_leet_encoded_refused(key):
    with pytest.raises(ValueError):
        be.summarize([_row(**{key: TOK})])


@pytest.mark.parametrize("note", [
    f"t0ken={TOK}", f"passphrase={TOK}", f"pwd={TOK}",
    f"signing_key={TOK}", f"token%3D{TOK}", f"token&#61;{TOK}",
    f"password is {TOK}", f"tökën: {TOK}",
    f"sk-{TOK}", f"ghp_{TOK}", f"AKIA{TOK}XXXX",
    f"123456789:AA{TOK}abcdefghij",
    f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{TOK}",
    f"-----BEGIN PRIVATE KEY----- {TOK}",
])
def test_secret_text_leet_encoded_shaped_redacted(note, tmp_path):
    path, _ = be.write_report([_row(note=note)], tmp_path / "r.md")
    assert TOK not in path.read_text()


def test_secret_filename_without_equals_refused(tmp_path):
    with pytest.raises(ValueError):
        be.write_report([_row()], tmp_path / f"api_key-{TOK}.md")


# --- backtest export: truth under alternate keys -------------------------

@pytest.mark.parametrize("row", [
    _row(asset="EURUSD"),
    _row(symbol_name="BTCUSD"),
    _row(underlying="USTEC"),
    _row(instrument_id="EURUSD"),
    _row(exit_date="2099-01-01"),
    _row(trade_date="01/01/2099"),
    _row(datetime="2099-01-01T00:00:00Z"),
    _row(closed_ts="4102444800"),
    _row(closed_ts="Jan 1 2099"),
    _row(meta={"asset": "EURUSD"}),
    _row(meta={"exit_date": "2099-01-01"}),
])
def test_future_foreign_alt_keys_refused(row):
    with pytest.raises(ValueError):
        be.summarize([row])


def test_duplicate_identity_alt_spellings_refused():
    with pytest.raises(ValueError):
        be.summarize([_row(alert_id=7), _row(**{"alert-id": 7})])
    with pytest.raises(ValueError):
        be.summarize([_row(trade_id=7), _row(trade_id="7")])
    same = _row()
    with pytest.raises(ValueError):
        be.summarize([same, same])


def test_row_geometry_and_direction_refused():
    with pytest.raises(ValueError):
        be.summarize([_row(r_net=2.0, pnl=-100.0)])
    with pytest.raises(ValueError):
        be.summarize([_row(direction="sideways")])
    # Honest spellings still work.
    assert be.summarize([_row(direction="long")])["trades"] == 1
    assert be.summarize([_row(direction=-1, r_net=-1.0,
                              pnl=-10.0)])["trades"] == 1


def test_breakeven_summary_renders_and_forged_pnl_refused():
    text = be.format_summary(
        be.summarize([_row(r_net=0.0, pnl=0.0)]))
    assert "trades: 1" in text
    good = be.summarize([_row()])
    with pytest.raises(ValueError):
        be.format_summary({**good, "pnl_unknown": 1,
                           "total_pnl": 999.0})
    with pytest.raises(ValueError):
        be.format_summary({**good, "total_pnl": -999.0})


def test_report_parent_is_file_named_refusal(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    with pytest.raises(ValueError):
        be.write_report([_row()], blocker / "r.md")


# --- data health ----------------------------------------------------------

def test_reason_secret_leet_space_encoded_redacted(tmp_path):
    tracker = GapTracker(str(tmp_path))
    now = datetime.now(UTC)
    event = tracker.update(
        DataHealth(False, f"token {TOK} t0ken={TOK} "
                          f"passphrase={TOK} token%3D{TOK}"),
        now, 1.0)
    assert event is not None and TOK not in event.reason
    assert TOK not in (tmp_path / "data_gaps.jsonl").read_text()


def test_future_gap_start_never_mints_future_recovery(tmp_path):
    now = datetime.now(UTC)
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": {
            "started_at": (now + timedelta(days=60)).isoformat(),
            "h4_gap_bars": 5, "heat_at_start_pct": 1.0,
            "alerted": False}}))
    tracker = GapTracker(str(tmp_path))
    event = tracker.update(DataHealth(True, "feed fresh"), now, 0.0)
    if event is not None:
        assert event.started_at <= event.ended_at
    log = tmp_path / "data_gaps.jsonl"
    if log.exists():
        assert (now + timedelta(days=60)).date().isoformat() \
            not in log.read_text()


def test_leet_gap_state_key_not_silently_dropped(tmp_path):
    now = datetime.now(UTC)
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"0pen_gap": {
            "started_at": now.isoformat(), "h4_gap_bars": 5,
            "heat_at_start_pct": 1.0, "alerted": False}}))
    tracker = GapTracker(str(tmp_path))
    # Corrupt/respelled state is quarantined or named, never a
    # silent clean slate pretending no gap was recorded.
    assert tracker.state_error is not None or list(
        tmp_path.glob("*quarantine*")) or list(
        tmp_path.glob("*.corrupt*")) or tracker._state["open_gap"]


def test_gap_state_ancestor_symlink_never_followed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    tracker = GapTracker(str(link / "sub"))
    assert tracker.disabled
    assert not list(real.rglob("gap_state.json"))


# --- mt5 export -----------------------------------------------------------

_HEADER = "time,open,high,low,close,volume,real_volume,spread\n"
_GOOD = ("2026-12-10 12:00:00,2650,2651,2649,2650.5,100,10,240\n"
         "2026-12-10 12:01:00,2650.5,2652,2650,2651,100,10,240\n")


def _export(tmp_path, body=_GOOD, tf="M1"):
    (tmp_path / f"mt5-{tf}-20261210.csv").write_text(_HEADER + body)
    return tmp_path


def test_mt5_loader_never_rereads_by_path(tmp_path, monkeypatch):
    _export(tmp_path)
    real_read = pd.read_csv
    calls = []

    def swapping_read(*args, **kwargs):
        calls.append(1)
        frame = real_read(*args, **kwargs)
        if len(calls) == 1:
            # Member swapped after the pinned read: a second,
            # path-based read would load the foreign file.
            _export(tmp_path,
                    "2026-12-10 12:00:00,100,101,99,100.5,1,0,240\n")
        return frame

    monkeypatch.setattr(mx.pd, "read_csv", swapping_read)
    df = mx.load_mt5_export(tmp_path, "M1")
    assert len(df) == 2 and df["close"].iloc[0] == 2650.5


@pytest.mark.parametrize("body", [
    # EURUSD-scale prices relabelled gold.
    "2026-12-10 12:00:00,1.085,1.086,1.084,1.0855,100,10,2\n",
    # BTC-scale prices relabelled gold.
    "2026-12-10 12:00:00,65000,65100,64900,65050,100,10,240\n",
    # Off-grid seconds on an M1 bar.
    "2026-12-10 12:00:37,2650,2651,2649,2650.5,100,10,240\n",
])
def test_mt5_foreign_scale_and_offgrid_refused(tmp_path, body):
    _export(tmp_path, body)
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "M1")


def test_mt5_dense_bars_on_h4_grid_refused(tmp_path):
    _export(tmp_path, _GOOD, tf="H4")
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "H4")


def _bars():
    idx = pd.date_range("2026-12-10", periods=4, freq="1min",
                        tz="UTC")
    return pd.DataFrame({"spread_usd": [0.24] * 4}, index=idx)


def _cand(playbook="pb", entry=2650.0, inv=2640.0, reason="tp",
          entry_i=1, exit_i=2):
    return NS(playbook=playbook, outcome=NS(
        signal=NS(direction=1, entry_ref=entry, invalidation=inv,
                  index=0),
        entry_index=entry_i, exit_index=exit_i, r_net=2.0, exit_reason=reason))


def test_samples_foreign_scale_and_dup_respelled_skipped():
    samples, skipped = mx.samples_from_candidates(
        [_cand(entry=1.085, inv=1.075)], _bars())
    assert samples == [] and skipped == 1
    samples, skipped = mx.samples_from_candidates(
        [_cand("p b"), _cand("pb")], _bars())
    assert len(samples) == 1 and skipped == 1


def test_samples_exit_reason_secret_leet_redacted():
    samples, _ = mx.samples_from_candidates(
        [_cand(reason=f"t0ken={TOK} token {TOK}")], _bars())
    assert samples and TOK not in samples[0].exit_reason


# --- composed honest rehearsal, Copy-on-Write -----------------------------

def test_composed_honest_cow_export_load_recovery(tmp_path):
    with pd.option_context("mode.copy_on_write", True):
        rows = [_row(), _row(r_net=-1.0, pnl=-10.0,
                             playbook="pb2")]
        path, summary = be.write_report(rows, tmp_path / "r.md",
                                        period="2026-12")
        raw = json.loads(path.read_text().split("```json")[1]
                         .split("```")[0])
        assert raw["summary"]["trades"] == summary["trades"] == 2
        assert len(raw["trades"]) == 2

        export_dir = tmp_path / "export"
        export_dir.mkdir()
        _export(export_dir)
        bars = mx.load_mt5_export(export_dir, "M1")
        assert bars.attrs["symbol"] == "XAUUSD"
        before = bars.copy(deep=True)
        samples, skipped = mx.samples_from_candidates(
            [_cand(entry_i=0, exit_i=1)], bars)
        assert len(samples) == 1 and skipped == 0
        pd.testing.assert_frame_equal(bars, before)

        tracker = GapTracker(str(tmp_path / "state"))
        now = datetime.now(UTC)
        started = tracker.update(
            DataHealth(False, "H4 feed gap", h4_gap_bars=2,
                       d1_stale=True), now, 1.0)
        assert started is not None and started.kind == "started"
        ended = tracker.update(
            DataHealth(True, "feed fresh"),
            now + timedelta(hours=1), 0.0)
        assert ended is not None and ended.kind == "ended"
        assert os.path.exists(tmp_path / "state" / "gap_state.json")
