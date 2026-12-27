"""Runbook verifier proof: consistency named, authenticity never.

A forged live-shaped bundle can pass consistency -- that is the
stated honesty bound, tested here so nobody upgrades the claim
by accident.  Live proof remains the host run, demo first.
"""
import copy
import hashlib
import hmac
import json
import os
import subprocess

import pytest
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_snapshot_runbook import (
    runbook, verify_bundle)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key-0123456789abcdef"  # >=32 bytes (#15)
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
Position = namedtuple(
    "Position", "ticket symbol type volume price_open sl tp magic")


class FakeMT5:
    __name__ = "MetaTrader5"  # spoof attempt: still fake

    def __init__(self, **over):
        self.terminal = over.get("terminal", Terminal(True, 4755))
        self.account = over.get("account", Account(
            123456, "Broker-Demo", 10000.0, 10010.0, 9990.0,
            "USD", 0))
        self.symbol = over.get(
            "symbol", Symbol("XAUUSD", 2, 0.01, 0.01, 50.0, 0.01,
                             4, 2, 0, 0))
        self.tick = over.get(
            "tick", Tick(2650.10, 2650.40, NOW.timestamp() - 30))
        self.positions = over.get("positions", (
            Position(11, "XAUUSD", 0, 0.01, 2640.0, 0.0, 0.0, 7),))
        self.orders = over.get("orders", ())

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
        return self.positions

    def orders_get(self):
        return self.orders

    def last_error(self):
        return (1, "ok")


def bundle(fake=None, with_snapshot=False, when=None,
           symbol="XAUUSD", **kw):
    result = produce_manifest(fake or FakeMT5(), symbol=symbol,
                              identity_key=KEY, now=when or NOW,
                              **kw)
    kept = {"manifest": result["manifest"],
            "receipt": result["receipt"]}
    if with_snapshot:
        kept["snapshot"] = result["snapshot"]
    return kept


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


_BINDING_KEYS = ("manifest_hash", "manifest_binding_hash",
                 "receipt_binding_hmac", "key_id",
                 "receipt_binding_version")


