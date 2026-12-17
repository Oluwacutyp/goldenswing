"""Data round7 slice B (sanity/health) lane audit.

Degenerate shapes: lying subclasses (stored vs claimed) minting
HEALTHY/available verdicts, respelled vocabulary (homoglyph /
zero-width / fullwidth / combining / separator / newline) evading
gates or splitting identities, duplicate/respelled keys, forged
health records self-certifying, impossible gap arithmetic, and
secret leakage in health output.  Honest shapes still pass.
"""
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.intelligence import data as idata
from goldenswing.live.data_health import (
    DataHealth,
    GapTracker,
    _gap_bars,
    _heat_or_holding,
    _valid_gap_state,
    check_data_health,
)
from goldenswing.modes import data as mdata

# Pinned Wednesday daytime (battery49): wall-clock NOW made
# FRESH_H4 = NOW-1h predate the overdue H4 boundary whenever
# the suite ran 30-60min past a boundary (and nulled on
# weekends) — a clock-flaky fixture, not a health verdict.
# 15:00Z Wed: last H4 close 14:00Z (09:00 ET grid), last D1
# close Tue 22:00Z (17:00 ET).
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)
FRESH_H4 = datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc)
FRESH_D1 = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)
ANCIENT = datetime(2020, 1, 1, tzinfo=timezone.utc)
TOK = "ZZSECRETZZ123456"


class EvilDT(datetime):
    """Stored ancient; astimezone claims fresh."""

    def astimezone(self, tz=None):
        return datetime.now(timezone.utc) - timedelta(hours=1)


class EvilStr(str):
    """Stored ancient date; contains/replace claim a fresh stamp."""

    def __contains__(self, item):
        return True

    def replace(self, *args):
        fresh = datetime.now(timezone.utc) - timedelta(hours=1)
        return fresh.isoformat()


class EvilFloat(float):
    def __float__(self):
        return 0.0


class EvilInt(int):
    def __int__(self):
        return 0

    def __float__(self):
        return 0.0


class EvilFrac(Fraction):
    def __float__(self):
        return 0.0


class EvilDict(dict):
    def get(self, key, default=None):
        return None


# ------------------------------------------------------------ data_health
def test_honest_fresh_closes_healthy():
    health = check_data_health(FRESH_H4, FRESH_D1, NOW)
    assert health.healthy is True and bool(health)
    # pd.Timestamp / ISO string honest shapes too.
    assert check_data_health(pd.Timestamp(FRESH_H4),
                             pd.Timestamp(FRESH_D1),
                             pd.Timestamp(NOW)).healthy is True
    assert check_data_health(FRESH_H4.isoformat(),
                             FRESH_D1.isoformat(),
                             NOW.isoformat()).healthy is True


def test_lying_datetime_subclass_never_fresh():
    evil = EvilDT(2020, 1, 1, tzinfo=timezone.utc)
    assert check_data_health(evil, evil, NOW).healthy is False
    # A lying `now` claiming the wall over an ancient stored clock
    # must not mint a fresh verdict either.
    assert check_data_health(FRESH_H4, FRESH_D1, evil).healthy is False


def test_lying_str_stamp_read_as_stored():
    evil = EvilStr("2020-01-01")
    assert check_data_health(evil, evil, NOW).healthy is False


def test_respelled_stamp_vocabulary_refused():
    base = datetime(2026, 12, 16, 12, 30, tzinfo=timezone.utc)
    for stamp in (
            "2026-12-16+00:00",               # date + tz colon guess
            "12:00",                          # time only
            "2026-12-16T11:00:00+00:60",      # offset minute respell
            "2026-12-16T11:00:00+23:59",      # outside offset band
            "２０２６-12-16T11:00:00+00:00",  # fullwidth digits
            "2026-12-16T11:00:00\u200b+00:00",  # zero-width
            "2026_12_16T11:00:00+00:00",      # separator variant
    ):
        health = check_data_health(
            stamp, "2026-12-16T10:00:00+00:00", base)
        assert health.healthy is False, stamp


