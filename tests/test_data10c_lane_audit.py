"""Data round10 slice C: export/health degenerate audit.

New shapes beyond rounds 1-9: escape/base64/hex/quoted-printable
encoded secret and duplicate keys, the hmac/passcode/private/
recovery-phrase secret vocabulary, secret shapes embedded after a
word character or split around a filler field, secret-bearing
parent directories and error echoes, future/foreign/foreign-scale
rows under *_at/*_on/*_price and pair_name-style keys, micro/nano
epoch stamps, hex duplicate ids, zero-PnL wins and breakeven-R
money, respelled duplicate MT5 members beside the honest file,
off-hour H4/D1 bars, truncated/extra-field CSV rows, absurd bar
range and zero tick volume, zero-spread samples, unknown gap-state
keys, encoded gap reasons, a gap ancestor swapped after init, and
H4/D1 closes stamped off their real grids.  Honest export ->
report -> recount, MT5 load -> samples, and gap -> recovery are
rehearsed composed, including pandas Copy-on-Write.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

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
TOK = "TOPSECRET10C123"


def _row(**kw):
    row = {"r_net": 1.0, "pnl": 10.0, "playbook": "pb"}
    row.update(kw)
    return row


# --- backtest export: encoded keys + secret vocabulary -------------------

@pytest.mark.parametrize("key", [
    "\\u0074oken", "\\x74oken", "=74oken", "dG9rZW4=",
    "746f6b656e", "hmac", "passcode", "pass_code", "private",
    "access_code", "backup_code", "verification_code",
    "recovery_phrase", "wallet_seed", "master_seed", "keystore",
    "signature", "seed", "pin", "mfa", "2fa",
])
def test_encoded_and_vocab_secret_keys_refused(key):
    with pytest.raises(ValueError):
        be.summarize([_row(**{key: TOK})])


@pytest.mark.parametrize("note", [
    f"hmac={TOK}", f"passcode={TOK}", f"private={TOK}",
    f"signature: {TOK}", f"pin={TOK}",
    f"recovery phrase is {TOK}", f"seed phrase: {TOK}",
    f"access code={TOK}", f"xsk-live-{TOK}",
    f"note xghp_{TOK}",
])
def test_vocab_and_embedded_secret_text_redacted(note, tmp_path):
    path, _ = be.write_report([_row(note=note)], tmp_path / "r.md")
    assert TOK not in path.read_text()


def test_split_secret_around_filler_refused():
    with pytest.raises(ValueError):
        be.summarize([_row(a="sk-", playbook="zzzz",
                           b=f"live-{TOK}")])


def test_secret_parent_dir_and_vocab_filename_refused(tmp_path):
    with pytest.raises(ValueError):
        be.write_report([_row()], tmp_path / f"token-{TOK}" / "r.md")
    with pytest.raises(ValueError):
        be.write_report([_row()], tmp_path / f"hmac-{TOK}.md")
    assert not list(tmp_path.rglob("r.md"))


# --- backtest export: truth under generalised keys ------------------------

@pytest.mark.parametrize("row", [
    _row(closed_on="2099-01-01"),
    _row(exit_at="2099-01-01"),
    _row(created_at="2099-01-01"),
    _row(trade_time="2099-01-01 00:00:00"),
    _row(closed_ts="4102444800000000"),       # epoch microseconds
    _row(closed_ts="4102444800000000000"),    # epoch nanoseconds
    _row(pair_name="EURUSD"),
    _row(symbol_code="EURUSD"),
    _row(instrument_name="BTCUSD"),
    _row(entry_price=1.085),
    _row(entry_price=65000.0),
    _row(close_price="1.085"),
    _row(meta={"fill_price": 65000.0}),
    _row(meta={"exit_at": "2099-01-01"}),
])
def test_future_foreign_scale_generalised_keys_refused(row):
    with pytest.raises(ValueError):
        be.summarize([row])


def test_honest_price_and_stamp_keys_still_export():
    assert be.summarize([_row(entry_price=2650.0,
                              closed_on="2026-12-10",
                              pair_name="XAUUSD")])["trades"] == 1


def test_hex_duplicate_id_refused():
    with pytest.raises(ValueError):
        be.summarize([_row(alert_id=7), _row(alert_id="0x7")])


def test_zero_pnl_geometry_refused():
    with pytest.raises(ValueError):
        be.summarize([_row(pnl=0.0)])
    with pytest.raises(ValueError):
        be.summarize([_row(r_net=0.0, pnl=999999.0)])
    good = be.summarize([_row()])
    with pytest.raises(ValueError):
        be.format_summary({**good, "total_pnl": 0.0})
    # Honest breakeven still renders.
    assert "trades: 1" in be.format_summary(
        be.summarize([_row(r_net=0.0, pnl=0.0)]))


def test_summary_duplicate_respelled_key_refused():
    good = be.summarize([_row()])
    with pytest.raises(ValueError):
        be.format_summary({**good, "trades ": 999})
    with pytest.raises(ValueError):
        be.format_summary({**good, "\\u0074rades": 999})
    with pytest.raises(ValueError):
        be.format_summary({**good, 7: 999})


def test_oversized_report_refused_not_truncated(tmp_path,
                                                monkeypatch):
    # jrnl13b canonical snapshot restores rebound globals
    # mid-export (anti-tamper), so the cap is pinned in the
    # snapshot too; the shipped cap value itself is pinned.
    assert be._MAX_REPORT_CHARS == 16_000_000
    monkeypatch.setattr(be, "_MAX_REPORT_CHARS", 10000)
    monkeypatch.setitem(
        be._CANONICAL_GLOBALS, "_MAX_REPORT_CHARS", 10000)
    rows = [_row(note="x" * 9000, playbook=f"p{i}")
            for i in range(4)]
    with pytest.raises(ValueError):
        be.write_report(rows, tmp_path / "r.md")
    assert not (tmp_path / "r.md").exists()


def test_secret_symbol_value_never_echoed_in_error():
    with pytest.raises(ValueError) as exc:
        be.summarize([_row(symbol=f"sk-live-{TOK}")])
    assert TOK not in str(exc.value)


# --- data health -----------------------------------------------------------

def test_reason_encoded_and_vocab_secret_redacted(tmp_path):
    tracker = GapTracker(str(tmp_path))
    encoded = base64.b64encode(f"sk-live-{TOK}".encode()).decode()
    event = tracker.update(
        DataHealth(False, f"note {encoded} hmac={TOK} "
                          f"sk live {TOK} passcode={TOK}"),
        datetime.now(UTC), 1.0)
    assert event is not None and TOK not in event.reason
    assert TOK not in (tmp_path / "data_gaps.jsonl").read_text()


def test_unknown_gap_state_keys_quarantined(tmp_path):
    now = datetime.now(UTC)
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": None,
         "gap": {"started_at": now.isoformat()}}))
    tracker = GapTracker(str(tmp_path))
    assert list(tmp_path.glob("*.corrupt*")) \
        or tracker.state_error is not None
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "gap_state.json").write_text(json.dumps(
        {"open_gap": {"started_at": now.isoformat(),
                      "h4_gap_bars": 5, "heat_at_start_pct": 1.0,
                      "alerted": False, "token": TOK}}))
    GapTracker(str(nested))
    assert list(nested.glob("*.corrupt*"))


def test_encoded_duplicate_gap_key_quarantined(tmp_path):
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": None,
         "b3Blbl9nYXA=": {"started_at":
                           "2026-12-10T00:00:00+00:00"}}))
    GapTracker(str(tmp_path))
    assert list(tmp_path.glob("*.corrupt*"))


def test_gap_ancestor_swap_after_init_never_writes_through(tmp_path):
    real = tmp_path / "real"
    (real / "state").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    tracker = GapTracker(str(real / "state"))
    os.rename(real, tmp_path / "real-moved")
    os.symlink(elsewhere, real)
    event = tracker.update(DataHealth(False, "feed gap"),
                           datetime.now(UTC), 1.0)
    assert event is not None and event.kind == "started"
    assert not list(elsewhere.rglob("*"))
    assert tracker.state_error is not None or tracker.disabled


def test_off_grid_closes_never_fresh():
    now = datetime(2026, 12, 15, 12, 31, tzinfo=UTC)
    d1 = datetime(2026, 12, 14, 22, 0, tzinfo=UTC)
    h4 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    assert check_data_health(h4, d1, now).healthy
    # A forming bar stamped a minute ago is not an H4 close.
    assert not check_data_health(
        datetime(2026, 12, 15, 12, 30, tzinfo=UTC), d1, now).healthy
    # Small clock skew around a grid close stays honest.
    assert check_data_health(
        datetime(2026, 12, 15, 10, 4, tzinfo=UTC),
        d1, now).healthy
    # Today's midday stamp is not a D1 close (17:00 ET).
    assert not check_data_health(
        h4, datetime(2026, 12, 15, 12, 30, tzinfo=UTC),
        now).healthy


# --- mt5 export --------------------------------------------------------------

_HEADER = "time,open,high,low,close,volume,real_volume,spread\n"
_GOOD = ("2026-12-10 12:00:00,2650,2651,2649,2650.5,100,10,240\n"
         "2026-12-10 12:01:00,2650.5,2652,2650,2651,100,10,240\n")


def _export(tmp_path, body=_GOOD, tf="M1", name=None):
    (tmp_path / (name or f"mt5-{tf}-20261210.csv")).write_text(
        _HEADER + body)
    return tmp_path


@pytest.mark.parametrize("dup", [
    "mt5-M1-20261211.CSV", "mt5-m1-20261211.csv",
    "mt5-M1-20261211.csv.bak", "MT5-M1-20261211.csv",
])
def test_respelled_duplicate_member_refused(tmp_path, dup):
    _export(tmp_path)
    (tmp_path / dup).write_text(_HEADER + _GOOD)
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "M1")


def test_other_timeframe_member_still_loads(tmp_path):
    _export(tmp_path)
    (tmp_path / "mt5-H1-20261210.csv").write_text(_HEADER + _GOOD)
    assert len(mx.load_mt5_export(tmp_path, "M1")) == 2


@pytest.mark.parametrize("body,tf", [
    ("2026-12-10 12:37:00,2650,2651,2649,2650.5,100,10,240\n", "H4"),
    ("2026-12-10 12:07:00,2650,2651,2649,2650.5,100,10,240\n", "M15"),
    ("2026-12-10 12:34:00,2650,2651,2649,2650.5,100,10,240\n", "D1"),
    # Absurd range dressed as a gold bar.
    ("2026-12-10 12:00:00,2650,20000,10,2650.5,100,10,240\n", "M1"),
    # No ticks, no bar.
    ("2026-12-10 12:00:00,2650,2651,2649,2650.5,0,0,240\n", "M1"),
    # Truncated / extra-field rows.
    (_GOOD + "2026-12-10 12:02:00,2651,2652\n", "M1"),
    (_GOOD.rstrip("\n") + ",999\n", "M1"),
])
def test_offgrid_absurd_truncated_bars_refused(tmp_path, body, tf):
    _export(tmp_path, body, tf=tf)
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, tf)


def test_encoded_duplicate_column_refused(tmp_path):
    (tmp_path / "mt5-M1-20261210.csv").write_text(
        _HEADER.rstrip("\n") + ",\\u0074ime\n"
        + _GOOD.splitlines()[0] + ",x\n")
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "M1")


def test_secret_member_name_never_echoed(tmp_path):
    _export(tmp_path, name=f"mt5-M1-token{TOK}.csv")
    with pytest.raises(ValueError) as exc:
        mx.load_mt5_export(tmp_path, "M1")
    assert TOK not in str(exc.value)


def test_future_bar_beyond_skew_refused(tmp_path):
    stamp = (datetime.now(UTC) + timedelta(hours=12)).strftime(
        "%Y-%m-%d %H:00:00")
    _export(tmp_path,
            f"{stamp},2650,2651,2649,2650.5,100,10,240\n")
    with pytest.raises(ValueError):
        mx.load_mt5_export(tmp_path, "M1")


def _bars(spread=0.24):
    idx = pd.date_range("2026-12-10", periods=4, freq="1min",
                        tz="UTC")
    return pd.DataFrame({"spread_usd": [spread] * 4}, index=idx)


def _cand(playbook="pb", entry=2650.0, inv=2640.0, reason="tp",
          entry_i=1, exit_i=2):
    return NS(playbook=playbook, outcome=NS(
        signal=NS(direction=1, entry_ref=entry, invalidation=inv,
                  index=0),
        entry_index=entry_i, exit_index=exit_i, r_net=2.0,
        exit_reason=reason))


def test_samples_zero_spread_and_absurd_risk_skipped():
    samples, skipped = mx.samples_from_candidates(
        [_cand()], _bars(spread=0.0))
    assert samples == [] and skipped == 1
    samples, skipped = mx.samples_from_candidates(
        [_cand(entry=20000.0, inv=10.0)], _bars())
    assert samples == [] and skipped == 1


def test_samples_encoded_playbook_and_vocab_reason():
    samples, skipped = mx.samples_from_candidates(
        [_cand(playbook="\\u0070b"), _cand()], _bars())
    assert len(samples) == 1 and skipped == 1
    samples, _ = mx.samples_from_candidates(
        [_cand(reason=f"hmac={TOK}")], _bars())
    assert samples and TOK not in samples[0].exit_reason


# --- composed honest rehearsal, Copy-on-Write -------------------------------

def test_composed_honest_cow_export_load_recovery(tmp_path):
    with pd.option_context("mode.copy_on_write", True):
        rows = [_row(entry_price=2650.0),
                _row(r_net=-1.0, pnl=-10.0, playbook="pb2")]
        path, summary = be.write_report(
            rows, tmp_path / "nested" / "r.md", period="2026-12")
        raw = json.loads(path.read_text().split("```json")[1]
                         .split("```")[0])
        assert raw["summary"]["trades"] == summary["trades"] == 2

        export_dir = tmp_path / "export"
        export_dir.mkdir()
        _export(export_dir)
        (export_dir / "mt5-H1-20261210.csv").write_text(
            _HEADER + _GOOD)
        bars = mx.load_mt5_export(export_dir, "M1")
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
        assert tracker.state_error is None
