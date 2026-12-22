"""Data round12 slice C: export/health degenerate audit.

New shapes beyond rounds 1-11, on the export / health surfaces
only: plain-English and glued-short-token secret vocabulary
(login code / one-time code / recovery code / card + account
number / authvalue / key_value) in manifest keys, values,
member names, tick paths and gap reasons, wrapper/nested
manifests carrying them, wrapped/grouped and base32/rot13/
reversed encodings, separator-respelled duplicate keys and
huge ints in strict JSON, degenerate manifest-count details
and respelled CSV headers, and the tmp-NAME swap at every
fd-pinned publish site flagged residual in battery68
(commands zip/text/gzip/slice, desk bundle, backtest export,
learning export, outbox, gap state, tick cleanup): swapping
the temp name for an attacker file mid-write must neither
publish the attacker inode nor delete it in cleanup.
Secret fixtures are assembled at runtime; every destructive
probe runs in scratch dirs only.  The honest composed
export/bundle/desk/outbox/gap path is the control.
"""
from __future__ import annotations

import base64
import codecs
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import desk_bundle as DB
from goldenswing.alerts import outbox as O
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import learning as L
from goldenswing.execution import mt5_commands as M
from goldenswing.feed.tick_log import export_tick_history
from goldenswing.live.data_health import (
    DataHealth,
    GapTracker,
    check_data_health,
)

UTC = timezone.utc
TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
SK = "-".join(["sk", "live", TOK])  # noqa: FLY002
NOW = datetime(2026, 12, 15, 12, 31, tzinfo=UTC)
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNg"
    "YGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


def _b64(text):
    return base64.b64encode(text.encode()).decode()


# --- plain-English / glued secret vocabulary: manifest keys ----------------

@pytest.mark.parametrize("key", [
    "login_code", "login code", "one_time_code", "one-time code",
    "recovery_code", "security_code", "verification_pin",
    "card_number", "account_number", "routing_number",
    "cvv", "cvc", "iban", "ssn", "social_security_number",
    "date_of_birth", "passport_number", "drivers_license",
    "csrf", "xsrf_token", "keyfile", "key_file", "key_pair",
    "key_value", "keyvalue", "keydata", "authvalue", "authdata",
    "pwdvalue", "otpvalue", "otpcode", "jwtvalue", "hmacvalue",
    "hmacdata", "pinvalue", "pincode", "seedvalue", "seeddata",
    "seed_phrase_value", "recovery_words", "backup_phrase",
    "security_answer", "keychain", "keyring", "truststore",
    "dotenv", "nekot", "terces", "drowssap", "auth2", "pwd123",
    "cred", "creds", "login",
])
def test_manifest_plain_english_secret_keys_refused(key):
    with pytest.raises(ValueError) as exc:
        C._plain_manifest({key: TOK})
    assert TOK not in str(exc.value)


@pytest.mark.parametrize("wrapped", [
    {"data": {"login_code": TOK}},
    {"items": [{"recovery_code": TOK}]},
    {"a": {"b": {"c": {"authvalue": TOK}}}},
    [{"card_number": TOK}],
    {"note": {"one_time_code": TOK}},
])
def test_manifest_wrapper_nested_secret_keys_refused(wrapped):
    with pytest.raises(ValueError):
        C._plain_manifest(wrapped)


def test_manifest_honest_keys_still_pass():
    out = C._plain_manifest({
        "author": "peace", "keyboard": "qwerty",
        "config_fingerprint": "abc123", "shipping": "none",
        "pinned": True, "bars_count": 2,
        "account": "demo", "card": "desk", "recovery": "gap",
        "security": "ok", "key_levels": [1, 2],
        "authorship": "x",
    })
    assert out["author"] == "peace"
    assert out["key_levels"] == [1, 2]


# --- plain-English secret values / encodings --------------------------------

