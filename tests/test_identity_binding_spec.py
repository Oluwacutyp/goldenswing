"""identity_binding_hmac binds quoting spec, not name only.

Name-only binding let an identity block minted at
digits 2/point 0.01 transplant into a same-name
digits 3/point 0.001 manifest and recompute clean
(10x friction repricing). v3 binds the canonical spec;
v2 dual-accepts owed, never complete/actionable.
Forecast BLOCKED, live_allowed=false throughout.
"""
import copy
from datetime import timedelta

import test_archive_symbol_spec as fx
from goldenswing.execution.terminal_evidence import (
    canonical_symbol_spec, identity_binding_hmac,
    identity_key_bytes)
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index)
from goldenswing.execution.terminal_snapshot_retention import (
    plan_retention)
from goldenswing.execution.terminal_snapshot_runbook import (
    verify_bundle)

NOW, KEY = fx.NOW, fx.KEY


def _ctx(manifest):
    return dict(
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
            "producer_receipt_hash"])


def _fix_hashes(kept, key=KEY):
    # Rehash everything except the binding itself.
    import hashlib
    import hmac
    import json

    def _hash(v):
        return hashlib.sha256(json.dumps(
            v, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode()
        ).hexdigest()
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


def _v2_bundle(kept, key=KEY):
    kept = _fix_hashes(kept, key)
    manifest = kept["manifest"]
    _kb, _ = identity_key_bytes(key)
    manifest["identity_binding_hmac"] = \
        identity_binding_hmac(_kb, **_ctx(manifest))
    return _fix_hashes(kept, key)


def test_canonical_spec_coherent_or_unknown():
    assert canonical_symbol_spec(2, 0.01) == (2, 0.01)
    assert canonical_symbol_spec(3, 0.001) == (3, 0.001)
    # Tolerance neighbour + int point: one spec.
    assert canonical_symbol_spec(2, 0.010000001) == (2, 0.01)
    assert canonical_symbol_spec(0, 1) == (0, 1.0)
    assert canonical_symbol_spec(0, 1.0) == (0, 1.0)
    # Incoherent / garbage: unknown, never verbatim.
    for digits, point in [(2, 0.001), (3, 0.01), (True, 0.1),
                          (2.0, 0.01), (2, "0.01"), (9, 1e-9),
                          (-1, 10.0), (2, float("nan")),
                          (2, float("inf")), (2, 0), (None, None),
                          (2, None), (None, 0.01)]:
        assert canonical_symbol_spec(digits, point) == \
            (None, None), (digits, point)


def test_v3_distinguishes_spec_v2_legacy_exact():
    _kb, _ = identity_key_bytes(KEY)
    base = dict(environment="real", symbol="XAUUSD",
                login_hmac="a" * 64, server_hmac="b" * 64,
                key_id="gsik1-" + "0" * 16, currency="USD",
                terminal_build=4755, source="live_terminal",
                captured_at=NOW.isoformat(),
                producer_receipt_hash="c" * 64)
    v3_d2 = identity_binding_hmac(
        _kb, **base, symbol_digits=2, symbol_point=0.01)
    v3_d3 = identity_binding_hmac(
        _kb, **base, symbol_digits=3, symbol_point=0.001)
    v3_neighbour = identity_binding_hmac(
        _kb, **base, symbol_digits=2,
        symbol_point=0.010000001)
    v3_unknown = identity_binding_hmac(
        _kb, **base, symbol_digits=None, symbol_point=None)
    v2 = identity_binding_hmac(_kb, **base)
    assert len({v3_d2, v3_d3, v3_unknown, v2}) == 4
    assert v3_neighbour == v3_d2
    # Incoherent spec binds as unknown, not verbatim.
    assert identity_binding_hmac(
        _kb, **base, symbol_digits=2,
        symbol_point=0.001) == v3_unknown


def test_spec_transplant_inconsistent():
    # Genuine digits-2 bundle; splice its identity binding
    # into a same-name digits-3 manifest (all else rehashed
    # by the key holder except the binding).
    donor = fx.forged(NOW, 2, digits=2, point=0.01)
    target = fx.forged(NOW, 2, digits=3, point=0.001)
    target["manifest"]["identity_binding_hmac"] = \
        donor["manifest"]["identity_binding_hmac"]
    target = _fix_hashes(target)
    # producer_receipt_hash moved under _fix_hashes, so also
    # prove the pure spec leg: rebind target ctx at donor
    # spec, verify must name mismatch, not owed.
    _kb, _ = identity_key_bytes(KEY)
    target["manifest"]["identity_binding_hmac"] = \
        identity_binding_hmac(
            _kb, **_ctx(target["manifest"]),
            symbol_digits=2, symbol_point=0.01)
    target = _fix_hashes(target)
    verdict = verify_bundle(
        target, now=NOW + timedelta(minutes=5),
        identity_key=KEY)
    assert verdict["status"] == "inconsistent", verdict
    assert "identity_binding_mismatch:" \
        "identity_binding_hmac" in \
        verdict["inconsistent_findings"]
    assert verdict["live_allowed"] is False


def test_genuine_v3_complete_no_binding_owed():
    bundles = fx.demo_real()
    for kept in bundles:
        verdict = verify_bundle(
            kept, now=NOW + timedelta(hours=3),
            identity_key=KEY)
        assert not any(o.startswith("identity_binding")
                       for o in verdict["owed"]), verdict
        assert verdict["live_allowed"] is False


def test_v2_dual_accept_owed_never_actionable():
    bundles = [_v2_bundle(b) for b in fx.demo_real()]
    verdict = verify_bundle(
        bundles[1], now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] != "inconsistent", verdict
    assert "identity_binding_v2_symbol_spec_unbound" in \
        verdict["owed"]
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    audit = audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert audit["status"] != "complete", audit
    assert "identity_binding_v2_not_actionable" in \
        audit["blocked_findings"]
    plan = plan_retention(
        bundles, index=index, now=NOW + timedelta(days=30),
        policy={"max_age_seconds": 86400},
        identity_key=KEY)
    assert plan["status"] != "complete"
    assert "identity_binding_v2_not_actionable" in \
        plan["blocked_findings"]
    assert plan["counts"][
        "actionable_prune_candidate"] == 0
    assert plan["live_allowed"] is False


def test_v2_delivery_mapping_named():
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            rotation_finding_class)
    assert rotation_finding_class(
        "identity_binding_v2_symbol_spec_unbound") == \
        "identity_binding_v2_not_actionable"
    assert rotation_finding_class(
        "identity_binding_v2_not_actionable") == \
        "identity_binding_v2_not_actionable"


