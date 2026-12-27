"""Archive index symbol-spec binding: name is not the spec.

Same exact symbol name at digits 2/point 0.01 vs digits
3/point 0.001 reprices friction 10x. The index, demo
binding, continuity, adjacency consumer, and proof mint
must all see the quoting spec, not just the name.
Forecast BLOCKED, live_allowed=false throughout.
"""
import copy
import hashlib
import hmac
import json
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.execution.terminal_evidence import (
    identity_binding_hmac, identity_key_bytes,
    identity_key_map)
from goldenswing.execution.terminal_rebind_proof import (
    mint_rebind_proof)
from goldenswing.execution.terminal_snapshot import (
    produce_manifest)
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index,
    verified_index_entries)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key-0123456789abcdef"
OLD = "old-identity-key-0123456789abcdef00"
NEW = "new-identity-key-0123456789abcdef00"
Terminal = namedtuple("Terminal", "connected build")
Account = namedtuple(
    "Account",
    "login server balance equity margin_free currency "
    "trade_mode")
Symbol = namedtuple(
    "Symbol",
    "name digits point volume_min volume_max volume_step "
    "trade_mode filling_mode trade_stops_level "
    "trade_freeze_level")
Tick = namedtuple("Tick", "bid ask time")


class FakeMT5:
    __name__ = "MetaTrader5"

    def __init__(self, at, trade_mode=0, digits=2,
                 point=0.01):
        self.terminal = Terminal(True, 4755)
        self.account = Account(123456, "Broker", 10000.0,
                               10010.0, 9990.0, "USD",
                               trade_mode)
        self.symbol = Symbol("XAUUSD", digits, point, 0.01,
                             50.0, 0.01, 4, 2, 0, 0)
        self.tick = Tick(2650.10, 2650.40,
                         at.timestamp() - 30)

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


def forged(at, trade_mode=0, key=KEY, digits=2, point=0.01):
    result = produce_manifest(
        FakeMT5(at, trade_mode, digits, point),
        symbol="XAUUSD", identity_key=key, now=at)
    kept = {"manifest": result["manifest"],
            "receipt": result["receipt"],
            "snapshot": result["snapshot"]}
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    return rehash(kept, key)


