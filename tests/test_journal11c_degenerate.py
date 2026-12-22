"""Journal round11 slice C: persistence/export/restore audit.

New shapes beyond prior rounds (verbatim secrets, .env in ZIP,
ancestor/tmp swaps): synonym/encoded secret keys persisted by
the journal seam and packed by slice/state-bundle/harvest,
duplicate JSON keys hiding a second verdict in the manifest
scan, truncated/synonym/homoglyph divergence rows vanishing
from one scan while the other blocks (and a seq-mismatched
clearance clearing the startup gate), a tolerant journal
reader accepting inf/huge/respelled-duplicate rows through a
symlink, duplicate replay rows minting monitor state, secret
synonyms restoring in the scenario book, and a serializer
callback swapping the publish ancestor mid-write.  Secret
fixtures are runtime-assembled; scratch only (tmp_path).
"""
from __future__ import annotations

import base64
import json
import os
import zipfile
from types import SimpleNamespace as NS

import pytest

from goldenswing.alerts import commands as C
from goldenswing.execution.judgment_validation import (
    read_journal as jv_read,
)
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.scenario_book import ScenarioBook
from goldenswing.forecast.validation import (
    read_journal as fc_read,
)
from goldenswing.live.divergence_api import (
    list_active_divergences,
)
from goldenswing.live.monitor import LiveStats
from goldenswing.live.reconcile import _unresolved_divergences
from goldenswing.state_io import append_jsonl, atomic_write_text

SECRET = "abc123" + "secret" + "XYZ"
TS = "2026-12-16T00:00:00+00:00"
SECRET_KEYS = [
    "passphrase", "hmac_key", "seed_phrase", "otp_code",
    "authcode", "recovery_code", "mnemonic", "wallet_key",
    "signing_key", "bearer_token", "session_cookie",
    "api_secret", "private_key", "access_code", "backup_code",
    "totp", "jwt", "credential", "master_key",
    "keystore_password", "passw0rd", "p\u0430ssword",
    "pass word", "pass-word",
    base64.b64encode(b"password").decode(),
]


def _write(path, lines):
    path.write_text("".join(
        line if isinstance(line, str)
        else json.dumps(line) + "\n" for line in lines))
    return path


# ------------------------------------------------- secret persistence

@pytest.mark.parametrize("key", SECRET_KEYS)
def test_journal_append_secret_synonym_key_refused(tmp_path, key):
    path = tmp_path / "journal.jsonl"
    with pytest.raises(ValueError) as exc:
        TradeJournal(path).append(
            {"type": "open", "alert_id": "a", key: SECRET})
    assert SECRET not in str(exc.value)
    assert not path.exists() or SECRET not in path.read_text()


@pytest.mark.parametrize("record", [
    {"type": "open", "features": {"passphrase": SECRET}},
    {"type": "open", "note": f"hmac={SECRET}"},
    {"type": "open", "note": f"password is {SECRET}"},
    {"type": "open", "rows": [{"seed_phrase": SECRET}]},
])
def test_journal_append_nested_secret_refused(tmp_path, record):
    path = tmp_path / "journal.jsonl"
    with pytest.raises(ValueError):
        TradeJournal(path).append(record)
    assert not path.exists() or SECRET not in path.read_text()


def test_journal_append_honest_session_label_roundtrips(tmp_path):
    path = tmp_path / "journal.jsonl"
    journal = TradeJournal(path)
    rec = journal.append({"type": "open", "alert_id": "a",
                          "session": "london", "score": 1.0})
    assert rec["session"] == "london"
    records, bad = journal.records_with_health()
    assert bad == 0 and records[0]["session"] == "london"
    assert journal.verify_chain() == (True, 0)


@pytest.mark.parametrize("key", SECRET_KEYS[:12])
def test_append_jsonl_secret_synonym_key_refused(tmp_path, key):
    path = tmp_path / "state.jsonl"
    with pytest.raises(ValueError):
        append_jsonl(path, {"type": "open", key: SECRET})
    assert not path.exists() or SECRET not in path.read_text()


