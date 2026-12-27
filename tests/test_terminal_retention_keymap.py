"""Retention key-map + keyless archive + identity transplant."""
import copy
import hashlib
import json
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    identity_binding_hmac, identity_key_bytes,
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
    # Genuine-live fixture: the producer key holder binds
    # identity to the relabelled source/capture/receipt
    # (v2); a later transplant without rebind is caught.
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
            "producer_receipt_hash"])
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


def _bundle_hash(bundle):
    return _hash({
        "manifest_hash": bundle["manifest"]["manifest_hash"],
        "receipt_hash": bundle["receipt"]["receipt_hash"],
        "snapshot_hash": bundle["receipt"]["snapshot_hash"]})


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
        old_bundle_hash=_bundle_hash(demo),
        new_bundle_hash=_bundle_hash(demo_new),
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


def test_binding_v2_capture_splice_inconsistent():
    # Non-key-holder splice: refresh captured_at on a
    # genuine bundle, fix only unkeyed hashes + receipt
    # HMAC (key-holder receipt fix): v2 binding still
    # names the capture transplant.
    bundles, _ = rotated_archive()
    demo = copy.deepcopy(bundles[2])
    demo["manifest"]["captured_at"] = (
        NOW + timedelta(hours=2, minutes=30)).isoformat()
    demo["receipt"]["captured_at"] = \
        demo["manifest"]["captured_at"]
    demo["snapshot"]["captured_at"] = \
        demo["manifest"]["captured_at"]
    receipt, manifest = demo["receipt"], demo["manifest"]
    receipt["snapshot_hash"] = _hash(demo["snapshot"])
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
    _fix_receipt_hmac(demo, NEW)
    verdict = verify_bundle(
        demo, now=NOW + timedelta(hours=3), identity_key=NEW)
    assert verdict["status"] == "inconsistent"
    assert any("identity_binding_mismatch" in f
               for f in verdict["inconsistent_findings"])
    assert verdict["live_allowed"] is False


