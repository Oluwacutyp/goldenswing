"""Retention key-map + keyless archive + identity transplant."""
import copy
import hashlib
import json
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    identity_key_map, make_key_rebind_proof)
from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index)
from goldenswing.execution.terminal_snapshot_retention import (
    plan_retention, verify_retention_plan)
from goldenswing.execution.terminal_snapshot_runbook import (
    verify_bundle)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
OLD = "old-identity-key-0123456789abcdef00"
NEW = "new-identity-key-0123456789abcdef00"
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
    # Rehash unkeyed checksums only (no key-holder HMACs):
    # receipt binding HMAC goes stale unless caller fixes it.
    receipt, manifest = kept["receipt"], kept["manifest"]
    receipt["snapshot_hash"] = _hash(kept["snapshot"])
    receipt["receipt_hash"] = _hash({
        k: v for k, v in receipt.items()
        if k != "receipt_hash" and k not in (
            "manifest_hash", "manifest_binding_hash",
            "receipt_binding_hmac", "key_id",
            "receipt_binding_version")})
    manifest["producer_receipt_hash"] = receipt["receipt_hash"]
    manifest["manifest_hash"] = _hash({
        k: v for k, v in manifest.items()
        if k != "manifest_hash"})
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    return kept


def _fix_receipt_hmac(kept, key):
    import hmac as _hmac
    receipt, manifest = kept["receipt"], kept["manifest"]
    receipt["key_id"] = manifest.get("key_id")
    receipt["receipt_binding_version"] = 2
    receipt["receipt_binding_hmac"] = _hmac.new(
        key.encode(),
        f"goldenswing-terminal-receipt-binding-v2:"
        f"{receipt['key_id']}:{receipt['receipt_hash']}"
        f":{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    return kept


def rotated_archive():
    demo = _fix_receipt_hmac(forged(NOW, 0, OLD), OLD)
    demo_new = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=1), 0, NEW), NEW)
    real = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=2), 2, NEW), NEW)
    proof = make_key_rebind_proof(
        old_key=OLD, new_key=NEW, environment="demo",
        symbol="XAUUSD",
        old_login_hmac=demo["manifest"]["account"]["login_hmac"],
        old_server_hmac=demo["manifest"]["terminal"]["server_hmac"],
        new_login_hmac=demo_new["manifest"]["account"]["login_hmac"],
        new_server_hmac=demo_new["manifest"]["terminal"]["server_hmac"],
        old_bundle_hash="a" * 64, new_bundle_hash="b" * 64,
        rebound_at=NOW.isoformat())
    # Old demo -> new demo is a generation transition
    # within demo (rebind-covered); real binds to the
    # fresh new-generation demo.
    return [demo, demo_new, real], proof


def test_keyless_archive_blocked_never_complete():
    bundles, _ = rotated_archive()
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3))
    assert verdict["status"] == "blocked"
    assert "archive_identity_key_required" in \
        verdict["blocked_findings"]
    assert "identity_key_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False


def test_rotated_retention_plan_with_key_map():
    bundles, proof = rotated_archive()
    key_map = identity_key_map(NEW, OLD)
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=NEW, identity_keys=key_map)
    plan = plan_retention(
        bundles, index=index, now=NOW + timedelta(days=30),
        policy={"max_age_seconds": 86400},
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert plan["status"] == "complete", plan["findings"]
    verify = verify_retention_plan(
        plan, bundles, index=index,
        now=NOW + timedelta(days=30), identity_key=NEW,
        identity_keys=key_map, rebind_proofs=[proof])
    assert verify["status"] == "complete", verify["findings"]
    # Active key only: old generation blocks by name.
    blocked = plan_retention(
        bundles, index=index, now=NOW + timedelta(days=30),
        policy={"max_age_seconds": 86400}, identity_key=NEW)
    assert blocked["status"] != "complete"
    assert blocked["counts"]["actionable_prune_candidate"] == 0
    # Keyless: never actionable.
    keyless = plan_retention(
        bundles, index=index, now=NOW + timedelta(days=30),
        policy={"max_age_seconds": 86400})
    assert keyless["status"] != "complete"
    assert keyless["counts"]["actionable_prune_candidate"] == 0


def test_map_only_never_complete_or_actionable():
    bundles, proof = rotated_archive()
    key_map = identity_key_map(NEW, OLD)
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_keys=key_map, rebind_proofs=[proof])
    assert verdict["status"] == "blocked"
    assert "archive_identity_key_required" in \
        verdict["blocked_findings"]


def test_identity_transplant_environment_flip_inconsistent():
    bundles, _ = rotated_archive()
    demo = copy.deepcopy(bundles[0])
    demo["manifest"]["account"]["environment"] = "real"
    demo["manifest"]["manifest_hash"] = _hash({
        k: v for k, v in demo["manifest"].items()
        if k != "manifest_hash"})
    demo["receipt"]["manifest_hash"] = \
        demo["manifest"]["manifest_hash"]
    demo["receipt"]["manifest_binding_hash"] = _hash({
        "receipt_hash": demo["receipt"]["receipt_hash"],
        "manifest_hash": demo["manifest"]["manifest_hash"]})
    _fix_receipt_hmac(demo, OLD)  # even key-holder receipt fix
    verdict = verify_bundle(
        demo, now=NOW, identity_key=OLD)
    assert verdict["status"] == "inconsistent"
    assert any("identity_binding_mismatch" in f
               for f in verdict["inconsistent_findings"])
    assert verdict["live_allowed"] is False
