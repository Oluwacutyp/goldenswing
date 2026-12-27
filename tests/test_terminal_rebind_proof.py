"""Proof-mint CLI/library + archive index rebuild tooling."""
import copy
import hashlib
import json
import os
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from goldenswing.execution.terminal_evidence import (
    identity_binding_hmac, identity_key_bytes,
    identity_key_map, verify_demo_key_rebind_proof,
    verify_key_rebind_proof)
from goldenswing.execution.terminal_rebind_proof import (
    mint_rebind_proof)
from goldenswing.execution.terminal_snapshot import (
    produce_manifest)
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index, rebind_covers)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
OLD = "old-identity-key-0123456789abcdef00"
NEW = "new-identity-key-0123456789abcdef00"
ROOT = Path(__file__).resolve().parents[1]
Terminal = namedtuple("Terminal", "connected build")
Account = namedtuple(
    "Account",
    "login server balance equity margin_free currency trade_mode")
Symbol = namedtuple(
    "Symbol",
    "name digits point volume_min volume_max volume_step "
    "trade_mode filling_mode trade_stops_level trade_freeze_level")
Tick = namedtuple("Tick", "bid ask time")


class FakeMT5:
    __name__ = "MetaTrader5"

    def __init__(self, at, trade_mode=0):
        self.terminal = Terminal(True, 4755)
        self.account = Account(123456, "Broker", 10000.0,
                               10010.0, 9990.0, "USD", trade_mode)
        self.symbol = Symbol("XAUUSD", 2, 0.01, 0.01, 50.0,
                             0.01, 4, 2, 0, 0)
        self.tick = Tick(2650.10, 2650.40, at.timestamp() - 30)

    def initialize(self, **kw):
        return True

    def shutdown(self):
        return None

    def terminal_info(self):
        return self.terminal

    def account_info(self):
        return self.account

    def symbol_info(self, symbol):
        return self.symbol

    def symbol_select(self, symbol, enable):
        return True

    def symbol_info_tick(self, symbol):
        return self.tick

    def positions_get(self):
        return ()

    def orders_get(self):
        return ()

    def last_error(self):
        return (1, "ok")


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def forged(at, trade_mode, key):
    result = produce_manifest(
        FakeMT5(at, trade_mode), symbol="XAUUSD",
        identity_key=key, now=at)
    kept = {"manifest": result["manifest"],
            "receipt": result["receipt"],
            "snapshot": result["snapshot"]}
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    receipt, manifest = kept["receipt"], kept["manifest"]
    receipt["snapshot_hash"] = _hash(kept["snapshot"])
    receipt["receipt_hash"] = _hash({
        k: v for k, v in receipt.items()
        if k != "receipt_hash" and k not in (
            "manifest_hash", "manifest_binding_hash",
            "receipt_binding_hmac", "key_id",
            "receipt_binding_version")})
    manifest["producer_receipt_hash"] = receipt["receipt_hash"]
    _kb, _ = identity_key_bytes(key)
    manifest["identity_binding_hmac"] = identity_binding_hmac(
        _kb, environment=manifest["account"]["environment"],
        symbol=manifest["symbol"]["name"],
        login_hmac=manifest["account"]["login_hmac"],
        server_hmac=manifest["terminal"]["server_hmac"],
        key_id=manifest["key_id"],
        currency=manifest["account"]["currency"],
        terminal_build=manifest["terminal"]["build"],
        source=manifest["source"],
        captured_at=manifest["captured_at"],
        producer_receipt_hash=manifest[
            "producer_receipt_hash"],
            symbol_digits=(manifest.get("symbol") or {}).get("digits"),
            symbol_point=(manifest.get("symbol") or {}).get("point"))
    manifest["manifest_hash"] = _hash({
        k: v for k, v in manifest.items()
        if k != "manifest_hash"})
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    import hmac as _hmac
    receipt["key_id"] = manifest.get("key_id")
    receipt["receipt_binding_version"] = 2
    receipt["receipt_binding_hmac"] = _hmac.new(
        key.encode(),
        f"goldenswing-terminal-receipt-binding-v2:"
        f"{receipt['key_id']}:{receipt['receipt_hash']}"
        f":{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    return kept


def bundles():
    demo_old = forged(NOW, 0, OLD)
    demo_new = forged(NOW + timedelta(hours=1), 0, NEW)
    real_new = forged(NOW + timedelta(hours=2), 2, NEW)
    return demo_old, demo_new, real_new


def test_mint_same_env_derives_and_covers():
    demo_old, demo_new, _ = bundles()
    proof = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(minutes=30)).isoformat())
    assert proof["schema"] == \
        "goldenswing-identity-key-rebind/1"
    assert proof["live_allowed"] is False
    assert verify_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))
    # /1 carries no adjacency: archive consumer blocks it
    # by name (no permanent opt-out), re-mint /2 owed.
    verdict = audit_archive(
        [demo_old, demo_new],
        now=NOW + timedelta(hours=3), identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert "rebind_adjacency_unbound_not_actionable" in \
        verdict["blocked_findings"]
    assert "rebind_adjacency_remint_owed" in verdict["owed"]


def test_mint_same_env_rebound_endpoint_covers():
    demo_old, demo_new, _ = bundles()
    # Two-proof recap sequence: rebound_at == recap capture
    # is inclusive for same-environment cover.
    proof = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(hours=1)).isoformat())
    assert verify_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))