def test_binding_v1_dual_accept_owed_not_actionable():
    # Downgrade a genuine v2 binding to v1 (key holder):
    # audit dual-accepts owed, retention never actionable.
    bundles, proof = rotated_archive()
    key_map = identity_key_map(NEW, OLD)
    for kept, key in zip(bundles, (OLD, NEW, NEW)):
        manifest = kept["manifest"]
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
                terminal_build=manifest["terminal"]["build"])
        manifest["manifest_hash"] = _hash({
            k: v for k, v in manifest.items()
            if k != "manifest_hash"})
        kept["receipt"]["manifest_hash"] = \
            manifest["manifest_hash"]
        kept["receipt"]["manifest_binding_hash"] = _hash({
            "receipt_hash": kept["receipt"]["receipt_hash"],
            "manifest_hash": manifest["manifest_hash"]})
        _fix_receipt_hmac(kept, key)
    verdict = verify_bundle(
        bundles[2], now=NOW + timedelta(hours=3),
        identity_key=NEW)
    assert verdict["status"] != "inconsistent", verdict
    assert "identity_binding_v1_source_capture_receipt_unbound" \
        in verdict["owed"]
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=NEW, identity_keys=key_map)
    plan = plan_retention(
        bundles, index=index, now=NOW + timedelta(days=30),
        policy={"max_age_seconds": 86400},
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert plan["status"] != "complete"
    assert "identity_binding_v1_not_actionable" in \
        plan["blocked_findings"]
    assert plan["counts"]["actionable_prune_candidate"] == 0
    assert plan["live_allowed"] is False


def test_health_alert_delivery_thread_key_map():
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    from goldenswing.execution.terminal_health_alert import (
        evaluate_health_alert, verify_health_alert)
    from goldenswing.execution.terminal_health_alert_delivery \
        import audit_health_alert_delivery
    bundles, proof = rotated_archive()
    key_map = identity_key_map(NEW, OLD)
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=NEW, identity_keys=key_map)
    at = NOW + timedelta(hours=3)
    health = score_terminal_health(
        bundles, index=index, now=at, identity_key=NEW,
        identity_keys=key_map, rebind_proofs=[proof])
    # Without the map the rotated archive cannot verify
    # complete through the alert layer.
    bare = evaluate_health_alert(
        [health], bundles, index=index, now=at,
        identity_key=NEW)
    mapped = evaluate_health_alert(
        [health], bundles, index=index, now=at,
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert mapped["status"] != "inconsistent", mapped
    assert bare["status"] == "inconsistent" or \
        bare["severity"] != mapped["severity"] or \
        bare["escalation_level"] >= mapped["escalation_level"]
    verified = verify_health_alert(
        mapped, [health], bundles, index=index, now=at,
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert verified["status"] == mapped["status"], verified
    delivery = audit_health_alert_delivery(
        mapped, [health], bundles, index=index, now=at,
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert delivery["status"] != "inconsistent", delivery
    assert delivery["live_allowed"] is False
    assert mapped["live_allowed"] is False


def test_health_cli_prev_key_and_rebind_proof(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    bundles, proof = rotated_archive()
    current = tmp_path / "current"
    current.mkdir()
    names = ["a.json", "b.json", "c.json"]
    for name, kept in zip(names, bundles):
        (current / name).write_text(json.dumps(kept))
    key_map = identity_key_map(NEW, OLD)
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=NEW, identity_keys=key_map,
        bundle_paths=names)
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(index))
    proof_path = tmp_path / "rebind.json"
    proof_path.write_text(json.dumps(proof))
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "terminal_health.py"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=NEW,
               GS_TERMINAL_PREV_IDENTITY_KEY=OLD)
    # Captures are historical (2026-12-26): score at wall
    # clock will block on staleness, but must not be
    # inconsistent from the rotated generation, and the
    # prev-key/rebind inputs must be accepted.
    run = subprocess.run(
        [sys.executable, str(script), "score",
         "--current-dir", str(current),
         "--index", str(index_path),
         "--rebind-proof", str(proof_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode in (0, 3), run.stderr
    result = json.loads(run.stdout)
    assert result["status"] != "inconsistent", result
    assert result["live_allowed"] is False
    # Unreadable proof is a usage refusal, never ignored.
    bad = subprocess.run(
        [sys.executable, str(script), "score",
         "--current-dir", str(current),
         "--index", str(index_path),
         "--rebind-proof", str(tmp_path / "missing.json")],
        capture_output=True, text=True, env=env)
    assert bad.returncode == 2, bad.stdout + bad.stderr


def test_prev_generation_captured_after_rebind_blocked():
    # Fresh bundles minted under the retired key after
    # rebound_at never complete, even with map + proof.
    bundles, proof = rotated_archive()
    fresh_old = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=3), 0, OLD), OLD)
    archive = bundles + [fresh_old]
    verdict = audit_archive(
        archive, now=NOW + timedelta(hours=4),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] != "complete"
    assert any(
        f.startswith("prev_generation_captured_after_rebind")
        for f in verdict["blocked_findings"])
    assert verdict["live_allowed"] is False


def _proof_for(demo, demo_new, **over):
    kw = dict(
        old_key=OLD, new_key=NEW, environment="demo",
        symbol="XAUUSD",
        old_login_hmac=demo["manifest"]["account"]["login_hmac"],
        old_server_hmac=demo["manifest"]["terminal"]["server_hmac"],
        new_login_hmac=demo_new["manifest"]["account"]["login_hmac"],
        new_server_hmac=demo_new["manifest"]["terminal"]["server_hmac"],
        old_bundle_hash=_bundle_hash(demo),
        new_bundle_hash=_bundle_hash(demo_new),
        rebound_at=NOW.isoformat())
    kw.update(over)
    return make_key_rebind_proof(**kw)


def test_rebind_proof_decorative_bundle_hashes_blocked():
    bundles, _ = rotated_archive()
    proof = _proof_for(bundles[0], bundles[1],
                       old_bundle_hash="a" * 64,
                       new_bundle_hash="b" * 64)
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] != "complete"
    assert "identity_key_generation_changed_in_archive:demo" \
        in verdict["blocked_findings"]