@pytest.mark.parametrize("value", [
    "login code: " + TOK, "one-time code: " + TOK,
    "recovery code is " + TOK, "card number: " + TOK,
    "account number: " + TOK, "iban: " + TOK, "ssn: " + TOK,
    "social security: " + TOK, "date of birth: " + TOK,
    "passport: " + TOK, "authvalue: " + TOK,
    "seed phrase value: " + TOK, "key value: " + TOK,
    "csrf: " + TOK, "security answer: " + TOK,
    "login: " + TOK, "cvv: " + TOK,
    "[token] " + TOK, "(token) " + TOK,
    "<token>" + TOK + "</token>",
    "Cookie: session=" + TOK,
])
def test_manifest_plain_english_secret_values_redacted(value):
    out = C._plain_manifest({"note": value})
    assert TOK not in out["note"]


@pytest.mark.parametrize("value", [
    base64.b32encode(SK.encode()).decode(),
    codecs.encode(SK, "rot13"),
    _b64(SK)[::-1],
    "\n".join(_b64(SK)[i:i + 8]
              for i in range(0, len(_b64(SK)), 8)),
    " ".join(_b64(SK)[i:i + 4]
             for i in range(0, len(_b64(SK)), 4)),
    " ".join(("token=" + TOK).encode().hex()[i:i + 2]
             for i in range(0, len(("token=" + TOK).encode()
                                    .hex()), 2)),
    ":".join(("token=" + TOK).encode().hex()[i:i + 2]
             for i in range(0, len(("token=" + TOK).encode()
                                    .hex()), 2)),
    "".join(f"\\x{b:02x}" for b in ("token=" + TOK).encode()),
    "".join(f"={b:02X}" for b in ("token=" + TOK).encode()),
    _b64(_b64(_b64(SK))),  # triple encoding stays redacted
])
def test_manifest_wrapped_encoded_secret_values_redacted(value):
    out = C._plain_manifest({"note": value})
    assert TOK not in out["note"]
    assert value not in out["note"]


@pytest.mark.parametrize("reason", [
    "login code: " + TOK, "recovery code: " + TOK,
    "card number: " + TOK, "authvalue: " + TOK,
    " ".join(_b64(SK)[i:i + 4]
             for i in range(0, len(_b64(SK)), 4)),
    base64.b32encode(SK.encode()).decode(),
])
def test_gap_reason_plain_english_and_wrapped_redacted(
        tmp_path, reason):
    tracker = GapTracker(str(tmp_path / "state"))
    event = tracker.update(
        DataHealth(False, reason), datetime.now(UTC), 1.0)
    assert event is not None
    assert TOK not in event.reason
    log = (tmp_path / "state" / "data_gaps.jsonl").read_text()
    assert TOK not in log


@pytest.mark.parametrize("shape", [
    "login code: ", "recovery code: ", "card number: ",
    "authvalue: ", "key value: ", "csrf: ",
])
def test_backtest_learning_redactors_plain_english(shape):
    assert TOK not in BE._redact_secrets(shape + TOK)
    assert TOK not in L._redact_secret_text(shape + TOK)


# --- member names / tick paths ----------------------------------------------

def _bundle(tmp_path, files, data_dir=None, results=None):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return C.build_zip_bundle(
        out_dir=out, zip_prefix="probe", files=files,
        data_dir=data_dir or tmp_path,
        manifest_base={"scope": "all"},
        results_md_fn=results or (lambda m: "# results\n"))


@pytest.mark.parametrize("name", [
    "login.txt", "login_code.txt", "recovery_code.txt",
    "one_time_code.txt", "card_number.txt", "cvv.txt",
    "iban.txt", "ssn.txt", "passport.txt", "keyfile.txt",
    "keychain.db", "authvalue.txt", "seedphrasevalue.txt",
    "nekot.txt", "csrf.txt", "truststore.jks", "dotenv",
    "account_number.txt",
])
def test_plain_english_secret_member_never_packed(tmp_path, name):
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


def test_secret_content_plain_english_member_never_packed(tmp_path):
    honest = tmp_path / "journal.jsonl"
    honest.write_text('{"type":"x"}\n')
    bad = tmp_path / "state.json"
    bad.write_text(json.dumps({"login_code": TOK}))
    zip_path, _manifest = _bundle(tmp_path, [honest, bad])
    with zipfile.ZipFile(zip_path) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist())
    assert TOK.encode() not in blob