def test_mint_demo_schema():
    demo_old, _, real_new = bundles()
    proof = mint_rebind_proof(
        demo_old, real_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(hours=1)).isoformat(),
        demo=True)
    assert proof["old_environment"] == "demo"
    assert proof["new_environment"] == "real"
    assert verify_demo_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))


def test_mint_refusals_named():
    demo_old, demo_new, real_new = bundles()
    mid = (NOW + timedelta(minutes=30)).isoformat()
    # Environment mismatch without --demo names the flag.
    with pytest.raises(ValueError, match="use_demo"):
        mint_rebind_proof(
            demo_old, real_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(hours=1)).isoformat())
    # Demo schema on same-environment bundles refuses.
    with pytest.raises(ValueError, match="demo_to_real"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid, demo=True)
    # Rebound outside the capture window refuses.
    with pytest.raises(ValueError, match="not_between"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(hours=5)).isoformat())
    # Swapped keys: generation mismatch, never reversed mint.
    with pytest.raises(ValueError, match="generation_mismatch"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=NEW, new_key=OLD,
            rebound_at=mid)
    # Legacy unlabelled bundle cannot be pinned.
    legacy = copy.deepcopy(demo_old)
    del legacy["manifest"]["key_id"]
    with pytest.raises(ValueError, match="unlabelled"):
        mint_rebind_proof(
            legacy, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid)
    # Receipt generation disagreeing with manifest refuses.
    split = copy.deepcopy(demo_new)
    split["receipt"]["key_id"] = \
        demo_old["manifest"]["key_id"]
    with pytest.raises(ValueError, match="receipt_key_id"):
        mint_rebind_proof(
            demo_old, split, old_key=OLD, new_key=NEW,
            rebound_at=mid)


def test_mint_spliced_identity_refused():
    demo_old, demo_new, _ = bundles()
    spliced = copy.deepcopy(demo_new)
    # Copy old identity HMACs into the new bundle and
    # rehash the unkeyed checksums: extraction-only minting
    # would dual-sign this; capture verification refuses.
    spliced["manifest"]["account"]["login_hmac"] = \
        demo_old["manifest"]["account"]["login_hmac"]
    spliced["manifest"]["manifest_hash"] = _hash({
        k: v for k, v in spliced["manifest"].items()
        if k != "manifest_hash"})
    with pytest.raises(ValueError, match="not_verified|copied"):
        mint_rebind_proof(
            demo_old, spliced, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(minutes=30)).isoformat())


def _run_cli(tmp_path, args, env_extra=None):
    env = dict(os.environ)
    env["GS_TERMINAL_PREV_IDENTITY_KEY"] = OLD
    env["GS_TERMINAL_IDENTITY_KEY"] = NEW
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_rebind_proof.py"),
         *args], capture_output=True, text=True, env=env,
        cwd=ROOT)