def test_rebind_proof_rebound_at_outside_window_blocked():
    bundles, _ = rotated_archive()
    proof = _proof_for(
        bundles[0], bundles[1],
        rebound_at=(NOW - timedelta(hours=1)).isoformat())
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] != "complete"
    assert "identity_key_generation_changed_in_archive:demo" \
        in verdict["blocked_findings"]


def test_rebind_proof_replay_second_transition_refused():
    from goldenswing.execution.terminal_snapshot_archive import (
        rebind_covers)
    bundles, proof = rotated_archive()
    kw = dict(
        environment="demo",
        old_key_id=bundles[0]["manifest"]["key_id"],
        new_key_id=bundles[1]["manifest"]["key_id"],
        old_login_hmac=bundles[0]["manifest"]["account"]["login_hmac"],
        old_server_hmac=bundles[0]["manifest"]["terminal"]["server_hmac"],
        new_login_hmac=bundles[1]["manifest"]["account"]["login_hmac"],
        new_server_hmac=bundles[1]["manifest"]["terminal"]["server_hmac"],
        symbol="XAUUSD",
        old_bundle_hash=_bundle_hash(bundles[0]),
        new_bundle_hash=_bundle_hash(bundles[1]),
        old_captured=NOW,
        new_captured=NOW + timedelta(hours=1))
    used = set()
    key_map = identity_key_map(NEW, OLD)
    assert rebind_covers([proof], key_map, used=used, **kw)
    # Same proof, and a byte-identical copy, refuse replay.
    assert not rebind_covers([proof], key_map, used=used, **kw)
    assert not rebind_covers(
        [copy.deepcopy(proof)], key_map, used=used, **kw)
    # Missing bundle binding fails closed, never decorative.
    kw2 = dict(kw, old_bundle_hash=None)
    assert not rebind_covers([proof], key_map, **kw2)


def test_all_prev_generation_archive_blocked():
    bundles, proof = rotated_archive()
    verdict = audit_archive(
        [bundles[0]], now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] == "blocked"
    assert "archive_no_active_generation_bundle" \
        in verdict["blocked_findings"]
    assert "active_generation_capture_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False


def test_runbook_cli_prev_env_as_active_refused(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    bundles, _ = rotated_archive()
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundles[0]))
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "terminal_snapshot_runbook.py"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=NEW,
               GS_TERMINAL_PREV_IDENTITY_KEY=OLD)
    # Retired env name as active key: usage refusal.
    bad = subprocess.run(
        [sys.executable, str(script), "--bundle",
         str(bundle_path), "--identity-key-env",
         "GS_TERMINAL_PREV_IDENTITY_KEY"],
        capture_output=True, text=True, env=env)
    assert bad.returncode == 2, bad.stdout + bad.stderr
    # Active + prev map verifies the old-generation demo
    # bundle post-rotation (historical, freshness blocks
    # are fine; generation mismatch must not appear).
    run = subprocess.run(
        [sys.executable, str(script), "--bundle",
         str(bundle_path), "--expected-environment", "demo"],
        capture_output=True, text=True, env=env)
    assert run.returncode in (0, 3), run.stderr
    verdict = json.loads(run.stdout)
    assert not any("generation_mismatch" in f
                   for f in verdict["findings"]), verdict
    assert verdict["live_allowed"] is False


def test_archive_cli_swapped_key_envs_refused(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "terminal_snapshot_archive.py"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=NEW,
               GS_TERMINAL_PREV_IDENTITY_KEY=OLD)
    run = subprocess.run(
        [sys.executable, str(script),
         "--identity-key-env", "GS_TERMINAL_PREV_IDENTITY_KEY",
         "--prev-identity-key-env", "GS_TERMINAL_IDENTITY_KEY",
         "--archive-dir", str(tmp_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2, run.stdout + run.stderr
