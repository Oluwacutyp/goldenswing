"""Runbook verifier proof: consistency named, authenticity never.

A forged live-shaped bundle can pass consistency -- that is the
stated honesty bound, tested here so nobody upgrades the claim
by accident.  Live proof remains the host run, demo first.
"""
import copy
import hashlib
import json
import os
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_snapshot_runbook import (
    runbook, verify_bundle)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key"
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


def bundle(fake=None, with_snapshot=False, **kw):
    result = produce_manifest(fake or FakeMT5(), symbol="XAUUSD",
                              identity_key=KEY, now=NOW, **kw)
    kept = {"manifest": result["manifest"],
            "receipt": result["receipt"]}
    if with_snapshot:
        kept["snapshot"] = result["snapshot"]
    return kept


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def rehash(kept):
    """Recompute every unkeyed checksum (the forgery move)."""
    kept = copy.deepcopy(kept)
    if "snapshot" in kept:
        kept["receipt"]["snapshot_hash"] = _hash(kept["snapshot"])
    manifest = kept["manifest"]
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    receipt = kept["receipt"]
    receipt["receipt_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "receipt_hash"})
    return kept


def forged_live(trade_mode=0):
    """Hand-forge a live-shaped bundle from a rehearsal one."""
    fake = FakeMT5(account=Account(
        123456, "Broker", 10000.0, 10010.0, 9990.0, "USD",
        trade_mode))
    kept = bundle(fake, with_snapshot=True)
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
    assert verdict["status"] == "complete"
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


def test_environment_gate_and_symbol_suffix():
    verdict = verify_bundle(bundle(), now=NOW, identity_key=KEY,
                            expected_environment="real")
    assert verdict["status"] == "blocked"
    assert any(f.startswith("environment_mismatch")
               for f in verdict["blocked_findings"])
    fake = FakeMT5(symbol=Symbol(
        "XAUUSD.m", 2, 0.01, 0.01, 50.0, 0.01, 4, 2, 0, 0))
    verdict = verify_bundle(bundle(fake), now=NOW, identity_key=KEY)
    assert verdict["status"] == "complete"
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
    # Hash alone satisfies the gate shape but stays owed proof.
    hashed = verify_bundle(real, now=NOW, identity_key=KEY,
                           require_live=True,
                           demo_proof_hash="a" * 64)
    assert hashed["status"] == "complete"
    assert hashed["demo_first"]["scope"] == \
        "demo_proof_hash_only_not_reverified"
    assert "demo_bundle_reverify_owed" in hashed["owed"]
    # A re-verified complete live demo bundle satisfies it fully.
    full = verify_bundle(real, now=NOW, identity_key=KEY,
                         require_live=True,
                         demo_bundle=forged_live(0))
    assert full["status"] == "complete"
    assert full["demo_first"]["scope"] == "demo_bundle_reverified"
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
         *argv], capture_output=True, text=True, env=env)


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