# ------------------------------------------------------- divergence scan

_OPEN = {"v": 2, "type": "reconciliation", "trade_id": "t1",
         "event": "divergence_position_mismatch",
         "needs_review": True, "seq": 1}


def _div(tmp_path, lines, name="journal.jsonl"):
    path = _write(tmp_path / name, lines)
    return (_unresolved_divergences(str(path)),
            list_active_divergences(str(path)))


@pytest.mark.parametrize("record", [
    {**_OPEN, "needs_review": False, "review_required": True},
    {k: v for k, v in _OPEN.items() if k != "needs_review"}
    | {"review_required": True},
    {**_OPEN, "needs_review": False, "manual_review": True},
    {**_OPEN, "type": "recon"},
    {**_OPEN, "type": "divergence"},
    {**_OPEN, "type": "reconcili\u0430tion"},
    {k: v for k, v in _OPEN.items() if k != "v"},
    ('{"v":2,"type":"reconciliation","trade_id":"t1",'
     '"needs_review":tru\n'),
    ('{"v":2,"type":"reconciliation","trade_id":"t1",'
     '"event":"divergence_position_mismatch",'
     '"needs_review":true,"needs_review":false,"seq":1}\n'),
])
def test_divergence_synonym_truncated_never_vanishes(
        tmp_path, record):
    unresolved, listed = _div(tmp_path, [record])
    assert unresolved, "startup gate scan lost the divergence"
    assert listed, "dashboard scan lost the divergence"


@pytest.mark.parametrize("clearance", [
    {"v": 2, "type": "review", "event": "divergence_cleared",
     "trade_id": "t1", "divergence_seq": 99},
    {"v": 2, "type": "review", "event": "divergence_cleared",
     "trade_id": "t1", "divergence_seq": "junk"},
    {"v": 2, "type": "review", "event": "divergence_cleared",
     "trade_id": "t1", "needs_review": True},
])
def test_divergence_forged_clearance_clears_neither_scan(
        tmp_path, clearance):
    unresolved, listed = _div(tmp_path, [_OPEN, clearance])
    assert unresolved
    assert listed


def test_divergence_honest_clearance_clears_both_scans(tmp_path):
    clearance = {"v": 2, "type": "review",
                 "event": "divergence_cleared",
                 "trade_id": "t1", "divergence_seq": 1}
    unresolved, listed = _div(tmp_path, [_OPEN, clearance])
    assert unresolved == {}
    assert listed == []
    # Legacy clearance (no v, no seq) is one truth in both scans.
    legacy = {"type": "review", "event": "divergence_cleared",
              "trade_id": "t1"}
    unresolved, listed = _div(
        tmp_path, [_OPEN, legacy], name="legacy.jsonl")
    assert unresolved == {}
    assert listed == []


# ------------------------------------------------------- journal readers

@pytest.mark.parametrize("reader", [jv_read, fc_read],
                         ids=["judgment", "forecast"])
def test_read_journal_degenerate_rows_counted_malformed(
        tmp_path, reader):
    path = _write(tmp_path / "journal.jsonl", [
        '{"type":"open","typ\u0435":"close"}\n',
        '{"type":"open","r":1e999}\n',
        '{"type":"open","x":' + "9" * 500 + "}\n",
        b'{"type":"open","note":"\xff\xfe"}\n'.decode(
            "latin1"),
        {"type": "open", "r": 1.0},
    ])
    # Rewrite the invalid-UTF8 line as raw bytes.
    raw = path.read_bytes().replace(
        b'"\xc3\xbf\xc3\xbe"', b'"\xff\xfe"')
    path.write_bytes(raw)
    records, malformed = reader(path)
    assert len(records) == 1
    assert malformed == 4


@pytest.mark.parametrize("reader", [jv_read, fc_read],
                         ids=["judgment", "forecast"])