def rehash(kept):
    """Recompute every checksum + pair binding (the forgery move).

    Mirrors the #15 bound pair: receipt_hash binds the core
    receipt (binding fields excluded), the manifest carries
    producer_receipt_hash, the receipt carries manifest_hash /
    manifest_binding_hash, and the binding HMAC is recomputed
    with KEY -- i.e. this forger holds the identity key, which
    is exactly the stated honesty bound.  Legit bundles come
    from produce_manifest, never from this helper.
    """
    kept = copy.deepcopy(kept)
    if "snapshot" in kept:
        kept["receipt"]["snapshot_hash"] = _hash(kept["snapshot"])
    manifest = kept["manifest"]
    receipt = kept["receipt"]
    receipt["receipt_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "receipt_hash" and k not in _BINDING_KEYS})
    manifest["producer_receipt_hash"] = receipt["receipt_hash"]
    if manifest.get("identity_binding_hmac") is not None:
        # Key-holder forger also rebinds identity to the
        # (possibly relabelled) source/capture/receipt:
        # v2 binding is no defence against the key holder,
        # only against non-key-holder transplants.
        from goldenswing.execution.terminal_evidence import (
            identity_binding_hmac, identity_key_bytes)
        _kb, _ = identity_key_bytes(KEY)
        _acct = manifest.get("account") or {}
        _term = manifest.get("terminal") or {}
        manifest["identity_binding_hmac"] = \
            identity_binding_hmac(
                _kb, environment=_acct.get("environment"),
                symbol=(manifest.get("symbol") or {}).get(
                    "name"),
                login_hmac=_acct.get("login_hmac"),
                server_hmac=_term.get("server_hmac"),
                key_id=manifest.get("key_id"),
                currency=_acct.get("currency"),
                terminal_build=_term.get("build"),
                source=manifest.get("source"),
                captured_at=manifest.get("captured_at"),
                producer_receipt_hash=manifest[
                    "producer_receipt_hash"],
                    symbol_digits=(manifest.get("symbol") or {}).get("digits"),
                    symbol_point=(manifest.get("symbol") or {}).get("point"))
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    receipt["key_id"] = manifest.get("key_id")
    receipt["receipt_binding_version"] = \
        2 if receipt["key_id"] is not None else 1
    receipt["receipt_binding_hmac"] = hmac.new(
        KEY.encode(),
        f"goldenswing-terminal-receipt-binding-v2:{receipt['key_id']}:{receipt['receipt_hash']}"
        f":{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    return kept


def forged_live(trade_mode=0, when=None, login=123456,
                server="Broker", symbol_name="XAUUSD"):
    """Hand-forge a live-shaped bundle from a rehearsal one."""
    when = when or NOW
    fake = FakeMT5(
        account=Account(login, server, 10000.0, 10010.0, 9990.0,
                        "USD", trade_mode),
        symbol=Symbol(symbol_name, 2, 0.01, 0.01, 50.0, 0.01,
                      4, 2, 0, 0),
        tick=Tick(2650.10, 2650.40, when.timestamp() - 30))
    kept = bundle(fake, with_snapshot=True, when=when,
                  symbol=symbol_name)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    return rehash(kept)


def test_rehearsal_bundle_complete_but_never_live():
    verdict = verify_bundle(bundle(), now=NOW, identity_key=KEY)
    assert verdict["status"] == "complete"
    assert verdict["ok"] is True
    assert verdict["proof_level"] == "rehearsal"
    assert "host_live_capture_owed" in verdict["owed"]
    assert "snapshot_recompute_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False
    live = verify_bundle(bundle(), now=NOW, identity_key=KEY,
                         require_live=True)
    assert live["status"] == "blocked"
    assert live["ok"] is False
    assert any(f.startswith("require_live_not_met")
               for f in live["blocked_findings"])


def test_runbook_demo_before_real_and_no_credential_commands():
    book = runbook()
    ids = [step["id"] for step in book["steps"]]
    assert ids.index("demo_first") < ids.index("read_only_capture")
    assert ids.index("verify_bundle") < ids.index(
        "expiry_and_no_promotion")
    for command in book["commands"].values():
        assert "password" not in command
        assert "--login" not in command
    assert book["live_allowed"] is False
    assert book["promotion_authorized"] is False


def test_tampered_manifest_or_receipt_is_inconsistent():
    kept = bundle()
    kept["manifest"]["account"]["balance"] = 999999.0
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("manifest_hash_mismatch" in f
               for f in verdict["inconsistent_findings"])
    kept = bundle()
    kept["receipt"]["positions_count"] = 5
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "receipt_hash_mismatch" in verdict["inconsistent_findings"]


def test_forbidden_call_and_trade_count_forgery_named():
    kept = bundle()
    kept["receipt"]["calls_made"] = \
        kept["receipt"]["calls_made"] + ["order_send"]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("forbidden_calls")
               for f in verdict["inconsistent_findings"])
    kept = bundle()
    kept["receipt"]["trade_calls_made"] = 1
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert "receipt_trade_calls_not_zero" in \
        verdict["inconsistent_findings"]


def test_call_order_and_missing_capture_calls_named():
    kept = bundle(initialize=True)
    calls = kept["receipt"]["calls_made"]
    assert calls[0] == "initialize" and calls[-1] == "shutdown"
    kept["receipt"]["calls_made"] = calls[1:] + [calls[0]]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert "initialize_not_first_call" in \
        verdict["inconsistent_findings"]
    kept = bundle()
    kept["receipt"]["calls_made"] = [
        c for c in kept["receipt"]["calls_made"]
        if c != "positions_get"]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert any(f.startswith("capture_calls_missing")
               for f in verdict["inconsistent_findings"])


def test_honest_blocked_bundle_is_blocked_not_inconsistent():
    fake = FakeMT5(terminal=Terminal(False, 4755))
    verdict = verify_bundle(bundle(fake), now=NOW, identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["proof_level"] == "blocked"
    assert verdict["inconsistent_findings"] == []
    assert verdict["findings"]


def test_expired_bundle_blocks_named():
    verdict = verify_bundle(
        bundle(), now=NOW + timedelta(seconds=1000),
        identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any(f.startswith("manifest_expired")
               for f in verdict["blocked_findings"])


def test_snapshot_recompute_with_key_and_tamper_named():
    verdict = verify_bundle(bundle(with_snapshot=True), now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "complete"
    assert verdict["proof_scope"] == "snapshot_recomputed"
    kept = bundle(with_snapshot=True)
    kept["snapshot"]["account"]["balance"] = 1.0
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "snapshot_hash_mismatch_receipt" in \
        verdict["inconsistent_findings"]
    assert any(f.startswith("manifest_recompute_mismatch")
               for f in verdict["inconsistent_findings"])
    # Verdict never echoes raw identity from the snapshot.
    assert "123456" not in repr(verdict)
    assert "Broker-Demo" not in repr(verdict)


def test_snapshot_without_key_owes_identity_recompute():
    verdict = verify_bundle(bundle(with_snapshot=True), now=NOW)
    # Keyless identity-bearing bundle is blocked, never
    # complete with unverified HMACs owed only.
    assert verdict["status"] == "blocked"
    assert "identity_key_required" in \
        verdict["blocked_findings"]
    assert "identity_recompute_owed" in verdict["owed"]
    assert verdict["proof_scope"] == \
        "manifest_receipt_consistency_only"


def test_raw_identity_and_secret_keys_outside_snapshot_refused():
    kept = bundle()
    kept["receipt"]["login"] = 123456
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("raw_identity_outside_snapshot")
               for f in verdict["inconsistent_findings"])
    assert "123456" not in repr(verdict["findings"])
    kept = bundle()
    kept["manifest"]["api_token"] = "should-not-be-here"
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert any(f.startswith("secret_shaped_key")
               for f in verdict["inconsistent_findings"])
    assert "should-not-be-here" not in repr(verdict)


def test_environment_gate_and_exact_symbol():
    verdict = verify_bundle(bundle(), now=NOW, identity_key=KEY,
                            expected_environment="real")
    assert verdict["status"] == "blocked"
    assert any(f.startswith("environment_mismatch")
               for f in verdict["blocked_findings"])
    # Exact symbol only: a broker suffix is a different string
    # and no longer agrees with the requested symbol.
    for suffix in ("XAUUSD.m", "XAUUSD-USD", "XAUUSD_raw"):
        fake = FakeMT5(symbol=Symbol(
            suffix, 2, 0.01, 0.01, 50.0, 0.01, 4, 2, 0, 0))
        verdict = verify_bundle(bundle(fake), now=NOW,
                                identity_key=KEY)
        assert verdict["status"] == "inconsistent", suffix
        assert "symbol_mismatch_manifest_receipt" in \
            verdict["inconsistent_findings"]
    kept = bundle()
    kept["receipt"]["symbol"] = "EURUSD"
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert "symbol_mismatch_manifest_receipt" in \
        verdict["inconsistent_findings"]


def test_forged_live_passes_consistency_only_honesty_bound():
    # The bound, stated as a test: unkeyed hashes + self-declared
    # source cannot prove capture authenticity.
    verdict = verify_bundle(forged_live(0), now=NOW,
                            identity_key=KEY, require_live=True,
                            expected_environment="demo")
    assert verdict["status"] == "complete"
    assert verdict["proof_level"] == "live_terminal"
    # Downgraded claim: consistency only, capture not proven.
    assert verdict["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert verdict["capture_authenticity_proven"] is False
    # Forged-live regression: capture authenticity stays owed
    # even when proof_level is live_terminal and ok/complete.
    assert "capture_authenticity_owed" in verdict["owed"]
    assert "authenticity" in verdict["honesty_bound"]
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False


def test_real_live_blocked_until_demo_bundle_reverified():
    real = forged_live(2)
    verdict = verify_bundle(real, now=NOW, identity_key=KEY,
                            require_live=True,
                            expected_environment="real")
    assert verdict["status"] == "blocked"
    assert "demo_first_proof_missing" in verdict["blocked_findings"]
    assert verdict["demo_first"]["satisfied"] is False
    # A random 64-hex hash alone blocks; it is never proof.
    hashed = verify_bundle(real, now=NOW, identity_key=KEY,
                           require_live=True,
                           demo_proof_hash="a" * 64)
    assert hashed["status"] == "blocked"
    assert hashed["ok"] is False
    assert hashed["demo_first"]["satisfied"] is False
    assert hashed["demo_first"]["scope"] == \
        "demo_proof_hash_only_blocked"
    assert "demo_proof_hash_only_not_proof" in \
        hashed["blocked_findings"]
    assert "demo_bundle_reverify_owed" in hashed["owed"]
    # A re-verified complete live demo bundle satisfies it fully.
    full = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=60)))
    assert full["status"] == "complete"
    assert full["demo_first"]["scope"] == \
        "demo_bundle_reverified_bound"
    # Contest is not demo; a rehearsal demo is not live demo.
    contest = verify_bundle(real, now=NOW, identity_key=KEY,
                            demo_bundle=forged_live(1))
    assert contest["status"] == "blocked"
    rehearsal = verify_bundle(real, now=NOW, identity_key=KEY,
                              demo_bundle=bundle())
    assert rehearsal["status"] == "blocked"


def test_incomplete_and_unknown_bundle_shapes_named():
    verdict = verify_bundle({"manifest": bundle()["manifest"]},
                            now=NOW, identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert "bundle_missing_receipt" in verdict["blocked_findings"]
    kept = bundle()
    kept["extra"] = {}
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("bundle_unknown_keys")
               for f in verdict["inconsistent_findings"])
    verdict = verify_bundle("not-a-bundle", now=NOW)
    assert verdict["status"] == "blocked"


def test_nonfinite_and_promotion_claims_named():
    kept = bundle()
    kept["receipt"]["positions_count"] = float("nan")
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("nonfinite_value")
               for f in verdict["inconsistent_findings"])
    kept = bundle()
    kept["manifest"]["promotion_authorized"] = True
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert verdict["promotion_authorized"] is False


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_runbook.py"),
         *argv], capture_output=True, text=True, env=env,
        timeout=15)