def rehash(kept, key=KEY):
    kept = copy.deepcopy(kept)
    manifest, receipt = kept["manifest"], kept["receipt"]
    receipt["snapshot_hash"] = _hash(kept["snapshot"])
    receipt["receipt_hash"] = _hash({
        k: v for k, v in receipt.items()
        if k != "receipt_hash" and k not in (
            "manifest_hash", "manifest_binding_hash",
            "receipt_binding_hmac", "key_id",
            "receipt_binding_version")})
    manifest["producer_receipt_hash"] = \
        receipt["receipt_hash"]
    _kb, _ = identity_key_bytes(key)
    manifest["identity_binding_hmac"] = \
        identity_binding_hmac(
            _kb,
            environment=manifest["account"]["environment"],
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
    receipt["key_id"] = manifest.get("key_id")
    receipt["receipt_binding_version"] = 2
    receipt["receipt_binding_hmac"] = hmac.new(
        key.encode(),
        f"goldenswing-terminal-receipt-binding-v2:"
        f"{receipt['key_id']}:{receipt['receipt_hash']}"
        f":{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    return kept


def demo_real(demo_digits=2, demo_point=0.01,
              real_digits=2, real_point=0.01):
    return [forged(NOW, 0, digits=demo_digits,
                   point=demo_point),
            forged(NOW + timedelta(hours=2), 2,
                   digits=real_digits, point=real_point)]


def rehash_index(index):
    index = copy.deepcopy(index)
    prev = None
    for entry in index["entries"]:
        entry["prev_entry_hash"] = prev
        entry["entry_hash"] = _hash({
            k: v for k, v in entry.items()
            if k != "entry_hash"})
        prev = entry["entry_hash"]
    index["head_entry_hash"] = prev
    index["index_hash"] = _hash({
        k: v for k, v in index.items()
        if k != "index_hash"})
    return index


def test_index_binds_spec_and_audit_surfaces_it():
    bundles = demo_real()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert [(e["symbol"], e["symbol_digits"],
             e["symbol_point"]) for e in index["entries"]] \
        == [("XAUUSD", 2, 0.01)] * 2
    verdict = audit_archive(
        bundles, index=index,
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert verdict["symbol_specs"] == [{
        "symbol_base": "XAUUSD", "symbol_digits": 2,
        "symbol_point": 0.01}]
    assert verdict["entries"][0]["symbol_digits"] == 2
    assert "symbol_spec" in \
        verdict["demo_first"]["binding"]
    assert verdict["live_allowed"] is False


def test_index_spec_tamper_and_malformed_inconsistent():
    bundles = demo_real()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    tampered = copy.deepcopy(index)
    tampered["entries"][1]["symbol_digits"] = 3
    tampered["entries"][1]["symbol_point"] = 0.001
    verdict = audit_archive(
        bundles, index=rehash_index(tampered),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("symbol_digits_mismatch" in f
               for f in verdict["findings"])
    assert any("symbol_point_mismatch" in f
               for f in verdict["findings"])
    for field, value in (("symbol_digits", True),
                         ("symbol_digits", 9),
                         ("symbol_point", -0.01),
                         ("symbol_point", "0.01")):
        bad = copy.deepcopy(index)
        bad["entries"][0][field] = value
        bad = rehash_index(bad)
        verdict = audit_archive(
            bundles, index=bad,
            now=NOW + timedelta(hours=3), identity_key=KEY)
        assert verdict["status"] == "inconsistent", field
        assert any("symbol_spec_malformed" in f
                   for f in verdict["findings"]), field
        with pytest.raises(ValueError):
            verified_index_entries(
                bad, now=NOW + timedelta(hours=3))


def test_legacy_specless_index_dual_accepts_lone_refuses():
    bundles = demo_real()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    legacy = copy.deepcopy(index)
    for entry in legacy["entries"]:
        del entry["symbol_digits"]
        del entry["symbol_point"]
        del entry["identity_binding_version"]
        del entry["demo_identity_binding_version"]
    verdict = audit_archive(
        bundles, index=rehash_index(legacy),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert "index_symbol_spec_unbound_legacy" in \
        verdict["owed"]
    assert verdict["index"][
        "symbol_spec_bound_entries"] == 0
    lone = copy.deepcopy(index)
    for entry in lone["entries"]:
        del entry["symbol_point"]
    verdict = audit_archive(
        bundles, index=rehash_index(lone),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("keys_mismatch" in f
               for f in verdict["findings"])


def test_spec_drift_same_name_blocks_demo_and_continuity():
    bundles = demo_real(real_digits=3, real_point=0.001)
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert "symbol_spec_changed_in_archive:XAUUSD" in \
        verdict["blocked_findings"]
    assert any("demo_proof_symbol_digits_mismatch" in f
               for f in verdict["blocked_findings"])
    assert any("demo_proof_symbol_point_mismatch" in f
               for f in verdict["blocked_findings"])
    assert verdict["demo_first"]["satisfied"] is False
    assert len(verdict["symbol_specs"]) == 2
    # Identity-change declaration never waives spec.
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=KEY, allow_demo_identity_change=True)
    assert verdict["status"] == "blocked"
    assert "symbol_spec_changed_in_archive:XAUUSD" in \
        verdict["blocked_findings"]


def test_unknown_spec_mixed_beside_known_blocks():
    bundles = demo_real()
    stripped = copy.deepcopy(bundles[1])
    stripped["manifest"]["symbol"]["digits"] = None
    stripped["manifest"]["symbol"]["point"] = None
    stripped["snapshot"]["symbol"]["digits"] = None
    stripped["snapshot"]["symbol"]["point"] = None
    bundles[1] = rehash(stripped)
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] != "complete"
    assert "symbol_spec_unknown_in_archive:XAUUSD" in \
        verdict["blocked_findings"]
    assert any("demo_proof_unbound:symbol_digits_absent"
               in f for f in verdict["blocked_findings"])


def test_expected_spec_binds_and_pair_validated():
    bundles = demo_real()
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=KEY, expected_symbol="XAUUSD",
        expected_symbol_digits=2,
        expected_symbol_point=0.01)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=KEY, expected_symbol_digits=3,
        expected_symbol_point=0.001)
    assert verdict["status"] == "blocked"
    assert any("symbol_spec_mismatch_expected" in f
               for f in verdict["blocked_findings"])
    with pytest.raises(ValueError):
        audit_archive(bundles, identity_key=KEY,
                      expected_symbol_digits=2)
    with pytest.raises(ValueError):
        audit_archive(bundles, identity_key=KEY,
                      expected_symbol_digits=2,
                      expected_symbol_point=0.001)
    with pytest.raises(ValueError):
        audit_archive(bundles, identity_key=KEY,
                      expected_symbol_digits=True,
                      expected_symbol_point=0.01)


def test_mint_and_adjacency_refuse_spec_drift():
    demo_old = forged(NOW, 0, key=OLD)
    demo_new = forged(NOW + timedelta(hours=1), 0, key=NEW,
                      digits=3, point=0.001)
    with pytest.raises(
            ValueError, match="rebind_symbol_spec_mismatch"):
        mint_rebind_proof(
            demo_old, demo_new, old_key=OLD, new_key=NEW,
            rebound_at=(NOW + timedelta(
                minutes=30)).isoformat())
    # Consumer side: a /2 proof minted over matching spec
    # presented against a spec-drifted archive index
    # refuses by name, never covers.
    demo_new_same = forged(NOW + timedelta(hours=1), 0,
                           key=NEW)
    bundles = [demo_old, demo_new_same]
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=NEW, identity_keys=identity_key_map(
            NEW, OLD))
    proof = mint_rebind_proof(
        demo_old, demo_new_same, old_key=OLD, new_key=NEW,
        rebound_at=(NOW + timedelta(minutes=30)).isoformat(),
        archive_index=index,
        now=NOW + timedelta(hours=3))
    legacy = copy.deepcopy(index)
    for entry in legacy["entries"]:
        del entry["symbol_digits"]
        del entry["symbol_point"]
        del entry["identity_binding_version"]
        del entry["demo_identity_binding_version"]
    legacy = rehash_index(legacy)
    # Adjacency binds the exact index hash; legacy index
    # is a different index, so mint against it refuses
    # spec-unbound at the entry agreement check.
    with pytest.raises(ValueError):
        mint_rebind_proof(
            demo_old, demo_new_same, old_key=OLD,
            new_key=NEW,
            rebound_at=(NOW + timedelta(
                minutes=30)).isoformat(),
            archive_index=legacy,
            now=NOW + timedelta(hours=3))
    verdict = audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert not any("symbol_spec" in f
                   for f in verdict["findings"]), \
        verdict["findings"]


def test_variant_spelling_cannot_launder_spec_change():
    # XAUUSD digits2 demo -> XAUUSD.m digits3 real: same
    # base, different variant and spec. Per-base spec
    # continuity blocks even though variant change alone
    # is policy-allowable downstream.
    demo = forged(NOW, 0)
    real = forged(NOW + timedelta(hours=2), 2, digits=3,
                  point=0.001)
    real["manifest"]["symbol"]["name"] = "XAUUSD.m"
    real["snapshot"]["symbol"]["name"] = "XAUUSD.m"
    real = rehash(real)
    verdict = audit_archive(
        [demo, real], now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] != "complete"
    assert "symbol_spec_changed_in_archive:XAUUSD" in \
        verdict["blocked_findings"]


def test_era_pinning_and_int_point_refused():
    bundles = demo_real()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    # Spec-present without key_id is no producer era.
    stripped = copy.deepcopy(index)
    for entry in stripped["entries"]:
        del entry["key_id"]
    verdict = audit_archive(
        bundles, index=rehash_index(stripped),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("keys_mismatch" in f
               for f in verdict["findings"])
    # Int point hashes differently from float point.
    int_point = copy.deepcopy(index)
    for entry in int_point["entries"]:
        entry["symbol_digits"] = 0
        entry["symbol_point"] = 1
    verdict = audit_archive(
        bundles, index=rehash_index(int_point),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("symbol_spec_malformed" in f
               for f in verdict["findings"])


def test_point_tolerance_neighbour_is_one_spec():
    bundles = demo_real(demo_point=0.010000001)
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert index["entries"][0]["symbol_point"] == 0.01
    verdict = audit_archive(
        bundles, index=index,
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]


def test_policy_expected_spec_continuity_and_health():
    from goldenswing.execution.terminal_continuity import (
        legacy_policy_filled, monitor_continuity,
        normalize_continuity_policy)
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    bundles = demo_real(real_digits=3, real_point=0.001)
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    policy = {"expected_symbol": "XAUUSD",
              "expected_symbol_digits": 2,
              "expected_symbol_point": 0.01,
              "allow_symbol_variant_change": True}
    receipt = monitor_continuity(
        bundles, index=index,
        now=NOW + timedelta(hours=3), policy=policy,
        identity_key=KEY)
    assert receipt["status"] == "blocked"
    assert any("symbol_spec" in f
               for f in receipt["blocked_findings"])
    health = score_terminal_health(
        bundles, index=index,
        now=NOW + timedelta(hours=3), policy=policy,
        identity_key=KEY)
    drift = next(c for c in health["components"]
                 if c["name"] == "identity_drift")
    assert drift["grade"] == "critical"
    assert any("symbol_spec" in f
               for f in drift["findings"])
    # Legacy policy shapes fill exact defaults.
    current = normalize_continuity_policy()
    legacy = {k: v for k, v in current.items()
              if k not in ("expected_symbol_digits",
                           "expected_symbol_point")}
    filled = legacy_policy_filled(legacy)
    assert filled["expected_symbol_digits"] is None
    assert filled["expected_symbol_point"] is None
    with pytest.raises(ValueError):
        normalize_continuity_policy(
            {"expected_symbol_digits": 2})
    with pytest.raises(ValueError):
        normalize_continuity_policy(
            {"expected_symbol_digits": 2,
             "expected_symbol_point": 0.001})
