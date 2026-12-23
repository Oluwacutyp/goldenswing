"""Data round13 slice C: export/health degenerate audit.

Fresh shapes beyond rounds 1-12: ZIP member-name secret dress at
the bundle-contract layer (.env/credentials/key files renamed
into a manifest), unicode-confusable/diacritic member twins,
checksum dress (empty/all-zero hash beside non-empty size, and
the mirror), dir members without the zip slash, manifest
created_at epoch/future dress, total-size bomb claims,
file_member/sha256_file following a symlinked ancestor or
blocking on a FIFO, health verdicts whose reason dissents
("feed is dead" beside healthy=True) ending a gap, partial /
count-claiming trade rows booked as a complete export, mtime
future dress, secret/archive report filenames, and manifest
base second voices (writer-owned files/zip_bytes, count and
completeness claims) beside the real manifest.  Honest export/
health/bundle paths, honest field names and the 139 registry
names are pinned clean.  Scratch dirs only; secret fixtures
are assembled at runtime.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.alerts import bundle as B
from goldenswing.alerts import commands as C
from goldenswing.engine import backtest_export as BE
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live.data_health import (
    DataHealth,
    GapTracker,
    check_data_health,
)

UTC = timezone.utc
TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
H = hashlib.sha256(b"x").hexdigest()
EMPTY_H = hashlib.sha256(b"").hexdigest()
NOW = datetime(2026, 12, 15, 12, 31, tzinfo=UTC)
ROW = {"r_net": 1.0, "pnl": 10.0, "playbook": "x",
       "direction": "long"}


# --- bundle member-name secret dress ---------------------------------------

@pytest.mark.parametrize("name", [
    ".env", ".env.local", "state/.env", "credentials.json",
    "credential.txt", "id_rsa", "id_ed25519.pub",
    ".ssh/id_ed25519", ".aws/credentials", ".git/config",
    ".gnupg/private-keys-v1.d/x", "x.pem", "x.key", "x.p12",
    "token", "secret.txt", "x-token.txt", "api-key.json",
    "passwords.txt", "known_hosts", "authorized_keys",
    ".netrc", "wallet.dat", "seed.txt", "private/x.txt",
    "keys/x.txt", ".envrc", "report.env",
])
def test_bundle_secret_member_names_refused(name):
    with pytest.raises((TypeError, ValueError)):
        B.member_entry(name, size=1, sha256=H)


@pytest.mark.parametrize("a,b", [
    ("a.txt", "\u0430.txt"),          # Cyrillic а twin
    ("cafe.txt", "café.txt"),         # diacritic twin
    ("o.txt", "\u03bf.txt"),          # Greek omicron twin
    ("data/x.txt", "data/\u0445.txt"),
])
def test_bundle_unicode_twin_members_refused(a, b):
    members = [{"name": a, "size": 1, "sha256": H},
               {"name": b, "size": 1, "sha256": H}]
    with pytest.raises((TypeError, ValueError)):
        B.bundle_manifest(members, created_by="goldenswing")


def test_bundle_checksum_and_dir_dress_refused():
    for size, sha in [(5, EMPTY_H), (5, "0" * 64), (0, H)]:
        with pytest.raises((TypeError, ValueError)):
            B.member_entry("a.txt", size=size, sha256=sha)
    with pytest.raises((TypeError, ValueError)):
        B.member_entry("dir", size=0, sha256=EMPTY_H, is_dir=True)
    # Honest mirrors still pass.
    assert B.member_entry("a.txt", size=0, sha256=EMPTY_H)
    assert B.member_entry("dir/", size=0, sha256=EMPTY_H,
                          is_dir=True)
    assert B.bytes_member("a.txt", b"")["size"] == 0


def test_bundle_created_at_and_total_size_dress_refused():
    member = {"name": "a.txt", "size": 1, "sha256": H}
    for created in (0, -0.0, time.time() + 86400 * 30,
                    4102444800.0):
        with pytest.raises((TypeError, ValueError)):
            B.bundle_manifest([member], created_by="goldenswing",
                              created_at=created)
    honest = B.bundle_manifest(
        [member], created_by="goldenswing",
        created_at=time.time() - 60)
    assert honest["members"][0]["name"] == "a.txt"
    bomb = [{"name": f"f{i}.txt", "size": 10 ** 12, "sha256": H}
            for i in range(10)]
    with pytest.raises((TypeError, ValueError)):
        B.bundle_manifest(bomb, created_by="goldenswing")
    with pytest.raises((TypeError, ValueError)):
        B.member_entry("a.txt", size=10 ** 12, sha256=H)


def _call_bounded(fn, seconds=3.0):
    box = {}

    def run():
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), "call blocked (FIFO dress)"
    if "error" in box:
        raise box["error"]
    return box.get("value")


def test_file_member_symlink_ancestor_hardlink_fifo(tmp_path):
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real = real_dir / "a.txt"
    real.write_text("hello")
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises((TypeError, ValueError, OSError)):
        B.file_member("a.txt", link_dir / "a.txt")
    with pytest.raises((TypeError, ValueError, OSError)):
        B.sha256_file(link_dir / "a.txt")
    hard = tmp_path / "hard.txt"
    os.link(real, hard)
    with pytest.raises((TypeError, ValueError, OSError)):
        B.file_member("hard.txt", hard)
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises((TypeError, ValueError, OSError)):
        _call_bounded(lambda: B.file_member("pipe", fifo))
    with pytest.raises((TypeError, ValueError, OSError)):
        _call_bounded(lambda: B.sha256_file(fifo))
    os.unlink(hard)
    entry = B.file_member("a.txt", real)
    assert entry["size"] == 5
    assert entry["sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert B.sha256_file(real) == entry["sha256"]


# --- health verdict phrase dissent -----------------------------------------

@pytest.mark.parametrize("reason", [
    "feed is dead", "H4 feed gap: 5 expected bar(s) missing",
    "D1 feed stale", "feed fresh but stale", "not healthy",
    "unhealthy", "feed outage", "no data", "missing bars",
    "data health unknown: now unreadable", "feed offline",
    "partial data", "bars overdue", "feed frozen",
    "", None, 123, b"feed fresh",
])
def test_health_reason_dissent_is_not_healthy(reason):
    assert not DataHealth(True, reason)


@pytest.mark.parametrize("reason", [
    "feed fresh", "ok", "no gap", "gap recovered",
    "not stale", "feed recovered after gap",
])
def test_health_honest_reasons_stay_healthy(reason):
    assert DataHealth(True, reason)


def test_gap_tracker_dissenting_verdict_never_ends_gap(tmp_path):
    tracker = GapTracker(str(tmp_path))
    started = tracker.update(
        DataHealth(False, "gap", h4_gap_bars=2), NOW, 0.0)
    assert started is not None and started.kind == "started"
    event = tracker.update(
        DataHealth(True, "feed is dead, bars missing"),
        NOW + timedelta(hours=1), 0.0)
    assert event is None or event.kind != "ended"
    assert tracker._state["open_gap"] is not None
    ended = tracker.update(
        DataHealth(True, "feed fresh"),
        NOW + timedelta(hours=2), 0.0)
    assert ended is not None and ended.kind == "ended"


# --- backtest export partial / count / mtime dress --------------------------

@pytest.mark.parametrize("extra", [
    {"partial": True}, {"is_partial": True},
    {"complete": False}, {"is_complete": False},
    {"export_complete": False}, {"truncated": True},
    {"completeness": "partial"}, {"status": "incomplete"},
    {"export_status": "truncated"},
    {"meta": {"partial": True}},
    {"trades_count": 999}, {"trade_count": 0},
    {"file_count": 999}, {"member_count": 999},
    {"manifest": {"count": 999}},
    {"mtime": 9999999999}, {"file_mtime": "2099-01-01T00:00:00Z"},
    {"modified": 0}, {"exported": "1970-01-01T00:00:00Z"},
])
def test_export_partial_count_mtime_dress_refused(extra):
    with pytest.raises(ValueError):
        BE.summarize([dict(ROW, **extra)])


@pytest.mark.parametrize("name", [
    ".env", "report.env", "x.pem", "x.key", "id_rsa",
    "credentials.json", "token.txt", "report-token.txt",
    "a-secret.md", "report.zip", "report.md.exe",
    "report.sh", "report.tar.gz", ".hidden.md",
])
def test_write_report_secret_archive_filenames_refused(
        tmp_path, name):
    with pytest.raises(ValueError):
        BE.write_report([dict(ROW)], tmp_path / name)
    assert not (tmp_path / name).exists()


def test_export_honest_fields_and_registry_names_clean(tmp_path):
    honest = dict(
        ROW, pin_bar=3, sweep_index=2, planned_targets=[1.5],
        margin_used=5.0, margin_free=95.0,
        currency_pair="XAUUSD", stop_loss=2600.0,
        note="<redacted>", token_count=5, fencing_token=3,
        session_name="london", session_index=1)
    summary = BE.summarize([honest])
    assert summary["trades"] == 1
    path, _ = BE.write_report([honest], tmp_path / "report.md")
    assert "trades: 1" in path.read_text()
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    rows = [dict(ROW, playbook=name, trade_id=i)
            for i, name in enumerate(PLAYBOOK_NAMES)]
    assert BE.summarize(rows)["trades"] == 139


# --- manifest-base second voices --------------------------------------------

def _bundle(tmp_path, manifest_base):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "a.txt").write_text("hello")
    return C.build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="x",
        files=[data / "a.txt"], data_dir=data,
        manifest_base=manifest_base,
        results_md_fn=lambda m: "ok")


@pytest.mark.parametrize("base", [
    {"file_count": 999}, {"member_count": 0},
    {"complete": True, "partial": True}, {"partial": True},
    {"is_complete": False}, {"truncated": True},
    {"sha256": "0" * 64}, {"checksum": "deadbeef"},
    {"created_at": 0}, {"exported_at": "2099-01-01T00:00:00Z"},
    {"harvested_utc": "1970-01-01T00:00:00+00:00"},
    {"health": "feed is dead"}, {"feed_status": "dead"},
    {"files": [{"arcname": "fake.txt", "bytes": 1}]},
    {"skipped": []}, {"fallback_slim": True},
    {"zip_bytes": 123}, {"zip_name": "fake.zip"},
])
def test_manifest_base_claim_dress_refused(tmp_path, base):
    with pytest.raises((TypeError, ValueError)):
        _bundle(tmp_path, dict(base))


def test_manifest_honest_keys_and_composed_bundle_clean(tmp_path):
    base = {"scope": "all", "token_count": 5,
            "fencing_token": 3, "pin_bar": 2,
            "session_name": "london", "sweep_index": 1,
            "planned_targets": [1.5], "margin_used": 5.0,
            "currency_pair": "XAUUSD", "stop_loss": 2600.0,
            "note": "<redacted>",
            "harvested_utc": datetime.now(UTC).isoformat()}
    zip_path, manifest = _bundle(tmp_path, base)
    assert manifest["files"][0]["arcname"] == "a.txt"
    assert manifest["zip_bytes"] == zip_path.stat().st_size
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert names[-1] == B.BUNDLE_MANIFEST_NAME
        contract = json.loads(zf.read(B.BUNDLE_MANIFEST_NAME))
        recorded = {m["name"]: m for m in contract["members"]}
        assert set(recorded) == set(names) - {B.BUNDLE_MANIFEST_NAME}
        for name, member in recorded.items():
            blob = zf.read(name)
            assert member["size"] == len(blob)
            assert member["sha256"] == hashlib.sha256(
                blob).hexdigest()
    health = check_data_health(
        datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        datetime(2026, 12, 14, 22, 0, tzinfo=UTC), NOW)
    assert health and health.reason == "feed fresh"