def test_cli_runbook_and_verify_exit_codes(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    run = _cli("--runbook")
    assert run.returncode == 0
    assert json.loads(run.stdout)["schema"].endswith("runbook/1")
    kept = bundle()
    manifest = tmp / "manifest.json"
    receipt = tmp / "receipt.json"
    manifest.write_text(json.dumps(kept["manifest"]))
    receipt.write_text(json.dumps(kept["receipt"]))
    # Captured at NOW (2026) -- by wall clock this is stale, so
    # the CLI must block named, never pass an old bundle.
    run = _cli("--manifest", str(manifest),
               "--receipt", str(receipt), "--require-live")
    assert run.returncode == 3
    verdict = json.loads(run.stdout)
    assert verdict["status"] in ("blocked", "inconsistent")
    assert verdict["ok"] is False
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("--bundle", str(bad))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    run = _cli("--bundle", str(tmp / "missing.json"))
    assert run.returncode == 2


def test_garbage_typed_fields_block_named_never_crash():
    for mutate in (
            lambda b: b["manifest"]["account"].update(
                environment={"x": 1}),
            lambda b: b["manifest"].update(source=["live"]),
            lambda b: b["snapshot"].update(source={"x": 1}),
            lambda b: b["receipt"].update(calls_made=[{"x": 1}]),
            lambda b: b["manifest"].update(findings=[{"x": 1}])):
        kept = bundle(with_snapshot=True)
        mutate(kept)
        verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
        assert verdict["status"] in ("blocked", "inconsistent")
        assert verdict["ok"] is False
        json.dumps(verdict)  # verdict stays serializable


def test_demo_chronology_and_binding_enforced():
    real = forged_live(2)
    # Older legit demo (1h before real, past the 900s expiry at
    # verify time) still satisfies: freshness is demo-to-real.
    older = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=3600)))
    assert older["status"] == "complete", older["findings"]
    assert older["demo_first"]["gap_seconds"] == 3600
    # Ancient demo cannot be recycled.
    ancient = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=90000)))
    assert ancient["status"] == "blocked"
    assert "demo_too_old_before_real" in ancient["blocked_findings"]
    # Demo captured after the real bundle blocks.
    early_real = forged_live(2, when=NOW - timedelta(seconds=300))
    after = verify_bundle(
        early_real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=60)))
    assert after["status"] == "blocked"
    assert "demo_captured_after_real" in after["blocked_findings"]
    # Same-instant and sub-second-after demos do not prove
    # demo-first; an 86400.9s gap exceeds the window.
    same = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(0))
    assert same["status"] == "blocked"
    assert "demo_not_strictly_before_real" in \
        same["blocked_findings"]
    assert same["demo_first"]["demo_bundle_hash"]
    assert same["demo_first"]["demo_captured_at"]
    assert same["demo_first"]["demo_key_id"]
    sub = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW + timedelta(seconds=0.9)))
    assert sub["status"] == "blocked"
    assert "demo_captured_after_real" in \
        sub["blocked_findings"]
    over = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=86400.9)))
    assert over["status"] == "blocked"
    assert "demo_too_old_before_real" in \
        over["blocked_findings"]
    # Other symbol / server / login do not satisfy the gate.
    for demo, field in (
            (forged_live(0, symbol_name="EURUSD"), "symbol"),
            (forged_live(0, server="OtherBroker"), "server_hmac"),
            (forged_live(0, login=654321), "login_hmac")):
        verdict = verify_bundle(
            real, now=NOW, identity_key=KEY, require_live=True,
            demo_bundle=demo)
        assert verdict["status"] == "blocked", field
        assert f"demo_binding_mismatch:{field}" in \
            verdict["blocked_findings"]
    # Declared identity change (archive layer's normal demo/
    # real account change): named owed + scope, never silent;
    # symbol/chronology still enforced under the allowance.
    declared = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, login=654321, server="OtherBroker",
            when=NOW - timedelta(seconds=60)),
        allow_demo_identity_change=True)
    assert declared["status"] == "complete", declared["findings"]
    assert declared["demo_first"]["scope"] == \
        "demo_bundle_reverified_identity_change_declared"
    assert "demo_identity_change_declared:login_hmac" in \
        declared["owed"]
    assert "demo_identity_change_declared:server_hmac" in \
        declared["owed"]
    wrong_symbol = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(0, symbol_name="EURUSD"),
        allow_demo_identity_change=True)
    assert wrong_symbol["status"] == "blocked"
    # Declared wider gap window is echoed, default stays 86400.
    wide = verify_bundle(
        real, now=NOW, identity_key=KEY, require_live=True,
        demo_bundle=forged_live(
            0, when=NOW - timedelta(seconds=90000)),
        demo_max_gap_seconds=7 * 86400)
    assert wide["status"] == "complete", wide["findings"]
    assert wide["demo_first"]["max_gap_seconds"] == 7 * 86400
    # Absent binding field blocks named, never crashes/passes.
    demo = forged_live(0)
    demo["manifest"]["account"]["login_hmac"] = None
    verdict = verify_bundle(real, now=NOW, identity_key=KEY,
                            demo_bundle=rehash(demo))
    assert verdict["status"] == "blocked"
    assert "demo_binding_field_absent:login_hmac" in \
        verdict["blocked_findings"]


