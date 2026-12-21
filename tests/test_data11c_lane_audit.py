"""Data round11 slice C: export/health degenerate audit.

New shapes beyond rounds 1-10, on the export / health /
gap-tracker / data-health surfaces only (not loaders, not
backtest metrics): synonym/encoded/leet/homoglyph secret and
duplicate keys in bundle manifests, secret-vocabulary filenames
and secret parent directories packing into bundles, a homoglyph
twin member beside the honest file, an ancestor swapped for a
symlink mid-write (fd-pinned publish), truncated/extra-field/
unterminated CSV rows passing the manifest recount,
foreign-scale bars and ticks exported under a gold/FX label,
forming bars stamped at their future close reading fresh, a
future/lying-tz tick reading live, and secret leakage through
error echoes and gap reasons.  Secret fixtures are assembled at
runtime.  The honest export -> recount -> bundle -> gap
recovery path is rehearsed composed as the control.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts import commands as C
from goldenswing.execution import mt5_commands as M
from goldenswing.feed.tick_log import export_tick_history
from goldenswing.live.data_health import (
    DataHealth,
    GapTracker,
    check_data_health,
)
from goldenswing.live.health import HealthMonitor

UTC = timezone.utc
TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
SK = "-".join(["sk", "live", TOK])  # noqa: FLY002
NOW = datetime(2026, 12, 15, 12, 31, tzinfo=UTC)
D1 = datetime(2026, 12, 14, 22, 0, tzinfo=UTC)
H4 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


# --- bundle manifest: secret / duplicate keys -------------------------------

@pytest.mark.parametrize("key", [
    "passphrase", "hmac", "otp", "totp", "seed_phrase",
    "mnemonic", "private", "signature", "pin", "keystore",
    "auth", "pwd", "jwt", "api-key", "api.key", "api key",
    "master_key", "ssh_key", "access_code", "wallet_seed",
    "t0ken", "t\u043eken", "t\u00f6k\u00ebn",
    base64.b64encode(b"token").decode(), "746f6b656e",
    "%74oken", "\\u0074oken", "=74oken", SK,
])
def test_manifest_secret_keys_refused_without_echo(key):
    with pytest.raises(ValueError) as exc:
        C._plain_manifest({key: TOK})
    assert TOK not in str(exc.value)


@pytest.mark.parametrize("dup", [
    {"open": 1, "b3Blbg==": 2},
    {"a_b": 1, "a-b": 2},
    {"ab": 1, "a b": 2},
    {"halted": 1, "HALTED": 2},
])
def test_manifest_respelled_duplicate_keys_refused(dup):
    with pytest.raises(ValueError):
        C._plain_manifest(dup)


@pytest.mark.parametrize("value", [
    "hmac=" + TOK, "seed=" + TOK, "passphrase is " + TOK,
    base64.b64encode(SK.encode()).decode(),
    base64.b64encode(base64.b64encode(SK.encode())).decode(),
])
def test_manifest_secret_values_redacted(value):
    out = C._plain_manifest({"note": value})
    assert TOK not in out["note"]
    assert base64.b64encode(SK.encode()).decode() not in out["note"]


@pytest.mark.parametrize("text", [
    '{"halted": true, "halted ": false}',
    '{"halted": true, "HALTED": false}',
    '{"open": 1, "b3Blbg==": 2}',
])
def test_strict_json_respelled_duplicate_refused(text):
    with pytest.raises(ValueError):
        C._strict_json_loads(text)


# --- bundle members: secret names / parents / homoglyph twins ---------------

def _bundle(tmp_path, files, data_dir=None):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return C.build_zip_bundle(
        out_dir=out, zip_prefix="probe", files=files,
        data_dir=data_dir or tmp_path,
        manifest_base={"scope": "all"},
        results_md_fn=lambda m: "# results\n")


@pytest.mark.parametrize("name", [
    "hmac.txt", "passphrase.txt", "seed_phrase.txt",
    "mnemonic.txt", "keystore.json", "auth.json", "otp.txt",
    ".netrc", ".npmrc", "passwd", "pwd.txt", "signature.txt",
    "jwt.txt", "ssh_config", "authorized_keys", "shadow",
    "t0ken.txt", "%74oken.txt",
    base64.b64encode(b"token.txt").decode(),
])
def test_secret_vocabulary_member_never_packed(tmp_path, name):
    honest = tmp_path / "journal.jsonl"
    honest.write_text('{"type":"x"}\n')
    bad = tmp_path / name
    bad.write_text(TOK)
    zip_path, manifest = _bundle(tmp_path, [honest, bad])
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        blob = b"".join(zf.read(n) for n in names)
    assert name not in names
    assert TOK.encode() not in blob
    assert any(s["arcname"] == name for s in manifest["skipped"])


@pytest.mark.parametrize("parent", [
    "hmac_vault", "passphrase_dir", "private", ".ssh", "keys",
])
def test_secret_parent_dir_member_never_packed(tmp_path, parent):
    honest = tmp_path / "journal.jsonl"
    honest.write_text('{"type":"x"}\n')
    secret_dir = tmp_path / parent
    secret_dir.mkdir()
    bad = secret_dir / "state.json"
    bad.write_text('{"x":"' + TOK + '"}\n')
    zip_path, _manifest = _bundle(
        tmp_path, [honest, bad], data_dir=tmp_path / "elsewhere")
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        blob = b"".join(zf.read(n) for n in names)
    assert "state.json" not in names
    assert TOK.encode() not in blob


def test_homoglyph_duplicate_member_refused(tmp_path):
    (tmp_path / "a.txt").write_text("1")
    (tmp_path / "\u0430.txt").write_text("2")
    with pytest.raises(ValueError):
        _bundle(tmp_path, [tmp_path / "a.txt",
                           tmp_path / "\u0430.txt"])


def test_secret_shaped_arcname_error_never_echoes(tmp_path):
    bad = tmp_path / (SK + ".txt")
    bad.write_text("x")
    with pytest.raises(ValueError) as exc:
        _bundle(tmp_path, [bad])
    assert TOK not in str(exc.value)


# --- ancestor symlink swap mid-write (fd-pinned) -----------------------------

def test_atomic_zip_ancestor_swap_never_writes_victim(tmp_path):
    (tmp_path / "real" / "out").mkdir(parents=True)
    (tmp_path / "victim" / "out").mkdir(parents=True)

    def build(tmp):
        os.rename(tmp_path / "real", tmp_path / "real-moved")
        os.symlink(tmp_path / "victim", tmp_path / "real")
        with open(tmp, "wb") as fh:
            fh.write(b"ZIPDATA")

    size = C._atomic_zip_write(
        tmp_path / "real" / "out",
        tmp_path / "real" / "out" / "x.zip", build)
    assert size == len(b"ZIPDATA")
    assert (tmp_path / "real-moved" / "out" / "x.zip") \
        .read_bytes() == b"ZIPDATA"
    assert not list((tmp_path / "victim").rglob("*.zip"))
    assert not list((tmp_path / "victim").rglob("*.tmp"))


def test_atomic_text_ancestor_swap_never_writes_victim(
        tmp_path, monkeypatch):
    (tmp_path / "real" / "out").mkdir(parents=True)
    (tmp_path / "victim" / "out").mkdir(parents=True)
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            swapped.append(True)
            os.rename(tmp_path / "real", tmp_path / "real-moved")
            os.symlink(tmp_path / "victim", tmp_path / "real")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    C._atomic_text_write(
        tmp_path / "real" / "out" / "doc.md", "honest\n")
    assert (tmp_path / "real-moved" / "out" / "doc.md") \
        .read_text() == "honest\n"
    assert not list((tmp_path / "victim").rglob("*.*"))


# --- CSV field-count / truncation recount ------------------------------------

@pytest.mark.parametrize("body,count", [
    ("time,open,high\n2026,1,2\n2026,1\n", 2),          # truncated
    ("time,open\n2026,1,999\n", 1),                     # extra field
    ("time,open\n2026,1", 1),                           # unterminated
    ('time,open\n"2026\nx",1\n', 2),                    # forged count
    ("time,open\n2026,1\n\n", 2),                       # blank row
    ("time,open,time\n2026,1,2\n", 1),                  # dup header
])
def test_csv_recount_refuses_degenerate_rows(tmp_path, body, count):
    path = tmp_path / "bars.csv"
    path.write_text(body)
    with pytest.raises(M.ExportAllError):
        M._verify_manifest_counts(
            {"bars.csv": path},
            [{"file": "bars.csv", "count": count}])


def test_csv_recount_honest_rows_pass(tmp_path):
    path = tmp_path / "bars.csv"
    path.write_text("time,open\n2026,1\n2027,2\n")
    M._verify_manifest_counts(
        {"bars.csv": path}, [{"file": "bars.csv", "count": 2}])


# --- foreign-scale export rows ------------------------------------------------

def _frame(price):
    idx = pd.DatetimeIndex(
        [datetime(2026, 12, 10, 12, 0, tzinfo=UTC)])
    return pd.DataFrame(
        {"open": [price], "high": [price], "low": [price],
         "close": [price], "volume": [100.0],
         "real_volume": [10.0], "spread": [10.0]}, index=idx)


@pytest.mark.parametrize("broker,price,point", [
    ("export_all", 1.0850, None),       # FX scale as gold
    ("EURUSDm", 2650.0, 1e-5),          # gold scale as EURUSD
    ("USDJPYm", 1.0850, 1e-3),          # FX scale as JPY pair
    ("XAUUSDm", 32.50, 0.01),           # silver scale as gold
    ("EURUSDm", 150.12, 1e-5),          # JPY scale as EURUSD
    ("XAGUSDm", 2650.0, 0.001),         # gold scale as silver
])
def test_foreign_scale_bars_refused(broker, price, point):
    with pytest.raises(M.ExportAllError):
        M._export_validate_frame_snapshot(
            _frame(price), broker, "H1",
            datetime(2026, 12, 10, tzinfo=UTC),
            datetime(2026, 12, 11, tzinfo=UTC), None, point=point)


@pytest.mark.parametrize("broker,price,point", [
    ("export_all", 3780.0, None),
    ("EURUSDm", 1.0850, 1e-5),
    ("USDJPYm", 150.12, 1e-3),
    ("XAUUSDm", 3780.0, 0.01),
    ("XAGUSDm", 48.25, 0.001),
])
def test_honest_scale_bars_pass(broker, price, point):
    _last, snap = M._export_validate_frame_snapshot(
        _frame(price), broker, "H1",
        datetime(2026, 12, 10, tzinfo=UTC),
        datetime(2026, 12, 11, tzinfo=UTC), None, point=point)
    assert len(snap) == 1


class _FxFeed:
    def __init__(self, base):
        self.base = base

    def symbol_point_digits(self, symbol):
        if symbol != "EURUSDm":
            raise RuntimeError("no symbol")
        return 1e-5, 5

    def bars_range_for(self, symbol, tf, start, end):
        step = timedelta(minutes=M.EXPORT_ALL_TF_MINUTES[tf])
        idx = pd.date_range(start, end - step, freq=step, tz="UTC")
        close = np.full(len(idx), self.base)
        return pd.DataFrame(
            {"open": close, "high": close, "low": close,
             "close": close, "volume": 100, "real_volume": 0,
             "spread": 12}, index=idx)


def test_export_fx_foreign_scale_refused_no_zip(tmp_path):
    with pytest.raises(M.ExportAllError):
        M.build_export_fx(
            _FxFeed(2650.0), tmp_path, months=1,
            symbols=("EURUSD",), now=NOW)
    assert not list(tmp_path.glob("*.zip"))


# --- tick export: secret names, foreign scale, ancestor swap ------------------

class _TickFeed:
    def __init__(self, bid=3780.0, symbol="XAUUSDm"):
        self.cfg = NS(symbol=symbol)
        self.bid = bid

    def ticks_range(self, start, end):
        return pd.DataFrame({
            "time": [datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
                     datetime(2026, 12, 10, 12, 0, 1, tzinfo=UTC)],
            "bid": [self.bid, self.bid],
            "ask": [self.bid + 0.3, self.bid + 0.3],
            "volume": [1, 1]})


_TICK_S = datetime(2026, 12, 10, tzinfo=UTC)
_TICK_E = datetime(2026, 12, 11, tzinfo=UTC)


@pytest.mark.parametrize("rel", [
    "hmac_vault/ticks.csv", "out/hmac_ticks.csv",
    "out/passphrase.csv",
])
def test_tick_export_secret_name_or_parent_refused(tmp_path, rel):
    with pytest.raises(ValueError):
        export_tick_history(
            _TickFeed(), _TICK_S, _TICK_E, tmp_path / rel)
    assert not (tmp_path / rel).exists()


def test_tick_export_foreign_scale_gold_refused(tmp_path):
    with pytest.raises(ValueError):
        export_tick_history(
            _TickFeed(bid=1.0850), _TICK_S, _TICK_E,
            tmp_path / "ticks.csv")
    assert not (tmp_path / "ticks.csv").exists()


def test_tick_export_ancestor_swap_never_writes_victim(
        tmp_path, monkeypatch):
    (tmp_path / "real" / "out").mkdir(parents=True)
    (tmp_path / "victim" / "out").mkdir(parents=True)
    real_to_csv = pd.DataFrame.to_csv

    def swap_to_csv(self, *args, **kwargs):
        os.rename(tmp_path / "real", tmp_path / "real-moved")
        os.symlink(tmp_path / "victim", tmp_path / "real")
        return real_to_csv(self, *args, **kwargs)

    monkeypatch.setattr(pd.DataFrame, "to_csv", swap_to_csv)
    # The tick surface's established contract is refusal on a
    # swapped parent; the fd-pinned temp/cleanup must still
    # never write or delete through the swapped ancestor.
    with pytest.raises((ValueError, OSError)):
        export_tick_history(
            _TickFeed(), _TICK_S, _TICK_E,
            tmp_path / "real" / "out" / "ticks.csv")
    assert not list((tmp_path / "victim").rglob("*.*"))
    assert not list((tmp_path / "real-moved").rglob("*.tmp"))


# --- secret parent: /db, journal slice, state bundle --------------------------

def _secret_journal(tmp_path):
    vault = tmp_path / "passphrase_vault"
    vault.mkdir()
    journal = vault / "journal.jsonl"
    journal.write_text('{"type":"x"}\n')
    return journal


def test_db_secret_parent_refused(tmp_path):
    journal = _secret_journal(tmp_path)
    ctx = NS(journal_path=str(journal),
             reports_dir=str(tmp_path / "out"))
    res = C.journal_db_result(
        ctx, not_found_text="none", caption_prefix="j")
    assert res.document is None
    assert "refused" in (res.text or "")


def test_journal_slice_secret_parent_refused(tmp_path):
    journal = _secret_journal(tmp_path)
    assert C.write_journal_slice(
        journal, tmp_path / "slice.jsonl", 10000) is None


def test_state_bundle_secret_parent_refused(tmp_path):
    journal = _secret_journal(tmp_path)
    ctx = NS(journal_path=str(journal), journal=None,
             reports_dir=str(tmp_path / "out"), deterministic=None)
    with pytest.raises(C.StateBundleError):
        C.build_state_bundle(ctx)
    assert not list((tmp_path / "out").glob("*.zip")) \
        if (tmp_path / "out").exists() else True


# --- forged freshness stamps / forming bars -----------------------------------

@pytest.mark.parametrize("h4,d1,now", [
    # Forming H4 stamped off-grid 25m in the future, 10:00 missing.
    (datetime(2026, 12, 15, 12, 56, tzinfo=UTC), D1, NOW),
    # Forming H4 stamped at its 14:00 close, read at 13:45.
    (datetime(2026, 12, 15, 14, 0, tzinfo=UTC), D1,
     datetime(2026, 12, 15, 13, 45, tzinfo=UTC)),
    # Forming D1 stamped at today's 22:00 close, read at 21:45,
    # yesterday's close missing.
    (datetime(2026, 12, 15, 18, 0, tzinfo=UTC),
     datetime(2026, 12, 15, 22, 0, tzinfo=UTC),
     datetime(2026, 12, 15, 21, 45, tzinfo=UTC)),
])
def test_forming_bar_future_close_never_fresh(h4, d1, now):
    assert not check_data_health(h4, d1, now).healthy


def test_honest_close_and_small_skew_still_fresh():
    assert check_data_health(H4, D1, NOW).healthy
    assert check_data_health(
        H4 + timedelta(minutes=4), D1, NOW).healthy


def test_future_tick_beyond_skew_not_live():
    wall = datetime.now(UTC)
    hm = HealthMonitor()
    hm.note_tick(wall + timedelta(seconds=119))
    assert hm.tick_state(wall) != "live"


def test_lying_tz_tick_stamp_not_live():
    class LyingTZ(tzinfo):
        def utcoffset(self, dt):
            return timedelta(hours=-14)

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return timedelta(0)

    wall = datetime.now(UTC)
    # Stored fields 14h old; the lying offset claims it is now.
    stamp = (wall - timedelta(hours=14)).replace(tzinfo=LyingTZ())
    hm = HealthMonitor()
    hm.note_tick(stamp)
    assert hm.tick_state(wall) != "live"


@pytest.mark.parametrize("reason", [
    "auth=" + TOK, "seed=" + TOK,
    base64.b64encode(base64.b64encode(SK.encode())).decode(),
    "t o k e n = " + TOK,
])
def test_gap_reason_secret_shapes_redacted(tmp_path, reason):
    tracker = GapTracker(str(tmp_path / "state"))
    event = tracker.update(
        DataHealth(False, reason), datetime.now(UTC), 1.0)
    assert event is not None
    assert TOK not in event.reason
    log = (tmp_path / "state" / "data_gaps.jsonl").read_text()
    assert TOK not in log


# --- honest composed control ---------------------------------------------------

class _HonestFxFeed:
    POINTS: ClassVar = {"EURUSDm": (1e-5, 5), "USDJPYm": (1e-3, 3),
              "XAUUSDm": (0.01, 2)}
    BASE: ClassVar = {"EURUSDm": 1.0850, "USDJPYm": 150.120,
            "XAUUSDm": 3780.00}

    def symbol_point_digits(self, symbol):
        return self.POINTS[symbol]

    def bars_range_for(self, symbol, tf, start, end):
        step = timedelta(minutes=M.EXPORT_ALL_TF_MINUTES[tf])
        idx = pd.date_range(start, end - step, freq=step, tz="UTC")
        point = self.POINTS[symbol][0]
        close = np.round(
            (self.BASE[symbol]
             + np.arange(len(idx)) * point) / point) * point
        return pd.DataFrame(
            {"open": close, "high": close + point,
             "low": close - point, "close": close,
             "volume": 100, "real_volume": 0, "spread": 12},
            index=idx)


def test_composed_honest_export_bundle_gap_recovery(tmp_path):
    # Export: FX + JPY + gold at honest scales, recount every CSV.
    zip_path, manifest = M.build_export_fx(
        _HonestFxFeed(), tmp_path / "fx", months=1,
        symbols=("EURUSD", "USDJPY", "XAUUSD"), now=NOW)
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        inner = json.loads(zf.read("manifest.json"))
        for entry in inner["symbols"].values():
            for detail in entry["bars"].values():
                if not detail["count"]:
                    continue
                rows = list(csv.reader(io.StringIO(
                    zf.read(detail["file"]).decode())))
                assert len(rows) - 1 == detail["count"]
                assert all(len(r) == len(rows[0]) for r in rows)
    assert "manifest.json" in names
    assert manifest["symbols"]["XAUUSD"]["broker_symbol"] \
        == "XAUUSDm"

    # Bundle: honest journal packs, manifest hashes present.
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type":"x"}\n')
    bundle_path, bundle_manifest = C.build_zip_bundle(
        out_dir=tmp_path / "bundle-out", zip_prefix="honest",
        files=[journal], data_dir=tmp_path,
        manifest_base={"scope": "all"},
        results_md_fn=lambda m: "# results\n")
    with zipfile.ZipFile(bundle_path) as zf:
        assert "journal.jsonl" in zf.namelist()
    assert bundle_manifest["files"][0]["sha256"]

    # Tick export at gold scale.
    tick_path, rows = export_tick_history(
        _TickFeed(), _TICK_S, _TICK_E, tmp_path / "ticks.csv")
    assert rows == 2 and tick_path.exists()

    # Data health honest fresh; gap starts and ends.
    assert check_data_health(H4, D1, NOW).healthy
    tracker = GapTracker(str(tmp_path / "gap-state"))
    started = tracker.update(
        DataHealth(False, "H4 feed gap", h4_gap_bars=2),
        datetime.now(UTC), 1.0)
    assert started is not None and started.kind == "started"
    ended = tracker.update(
        DataHealth(True, "feed fresh"),
        datetime.now(UTC) + timedelta(minutes=5), 1.0)
    assert ended is not None and ended.kind == "ended"