def test_lying_numeric_heat_and_gap_bars_read_as_stored():
    assert _heat_or_holding(EvilFloat(5.0)) == 5.0
    assert _heat_or_holding(EvilInt(5)) == 5.0
    assert _heat_or_holding(EvilFrac(5, 1)) == 5.0
    # Stored NaN claiming flat is unknown heat: holding.
    assert _heat_or_holding(EvilFloat(float("nan"))) == 1.0
    assert _gap_bars(EvilFloat(500.0)) == 500
    assert _gap_bars(EvilInt(500)) == 500
    # Honest shapes unchanged.
    assert _heat_or_holding(0.0) == 0.0
    assert _heat_or_holding(Fraction(1, 2)) == 0.5
    assert _gap_bars(3) == 3


def test_inconsistent_health_record_never_healthy(tmp_path):
    forged = DataHealth(True, "feed fresh", h4_gap_bars=99,
                        d1_stale=True)
    assert bool(forged) is False
    tracker = GapTracker(str(tmp_path / "gap"))
    started = tracker.update(
        DataHealth(False, "gap", h4_gap_bars=3), NOW, 1.0)
    assert started is not None and started.kind == "started"
    # The forged twin must not end the real gap.
    event = tracker.update(forged, NOW + timedelta(hours=1), 1.0)
    assert event is None or event.kind != "ended"
    # A duck-typed / namespace healthy claim is not a verdict
    # minted by check_data_health: it cannot end the gap either.
    duck = types.SimpleNamespace(healthy=True, reason="feed fresh",
                                 h4_gap_bars=0, d1_stale=False)
    event = tracker.update(duck, NOW + timedelta(hours=2), 1.0)
    assert event is None or event.kind != "ended"
    # The honest record ends it.
    event = tracker.update(DataHealth(True, "feed fresh"),
                           NOW + timedelta(hours=3), 1.0)
    assert event is not None and event.kind == "ended"


def test_flipping_health_property_cannot_end_gap(tmp_path):
    class Flipping(DataHealth):
        def __init__(self):
            self.reads = 0

        @property
        def healthy(self):
            self.reads += 1
            return self.reads % 2 == 1

    tracker = GapTracker(str(tmp_path / "gap"))
    tracker.update(DataHealth(False, "gap", h4_gap_bars=3), NOW, 1.0)
    event = tracker.update(Flipping(), NOW + timedelta(hours=1), 1.0)
    assert event is None or event.kind != "ended"


def test_lying_gap_state_dict_read_as_stored():
    stored = {"open_gap": {
        "started_at": "2026-12-01T00:00:00+00:00",
        "h4_gap_bars": 9, "heat_at_start_pct": 5.0,
        "alerted": False}}
    # get() claims no gap; storage has one.
    state = _valid_gap_state(EvilDict(stored))
    assert state["open_gap"] is not None
    assert state["open_gap"]["h4_gap_bars"] == 9
    # Inner gap dict lying about every field.
    evil_gap = EvilDict(stored["open_gap"])
    state = _valid_gap_state({"open_gap": evil_gap})
    assert state["open_gap"]["started_at"].startswith("2026-12-01")
    assert state["open_gap"]["alerted"] is False


def test_duplicate_plain_keys_in_gap_state_refused():
    class LyingKey(str):
        def __eq__(self, other):
            return False

        def __hash__(self):
            return 424242

    raw = {LyingKey("open_gap"): None,
           "open_gap": {"started_at": "2026-12-01T00:00:00+00:00"}}
    assert len(raw) == 2  # stored duplicates, distinct hashes
    assert _valid_gap_state(raw) is None


def test_gap_state_dir_lying_shapes_disabled(tmp_path):
    class EvilPath(Path):
        def __str__(self):
            return str(tmp_path / "claimed")

        def __fspath__(self):
            return str(tmp_path / "claimed")

    tracker = GapTracker(EvilPath(str(tmp_path / "stored")))
    assert tracker.disabled is True
    assert not (tmp_path / "claimed").exists()

    class EvilStrDir(str):
        def __str__(self):
            return str(tmp_path / "claimed2")

    tracker = GapTracker(EvilStrDir(str(tmp_path / "stored2")))
    # Stored value is the path, never the claim.
    assert tracker.state_dir == str(tmp_path / "stored2")
    assert not (tmp_path / "claimed2").exists()