def test_receipt_binding_fields_exact():
    # Bound pair from produce_manifest verifies complete, with
    # no absent-binding owed; HMAC checked under KEY.
    kept = bundle()
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "complete", verdict["findings"]
    assert not any("binding" in f for f in verdict["owed"])
    # No key: blocked named, HMAC unverified owed,
    # never complete/assumed.
    verdict = verify_bundle(bundle(), now=NOW)
    assert verdict["status"] == "blocked"
    assert "identity_key_required" in \
        verdict["blocked_findings"]
    assert "receipt_binding_hmac_unverified" in verdict["owed"]
    # Short key blocks named, never silently downgraded.
    verdict = verify_bundle(bundle(), now=NOW,
                            identity_key="short")
    assert verdict["status"] == "blocked"
    assert "identity_key_too_short" in verdict["blocked_findings"]
    # Tampered binding fields are inconsistent by name (even
    # rehashed core: binding fields sit outside receipt_hash).
    kept = bundle()
    kept["receipt"]["manifest_hash"] = "b" * 64
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "receipt_binding_mismatch:manifest_hash" in \
        verdict["inconsistent_findings"]
    kept = bundle()
    kept["receipt"]["manifest_binding_hash"] = "b" * 64
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert "receipt_binding_mismatch:manifest_binding_hash" in \
        verdict["inconsistent_findings"]
    kept = bundle()
    kept["receipt"]["key_id"] = kept["manifest"].get("key_id")
    kept["receipt"]["receipt_binding_hmac"] = "b" * 64
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert "receipt_binding_mismatch:receipt_binding_hmac" in \
        verdict["inconsistent_findings"]
    # Manifest pointing at another receipt is unbound.
    kept = bundle()
    kept["manifest"]["producer_receipt_hash"] = "b" * 64
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "manifest_receipt_unbound" in \
        verdict["inconsistent_findings"]
    # Old predecessor-guess fields are unknown keys now.
    kept = bundle()
    kept["receipt"]["login_hmac"] = \
        kept["manifest"]["account"]["login_hmac"]
    verdict = verify_bundle(rehash(kept), now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("receipt_unknown_keys")
               for f in verdict["inconsistent_findings"])
    kept = bundle()
    kept["receipt"]["sent"] = True
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert "receipt_sent_claimed" in verdict["inconsistent_findings"]
    assert verdict["sent"] is False
    assert verdict["external_send"] is False
    assert verdict["deleted"] is False