class _TickFeed:
    cfg = NS(symbol="XAUUSDm")

    def ticks_range(self, start, end):
        return pd.DataFrame({
            "time": [datetime(2026, 12, 10, 12, 0, tzinfo=UTC)],
            "bid": [3780.0], "ask": [3780.3], "volume": [1]})


@pytest.mark.parametrize("rel", [
    "login_code.csv", "recovery_code/ticks.csv",
    "out/authvalue.csv", "out/keyfile.csv",
])
def test_tick_export_plain_english_secret_path_refused(
        tmp_path, rel):
    with pytest.raises(ValueError):
        export_tick_history(
            _TickFeed(), datetime(2026, 12, 10, tzinfo=UTC),
            datetime(2026, 12, 11, tzinfo=UTC), tmp_path / rel)
    assert not (tmp_path / rel).exists()


# --- duplicate-key manifest / huge int ---------------------------------------

@pytest.mark.parametrize("text", [
    '{"a_b": 1, "ab": 2}', '{"a-b": 1, "ab": 2}',
    '{"a b": 1, "ab": 2}', '{"open_gap": 1, "opengap": 2}',
    '{"n": ' + "9" * 100 + "}",
    '{"n": ' + "9" * 20 + "}",
    '{"a": {"n": ' + "9" * 40 + "}}",
])
def test_strict_json_separator_dup_and_huge_int_refused(text):
    with pytest.raises(ValueError):
        C._strict_json_loads(text)


def test_strict_json_honest_ints_pass():
    assert C._strict_json_loads('{"n": 1234567890123}') == {
        "n": 1234567890123}
    assert C._strict_json_loads('{"a_b": 1, "cd": 2}') == {
        "a_b": 1, "cd": 2}


@pytest.mark.parametrize("details", [
    [{"file": "bars.csv", "count": True}],
    [{"file": "bars.csv", "count": 1.0}],
    [{"file": "bars.csv", "count": "1"}],
    [{"file": "bars.csv"}],
    [{"file": ["bars.csv"], "count": 1}],
    [{"file": "bars.csv", "count": 10 ** 40}],
    ["bars.csv"],
    [None, {"file": "bars.csv", "count": 1},
     {"file": "bars.csv", "count": 1}],
    [{"file": "bars.csv", "count": 1, "count2": 2},
     {"file": "bars.csv", "count": 1}],
])
def test_manifest_count_degenerate_details_refused(
        tmp_path, details):
    path = tmp_path / "bars.csv"
    path.write_text("time,open\n2026,1\n")
    with pytest.raises(M.ExportAllError):
        M._verify_manifest_counts({"bars.csv": path}, details)


@pytest.mark.parametrize("header", [
    "time,t\u0456me", "open,0pen", "time,time_",
    "time, time", "open,open ", "\uff54ime,time",
])
def test_csv_respelled_header_refused(tmp_path, header):
    path = tmp_path / "bars.csv"
    cols = header.split(",")
    path.write_text(header + "\n" + ",".join(["1"] * len(cols))
                    + "\n")
    with pytest.raises(M.ExportAllError):
        M._verify_manifest_counts(
            {"bars.csv": path},
            [{"file": "bars.csv", "count": 1}])


# --- tmp-NAME swap at fd-pinned publish sites --------------------------------

def _swap_tmp(directory: Path, marker=b"ATTACKER"):
    """Replace the (single) scratch tmp file in ``directory``
    with an attacker file; return its path."""
    tmps = [p for p in directory.iterdir()
            if p.name.endswith(".tmp")]
    assert len(tmps) == 1, tmps
    victim = tmps[0]
    victim.unlink()
    victim.write_bytes(marker)
    return victim


def test_atomic_zip_callback_tmp_swap_never_publishes(
        tmp_path):
    out = tmp_path / "out"
    out.mkdir()

    def build(tmp):
        Path(tmp).write_bytes(b"HONESTZIP")
        _swap_tmp(out)

    with pytest.raises((ValueError, OSError)):
        C._atomic_zip_write(out, out / "x.zip", build)
    assert not (out / "x.zip").exists()
    # Cleanup must not delete the swapped-in file either.
    assert [p.read_bytes() for p in out.iterdir()] == [b"ATTACKER"]