def test_ancient_backdate_duration_bounded(tmp_path):
    tracker = GapTracker(str(tmp_path / "gap"))
    event = tracker.update(DataHealth(False, "gap", h4_gap_bars=1),
                           NOW, 1.0, started_at=ANCIENT)
    assert event is not None and event.kind == "started"
    assert event.duration <= timedelta(days=366)
    event = tracker.update(DataHealth(False, "gap", h4_gap_bars=1),
                           NOW, 1.0)
    assert event is not None and event.kind == "escalated"
    assert event.duration <= timedelta(days=366)


def test_secret_never_in_health_output(tmp_path):
    tracker = GapTracker(str(tmp_path / "gap"))
    event = tracker.update(
        DataHealth(False, f"feed down api_key={TOK} Bearer {TOK} "
                          f"password={TOK}"),
        NOW, 0.0)
    assert TOK not in event.reason
    log = (tmp_path / "gap" / "data_gaps.jsonl").read_text()
    assert TOK not in log
    # Zero-width / fullwidth respelling of the key name too.
    event2_tracker = GapTracker(str(tmp_path / "gap2"))
    event = event2_tracker.update(
        DataHealth(False, f"down api\u200bkey={TOK} "
                          f"ａｐｉ＿ｋｅｙ＝{TOK}"),
        NOW, 0.0)
    assert TOK not in event.reason
    # A forged type name cannot smuggle text into the reason.
    evil_now = type(f"x api_key={TOK}\nINJECTED", (), {})()
    health = check_data_health(FRESH_H4, FRESH_D1, evil_now)
    assert health.healthy is False
    assert TOK not in health.reason and "\n" not in health.reason


# ------------------------------------------------------- intelligence/data
def test_plain_dict_module_spoof_key_refused():
    class EvilKey:
        __module__ = "pandas.core.indexes"

        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("open")

    assert idata.plain_dict({EvilKey(): 1}) is None
    # Honest exact-type keys still pass.
    assert idata.plain_dict(
        {pd.Timestamp("2026-12-16", tz="UTC"): 1}) is not None
    assert idata.plain_dict({NOW.date(): 1}) is not None


def test_to_utc_lying_datetime_read_as_stored():
    class EvilTZ(datetime):
        @property
        def tzinfo(self):
            return timezone.utc

    # Stored naive 2020: read as stored (naive = UTC convention),
    # never as the claimed aware fresh instant.
    out = idata.to_utc(EvilTZ(2020, 1, 1, 12, 0))
    assert out.year == 2020
    evil = EvilDT(2020, 1, 1, tzinfo=timezone.utc)
    assert idata.to_utc(evil).year == 2020


def test_clean_text_respelled_labels_refused():
    assert idata.clean_text("M15", 10) == "M15"
    assert idata.clean_text("H\u03011", 10) is None      # combining
    assert idata.clean_text("Ｍ１５", 10) is None        # fullwidth
    assert idata.clean_text("M15\ufe0f", 10) is None     # variation sel.
    assert idata.clean_text("M15\u200b", 10) is None     # zero-width


def test_oanda_csv_respelled_duplicate_header_refused(tmp_path):
    path = tmp_path / "evil.csv"
    path.write_text(
        "ts,open,Open,high,low,close,volume\n"
        "2026-12-15T12:00:00Z,4000,9999,4010,3990,4005,10\n")
    with pytest.raises(ValueError):
        idata._load_oanda(path)
    path.write_text(
        "ts,open,оpen,high,low,close,volume\n"  # Cyrillic о
        "2026-12-15T12:00:00Z,4000,9999,4010,3990,4005,10\n")
    with pytest.raises(ValueError):
        idata._load_oanda(path)