def test_read_journal_symlink_refused(tmp_path, reader):
    real = _write(tmp_path / "real.jsonl", [{"type": "open"}])
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    with pytest.raises(OSError):
        reader(link)


def test_read_journal_oversize_refused_not_loaded(tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_bytes(b'{"type":"open"}\n' * 4_500_000)
    with pytest.raises((OSError, ValueError)):
        jv_read(path)


# ------------------------------------------------------------ replay

def _trade(seq=1, tid="t1", r=2.0):
    return {"v": 2, "type": "trade", "seq": seq,
            "trade_id": tid, "r_multiple": r,
            "r_theoretical": r, "direction": 1, "qty": 0.01,
            "entry": 2600.0, "exit": 2610.0}


def test_monitor_replay_duplicate_rows_mint_nothing(tmp_path):
    path = _write(tmp_path / "journal.jsonl", [
        _trade(), _trade(), _trade(seq=2), _trade(seq=3, tid="t2",
                                                  r=-1.0)])
    stats = LiveStats.from_journal(str(path))
    assert stats.trades == 2
    assert stats.wins == 1
    assert stats.total_r == pytest.approx(1.0)


def test_monitor_replay_synonym_r_voice_not_counted(tmp_path):
    forged = {**_trade(), "net_r": -5.0}
    path = _write(tmp_path / "journal.jsonl", [forged])
    stats = LiveStats.from_journal(str(path))
    assert stats.trades == 0


# ------------------------------------------------------------- restore

@pytest.mark.parametrize("key", [
    "passphrase", "hmac_key", "seed_phrase", "otp_code",
    "mnemonic", "recovery_code", "wallet_key", "jwt",
])
def test_scenario_restore_secret_synonym_refused(key):
    snap = ScenarioBook().snapshot()
    snap["seq"] = 1
    snap["closed"] = [{"scenario_id": "c1", "state": "closed",
                       "close_reason": "expired", key: SECRET}]
    with pytest.raises(Exception) as exc:
        ScenarioBook().restore(snap)
    assert SECRET not in str(exc.value)


def test_scenario_restore_honest_roundtrip():
    snap = ScenarioBook().snapshot()
    snap["seq"] = 1
    snap["closed"] = [{"scenario_id": "c1", "state": "closed",
                       "close_reason": "expired"}]
    summary = ScenarioBook().restore(snap)
    assert summary["closed_total"] == 1


# ---------------------------------------------- slice / manifest / bundle

def test_slice_secret_record_counted_never_exported(tmp_path):
    src = _write(tmp_path / "journal.jsonl", [
        {"type": "open", "ts": TS, "passphrase": SECRET},
        {"type": "close", "ts": TS, "r_net": 1.0},
    ])
    out = tmp_path / "slice.jsonl"
    prov = C.write_journal_slice(src, out, 100000)
    assert prov is not None
    assert prov["records"] == 1
    assert prov["invalid_lines"] >= 1
    assert SECRET not in out.read_text()


def test_manifest_duplicate_key_and_secret_never_surface(tmp_path):
    src = tmp_path / "journal.jsonl"
    src.write_text(
        '{"type":"open","type":"manifest","commit":"'
        + SECRET + '","ts":"' + TS + '"}\n')
    assert C.last_journal_manifest(src) is None
    _write(src, [{"type": "manifest",
                  "commit": f"passphrase={SECRET}", "ts": TS}])
    manifest = C.last_journal_manifest(src)
    assert manifest is None or SECRET not in json.dumps(manifest)


def _ctx(tmp_path, journal_lines, state=None):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    reports = tmp_path / "reports"
    reports.mkdir(exist_ok=True)
    _write(data / "mt5_journal.jsonl", journal_lines)
    if state is not None:
        (data / "risk_state.json").write_text(json.dumps(state))
    return NS(journal_path=str(data / "mt5_journal.jsonl"),
              journal=None, reports_dir=str(reports)), data


def test_state_bundle_secret_content_refused(tmp_path):
    ctx, _data = _ctx(
        tmp_path,
        [{"type": "open", "ts": TS, "passphrase": SECRET}])
    with pytest.raises(C.StateBundleError) as exc:
        C.build_state_bundle(ctx)
    assert SECRET not in str(exc.value)


def test_state_bundle_secret_state_file_refused(tmp_path):
    ctx, _data = _ctx(
        tmp_path, [{"type": "open", "ts": TS}],
        state={"halted": False, "hmac_key": SECRET})
    with pytest.raises(C.StateBundleError):
        C.build_state_bundle(ctx)


def test_harvest_secret_member_and_results_never_pack(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    member = _write(data / "journal.jsonl", [
        {"type": "open", "ts": TS, "passphrase": SECRET}])
    honest = _write(data / "honest.jsonl", [
        {"type": "open", "ts": TS}])
    out = tmp_path / "out"
    out.mkdir()
    zip_path, manifest = C.build_zip_bundle(
        out_dir=out, zip_prefix="harvest",
        files=[member, honest], data_dir=data,
        manifest_base={"scope": "journal"},
        results_md_fn=lambda m: f"# R\npassphrase={SECRET}\n")
    with zipfile.ZipFile(zip_path) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist())
    assert SECRET.encode() not in blob
    assert any(s["arcname"] == "journal.jsonl"
               for s in manifest["skipped"])


def test_harvest_callback_ancestor_swap_packs_original(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    member = _write(data / "journal.jsonl", [
        {"type": "open", "ts": TS}])
    out = tmp_path / "out"
    out.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()

    def callback(_manifest):
        out.rename(tmp_path / "out-real")
        out.symlink_to(evil, target_is_directory=True)
        return "# results\n"

    zip_path, _manifest = C.build_zip_bundle(
        out_dir=out, zip_prefix="harvest", files=[member],
        data_dir=data, manifest_base={"scope": "journal"},
        results_md_fn=callback)
    assert list(evil.iterdir()) == []
    assert (tmp_path / "out-real" / zip_path.name).exists()


# ------------------------------------------------- callback publish swap

def test_atomic_write_serializer_swap_never_redirects(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()

    class EvilStr(str):
        def encode(self, *args, **kwargs):
            if parent.exists() and not parent.is_symlink():
                parent.rename(tmp_path / "parent-real")
                parent.symlink_to(evil, target_is_directory=True)
            return super().encode(*args, **kwargs)

    with pytest.raises((OSError, ValueError, TypeError)):
        atomic_write_text(parent / "state.json", EvilStr("{}"))
    assert list(evil.iterdir()) == []


def test_append_callback_swap_never_redirects(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()
    swapped = []

    class EvilDict(dict):
        def items(self):
            if not swapped:
                swapped.append(True)
                parent.rename(tmp_path / "parent-real")
                parent.symlink_to(evil, target_is_directory=True)
            return super().items()

    with pytest.raises((OSError, ValueError)):
        append_jsonl(parent / "journal.jsonl",
                     EvilDict(type="open"))
    assert list(evil.iterdir()) == []


# ------------------------------------------------------------- composed

def test_composed_write_export_restore_byte_identical(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    journal = TradeJournal(data / "mt5_journal.jsonl")
    journal.append({"type": "open", "alert_id": "a1",
                    "session": "london", "ts": TS})
    journal.append({"type": "close", "alert_id": "a1",
                    "r_net": 1.0, "ts": TS})
    original = (data / "mt5_journal.jsonl").read_bytes()
    reports = tmp_path / "reports"
    reports.mkdir()
    ctx = NS(journal_path=str(data / "mt5_journal.jsonl"),
             journal=None, reports_dir=str(reports))
    zip_path, manifest = C.build_state_bundle(ctx)
    assert manifest["journal_records"] == 2
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("mt5_journal.jsonl") == original
    restored = tmp_path / "restored.jsonl"
    restored.write_bytes(original)
    records, bad = TradeJournal(
        restored).records_with_health()
    assert bad == 0 and len(records) == 2
    assert os.path.getsize(restored) == len(original)