def test_garbage_api_named_never_crashes_or_hangs():
    cyclic = bundle()
    cyclic["manifest"]["loop"] = cyclic["manifest"]
    verdict = verify_bundle(cyclic, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("cyclic_structure")
               for f in verdict["inconsistent_findings"])
    json.dumps(verdict)
    deep = bundle()
    node = deep["manifest"]
    for _ in range(60):
        node["nest"] = {}
        node = node["nest"]
    verdict = verify_bundle(deep, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "bundle_too_deep" in verdict["inconsistent_findings"]
    huge = bundle()
    huge["manifest"]["account"]["balance"] = 10 ** 5000
    verdict = verify_bundle(huge, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    json.dumps(verdict)
    for kwargs in ({"now": "tomorrow"}, {"now": 123},
                   {"now": NOW.replace(tzinfo=None)},
                   {"expected_environment": ["demo"]},
                   {"expected_environment": "moon"},
                   {"require_live": "yes"},
                   {"allow_demo_identity_change": "yes"},
                   {"demo_max_gap_seconds": 0},
                   {"demo_max_gap_seconds": "week"},
                   {"identity_key": 12345}):
        try:
            verify_bundle(bundle(), **{"now": NOW, **kwargs})
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)


def test_no_secret_or_identity_echo_and_case_insensitive():
    secret = "hunter2-secret-value"
    kept = bundle()
    kept["manifest"][f"password_{secret}"] = secret
    kept["receipt"]["LOGIN"] = 123456
    kept["receipt"]["Server"] = "Broker-Demo"
    kept["receipt"]["calls_made"] = \
        kept["receipt"]["calls_made"] + [f"order_{secret}"]
    kept["receipt"]["producer_findings"] = [f"login_{secret}"]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert secret not in repr(verdict)
    assert "123456" not in repr(verdict["findings"])
    assert "Broker-Demo" not in repr(verdict)
    assert any(f.startswith("raw_identity_outside_snapshot")
               for f in verdict["inconsistent_findings"])
    assert any(f.startswith("secret_shaped_key")
               for f in verdict["inconsistent_findings"])
    assert "producer_finding_unrecognized" in \
        verdict["blocked_findings"]
    # Garbage environment/proof values are never echoed.
    kept = bundle()
    kept["manifest"]["account"]["environment"] = secret
    kept["manifest"]["proof_level"] = secret
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY,
                            expected_environment="demo",
                            require_live=True)
    assert secret not in repr(verdict)


def test_finding_caps_and_call_order_repeats():
    kept = bundle()
    for i in range(200):
        kept["manifest"][f"api_token_{i}"] = "x"
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert len(verdict["findings"]) <= 50
    assert len(verdict["inconsistent_findings"]) <= 50
    # Out-of-order capture calls named.
    kept = bundle()
    calls = kept["receipt"]["calls_made"]
    kept["receipt"]["calls_made"] = [
        "terminal_info", "account_info", "positions_get",
        "symbol_info", "symbol_info_tick", "orders_get"]
    assert calls != kept["receipt"]["calls_made"]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert any(f.startswith("call_order_invalid")
               for f in verdict["inconsistent_findings"])
    # Repeats beyond producer shape named (select / last_error).
    for extra in (["symbol_select", "symbol_select"],
                  ["last_error"] * 5, ["terminal_info"]):
        kept = bundle()
        kept["receipt"]["calls_made"] = \
            kept["receipt"]["calls_made"] + extra
        verdict = verify_bundle(rehash(kept), now=NOW,
                                identity_key=KEY)
        assert verdict["status"] == "inconsistent", extra
    # Unbounded producer findings malformed, capped output.
    kept = bundle()
    kept["receipt"]["producer_findings"] = \
        [f"finding_{i:03d}" for i in range(200)]
    verdict = verify_bundle(rehash(kept), now=NOW, identity_key=KEY)
    assert "producer_findings_malformed" in \
        verdict["inconsistent_findings"]
    assert len(verdict["findings"]) <= 50