def test_atomic_zip_callback_tmp_swap_then_raise_keeps_victim(
        tmp_path):
    out = tmp_path / "out"
    out.mkdir()

    def build(tmp):
        Path(tmp).write_bytes(b"HONESTZIP")
        _swap_tmp(out)
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        C._atomic_zip_write(out, out / "x.zip", build)
    assert [p.read_bytes() for p in out.iterdir()] == [b"ATTACKER"]


def test_atomic_text_fsync_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    with pytest.raises((ValueError, OSError)):
        C._atomic_text_write(tmp_path / "doc.md", "honest\n")
    assert not (tmp_path / "doc.md").exists()
    assert [p.read_bytes()
            for p in tmp_path.iterdir()] == [b"ATTACKER"]


def test_journal_slice_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    src = tmp_path / "journal.jsonl"
    src.write_text('{"type":"x"}\n')
    real_refused = C._target_refused
    calls = []

    def swap_on_second(dir_fd, name):
        calls.append(True)
        if len(calls) == 2:
            _swap_tmp(tmp_path)
        return real_refused(dir_fd, name)

    monkeypatch.setattr(C, "_target_refused", swap_on_second)
    result = C.write_journal_slice(
        src, tmp_path / "slice.jsonl", 10000)
    assert result is None
    assert not (tmp_path / "slice.jsonl").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_gzip_tmp_swap_never_publishes(tmp_path, monkeypatch):
    import gzip as gzip_mod
    src = tmp_path / "journal.jsonl"
    src.write_text('{"type":"x"}\n' * 10)
    real_close = gzip_mod.GzipFile.close
    swapped = []

    def swap_then_close(self):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_close(self)

    monkeypatch.setattr(gzip_mod.GzipFile, "close",
                        swap_then_close)
    with pytest.raises((ValueError, OSError)):
        C._gzip_journal(src, tmp_path / "journal.jsonl.gz")
    assert not (tmp_path / "journal.jsonl.gz").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_desk_bundle_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    real_writestr = zipfile.ZipFile.writestr
    swapped = []

    def swap_then_writestr(self, *args, **kwargs):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_writestr(self, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "writestr",
                        swap_then_writestr)
    with pytest.raises((ValueError, OSError)):
        DB.build_desk_bundle(
            out_dir=tmp_path, day="2026-12-15", png=PNG,
            caption="desk card", stats={})
    assert not list(tmp_path.glob("*.zip"))
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_backtest_export_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    trades = [{"playbook": "x", "direction": "long",
               "r_net": 1.0, "pnl": 10.0, "reason": "ok"}]
    with pytest.raises((ValueError, OSError)):
        BE.write_report(trades, tmp_path / "report.md")
    assert not (tmp_path / "report.md").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_learning_export_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    with pytest.raises((ValueError, OSError)):
        L._write_export_file(tmp_path / "train.jsonl", "{}\n")
    assert not (tmp_path / "train.jsonl").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_outbox_tmp_swap_never_publishes(tmp_path, monkeypatch):
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            swapped.append(True)
            _swap_tmp(tmp_path)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    with pytest.raises((ValueError, OSError)):
        O._atomic_write(tmp_path / "alert.txt", b"honest")
    assert not (tmp_path / "alert.txt").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_gap_state_tmp_swap_never_publishes(
        tmp_path, monkeypatch):
    tracker = GapTracker(str(tmp_path / "state"))
    state_dir = tmp_path / "state"
    real_fsync = os.fsync
    swapped = []

    def swap_then_fsync(fd):
        if not swapped:
            tmps = [p for p in state_dir.iterdir()
                    if p.name.endswith(".tmp")]
            if tmps:
                swapped.append(True)
                _swap_tmp(state_dir)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", swap_then_fsync)
    tracker.update(DataHealth(False, "H4 feed gap"),
                   datetime.now(UTC), 1.0)
    saved = state_dir / "gap_state.json"
    assert not saved.exists() or \
        saved.read_bytes() != b"ATTACKER"
    assert b"ATTACKER" in [p.read_bytes()
                            for p in state_dir.iterdir()
                            if p.name.endswith(".tmp")]