def test_oanda_csv_respelled_timestamps_not_fabricated(tmp_path):
    path = tmp_path / "evil.csv"
    for stamp in ("12:00", "２０２６-12-15T12:00:00Z",
                  "2026-12-15+00:00", "2026-12-15T12:00:00+99:99"):
        path.write_text(
            "ts,open,high,low,close,volume\n"
            f"{stamp},4000,4010,3990,4005,10\n")
        with pytest.raises(ValueError):
            idata._load_oanda(path)
    # Honest shape still loads.
    path.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-12-15 12:00:00+00:00,4000,4010,3990,4005,10\n"
        "2026-12-15 13:00:00+00:00,4005,4010,3990,4006,10\n")
    assert len(idata._load_oanda(path)) == 2


def test_oanda_epoch_fractional_seconds_absent(tmp_path):
    path = tmp_path / "frac.csv"
    base = int(datetime(2026, 12, 15, 12,
                        tzinfo=timezone.utc).timestamp())
    path.write_text(
        "ts,open,high,low,close,volume\n"
        f"{base}.5,4000,4010,3990,4005,10\n"
        f"{base + 3600}.5,4005,4010,3990,4006,10\n")
    with pytest.raises(ValueError):
        idata._load_oanda(path)


def test_m1_csv_respelled_duplicate_header_refused(tmp_path):
    ms = int(datetime(2026, 12, 15, 12,
                      tzinfo=timezone.utc).timestamp() * 1000)
    (tmp_path / "xauusd_bid_m1_2026_12.csv").write_text(
        "timestamp,open,Open,high,low,close\n"
        f"{ms},4000,9999,4010,3990,4005\n")
    with pytest.raises(ValueError):
        idata._load_m1(tmp_path, pd.Timestamp("2026-12-15", tz="UTC"),
                       pd.Timestamp("2026-12-16", tz="UTC"))


def test_sound_bars_masked_na_bar_absent():
    idx = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("h"),
                        periods=3, freq="1h")
    frame = pd.DataFrame(
        {"open": pd.array([4000.0, None, 4002.0], dtype="Float64"),
         "high": [4010.0] * 3, "low": [3990.0] * 3,
         "close": [4005.0] * 3, "volume": [1.0] * 3}, index=idx)
    out = idata.sound_bars(frame)
    assert out["open"].tolist() == [4000.0, 4002.0]


def test_intel_errors_do_not_leak_values():
    with pytest.raises(ValueError) as exc:
        idata.to_utc(TOK)
    assert TOK not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        idata._path_or_error(TOK + "\x00", "data_dir")
    assert TOK not in str(exc.value)


# ------------------------------------------------------------ modes/data
def test_modes_identity_respelled_vocabulary_refused():
    assert mdata._identity_ok("GC=F", "15m", "60d") is True
    for symbol, interval, period in (
            ("GC=F", "15m\n", "60d"), ("GC=F", "15m", "60d\n"),
            ("GC=F", "15m", "max\n"), ("GС=F", "15m", "60d"),
            ("ＧＣ＝Ｆ", "15m", "60d"), ("GC／F", "15m", "60d"),
            ("GC=F\u200b", "15m", "60d")):
        assert mdata._identity_ok(symbol, interval, period) is False, \
            (symbol, interval, period)


def test_modes_tz_clock_respelled_stamps_refused():
    assert mdata._has_tz_clock(["2026-12-16T12:00:00+00:00"]) is True
    for stamp in ("2026-12-16+00:00", "12:00Z",
                  "2026-12-16T12:00:00+99:99",
                  "２０２６-12-16T12:00:00Z",
                  "2026-12-16T12:00:00+00:60"):
        assert mdata._has_tz_clock([stamp]) is False, stamp


def test_modes_numeric_ohlcv_respelled_duplicate_refused():
    honest = pd.DataFrame({"open": [1.0], "high": [1.0],
                           "low": [1.0], "close": [1.0]})
    assert mdata._numeric_ohlcv(honest) is True
    evil = honest.copy()
    evil["оpen"] = [999.0]  # Cyrillic о: a second "open"
    assert mdata._numeric_ohlcv(evil) is False
    evil2 = honest.copy()
    evil2["ＯＰＥＮ"] = [999.0]  # fullwidth OPEN
    assert mdata._numeric_ohlcv(evil2) is False