def test_v2_verdict_blocked_never_complete():
    bundles = [_v2_bundle(b) for b in fx.demo_real()]
    verdict = verify_bundle(
        bundles[1], now=NOW + timedelta(hours=3),
        identity_key=KEY, demo_bundle=bundles[0])
    assert verdict["status"] == "blocked", verdict
    assert verdict["ok"] is False
    assert "identity_binding_v2_not_actionable" in \
        verdict["blocked_findings"]


def test_rebind_mint_refuses_v2():
    import pytest
    from goldenswing.execution.terminal_rebind_proof import (
        mint_rebind_proof)
    old = _v2_bundle(
        fx.forged(NOW, 2, key=fx.OLD), fx.OLD)
    new = fx.forged(NOW + timedelta(hours=2), 2, key=fx.NEW)
    with pytest.raises(
            ValueError,
            match="identity_binding_owed_not_mintable"):
        mint_rebind_proof(
            old, new, old_key=fx.OLD, new_key=fx.NEW,
            rebound_at=NOW + timedelta(hours=1))


def test_huge_int_point_never_crashes():
    assert canonical_symbol_spec(0, 10 ** 5000) == (None, None)
    assert canonical_symbol_spec(2, 10 ** 5000) == (None, None)
    _kb, _ = identity_key_bytes(KEY)
    assert identity_binding_hmac(
        _kb, environment="real", symbol="XAUUSD",
        login_hmac="a" * 64, server_hmac="b" * 64,
        key_id="gsik1-" + "0" * 16,
        symbol_digits=2, symbol_point=10 ** 5000) is not None