def test_cli_mint_env_only_and_no_overwrite(tmp_path):
    demo_old, demo_new, _ = bundles()
    old_p = tmp_path / "old.json"
    new_p = tmp_path / "new.json"
    out_p = tmp_path / "proof.json"
    old_p.write_text(json.dumps(demo_old))
    new_p.write_text(json.dumps(demo_new))
    args = ["--old-bundle", str(old_p),
            "--new-bundle", str(new_p),
            "--rebound-at",
            (NOW + timedelta(minutes=30)).isoformat(),
            "--out", str(out_p)]
    run = _run_cli(tmp_path, args)
    assert run.returncode == 0, run.stderr
    proof = json.loads(out_p.read_text())
    assert verify_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))
    assert OLD not in run.stdout + run.stderr
    assert NEW not in run.stdout + run.stderr
    # Second mint to the same --out refuses, file untouched.
    before = out_p.read_text()
    run = _run_cli(tmp_path, args)
    assert run.returncode == 2
    assert "out_already_exists" in run.stderr
    assert out_p.read_text() == before
    # Env-name swap refuses by name.
    run = _run_cli(tmp_path, args + [
        "--prev-identity-key-env", "GS_TERMINAL_IDENTITY_KEY"])
    assert run.returncode == 2
    assert "prev_identity_key_env_not_allowed" in run.stderr
    # Missing key refuses; nothing minted.
    env = dict(os.environ)
    env.pop("GS_TERMINAL_PREV_IDENTITY_KEY", None)
    env["GS_TERMINAL_IDENTITY_KEY"] = NEW
    run = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_rebind_proof.py"),
         *args[:-2]], capture_output=True, text=True,
        env=env, cwd=ROOT)
    assert run.returncode == 2
    assert "both_identity_keys_required" in run.stderr


def _archive_cli(tmp_path, args):
    env = dict(os.environ)
    env["GS_TERMINAL_PREV_IDENTITY_KEY"] = OLD
    env["GS_TERMINAL_IDENTITY_KEY"] = NEW
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_archive.py"),
         *args], capture_output=True, text=True, env=env,
        cwd=ROOT)


def test_rebuild_index_drop_change_gates(tmp_path):
    demo_old, demo_new, real_new = bundles()
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "demo-old.json").write_text(json.dumps(demo_old))
    (archive / "demo-new.json").write_text(json.dumps(demo_new))
    proof = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(minutes=30)).isoformat())
    proof_p = tmp_path / "proof.json"
    proof_p.write_text(json.dumps(proof))
    index_p = archive / "index.json"
    run = _archive_cli(tmp_path, [
        "--archive-dir", str(archive), "--build-index",
        "--rebind-proof", str(proof_p),
        "--out", str(index_p)])
    assert run.returncode == 0, run.stderr
    # Rebuild with an added bundle: passes, old index kept.
    (archive / "real-new.json").write_text(json.dumps(real_new))
    rebuilt_p = tmp_path / "index2.json"
    run = _archive_cli(tmp_path, [
        "--archive-dir", str(archive), "--rebuild-index",
        "--index", str(index_p), "--out", str(rebuilt_p),
        "--rebind-proof", str(proof_p),
        "--allow-demo-identity-change"])
    assert run.returncode == 0, run.stderr
    assert "added=1" in run.stderr
    assert json.loads(rebuilt_p.read_text())["entry_count"] == 3
    assert json.loads(index_p.read_text())["entry_count"] == 2
    # Drop: removing a bundle refuses unless allowed.
    # Operator swap: superseded index removed by hand, the
    # rebuilt index (outside archive here) is the old index.
    index_p.unlink()
    (archive / "demo-old.json").unlink()
    dropped_p = tmp_path / "index3.json"
    run = _archive_cli(tmp_path, [
        "--archive-dir", str(archive), "--rebuild-index",
        "--index", str(rebuilt_p), "--out", str(dropped_p),
        "--rebind-proof", str(proof_p),
        "--allow-demo-identity-change"])
    assert run.returncode == 2, run.stderr
    assert "rebuild_entry_drop_refused:demo-old.json" \
        in run.stderr
    assert not dropped_p.exists()
    run = _archive_cli(tmp_path, [
        "--archive-dir", str(archive), "--rebuild-index",
        "--index", str(rebuilt_p), "--out", str(dropped_p),
        "--rebind-proof", str(proof_p),
        "--allow-demo-identity-change", "--allow-entry-drop"])
    # Allowed drop rebuilds complete on what remains
    # (demo-new still proves real-new); the drop was named
    # and explicitly allowed, never silent.
    assert run.returncode == 0, run.stderr
    assert json.loads(dropped_p.read_text())["entry_count"] == 2
    # Rebuild without --index/--out refuses by name.
    run = _archive_cli(tmp_path, [
        "--archive-dir", str(archive), "--rebuild-index"])
    assert run.returncode == 2
    assert "requires --index" in run.stderr