def _modes_frame(periods, end=None):
    end = end or pd.Timestamp.now(tz="UTC").floor("15min") \
        - pd.Timedelta(minutes=30)
    idx = pd.date_range(end=end, periods=periods, freq="15min")
    return pd.DataFrame(
        {"Open": 4000.0, "High": 4010.0, "Low": 3990.0,
         "Close": 4005.0, "Volume": 1.0}, index=idx)


def test_modes_fetch_tiny_frame_not_available(tmp_path, monkeypatch):
    fake = types.SimpleNamespace(
        download=lambda *a, **k: _modes_frame(2))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    cache = tmp_path / "tiny.csv"
    assert mdata.fetch_intraday("GC=F", "15m", "60d", cache) is None
    assert not cache.exists()
    # Honest-size fetch still serves and caches.
    fake.download = lambda *a, **k: _modes_frame(150)
    out = mdata.fetch_intraday("GC=F", "15m", "60d", cache)
    assert out is not None and len(out) > 100
    assert cache.exists()


def test_modes_fetch_lying_frame_subclass_refused(tmp_path,
                                                  monkeypatch):
    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

    frame = EvilFrame(_modes_frame(150))
    fake = types.SimpleNamespace(download=lambda *a, **k: frame)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert mdata.fetch_intraday(
        "GC=F", "15m", "60d", tmp_path / "evil.csv") is None


def test_modes_peer_token_overlap_not_available(monkeypatch):
    gold = _modes_frame(200)
    peer_idx = pd.date_range(start=gold.index[-1], periods=200,
                             freq="15min")
    peer = pd.DataFrame({"open": 30.0}, index=peer_idx)

    def fake_load(symbol, interval, period, tag, refresh=False):
        return gold if symbol == mdata.GOLD_SYMBOL else peer

    monkeypatch.setattr(mdata, "load_intraday", fake_load)
    _gold, peers = mdata.load_mode_universe("15m", "60d")
    assert all(v is None for v in peers.values())
    # Honest overlapping peer still serves.
    peer_ok = pd.DataFrame({"open": 30.0}, index=gold.index)

    def fake_load_ok(symbol, interval, period, tag, refresh=False):
        return gold if symbol == mdata.GOLD_SYMBOL else peer_ok

    monkeypatch.setattr(mdata, "load_intraday", fake_load_ok)
    _gold, peers = mdata.load_mode_universe("15m", "60d")
    assert all(v is not None for v in peers.values())


def test_modes_errors_do_not_leak_values():
    with pytest.raises(ValueError) as exc:
        mdata.load_intraday(TOK + " ", "15m", "60d", "GCF_15M_60d")
    assert TOK not in str(exc.value)


# ---------------------------------------------------- composed rehearsal
def test_composed_honest_health_and_forged_twin(tmp_path):
    # Honest path: fresh closes -> healthy; a real gap opens on
    # stale closes and ends only on the honest fresh verdict.
    tracker = GapTracker(str(tmp_path / "gap"))
    stale = check_data_health(ANCIENT, ANCIENT, NOW)
    assert stale.healthy is False and not stale
    started = tracker.update(stale, NOW, 1.0)
    assert started is not None and started.kind == "started"
    # Forged twin: ancient stored closes claiming fresh, plus an
    # inconsistent record — neither reads healthy nor ends the gap.
    evil = EvilDT(2020, 1, 1, tzinfo=timezone.utc)
    twin = check_data_health(evil, evil, NOW)
    assert twin.healthy is False and not twin
    event = tracker.update(twin, NOW + timedelta(hours=1), 1.0)
    assert event is None or event.kind != "ended"
    event = tracker.update(
        DataHealth(True, "feed fresh", h4_gap_bars=7),
        NOW + timedelta(hours=2), 1.0)
    assert event is None or event.kind != "ended"
    fresh = check_data_health(FRESH_H4, FRESH_D1, NOW)
    assert fresh.healthy is True and bool(fresh)
    event = tracker.update(fresh, NOW + timedelta(hours=3), 1.0)
    assert event is not None and event.kind == "ended"
    assert os.path.exists(tmp_path / "gap" / "gap_state.json")