def test_tick_tmp_swap_cleanup_keeps_swapped_file(
        tmp_path, monkeypatch):
    real_to_csv = pd.DataFrame.to_csv

    def swap_to_csv(self, *args, **kwargs):
        result = real_to_csv(self, *args, **kwargs)
        _swap_tmp(tmp_path)
        return result

    monkeypatch.setattr(pd.DataFrame, "to_csv", swap_to_csv)
    with pytest.raises((ValueError, OSError)):
        export_tick_history(
            _TickFeed(), datetime(2026, 12, 10, tzinfo=UTC),
            datetime(2026, 12, 11, tzinfo=UTC),
            tmp_path / "ticks.csv")
    assert not (tmp_path / "ticks.csv").exists()
    assert b"ATTACKER" in [p.read_bytes()
                            for p in tmp_path.iterdir()
                            if p.name.endswith(".tmp")]


def test_bundle_results_callback_tmp_swap_never_publishes(
        tmp_path):
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type":"x"}\n')

    def results(_manifest):
        _swap_tmp(tmp_path / "out")
        return "# results\n"

    with pytest.raises((ValueError, OSError)):
        _bundle(tmp_path, [journal], results=results)
    assert not list((tmp_path / "out").glob("*.zip"))
    assert b"ATTACKER" in [p.read_bytes()
                            for p in (tmp_path / "out").iterdir()
                            if p.name.endswith(".tmp")]


# --- honest composed control ---------------------------------------------------

def test_composed_honest_export_health_round12(tmp_path):
    # Bundle with honest keys/members.
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"type":"x"}\n')
    zip_path, manifest = _bundle(tmp_path, [journal])
    with zipfile.ZipFile(zip_path) as zf:
        assert "journal.jsonl" in zf.namelist()
    assert manifest["files"][0]["sha256"]

    # Desk bundle, outbox, backtest + learning exports publish.
    desk_path, _family = DB.build_desk_bundle(
        out_dir=tmp_path / "desk", day="2026-12-15", png=PNG,
        caption="desk card", stats={})
    assert desk_path.exists()
    O._atomic_write(tmp_path / "alert.txt", b"honest")
    assert (tmp_path / "alert.txt").read_bytes() == b"honest"
    report_path, _summary = BE.write_report(
        [{"playbook": "x", "direction": "long", "r_net": 1.0,
          "pnl": 10.0, "reason": "ok"}], tmp_path / "report.md")
    assert "backtest report" in report_path.read_text()
    L._write_export_file(tmp_path / "train.jsonl", "{}\n")
    assert (tmp_path / "train.jsonl").read_text() == "{}\n"

    # Tick export + manifest recount + health/gap recovery.
    tick_path, rows = export_tick_history(
        _TickFeed(), datetime(2026, 12, 10, tzinfo=UTC),
        datetime(2026, 12, 11, tzinfo=UTC), tmp_path / "ticks.csv")
    assert rows == 1 and tick_path.exists()
    bars = tmp_path / "bars.csv"
    bars.write_text("time,open\n2026,1\n")
    M._verify_manifest_counts(
        {"bars.csv": bars}, [{"file": "bars.csv", "count": 1}])
    assert check_data_health(
        datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
        datetime(2026, 12, 14, 22, 0, tzinfo=UTC), NOW).healthy
    tracker = GapTracker(str(tmp_path / "gap-state"))
    started = tracker.update(
        DataHealth(False, "H4 feed gap", h4_gap_bars=2),
        datetime.now(UTC), 1.0)
    assert started is not None and started.kind == "started"
    ended = tracker.update(
        DataHealth(True, "feed fresh"),
        datetime.now(UTC) + timedelta(minutes=5), 1.0)
    assert ended is not None and ended.kind == "ended"
    assert (tmp_path / "gap-state" / "gap_state.json").exists()