def _index(bundles_list):
    return build_archive_index(
        bundles_list, created_at=NOW + timedelta(hours=5),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD))


def test_mint_adjacency_in_index():
    demo_old, demo_new, real_new = bundles()
    mid = (NOW + timedelta(minutes=30)).isoformat()
    index = _index([demo_old, demo_new])
    proof = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=mid, archive_index=index,
        expected_index_hash=index["index_hash"],
        now=NOW + timedelta(hours=5))
    assert verify_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))
    # Anchor mismatch / malformed refuse before minting.
    with pytest.raises(ValueError, match="anchor_mismatch"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid, archive_index=index,
            expected_index_hash="0" * 64,
            now=NOW + timedelta(hours=5))
    with pytest.raises(ValueError, match="requires_archive"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid, expected_index_hash="0" * 64)
    # Tampered index (entry edited, not rehashed) refuses.
    bad = copy.deepcopy(index)
    bad["entries"][0]["symbol"] = "EURUSD"
    with pytest.raises(ValueError, match="archive_index"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid, archive_index=bad,
            now=NOW + timedelta(hours=5))
    # Bundle absent from the index refuses by name.
    with pytest.raises(ValueError, match="not_in_index"):
        mint_rebind_proof(
            demo_old, real_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(hours=1)).isoformat(),
            demo=True, archive_index=index,
            now=NOW + timedelta(hours=5))
    # Intervening same-env capture: not consecutive.
    demo_mid = forged(NOW + timedelta(minutes=30), 0, OLD)
    with pytest.raises(ValueError, match="intervening"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(minutes=45)).isoformat(),
            archive_index=_index([demo_old, demo_mid, demo_new]),
            now=NOW + timedelta(hours=5))
    # Old generation captured after the new bundle: flap.
    demo_late_old = forged(NOW + timedelta(hours=2), 0, OLD)
    with pytest.raises(ValueError, match="old_generation"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid,
            archive_index=_index(
                [demo_old, demo_new, demo_late_old]),
            now=NOW + timedelta(hours=5))
    # Demo schema: recap after real-new is adjacent;
    # recap between demo-old and real-new intervenes.
    demo_recap = forged(NOW + timedelta(hours=3), 0, NEW)
    proof = mint_rebind_proof(
        demo_old, real_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(hours=1)).isoformat(),
        demo=True,
        archive_index=_index([demo_old, real_new, demo_recap]),
        now=NOW + timedelta(hours=5))
    assert verify_demo_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))
    with pytest.raises(ValueError, match="intervening"):
        mint_rebind_proof(
            demo_old, real_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(minutes=30)).isoformat(),
            demo=True,
            archive_index=_index(
                [demo_old, demo_new, real_new]),
            now=NOW + timedelta(hours=5))