def test_cli_out_refusals_and_atomic_write(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    kept = bundle()
    manifest = tmp / "manifest.json"
    receipt = tmp / "receipt.json"
    manifest.write_text(json.dumps(kept["manifest"]))
    receipt.write_text(json.dumps(kept["receipt"]))
    before = manifest.read_bytes()
    # --out equal to an input refuses, evidence untouched.
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--out", str(manifest))
    assert run.returncode == 2
    assert "out_resolves_to_input" in run.stderr
    assert manifest.read_bytes() == before
    # --out over an existing non-report refuses.
    victim = tmp / "victim.txt"
    victim.write_text("evidence")
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--out", str(victim))
    assert run.returncode == 2
    assert "out_exists_not_verdict_report" in run.stderr
    assert victim.read_text() == "evidence"
    # Planted predictable .tmp symlink is never followed.
    out = tmp / "verdict.json"
    (tmp / "verdict.json.tmp").symlink_to(victim)
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--out", str(out))
    assert run.returncode == 3  # stale bundle, verdict written
    assert victim.read_text() == "evidence"
    assert json.loads(out.read_text())["schema"].endswith(
        "runbook-verdict/1")
    # Overwriting a prior verdict report is allowed.
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--out", str(out))
    assert run.returncode == 3


def test_cli_garbage_runbook_combo_and_env_pattern(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    deep = tmp / "deep.json"
    deep.write_text("[" * 100000 + "]" * 100000)
    run = _cli("--bundle", str(deep))
    assert run.returncode == 2 and "malformed_json" in run.stderr
    big = tmp / "big.json"
    big.write_text('{"manifest": ' + "9" * 100000 + "}")
    run = _cli("--bundle", str(big))
    assert run.returncode == 2
    assert "integer_too_large" in run.stderr
    if hasattr(os, "mkfifo"):
        fifo = tmp / "fifo.json"
        os.mkfifo(fifo)
        run = _cli("--bundle", str(fifo))
        assert run.returncode == 2
        assert "not_regular_file" in run.stderr
    # Duplicate key name is never echoed.
    dup = tmp / "dup.json"
    dup.write_text('{"password_hunter2": 1, "password_hunter2": 2}')
    run = _cli("--bundle", str(dup))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    assert "hunter2" not in run.stderr
    # Symlink input refused by name.
    target = tmp / "target.json"
    target.write_text("{}")
    link = tmp / "link.json"
    link.symlink_to(target)
    run = _cli("--bundle", str(link))
    assert run.returncode == 2
    assert "symlink_input_refused" in run.stderr
    # --runbook ignores nothing: combos refuse exit 2.
    for argv in (("--runbook", "--require-live"),
                 ("--runbook", "--expected-environment", "demo"),
                 ("--runbook", "--out", str(tmp / "x.json")),
                 ("--runbook", "--demo-proof-hash", "a" * 64)):
        run = _cli(*argv)
        assert run.returncode == 2, argv
        assert "runbook_combination_refused" in run.stderr
    # Identity key env var name restricted to GS_*_IDENTITY_KEY.
    kept = bundle()
    manifest = tmp / "manifest.json"
    receipt = tmp / "receipt.json"
    manifest.write_text(json.dumps(kept["manifest"]))
    receipt.write_text(json.dumps(kept["receipt"]))
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--identity-key-env", "PATH")
    assert run.returncode == 2
    assert "identity_key_env_name_refused" in run.stderr
    run = _cli("--manifest", str(manifest), "--receipt",
               str(receipt), "--identity-key-env",
               "GS_OTHER_IDENTITY_KEY")
    assert run.returncode == 3  # accepted name; stale bundle


def test_verdict_hmac_signed_only_by_matching_key():
    from goldenswing.execution.terminal_snapshot_runbook import (
        verdict_hmac)
    kept = bundle()
    verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert verdict["verdict_hmac"] == verdict_hmac(
        verdict, KEY.encode())
    assert "verdict_hmac_unverified" not in verdict["owed"]
    tampered = copy.deepcopy(verdict)
    tampered["symbol"] = "EURUSD"
    assert verdict_hmac(tampered, KEY.encode()) != \
        verdict["verdict_hmac"]
    unsigned = verify_bundle(kept, now=NOW)
    assert unsigned["verdict_hmac"] is None
    assert "verdict_hmac_unverified" in unsigned["owed"]
    rotated = verify_bundle(
        kept, now=NOW, identity_key="x" * 40)
    assert rotated["verdict_hmac"] is None
    assert "verdict_hmac_unverified" in rotated["owed"]


def test_receipt_key_id_inside_hmac_domain():
    # Relabelling receipt+manifest to another generation
    # (labels still agree) breaks the v2 HMAC: the label
    # is signed, not merely agreed beside the signature.
    from goldenswing.execution.terminal_snapshot import (
        receipt_binding_hmac, verify_pair)
    kept = bundle()
    receipt, manifest = kept["receipt"], kept["manifest"]
    assert receipt["receipt_binding_hmac"] == \
        receipt_binding_hmac(
            KEY.encode(), receipt["receipt_hash"],
            manifest["manifest_hash"], receipt["key_id"])
    assert receipt_binding_hmac(
        KEY.encode(), receipt["receipt_hash"],
        manifest["manifest_hash"], None) != \
        receipt["receipt_binding_hmac"]
    forged = copy.deepcopy(kept)
    forged["receipt"]["key_id"] = "gsik1-" + "0" * 16
    forged["manifest"]["key_id"] = "gsik1-" + "0" * 16
    pair = verify_pair(forged["receipt"], forged["manifest"],
                       identity_key=KEY, now=NOW)
    assert not pair["authenticated"]
    assert "receipt_binding_hmac_mismatch" in pair["findings"] \
        or "identity_key_generation_mismatch" in \
        pair["findings"]


def test_receipt_binding_version_field_and_helper_validation():
    from goldenswing.execution.terminal_snapshot import (
        receipt_binding_hmac, receipt_binding_version_ok,
        verify_pair)
    kept = bundle()
    receipt, manifest = kept["receipt"], kept["manifest"]
    assert receipt["receipt_binding_version"] == 2
    assert receipt_binding_version_ok(2, receipt["key_id"])
    assert receipt_binding_version_ok(1, None)
    assert receipt_binding_version_ok(None, None)
    # Labelled without a stated version: dual-accept closed.
    assert not receipt_binding_version_ok(None, receipt["key_id"])
    assert not receipt_binding_version_ok(1, receipt["key_id"])
    assert not receipt_binding_version_ok(2, None)
    assert not receipt_binding_version_ok(True, None)
    assert not receipt_binding_version_ok("2", receipt["key_id"])
    for bad in (
            (b"short", receipt["receipt_hash"],
             manifest["manifest_hash"], receipt["key_id"], 2),
            (KEY.encode(), "junk", manifest["manifest_hash"],
             receipt["key_id"], 2),
            (KEY.encode(), receipt["receipt_hash"], None,
             receipt["key_id"], 2),
            (KEY.encode(), receipt["receipt_hash"],
             manifest["manifest_hash"], "gsik1-junk", 2),
            (KEY.encode(), receipt["receipt_hash"],
             manifest["manifest_hash"], receipt["key_id"], 1),
            ("not-bytes-key-material-32-chars!!",
             receipt["receipt_hash"], manifest["manifest_hash"],
             receipt["key_id"], 2)):
        try:
            receipt_binding_hmac(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    # Full domain: the old short receipt-v2 string differs.
    old = hmac.new(
        KEY.encode(),
        f"receipt-v2:{receipt['key_id']}:"
        f"{receipt['receipt_hash']}:"
        f"{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    assert old != receipt["receipt_binding_hmac"]
    # Stripping the version from a labelled receipt blocks
    # by name in both verifiers, never legacy-upgraded.
    stripped = copy.deepcopy(kept)
    del stripped["receipt"]["receipt_binding_version"]
    pair = verify_pair(stripped["receipt"],
                       stripped["manifest"],
                       identity_key=KEY, now=NOW)
    assert not pair["ok"] and not pair["authenticated"]
    assert "receipt_binding_version_mismatch" in pair["findings"]
    verdict = verify_bundle(stripped, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "receipt_binding_version_mismatch" in \
        verdict["inconsistent_findings"]


def test_recompute_built_at_normalization_bounded():
    # Manifest built 600s after capture (inside the 900s
    # window, age consistent): recompute at captured_at
    # differs only built_at/age_seconds/hash -> normalized,
    # named owed, snapshot_recomputed.
    kept = bundle(with_snapshot=True)
    manifest = kept["manifest"]
    built = NOW + timedelta(seconds=600)
    manifest["built_at"] = built.isoformat()
    manifest["age_seconds"] = 600
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items()
         if k != "manifest_hash"})
    kept["receipt"]["manifest_hash"] = manifest["manifest_hash"]
    kept["receipt"]["manifest_binding_hash"] = _hash({
        "receipt_hash": kept["receipt"]["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    kept["receipt"]["receipt_binding_hmac"] = hmac.new(
        KEY.encode(),
        "goldenswing-terminal-receipt-binding-v2:"
        f"{kept['receipt']['key_id']}:"
        f"{kept['receipt']['receipt_hash']}:"
        f"{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    verdict = verify_bundle(
        kept, now=NOW + timedelta(seconds=600),
        identity_key=KEY)
    assert verdict["proof_scope"] == "snapshot_recomputed"
    assert "recompute_built_at_normalized" in verdict["owed"]
    assert not any(f.startswith("manifest_recompute_mismatch")
                   for f in verdict["inconsistent_findings"])
    # Inconsistent age is never normalized away.
    kept["manifest"]["age_seconds"] = 5
    kept["manifest"]["manifest_hash"] = _hash(
        {k: v for k, v in kept["manifest"].items()
         if k != "manifest_hash"})
    verdict = verify_bundle(
        kept, now=NOW + timedelta(seconds=600),
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"


def test_claimed_hmac_non_ascii_named_not_crash():
    from goldenswing.execution.terminal_snapshot import verify_pair
    for junk in ("é" * 64, "\ud800" * 64):
        kept = bundle()
        kept["receipt"]["receipt_binding_hmac"] = junk
        pair = verify_pair(kept["receipt"], kept["manifest"],
                           identity_key=KEY, now=NOW)
        assert not pair["ok"] and not pair["authenticated"]
        assert "receipt_binding_hmac_mismatch" in pair["findings"]
        verdict = verify_bundle(kept, now=NOW, identity_key=KEY)
        assert verdict["status"] == "inconsistent"


def test_authenticated_requires_clean_pair():
    from goldenswing.execution.terminal_snapshot import verify_pair
    kept = bundle()
    del kept["receipt"]["receipt_binding_version"]
    pair = verify_pair(kept["receipt"], kept["manifest"],
                       identity_key=KEY, now=NOW)
    assert not pair["ok"] and pair["authenticated"] is False
    kept = bundle()
    pair = verify_pair(
        kept["receipt"], kept["manifest"], identity_key=KEY,
        now=NOW + timedelta(seconds=10000))
    assert not pair["ok"] and pair["authenticated"] is False


def test_short_key_with_snapshot_blocked_not_inconsistent():
    kept = bundle(with_snapshot=True)
    verdict = verify_bundle(kept, now=NOW, identity_key="short")
    assert verdict["status"] == "blocked"
    assert not any(f.startswith("manifest_recompute_mismatch")
                   for f in verdict["inconsistent_findings"])
    verdict = verify_bundle(
        bundle(), now=NOW, identity_key=bytearray(KEY.encode()))
    assert verdict["status"] == "complete"


def test_verdict_frame_sources_bound_and_owed():
    kept = bundle()
    frames = [{"timeframe": tf, "sha256": "a" * 64}
              for tf in ("M5", "M15", "H1", "H4", "D1")]
    verdict = verify_bundle(
        kept, now=NOW, identity_key=KEY,
        frame_sources=list(reversed(frames)))
    assert verdict["frame_sources"] == frames
    assert "verdict_frames_unbound" not in verdict["owed"]
    from goldenswing.execution.terminal_snapshot_runbook import (
        verdict_hmac)
    assert verdict["verdict_hmac"] == verdict_hmac(
        verdict, KEY.encode())
    swapped = copy.deepcopy(verdict)
    swapped["frame_sources"][0]["sha256"] = "b" * 64
    assert verdict_hmac(swapped, KEY.encode()) != \
        verdict["verdict_hmac"]
    unbound = verify_bundle(kept, now=NOW, identity_key=KEY)
    assert unbound["frame_sources"] is None
    assert "verdict_frames_unbound" in unbound["owed"]
    junk = verify_bundle(
        kept, now=NOW, identity_key=KEY,
        frame_sources=[{"timeframe": "H1",
                        "sha256": "a" * 64}])
    assert junk["frame_sources"] is None
    assert "verdict_frames_unbound" in junk["owed"]


def test_key_map_verify_old_sign_current_only():
    from goldenswing.execution.terminal_evidence import (
        identity_key_map)
    kept = bundle()  # captured under KEY
    new_key = "n" * 40
    key_map = identity_key_map(new_key, KEY)
    verdict = verify_bundle(
        kept, now=NOW, identity_key=new_key,
        identity_keys=key_map)
    # Old generation verifies via map, never signed current.
    assert "identity_key_generation_mismatch" not in \
        verdict["findings"]
    assert verdict["verdict_hmac"] is None
    assert "verdict_hmac_unverified" in verdict["owed"]
    # Unknown generation in map: mismatch stands.
    other_map = identity_key_map(new_key, "z" * 40)
    verdict2 = verify_bundle(
        kept, now=NOW, identity_key=new_key,
        identity_keys=other_map)
    assert verdict2["verdict_hmac"] is None
    with pytest.raises(ValueError):
        identity_key_map("short")
    with pytest.raises(ValueError):
        identity_key_map(new_key, "short")


def test_key_rebind_proof_dual_signed_only():
    from goldenswing.execution.terminal_evidence import (
        identity_key_map, make_key_rebind_proof,
        verify_key_rebind_proof)
    old_key, new_key = "o" * 40, "n" * 40
    proof = make_key_rebind_proof(
        old_key=old_key, new_key=new_key,
        environment="real", symbol="XAUUSDm",
        old_login_hmac="1" * 64, old_server_hmac="2" * 64,
        new_login_hmac="3" * 64, new_server_hmac="4" * 64,
        old_bundle_hash="5" * 64, new_bundle_hash="6" * 64,
        rebound_at="2026-12-27T00:00:00+00:00")
    key_map = identity_key_map(new_key, old_key)
    assert verify_key_rebind_proof(proof, key_map)
    assert proof["live_allowed"] is False
    assert proof["capture_authenticity_proven"] is False
    # Transplant / tamper / missing old key refuse.
    tampered = dict(proof, new_login_hmac="7" * 64)
    assert not verify_key_rebind_proof(tampered, key_map)
    assert not verify_key_rebind_proof(
        proof, identity_key_map(new_key))
    relabelled = dict(proof, environment="demo")
    assert not verify_key_rebind_proof(relabelled, key_map)
    extra = dict(proof, extra=1)
    assert not verify_key_rebind_proof(extra, key_map)
    with pytest.raises(ValueError):
        make_key_rebind_proof(
            old_key=old_key, new_key=old_key,
            environment="real", symbol="XAUUSDm",
            old_login_hmac="1" * 64, old_server_hmac="2" * 64,
            new_login_hmac="3" * 64, new_server_hmac="4" * 64,
            old_bundle_hash="5" * 64, new_bundle_hash="6" * 64,
            rebound_at="2026-12-27T00:00:00+00:00")


def test_expected_build_sha_exact_mismatch_unconfigured():
    kept = bundle(
        build_sha="054fe8c7dee3c390d8c388a1fef5d68a5cf9f2e3")
    verdict = verify_bundle(
        kept, now=NOW, identity_key=KEY,
        expected_build_sha="054FE8C7DEE3C390D8C388A1FEF5D68A5CF9F2E3")
    assert verdict["status"] == "complete"
    assert verdict["build_sha"] == \
        "054fe8c7dee3c390d8c388a1fef5d68a5cf9f2e3"
    assert verdict["build_identity_status"] == "configured"
    assert verdict["build_sha_match"] is True
    assert verdict["live_allowed"] is False
    assert verdict["green"] is False
    wrong = verify_bundle(
        kept, now=NOW, identity_key=KEY,
        expected_build_sha="deadbeef" + "0" * 32)
    assert wrong["status"] == "blocked"
    assert "build_sha_mismatch" in wrong["blocked_findings"]
    assert wrong["build_sha_match"] is False
    unstamped = verify_bundle(
        bundle(), now=NOW, identity_key=KEY,
        expected_build_sha="054fe8c7dee3c390d8c388a1fef5d68a5cf9f2e3")
    assert unstamped["status"] == "blocked"
    assert "build_sha_unconfigured" in \
        unstamped["blocked_findings"]
    assert unstamped["build_identity_status"] == "unconfigured"


def test_expected_build_sha_prefix_never_exact():
    full = "054fe8c7dee3c390d8c388a1fef5d68a5cf9f2e3"
    legacy = bundle(build_sha=full)
    legacy["receipt"]["build_sha"] = "054fe8c7"
    short = verify_bundle(
        rehash(legacy), now=NOW,
        identity_key=KEY, expected_build_sha=full)
    assert short["status"] != "complete"
    assert "receipt_build_identity_invalid" in \
        short["inconsistent_findings"]
    assert "build_sha_mismatch" in short["blocked_findings"]
    assert short["build_identity_status"] == "invalid"
    assert short["green"] is False
    assert short["build_sha_match"] is False
    assert short["live_allowed"] is False
    with pytest.raises(ValueError) as caught:
        verify_bundle(
            bundle(build_sha=full), now=NOW,
            identity_key=KEY, expected_build_sha="054fe8c7")
    assert str(caught.value) == \
        "bad_input:expected_build_sha"


def test_expected_build_sha_garbage_bad_input_never_echoed():
    secret = "secret-shaped-value!!"
    with pytest.raises(ValueError) as caught:
        verify_bundle(bundle(), now=NOW, identity_key=KEY,
                      expected_build_sha=secret)
    assert str(caught.value) == "bad_input:expected_build_sha"
    assert secret not in str(caught.value)


def test_cli_expected_build_sha_garbage_usage_no_echo():
    secret = "secret-shaped-value!!"
    run = _cli("--bundle", "missing.json",
               "--expected-build-sha", secret)
    assert run.returncode == 2
    assert "bad_input:expected_build_sha" in run.stderr
    assert secret not in run.stderr + run.stdout
    book = runbook()
    assert "--expected-build-sha" in \
        book["commands"]["verify_demo"]
    assert "--expected-build-sha" in \
        book["commands"]["verify_real_after_demo"]


def test_complete_no_demand_names_exact_build_owed():
    verdict = verify_bundle(bundle(), now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "complete"
    assert "exact_build_sha_demand_owed" in verdict["owed"]
    assert "build_sha_unconfigured_owed" in verdict["owed"]
    assert verdict["build_sha_match"] is None
    assert verdict["green"] is False
    assert verdict["live_allowed"] is False
    full = "054fe8c7dee3c390d8c388a1fef5d68a5cf9f2e3"
    exact = verify_bundle(
        bundle(build_sha=full), now=NOW, identity_key=KEY,
        expected_build_sha=full)
    assert exact["status"] == "complete"
    assert "exact_build_sha_demand_owed" not in exact["owed"]
    assert exact["build_sha_match"] is True