def test_cli_adjacency_flags(tmp_path):
    demo_old, demo_new, _ = bundles()
    index = _index([demo_old, demo_new])
    old_p = tmp_path / "old.json"
    new_p = tmp_path / "new.json"
    index_p = tmp_path / "index.json"
    out_p = tmp_path / "proof.json"
    old_p.write_text(json.dumps(demo_old))
    new_p.write_text(json.dumps(demo_new))
    index_p.write_text(json.dumps(index))
    args = ["--old-bundle", str(old_p),
            "--new-bundle", str(new_p),
            "--rebound-at",
            (NOW + timedelta(minutes=30)).isoformat(),
            "--archive-index", str(index_p),
            "--expected-index-hash", index["index_hash"],
            "--out", str(out_p)]
    run = _run_cli(tmp_path, args)
    assert run.returncode == 0, run.stderr
    assert "adjacency_in_supplied_index=" in run.stderr
    assert "adjacency_anchor=expected" in run.stderr
    assert OLD not in run.stdout + run.stderr
    # Wrong anchor refuses, nothing written.
    out2 = tmp_path / "proof2.json"
    bad = [a if a != index["index_hash"] else "0" * 64
           for a in args]
    bad[-1] = str(out2)
    run = _run_cli(tmp_path, bad)
    assert run.returncode == 2
    assert "anchor_mismatch" in run.stderr
    assert not out2.exists()
    # Expected hash without an index refuses by name.
    run = _run_cli(tmp_path, [
        "--old-bundle", str(old_p),
        "--new-bundle", str(new_p),
        "--rebound-at",
        (NOW + timedelta(minutes=30)).isoformat(),
        "--expected-index-hash", index["index_hash"]])
    assert run.returncode == 2
    assert "requires_archive_index" in run.stderr


def _rehash(index):
    prev = None
    for entry in index["entries"]:
        entry["prev_entry_hash"] = prev
        entry["entry_hash"] = _hash({
            k: v for k, v in entry.items()
            if k != "entry_hash"})
        prev = entry["entry_hash"]
    index["head_entry_hash"] = prev
    index["index_hash"] = _hash({
        k: v for k, v in index.items() if k != "index_hash"})
    return index


def test_mint_adjacency_breaker_guards():
    demo_old, demo_new, _ = bundles()
    mid = (NOW + timedelta(minutes=30)).isoformat()
    demo_mid = forged(NOW + timedelta(minutes=30), 0, OLD)
    # Suffix-variant symbol intervening still breaks the
    # consumer transition: consecutive-in-env scope.
    index = _index([demo_old, demo_mid, demo_new])
    index["entries"][1]["symbol"] = "XAUUSD.m"
    with pytest.raises(ValueError, match="intervening|rebind"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(minutes=45)).isoformat(),
            archive_index=_rehash(index),
            now=NOW + timedelta(hours=5))
    # Legacy null generation inside the window refuses.
    index = _index([demo_old, demo_mid, demo_new])
    index["entries"][1]["key_id"] = None
    with pytest.raises(ValueError, match="generation_unknown"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(minutes=45)).isoformat(),
            archive_index=_rehash(index),
            now=NOW + timedelta(hours=5))
    # Contest old-generation capture after rebound_at:
    # generation order is global, not env-scoped.
    contest_old = forged(NOW + timedelta(hours=2), 1, OLD)
    with pytest.raises(ValueError, match="old_generation"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid,
            archive_index=_index(
                [demo_old, demo_new, contest_old]),
            now=NOW + timedelta(hours=5))
    # Non-canonical captured_at (offset form) refuses even
    # rehashed: builder emits canonical UTC only.
    index = _index([demo_old, demo_new])
    index["entries"][0]["captured_at"] = \
        "2026-12-26T06:00:00+01:00"
    with pytest.raises(ValueError, match="noncanonical"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=mid, archive_index=_rehash(index),
            now=NOW + timedelta(hours=5))


def test_consumer_checked_adjacency_audit():
    demo_old, demo_new, real_new = bundles()
    mid = (NOW + timedelta(minutes=30)).isoformat()
    index = _index([demo_old, demo_new])
    proof = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=mid, archive_index=index,
        now=NOW + timedelta(hours=5))
    # /2 dual-signs the adjacency binding itself.
    assert proof["schema"] == \
        "goldenswing-identity-key-rebind/2"
    assert proof["adjacency"] == {
        "index_hash": index["index_hash"],
        "head_entry_hash": index["head_entry_hash"],
        "old_sequence": 0, "new_sequence": 1,
        "entry_count": 2}
    assert verify_key_rebind_proof(
        proof, identity_key_map(NEW, OLD))
    tampered = copy.deepcopy(proof)
    tampered["adjacency"]["new_sequence"] = 0
    assert not verify_key_rebind_proof(
        tampered, identity_key_map(NEW, OLD))
    stripped = {k: v for k, v in proof.items()
                if k != "adjacency"}
    assert not verify_key_rebind_proof(
        stripped, identity_key_map(NEW, OLD))
    audit_kw = dict(
        now=NOW + timedelta(hours=6), identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    # Matching index: consumer re-derives adjacency.
    verdict = audit_archive(
        [demo_old, demo_new], index=index, **audit_kw)
    assert verdict["status"] == "complete", verdict
    assert "rebind_adjacency_consumer_checked" in \
        verdict["notes"]
    assert "external_index_anchor_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False
    # No index: /2 never downgrades to /1 cover.
    verdict = audit_archive([demo_old, demo_new], **audit_kw)
    assert verdict["status"] == "blocked"
    assert "rebind_adjacency_index_required_missing" in \
        verdict["blocked_findings"]
    assert "identity_key_generation_changed_in_archive:demo" \
        in verdict["blocked_findings"]
    assert "matching_archive_index_owed" in verdict["owed"]
    # Append-only growth: presented index extends the
    # signed prefix chain, adjacency still consumer-held.
    rebuilt = _index([demo_old, demo_new, real_new])
    verdict = audit_archive(
        [demo_old, demo_new, real_new], index=rebuilt,
        allow_demo_identity_change=True, **audit_kw)
    assert "rebind_adjacency_consumer_checked" in \
        verdict["notes"], verdict
    # Swapped prefix (different kept history): mismatch.
    swapped = _index([demo_old,
                      forged(NOW + timedelta(minutes=30), 0, OLD),
                      demo_new])
    verdict = audit_archive(
        [demo_old, demo_new], index=swapped, **audit_kw)
    assert "rebind_adjacency_index_mismatch" in \
        verdict["blocked_findings"]
    # /1 blocks at the consumer, never adjacency-claimed.
    proof1 = mint_rebind_proof(
        demo_old, demo_new, old_key=OLD, new_key=NEW,
        rebound_at=mid)
    verdict = audit_archive(
        [demo_old, demo_new], index=index,
        now=NOW + timedelta(hours=6), identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof1])
    assert verdict["status"] == "blocked"
    assert "rebind_adjacency_unbound_not_actionable" in \
        verdict["blocked_findings"]
    assert "rebind_adjacency_remint_owed" in verdict["owed"]
    assert "rebind_adjacency_consumer_checked" not in \
        verdict["notes"]


def test_consumer_checked_demo_adjacency_audit():
    demo_old, _, real_new = bundles()
    demo_recap = forged(NOW + timedelta(hours=3), 0, NEW)
    index = _index([demo_old, real_new, demo_recap])
    demo_proof = mint_rebind_proof(
        demo_old, real_new, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(hours=1)).isoformat(),
        demo=True, archive_index=index,
        now=NOW + timedelta(hours=5))
    assert demo_proof["schema"] == \
        "goldenswing-demo-identity-key-rebind/2"
    assert demo_proof["adjacency"]["old_sequence"] == 0
    assert demo_proof["adjacency"]["new_sequence"] == 1
    recap_proof = mint_rebind_proof(
        demo_old, demo_recap, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(hours=3)).isoformat(),
        now=NOW + timedelta(hours=5))
    audit_kw = dict(
        now=NOW + timedelta(hours=6), identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[demo_proof, recap_proof],
        allow_demo_identity_change=True)
    verdict = audit_archive(
        [demo_old, real_new, demo_recap], index=index,
        **audit_kw)
    assert "rebind_adjacency_consumer_checked" in \
        verdict["notes"], verdict
    assert "rebind_adjacency_index_required_missing" not in \
        verdict["blocked_findings"]
    verdict = audit_archive(
        [demo_old, real_new, demo_recap], **audit_kw)
    assert "rebind_adjacency_index_required_missing" in \
        verdict["blocked_findings"]
