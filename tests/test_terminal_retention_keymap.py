"""Retention key-map + keyless archive + identity transplant."""
import copy
import hashlib
import json
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    identity_binding_hmac, identity_key_bytes,
    identity_key_map, make_demo_key_rebind_proof,
    make_key_rebind_proof)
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


def _adjacency_for(archive, old, new, created_hours=3):
    index = build_archive_index(
        archive, created_at=NOW + timedelta(
            hours=created_hours),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD))
    seq = {e["bundle_hash"]: e["sequence"]
           for e in index["entries"]}
    return index, {
        "index_hash": index["index_hash"],
        "head_entry_hash": index["head_entry_hash"],
        "old_sequence": seq[_bundle_hash(old)],
        "new_sequence": seq[_bundle_hash(new)],
        "entry_count": index["entry_count"]}


def rotated_archive():
    demo = _fix_receipt_hmac(forged(NOW, 0, OLD), OLD)
    demo_new = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=1), 0, NEW), NEW)
    real = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=2), 2, NEW), NEW)
    _, adjacency = _adjacency_for(
        [demo, demo_new, real], demo, demo_new)
    proof = make_key_rebind_proof(
        old_key=OLD, new_key=NEW, environment="demo",
        symbol="XAUUSD",
        old_login_hmac=demo["manifest"]["account"]["login_hmac"],
        old_server_hmac=demo["manifest"]["terminal"]["server_hmac"],
        new_login_hmac=demo_new["manifest"]["account"]["login_hmac"],
        new_server_hmac=demo_new["manifest"]["terminal"]["server_hmac"],
        old_bundle_hash=_bundle_hash(demo),
        new_bundle_hash=_bundle_hash(demo_new),
        rebound_at=NOW.isoformat(), adjacency=adjacency)
    # Old demo -> new demo is a generation transition
    # within demo (rebind-covered); real binds to the
    # fresh new-generation demo.
    return [demo, demo_new, real], proof


def demo_rebind_proof(demo, real, rebound_at=None,
                      archive=None):
    adjacency = None
    if archive is not None:
        _, adjacency = _adjacency_for(archive, demo, real)
    return make_demo_key_rebind_proof(
        old_key=OLD, new_key=NEW, symbol="XAUUSD",
        old_login_hmac=demo["manifest"]["account"]["login_hmac"],
        old_server_hmac=demo["manifest"]["terminal"][
            "server_hmac"],
        new_login_hmac=real["manifest"]["account"]["login_hmac"],
        new_server_hmac=real["manifest"]["terminal"][
            "server_hmac"],
        old_bundle_hash=_bundle_hash(demo),
        new_bundle_hash=_bundle_hash(real),
        rebound_at=(rebound_at or
                    NOW + timedelta(minutes=30)).isoformat(),
        adjacency=adjacency)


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
        old_symbol_digits=2, old_symbol_point=0.01,
        new_symbol_digits=2, new_symbol_point=0.01,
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


def test_latest_record_not_active_generation_flap_blocked():
    # Any-active is not enough: demo reached NEW, then the
    # latest demo record fell back to OLD. Even with map +
    # forward rebind proof the archive blocks by name and
    # owes a fresh active-generation capture.
    bundles, proof = rotated_archive()
    flap_old = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=3), 0, OLD), OLD)
    verdict = audit_archive(
        bundles + [flap_old], now=NOW + timedelta(hours=4),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] != "complete"
    assert "archive_latest_record_not_active_generation:demo" \
        in verdict["blocked_findings"]
    assert "active_generation_capture_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False
    # Demo left behind at rotation (real moved to NEW,
    # latest demo still OLD) blocks the same way.
    demo_old, _, real_new = bundles
    verdict2 = audit_archive(
        [demo_old, real_new], now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert "archive_latest_record_not_active_generation:demo" \
        in verdict2["blocked_findings"]
    assert verdict2["status"] != "complete"


def test_watch_rotation_vocab_and_baseline_declaration():
    from goldenswing.execution.terminal_health_alert_delivery \
        import normalize_delivery_policy
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            _sanitize_finding,
            verify_health_alert_delivery_watch,
            watch_health_alert_delivery)
    # Closed rotation classes survive sanitization (nested
    # or direct, suffix dropped); arbitrary text refuses.
    assert _sanitize_finding(
        "alert_verify:identity_key_generation_changed_"
        "in_archive:demo") == \
        "identity_key_rotation_unattested"
    assert _sanitize_finding(
        "archive_latest_record_not_active_generation:demo") \
        == "archive_latest_record_not_active_generation"
    assert _sanitize_finding(
        "alert_verify:prev_generation_captured_after_"
        "rebind:entry_3") == \
        "prev_generation_captured_after_rebind"
    assert _sanitize_finding(
        "alert_verify:arbitrary_operator_text") == \
        "alert_verify_finding"
    assert _sanitize_finding("totally_made_up_finding") \
        is None
    # Baseline watch over a rotation-blocked delivery
    # receipt declares the rotation instead of absorbing
    # it as a fresh start.
    finding = "archive_latest_record_not_active_generation"
    receipt = {
        "schema":
            "goldenswing-terminal-health-alert-delivery/1",
        "status": "blocked", "ok": False,
        "audited_at": NOW.isoformat(),
        "policy": normalize_delivery_policy(),
        "identity_key_present": False,
        "identity_key_id": None,
        "alert": {"action": "notify_owner",
                  "severity": "warning",
                  "escalation_level": 1,
                  "fingerprint": "a" * 64,
                  "alert_hash": "b" * 64},
        "delivery": {"state": "undelivered",
                     "required": True,
                     "delivery_proven": False,
                     "trust":
                         "hash_bound_declared_not_proven",
                     "record_count": 0,
                     "valid_record_count": 0,
                     "fixture_record_count": 0,
                     "delivered_count": 0,
                     "accepted_count": 0,
                     "failed_count": 0,
                     "entries": []},
        "acknowledgement": {"present": False,
                            "active": False,
                            "expired": False,
                            "condition_fixed": False,
                            "ack_is_not_fixed": True},
        "reasons": [], "findings": [finding],
        "inconsistent_findings": [],
        "blocked_findings": [finding],
        "warnings": [], "owed": [],
        "deleted": False, "sent": False,
        "external_send": False,
        "execution": {"deleted": False, "executed": False,
                      "sent": False,
                      "external_send": False},
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": "consistency only",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["delivery_audit_hash"] = _hash(receipt)
    watch = watch_health_alert_delivery(
        receipt, None, now=NOW + timedelta(minutes=5))
    assert watch["events"] == ["baseline", "new_finding"], watch
    assert watch["primary_event"] == "new_finding", watch
    assert watch["status"] == "blocked", watch
    assert finding in watch["blocked_findings"]
    assert "rotation_baseline_declared_not_recovery" \
        in watch["reasons"]
    assert "active_generation_capture_or_rebind_proof" \
        in watch["owed"]
    assert watch["live_allowed"] is False
    verified = verify_health_alert_delivery_watch(
        watch, receipt, None,
        now=NOW + timedelta(minutes=6))
    assert verified["status"] == "blocked", verified
    assert verified["live_allowed"] is False


def test_demo_old_real_new_core_rebind_acceptance():
    bundles, same_env_proof = rotated_archive()
    demo_old, _, real_new = bundles
    proof = demo_rebind_proof(demo_old, real_new)
    key_map = identity_key_map(NEW, OLD)
    verdict = verify_bundle(
        real_new, now=NOW + timedelta(hours=2),
        identity_key=NEW, identity_keys=key_map,
        demo_bundle=demo_old, require_live=True,
        allow_demo_identity_change=True,
        demo_rebind_proofs=[proof])
    assert verdict["status"] == "complete", verdict["findings"]
    assert verdict["demo_first"]["satisfied"] is True
    assert verdict["demo_first"]["scope"] == \
        "demo_bundle_reverified_rebind_attested"
    assert verdict["demo_first"]["demo_bundle_hash"] == \
        _bundle_hash(demo_old)
    assert verdict["demo_first"]["demo_rebind_proof_hash"]
    assert "active_generation_demo_capture_owed" in \
        verdict["owed"]
    assert "demo_rebind_operator_attested" in verdict["owed"]
    assert verdict["live_allowed"] is False
    # Identity-change waiver is separate: proof alone blocks.
    undeclared = verify_bundle(
        real_new, now=NOW + timedelta(hours=2),
        identity_key=NEW, identity_keys=key_map,
        demo_bundle=demo_old, require_live=True,
        demo_rebind_proofs=[proof])
    assert undeclared["status"] != "complete"
    assert "demo_rebind_identity_change_undeclared" in \
        undeclared["blocked_findings"]
    # No proof, same-environment proof, boundary rebound,
    # and tampered pairing all block by name.
    for proofs in (None, [same_env_proof],
                   [demo_rebind_proof(demo_old, real_new,
                                      rebound_at=NOW)]):
        blocked = verify_bundle(
            real_new, now=NOW + timedelta(hours=2),
            identity_key=NEW, identity_keys=key_map,
            demo_bundle=demo_old, require_live=True,
            allow_demo_identity_change=True,
            demo_rebind_proofs=proofs)
        assert blocked["status"] != "complete"
        assert "demo_binding_key_generation_mismatch" in \
            blocked["blocked_findings"]
    tampered = dict(proof, new_login_hmac="0" * 64)
    blocked = verify_bundle(
        real_new, now=NOW + timedelta(hours=2),
        identity_key=NEW, identity_keys=key_map,
        demo_bundle=demo_old, require_live=True,
        allow_demo_identity_change=True,
        demo_rebind_proofs=[tampered])
    assert "demo_rebind_proof_not_covering" in \
        blocked["blocked_findings"]


def test_demo_old_real_new_archive_still_owes_recapture():
    bundles, _ = rotated_archive()
    demo_old, _, real_new = bundles
    proof = demo_rebind_proof(
        demo_old, real_new, archive=[demo_old, real_new])
    index, _ = _adjacency_for(
        [demo_old, real_new], demo_old, real_new)
    verdict = audit_archive(
        [demo_old, real_new], index=index,
        now=NOW + timedelta(hours=3),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof],
        allow_demo_identity_change=True)
    # Demo-first chronology is attested, but archive
    # current-evidence still blocks until the demo is
    # re-captured under the active generation.
    assert verdict["demo_first"]["satisfied"] is True
    assert verdict["demo_first"]["scope"] == \
        "demo_reverified_rebind_attested_by_archive"
    assert verdict["demo_first"]["binding"] == \
        "symbol+symbol_spec+demo_rebind_attested+declared_identity_change"
    assert verdict["status"] != "complete"
    assert "archive_latest_record_not_active_generation:demo" \
        in verdict["blocked_findings"]
    assert "active_generation_capture_owed" in verdict["owed"]
    assert verdict["live_allowed"] is False


def test_runbook_cli_demo_rebind_proof(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    bundles, _ = rotated_archive()
    demo_old, _, real_new = bundles
    proof = demo_rebind_proof(demo_old, real_new)
    real_path = tmp_path / "real.json"
    real_path.write_text(json.dumps(real_new))
    demo_path = tmp_path / "demo.json"
    demo_path.write_text(json.dumps(demo_old))
    proof_path = tmp_path / "rebind.json"
    proof_path.write_text(json.dumps(proof))
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "terminal_snapshot_runbook.py"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=NEW,
               GS_TERMINAL_PREV_IDENTITY_KEY=OLD)
    base = [sys.executable, str(script), "--bundle",
            str(real_path), "--demo-bundle", str(demo_path),
            "--expected-environment", "real", "--require-live",
            "--rebind-proof", str(proof_path)]
    # Freshness is wall-clock in the CLI; the fixture is
    # dated, so assert the named demo-first outcome in the
    # verdict rather than exit 0: scope attested, no
    # generation-mismatch block.
    run = subprocess.run(
        base + ["--allow-demo-identity-change"],
        capture_output=True, text=True, env=env)
    verdict = json.loads(run.stdout)
    assert verdict["demo_first"]["scope"] == \
        "demo_bundle_reverified_rebind_attested", run.stderr
    assert "demo_binding_key_generation_mismatch" not in \
        verdict["blocked_findings"]
    assert verdict["live_allowed"] is False
    # Without the identity-change declaration: blocked named.
    run2 = subprocess.run(base, capture_output=True,
                          text=True, env=env)
    verdict2 = json.loads(run2.stdout)
    assert "demo_rebind_identity_change_undeclared" in \
        verdict2["blocked_findings"]
    # Proof without demo bundle: usage refusal.
    run3 = subprocess.run(
        [sys.executable, str(script), "--bundle",
         str(real_path), "--rebind-proof", str(proof_path)],
        capture_output=True, text=True, env=env)
    assert run3.returncode == 2
    assert "rebind_proof_without_demo_bundle" in run3.stderr
    # Still refused combined with --runbook printing.
    run4 = subprocess.run(
        [sys.executable, str(script), "--runbook",
         "--rebind-proof", str(proof_path)],
        capture_output=True, text=True, env=env)
    assert run4.returncode == 2


def test_watch_rotation_real_chain_wrappers_and_warnings():
    from goldenswing.execution.terminal_health_alert_delivery \
        import normalize_delivery_policy, \
        rotation_finding_class
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            _sanitize_finding, watch_health_alert_delivery)
    # Real chain wrapping: continuity archive: -> health
    # verbatim -> alert current_verify: -> delivery
    # alert_verify:. Every layer strips, class survives.
    assert rotation_finding_class(
        "alert_verify:current_verify:archive:"
        "archive_latest_record_not_active_generation:demo") \
        == "archive_latest_record_not_active_generation"
    assert rotation_finding_class(
        "alert_verify:current_verify:"
        "identity_key_generation_transition:demo:"
        "entry_0->entry_1") == \
        "identity_key_rotation_unattested"
    assert _sanitize_finding(
        "alert_verify:current_verify:archive:"
        "prev_generation_captured_after_rebind:entry_3") \
        == "prev_generation_captured_after_rebind"
    assert rotation_finding_class(
        "alert_verify:current_verify:made_up:demo") is None
    # Delivery-complete receipt naming rotation only in
    # warnings (authentic blocked decision, page delivered)
    # still declares rotation at watch baseline.
    finding = "identity_key_rotation_unattested"
    receipt = {
        "schema":
            "goldenswing-terminal-health-alert-delivery/1",
        "status": "complete", "ok": True,
        "audited_at": NOW.isoformat(),
        "policy": normalize_delivery_policy(),
        "identity_key_present": False,
        "identity_key_id": None,
        "alert": {"action": "notify_owner",
                  "severity": "warning",
                  "escalation_level": 1,
                  "fingerprint": "a" * 64,
                  "alert_hash": "b" * 64},
        "delivery": {"state": "delivered_declared",
                     "required": True,
                     "delivery_proven": False,
                     "trust":
                         "hash_bound_declared_not_proven",
                     "record_count": 1,
                     "valid_record_count": 1,
                     "fixture_record_count": 0,
                     "delivered_count": 1,
                     "accepted_count": 0,
                     "failed_count": 0,
                     "entries": [{}]},
        "acknowledgement": {"present": True,
                            "active": True,
                            "expired": False,
                            "condition_fixed": False,
                            "ack_is_not_fixed": True},
        "reasons": [], "findings": [],
        "inconsistent_findings": [],
        "blocked_findings": [],
        "warnings": ["alert_decision_blocked_authentic",
                     finding],
        "owed": ["active_generation_capture_or_rebind_proof"],
        "deleted": False, "sent": False,
        "external_send": False,
        "execution": {"deleted": False, "executed": False,
                      "sent": False,
                      "external_send": False},
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": "consistency only",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["delivery_audit_hash"] = _hash(receipt)
    watch = watch_health_alert_delivery(
        receipt, None, now=NOW + timedelta(minutes=5))
    assert watch["events"] == ["baseline", "new_finding"], watch
    assert watch["primary_event"] == "new_finding", watch
    assert watch["status"] == "blocked", watch
    assert finding in watch["blocked_findings"]
    assert "rotation_baseline_declared_not_recovery" \
        in watch["reasons"]
    assert watch["live_allowed"] is False


def test_latest_unlabelled_record_generation_unknown():
    # Labelled active demo+real, then a latest contest
    # record with no key_id: fresh-environment unlabelled
    # latest escapes neither gate.
    bundles, proof = rotated_archive()
    contest = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=3), 1, NEW), NEW)
    contest["manifest"].pop("key_id", None)
    contest["manifest"]["manifest_hash"] = _hash({
        k: v for k, v in contest["manifest"].items()
        if k != "manifest_hash"})
    contest["receipt"]["manifest_hash"] = \
        contest["manifest"]["manifest_hash"]
    contest["receipt"]["manifest_binding_hash"] = _hash({
        "receipt_hash": contest["receipt"]["receipt_hash"],
        "manifest_hash": contest["manifest"]["manifest_hash"]})
    verdict = audit_archive(
        bundles + [contest], now=NOW + timedelta(hours=4),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof])
    assert verdict["status"] != "complete"
    assert any(
        f.startswith(
            "archive_latest_record_generation_unknown")
        for f in verdict["blocked_findings"]), verdict
    assert "active_generation_capture_owed" in verdict["owed"]


def test_rotation_suffix_grammar_and_primary_event():
    from goldenswing.execution.terminal_health_alert_delivery \
        import rotation_finding_class
    # Closed suffix grammar: env/entry/field only.
    assert rotation_finding_class(
        "identity_key_generation_transition:demo:"
        "entry_0->entry_1") == \
        "identity_key_rotation_unattested"
    assert rotation_finding_class(
        "identity_key_generation_changed_in_archive:"
        "demo:SECRET") is None
    assert rotation_finding_class(
        "identity_key_generation_changed_in_archive:") \
        is None
    assert rotation_finding_class(
        "identity_key_generation_mismatch") == \
        "identity_key_generation_mismatch"
    assert rotation_finding_class(
        "entry_2:identity_key_generation_changed_"
        "in_archive:demo") == \
        "identity_key_rotation_unattested"


def _single_gen_archive():
    demo = _fix_receipt_hmac(forged(NOW, 0, NEW), NEW)
    demo2 = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=1), 0, NEW), NEW)
    real = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=2), 2, NEW), NEW)
    return [demo, demo2, real]


def _downgrade_v1(bundles):
    for kept in bundles:
        manifest = kept["manifest"]
        _kb, _ = identity_key_bytes(NEW)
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
        _fix_receipt_hmac(kept, NEW)
    return bundles


def test_v1_archive_and_health_blocked_not_complete():
    # Decision: per-bundle dual-accept owed, archive/health
    # never complete on v1 (transplant-shaped) identity.
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    bundles = _downgrade_v1(_single_gen_archive())
    at = NOW + timedelta(hours=3)
    verdict = audit_archive(
        bundles, now=at, identity_key=NEW)
    assert verdict["status"] == "blocked", verdict
    assert "identity_binding_v1_not_actionable" in \
        verdict["blocked_findings"]
    assert "identity_binding_v1_source_capture_" \
        "receipt_unbound" in verdict["owed"]
    assert "identity_binding_rebind_owed" in verdict["owed"]
    index = build_archive_index(
        bundles, created_at=at, identity_key=NEW)
    health = score_terminal_health(
        bundles, index=index, now=at, identity_key=NEW)
    assert health["status"] == "blocked", health
    assert health["ok"] is False
    assert health["live_allowed"] is False
    # Control: v2 single-generation archive completes.
    control = audit_archive(
        _single_gen_archive(), now=at, identity_key=NEW)
    assert control["status"] == "complete", control


def test_legacy_unbound_archive_blocked_not_complete():
    bundles = _single_gen_archive()
    for kept in bundles:
        manifest = kept["manifest"]
        manifest.pop("identity_binding_hmac", None)
        manifest["manifest_hash"] = _hash({
            k: v for k, v in manifest.items()
            if k != "manifest_hash"})
        kept["receipt"]["manifest_hash"] = \
            manifest["manifest_hash"]
        kept["receipt"]["manifest_binding_hash"] = _hash({
            "receipt_hash": kept["receipt"]["receipt_hash"],
            "manifest_hash": manifest["manifest_hash"]})
        _fix_receipt_hmac(kept, NEW)
    verdict = audit_archive(
        bundles, now=NOW + timedelta(hours=3),
        identity_key=NEW)
    assert verdict["status"] == "blocked", verdict
    assert "identity_binding_unbound_legacy_" \
        "not_actionable" in verdict["blocked_findings"]
    assert verdict["live_allowed"] is False


def test_cascade_watch_key_id_binding():
    # Every cascade receipt binds its key generation;
    # verify with no key owes by name, verify with the
    # retired generation blocks by name, neither reads
    # as tamper or complete.
    from goldenswing.execution.terminal_evidence import (
        identity_key_id)
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    from goldenswing.execution.terminal_health_alert import (
        evaluate_health_alert)
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            audit_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            verify_health_alert_delivery_watch,
            watch_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            audit_health_alert_delivery_watch_delivery,
            verify_health_alert_delivery_watch_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery_watch \
        import (
            verify_health_alert_delivery_watch_delivery_watch,
            watch_health_alert_delivery_watch_delivery)
    bundles = _single_gen_archive()
    at = NOW + timedelta(hours=3)
    index = build_archive_index(
        bundles, created_at=at, identity_key=NEW)
    health = score_terminal_health(
        bundles, index=index, now=at, identity_key=NEW)
    alert = evaluate_health_alert(
        [health], bundles, index=index, now=at,
        identity_key=NEW)
    delivery = audit_health_alert_delivery(
        alert, [health], bundles, index=index, now=at,
        identity_key=NEW)
    _kb, _ = identity_key_bytes(NEW)
    expected_id = identity_key_id(_kb)
    watch = watch_health_alert_delivery(
        delivery, None, now=at, identity_key=NEW)
    assert watch["identity_key_present"] is True
    assert watch["identity_key_id"] == expected_id
    ok = verify_health_alert_delivery_watch(
        watch, delivery, None, now=at, identity_key=NEW)
    assert ok["status"] == watch["status"], ok
    owed = verify_health_alert_delivery_watch(
        watch, delivery, None, now=at)
    assert owed["status"] == "blocked", owed
    assert "receipt_identity_key_owed" in \
        owed["blocked_findings"]
    assert not owed["inconsistent_findings"], owed
    rotated = verify_health_alert_delivery_watch(
        watch, delivery, None, now=at, identity_key=OLD)
    assert rotated["status"] == "blocked", rotated
    assert "receipt_identity_key_generation_mismatch" in \
        rotated["blocked_findings"]
    # Deeper cascade layers bind and verify the same way.
    wd = audit_health_alert_delivery_watch_delivery(
        watch, [], [], [], authorize=False, now=at,
        identity_key=NEW)
    assert wd["identity_key_id"] == expected_id, wd
    wd_rot = verify_health_alert_delivery_watch_delivery(
        wd, watch, [], [], [], authorize=False, now=at,
        identity_key=OLD)
    assert wd_rot["status"] == "blocked", wd_rot
    assert "receipt_identity_key_generation_mismatch" in \
        wd_rot["blocked_findings"]
    wdw = watch_health_alert_delivery_watch_delivery(
        wd, None, now=at, identity_key=NEW)
    assert wdw["identity_key_id"] == expected_id, wdw
    wdw_owed = \
        verify_health_alert_delivery_watch_delivery_watch(
            wdw, wd, None, now=at)
    assert wdw_owed["status"] == "blocked", wdw_owed
    assert "receipt_identity_key_owed" in \
        wdw_owed["blocked_findings"]
    assert watch["live_allowed"] is False


def test_cross_layer_generation_and_v1_vocab():
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            rotation_finding_class)
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    from goldenswing.execution.terminal_health_alert import (
        evaluate_health_alert)
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            audit_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            watch_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            audit_health_alert_delivery_watch_delivery)
    # v1 class survives vocab with wrappers + idempotent.
    assert rotation_finding_class(
        "archive:identity_binding_v1_not_actionable") == \
        "identity_binding_v1_not_actionable"
    assert rotation_finding_class(
        "identity_key_rotation_unattested") == \
        "identity_key_rotation_unattested"
    bundles = _downgrade_v1(_single_gen_archive())
    at = NOW + timedelta(hours=3)
    index = build_archive_index(
        bundles, created_at=at, identity_key=NEW)
    health = score_terminal_health(
        bundles, index=index, now=at, identity_key=NEW)
    alert = evaluate_health_alert(
        [health], bundles, index=index, now=at,
        identity_key=NEW)
    delivery = audit_health_alert_delivery(
        alert, [health], bundles, index=index, now=at,
        identity_key=NEW)
    assert "identity_binding_v1_not_actionable" in \
        delivery["warnings"], delivery
    assert "identity_binding_rebind_owed" in delivery["owed"]
    watch = watch_health_alert_delivery(
        delivery, None, now=at, identity_key=NEW)
    assert watch["status"] == "blocked", watch
    assert "identity_binding_v1_not_actionable" in \
        watch["blocked_findings"]
    # Cross-layer: keyed watch audited keyless / retired
    # generation blocks by name, never complete.
    wd_keyless = \
        audit_health_alert_delivery_watch_delivery(
            watch, [], [], [], authorize=False, now=at)
    assert "receipt_identity_key_owed" in \
        wd_keyless["blocked_findings"], wd_keyless
    wd_old = audit_health_alert_delivery_watch_delivery(
        watch, [], [], [], authorize=False, now=at,
        identity_key=OLD)
    assert "receipt_identity_key_generation_mismatch" in \
        wd_old["blocked_findings"], wd_old
    assert wd_old["live_allowed"] is False


def _legacy(receipt, hash_key):
    legacy = copy.deepcopy(receipt)
    legacy.pop("identity_key_id")
    legacy[hash_key] = _hash({
        k: v for k, v in legacy.items() if k != hash_key})
    return legacy


def _cascade_receipts():
    from goldenswing.execution.terminal_health import (
        score_terminal_health)
    from goldenswing.execution.terminal_health_alert import (
        evaluate_health_alert)
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            audit_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            watch_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            audit_health_alert_delivery_watch_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery_watch \
        import watch_health_alert_delivery_watch_delivery
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery_watch_delivery \
        import (
            audit_health_alert_delivery_watch_delivery_watch_delivery)
    bundles = _single_gen_archive()
    at = NOW + timedelta(hours=3)
    index = build_archive_index(
        bundles, created_at=at, identity_key=NEW)
    health = score_terminal_health(
        bundles, index=index, now=at, identity_key=NEW)
    alert = evaluate_health_alert(
        [health], bundles, index=index, now=at,
        identity_key=NEW)
    delivery = audit_health_alert_delivery(
        alert, [health], bundles, index=index, now=at,
        identity_key=NEW)
    watch = watch_health_alert_delivery(
        delivery, None, now=at, identity_key=NEW)
    wd = audit_health_alert_delivery_watch_delivery(
        watch, [], [], [], authorize=False, now=at,
        identity_key=NEW)
    wdw = watch_health_alert_delivery_watch_delivery(
        wd, None, now=at, identity_key=NEW)
    wdwd = \
        audit_health_alert_delivery_watch_delivery_watch_delivery(
            wdw, [], [], [], authorize=False, now=at,
            identity_key=NEW)
    return at, bundles, index, health, alert, delivery, \
        watch, wd, wdw, wdwd


def test_legacy_receipt_verify_blocked_not_tamper():
    # Decision: exact pre-key_id receipt (or stripped +
    # rehashed new receipt -- indistinguishable) verifies
    # blocked by name at every cascade layer, never
    # complete, never inconsistent/tamper for legacy alone.
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            verify_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            verify_health_alert_delivery_watch)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            verify_health_alert_delivery_watch_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery_watch \
        import verify_health_alert_delivery_watch_delivery_watch
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery_watch_delivery \
        import (
            verify_health_alert_delivery_watch_delivery_watch_delivery)
    (at, bundles, index, health, alert, delivery, watch,
     wd, wdw, wdwd) = _cascade_receipts()
    legacy = "receipt_legacy_identity_key_id_unbound"
    verdicts = [
        verify_health_alert_delivery(
            _legacy(delivery, "delivery_audit_hash"), alert,
            [health], bundles, index=index, now=at,
            identity_key=NEW),
        verify_health_alert_delivery_watch(
            _legacy(watch, "watch_hash"), delivery, None,
            now=at, identity_key=NEW),
        verify_health_alert_delivery_watch_delivery(
            _legacy(wd, "watch_delivery_hash"), watch, [],
            [], [], authorize=False, now=at,
            identity_key=NEW),
        verify_health_alert_delivery_watch_delivery_watch(
            _legacy(wdw, "watch_hash"), wd, None, now=at,
            identity_key=NEW),
        verify_health_alert_delivery_watch_delivery_watch_delivery(
            _legacy(wdwd, "watch_delivery_watch_delivery_hash"), wdw, [],
            [], [], authorize=False, now=at,
            identity_key=NEW),
    ]
    for verdict in verdicts:
        assert verdict["status"] == "blocked", verdict
        assert legacy in verdict["blocked_findings"], verdict
        assert not verdict["inconsistent_findings"], verdict
        assert verdict["live_allowed"] is False


def test_legacy_upstream_blocked_not_upgraded():
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            watch_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            audit_health_alert_delivery_watch_delivery)
    (at, bundles, index, health, alert, delivery, watch,
     wd, wdw, wdwd) = _cascade_receipts()
    legacy = "receipt_legacy_identity_key_id_unbound"
    watched = watch_health_alert_delivery(
        _legacy(delivery, "delivery_audit_hash"), None,
        now=at, identity_key=NEW)
    assert watched["status"] == "blocked", watched
    assert legacy in watched["blocked_findings"], watched
    audited = audit_health_alert_delivery_watch_delivery(
        _legacy(watch, "watch_hash"), [], [], [],
        authorize=False, now=at, identity_key=NEW)
    assert audited["status"] == "blocked", audited
    assert legacy in audited["blocked_findings"], audited
    assert audited["live_allowed"] is False


def test_no_orphan_cascade_modules_or_scripts():
    # Production cascade ends at watch-delivery-watch-
    # delivery; every terminal cascade module/script on
    # disk must import only modules that exist (no mega
    # orphan, no dangling CLI).
    import ast
    import os
    root = os.path.join(os.path.dirname(__file__), "..")
    for folder in ("goldenswing/execution", "scripts"):
        for name in os.listdir(os.path.join(root, folder)):
            if "terminal_health_alert" not in name:
                continue
            path = os.path.join(root, folder, name)
            tree = ast.parse(open(path).read())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and \
                        node.module and node.module.startswith(
                            "goldenswing."):
                    parts = node.module.split(".")[1:]
                    target = os.path.join(
                        root, "goldenswing", *parts) + ".py"
                    assert os.path.exists(target), (
                        path, node.module)
    # Docs must not instruct importing deleted cascade
    # modules or running dangling cascade scripts.
    import re
    docs = os.path.join(root, "docs")
    for name in os.listdir(docs):
        text = open(os.path.join(docs, name),
                    errors="ignore").read()
        for mod in re.findall(
                r"goldenswing\.execution\."
                r"(terminal_health_alert[\w]*)", text):
            assert os.path.exists(os.path.join(
                root, "goldenswing", "execution",
                mod + ".py")), (name, mod)
        for script in re.findall(
                r"scripts/(terminal_health_alert[\w]*\.py)",
                text):
            assert os.path.exists(os.path.join(
                root, "scripts", script)), (name, script)


def test_legacy_watch_never_reaches_sender_or_diff():
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            watch_health_alert_delivery)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            deliver_health_alert_delivery_watch)
    (at, bundles, index, health, alert, delivery, watch,
     wd, wdw, wdwd) = _cascade_receipts()
    legacy_watch = _legacy(watch, "watch_hash")
    legacy_watch["escalation"]["recommended_action"] = \
        "escalate_owner"
    legacy_watch["watch_hash"] = _hash({
        k: v for k, v in legacy_watch.items()
        if k != "watch_hash"})
    calls = []

    def sender(payload):
        calls.append(payload)
        return {"outcome": "delivered",
                "provider_message_digest": "a" * 64}

    result = deliver_health_alert_delivery_watch(
        legacy_watch, sender, authorize=True,
        sender_digest="b" * 64, now=at, identity_key=NEW)
    assert calls == [], result
    assert result["status"] == "blocked", result
    assert "receipt_legacy_identity_key_id_unbound" in \
        result["blocked_findings"], result
    # Legacy baseline manufactures no recovered/no_change.
    watched = watch_health_alert_delivery(
        delivery, _legacy(delivery, "delivery_audit_hash"),
        now=at, identity_key=NEW)
    assert watched["comparable"] is False, watched
    assert "recovered" not in watched["events"], watched
    assert "no_change" not in watched["events"], watched
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch_delivery import (
            watch_dedupe_key)
    assert watch_dedupe_key(legacy_watch, now=at) is None
    assert watched["status"] == "blocked", watched


def test_demo_rebind_proof_applicability_and_receipt_pin():
    bundles, _ = rotated_archive()
    demo_old, demo_new, real_new = bundles
    proof = demo_rebind_proof(demo_old, real_new)
    key_map = identity_key_map(NEW, OLD)
    # Same-generation pair + proof: named not-applicable,
    # never silently accepted decoration.
    same = verify_bundle(
        real_new, now=NOW + timedelta(hours=2),
        identity_key=NEW, identity_keys=key_map,
        demo_bundle=demo_new, require_live=True,
        allow_demo_identity_change=True,
        demo_rebind_proofs=[proof])
    assert same["status"] != "complete"
    assert "demo_rebind_proof_not_applicable" in \
        same["blocked_findings"]
    # Proof where no demo binding is judged at all.
    alone = verify_bundle(
        demo_new, now=NOW + timedelta(hours=1),
        identity_key=NEW, identity_keys=key_map,
        demo_rebind_proofs=[proof])
    assert "demo_rebind_proof_not_applicable" in \
        alone["blocked_findings"]
    # Receipt generation label stripped from the demo:
    # manifest label alone cannot carry the proof.
    stripped = copy.deepcopy(demo_old)
    stripped["receipt"]["key_id"] = None
    blocked = verify_bundle(
        real_new, now=NOW + timedelta(hours=2),
        identity_key=NEW, identity_keys=key_map,
        demo_bundle=stripped, require_live=True,
        allow_demo_identity_change=True,
        demo_rebind_proofs=[proof])
    assert blocked["status"] != "complete"
    assert "demo_binding_key_generation_mismatch" in \
        blocked["blocked_findings"]
    assert blocked["live_allowed"] is False


def test_demo_rebind_retired_expiry_and_continuity_policy():
    from goldenswing.execution.terminal_continuity import (
        monitor_continuity, normalize_continuity_policy)
    bundles, _ = rotated_archive()
    demo_old, _, real_new = bundles
    proof = demo_rebind_proof(
        demo_old, real_new, archive=[demo_old, real_new])
    index, _ = _adjacency_for(
        [demo_old, real_new], demo_old, real_new)
    key_map = identity_key_map(NEW, OLD)
    # A fresh old-generation demo captured after the demo
    # rebind's rebound_at is a retired-key mint: blocked.
    late_old = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=4), 0, OLD), OLD)
    verdict = audit_archive(
        [demo_old, real_new, late_old],
        now=NOW + timedelta(hours=5), identity_key=NEW,
        identity_keys=key_map, rebind_proofs=[proof],
        allow_demo_identity_change=True)
    assert any(f.startswith(
        "prev_generation_captured_after_rebind")
        for f in verdict["blocked_findings"]), \
        verdict["blocked_findings"]
    assert verdict["live_allowed"] is False
    # Continuity policy carries the identity-change
    # declaration through archive recomputation.
    assert normalize_continuity_policy({})[
        "allow_demo_identity_change"] is False
    declared = monitor_continuity(
        [demo_old, real_new], index=index,
        now=NOW + timedelta(hours=3),
        policy={"allow_demo_identity_change": True,
                "require_index": False},
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert not any("demo_proof_key_generation_mismatch" in f
                   for f in declared["blocked_findings"]), \
        declared["blocked_findings"]
    undeclared = monitor_continuity(
        [demo_old, real_new], index=index,
        now=NOW + timedelta(hours=3),
        policy={"require_index": False},
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[proof])
    assert any("demo" in f and "mismatch" in f or
               "undeclared" in f
               for f in undeclared["blocked_findings"]), \
        undeclared["blocked_findings"]


def test_demo_recapture_after_real_two_proofs_clears_archive(
        tmp_path):
    # Operator recapture sequence: demo-old + real-new with
    # demo rebind proof blocks latest-record; re-capturing
    # demo under the active generation after the real
    # capture clears it only with BOTH proofs -- the demo
    # proof (demo->real) and a same-environment proof
    # binding demo-old -> demo-recap exact hashes.
    bundles, _ = rotated_archive()
    demo_old, _, real_new = bundles
    demo_recap = _fix_receipt_hmac(
        forged(NOW + timedelta(hours=3), 0, NEW), NEW)
    archive = [demo_old, real_new, demo_recap]
    index, demo_adjacency = _adjacency_for(
        archive, demo_old, real_new, created_hours=4)
    _, same_adjacency = _adjacency_for(
        archive, demo_old, demo_recap, created_hours=4)
    demo_proof = demo_rebind_proof(
        demo_old, real_new, archive=archive)
    # demo_rebind_proof builds its index at +3h; rebuild
    # adjacency at +4h so it matches the audit index.
    demo_proof = make_demo_key_rebind_proof(
        old_key=OLD, new_key=NEW, symbol="XAUUSD",
        old_login_hmac=demo_old["manifest"]["account"][
            "login_hmac"],
        old_server_hmac=demo_old["manifest"]["terminal"][
            "server_hmac"],
        new_login_hmac=real_new["manifest"]["account"][
            "login_hmac"],
        new_server_hmac=real_new["manifest"]["terminal"][
            "server_hmac"],
        old_bundle_hash=_bundle_hash(demo_old),
        new_bundle_hash=_bundle_hash(real_new),
        rebound_at=(NOW + timedelta(minutes=30)).isoformat(),
        adjacency=demo_adjacency)
    same_env_proof = make_key_rebind_proof(
        old_key=OLD, new_key=NEW, environment="demo",
        symbol="XAUUSD",
        old_login_hmac=demo_old["manifest"]["account"][
            "login_hmac"],
        old_server_hmac=demo_old["manifest"]["terminal"][
            "server_hmac"],
        new_login_hmac=demo_recap["manifest"]["account"][
            "login_hmac"],
        new_server_hmac=demo_recap["manifest"]["terminal"][
            "server_hmac"],
        old_bundle_hash=_bundle_hash(demo_old),
        new_bundle_hash=_bundle_hash(demo_recap),
        rebound_at=(NOW + timedelta(minutes=30)).isoformat(),
        adjacency=same_adjacency)
    key_map = identity_key_map(NEW, OLD)
    # Demo proof only: latest gate clears, generation
    # transition in demo still blocks by name.
    one_proof = audit_archive(
        archive, index=index, now=NOW + timedelta(hours=4),
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[demo_proof],
        allow_demo_identity_change=True)
    assert one_proof["status"] != "complete"
    assert "archive_latest_record_not_active_generation:demo" \
        not in one_proof["blocked_findings"]
    assert any(f.startswith(
        "identity_key_generation_changed_in_archive")
        for f in one_proof["blocked_findings"]), \
        one_proof["blocked_findings"]
    # Both proofs: complete, stale demo-capture owed gone.
    verdict = audit_archive(
        archive, index=index, now=NOW + timedelta(hours=4),
        identity_key=NEW, identity_keys=key_map,
        rebind_proofs=[demo_proof, same_env_proof],
        allow_demo_identity_change=True)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert "active_generation_demo_capture_owed" not in \
        verdict["owed"]
    assert verdict["live_allowed"] is False
    # Archive CLI proves the same sequence end to end
    # (wall-clock freshness makes the dated fixture
    # expired-at-audit; assert the named gates, not exit 0).
    import os
    import subprocess
    import sys
    from pathlib import Path
    paths = []
    for name, bundle in (("demo_old", demo_old),
                         ("real", real_new),
                         ("demo_recap", demo_recap)):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(bundle))
        paths.append(path)
    proof_paths = []
    for name, proof in (("demo_proof", demo_proof),
                        ("same_env", same_env_proof)):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(proof))
        proof_paths.append(path)
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "terminal_snapshot_archive.py"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=NEW,
               GS_TERMINAL_PREV_IDENTITY_KEY=OLD)
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(index))
    cmd = [sys.executable, str(script),
           "--allow-demo-identity-change",
           "--index", str(index_path)]
    for path in paths:
        cmd += ["--bundle", str(path)]
    for path in proof_paths:
        cmd += ["--rebind-proof", str(path)]
    run = subprocess.run(cmd, capture_output=True, text=True,
                         env=env)
    cli = json.loads(run.stdout)
    assert "archive_latest_record_not_active_generation:demo" \
        not in cli["blocked_findings"], run.stderr
    assert not any(f.startswith(
        "identity_key_generation_changed_in_archive")
        for f in cli["blocked_findings"]), cli["blocked_findings"]
    assert "active_generation_demo_capture_owed" not in \
        cli["owed"]
    assert cli["live_allowed"] is False


def test_legacy_policy_class_survives_delivery_watch_vocab():
    from goldenswing.execution.terminal_health_alert_delivery \
        import rotation_finding_class
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            _sanitize_finding)
    finding = ("receipt_legacy_policy_allow_demo_identity_"
               "change_unbound")
    assert rotation_finding_class(
        f"alert_verify:current_verify:{finding}") == finding
    assert _sanitize_finding(
        f"alert_verify:current_verify:{finding}") == finding
    # Arbitrary suffix never collapse-accepted.
    assert rotation_finding_class(
        f"{finding}:secret_shaped_suffix") is None


def test_legacy_policy_watch_baseline_not_absorbed():
    # Delivery-complete receipt naming the legacy class in
    # warnings: watch baseline blocks as new_finding instead
    # of absorbing it as a fresh monitor start.
    from goldenswing.execution.terminal_health_alert_delivery \
        import normalize_delivery_policy
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            watch_health_alert_delivery)
    finding = ("receipt_legacy_policy_allow_demo_identity_"
               "change_unbound")
    receipt = {
        "schema":
            "goldenswing-terminal-health-alert-delivery/1",
        "status": "blocked", "ok": False,
        "audited_at": NOW.isoformat(),
        "policy": normalize_delivery_policy(),
        "identity_key_present": False,
        "identity_key_id": None,
        "alert": {"action": "notify_owner",
                  "severity": "warning",
                  "escalation_level": 1,
                  "fingerprint": "a" * 64,
                  "alert_hash": "b" * 64},
        "delivery": {"state": "undelivered",
                     "required": True,
                     "delivery_proven": False,
                     "trust":
                         "hash_bound_declared_not_proven",
                     "record_count": 0,
                     "valid_record_count": 0,
                     "fixture_record_count": 0,
                     "delivered_count": 0,
                     "accepted_count": 0,
                     "failed_count": 0,
                     "entries": []},
        "acknowledgement": {"present": False,
                            "active": False,
                            "expired": False,
                            "condition_fixed": False,
                            "ack_is_not_fixed": True},
        "reasons": [], "findings": [finding],
        "inconsistent_findings": [],
        "blocked_findings": [finding],
        "warnings": [finding],
        "owed": ["receipt_remint_owed"],
        "deleted": False, "sent": False,
        "external_send": False,
        "execution": {"deleted": False, "executed": False,
                      "sent": False,
                      "external_send": False},
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": "consistency only",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["delivery_audit_hash"] = _hash(receipt)
    watch = watch_health_alert_delivery(
        receipt, None, now=NOW + timedelta(minutes=5))
    assert watch["status"] == "blocked", watch
    assert watch["primary_event"] == "new_finding", watch
    assert finding in watch["blocked_findings"]
    assert watch["live_allowed"] is False


def test_demo_relabel_clone_does_not_clear_latest_gate():
    # Non-key-holder relabels a cloned old demo to the
    # active key_id, bumps captured_at, rehashes unkeyed
    # checksums: archive goes inconsistent on binding
    # HMACs AND the latest-record recapture naming survives.
    bundles, _ = rotated_archive()
    demo_old, demo_new, real_new = bundles
    proof = demo_rebind_proof(demo_old, real_new)
    clone = copy.deepcopy(demo_old)
    active_kid = demo_new["manifest"]["key_id"]
    clone["manifest"]["key_id"] = active_kid
    clone["receipt"]["key_id"] = active_kid
    later = (NOW + timedelta(hours=3)).isoformat()
    clone["manifest"]["captured_at"] = later
    clone["receipt"]["captured_at"] = later
    if "snapshot" in clone:
        clone["snapshot"]["captured_at"] = later
    clone["manifest"]["manifest_hash"] = _hash({
        k: v for k, v in clone["manifest"].items()
        if k != "manifest_hash"})
    clone["receipt"]["manifest_hash"] = \
        clone["manifest"]["manifest_hash"]
    clone["receipt"]["manifest_binding_hash"] = _hash({
        "receipt_hash": clone["receipt"]["receipt_hash"],
        "manifest_hash": clone["manifest"]["manifest_hash"]})
    verdict = audit_archive(
        [demo_old, real_new, clone],
        now=NOW + timedelta(hours=4),
        identity_key=NEW,
        identity_keys=identity_key_map(NEW, OLD),
        rebind_proofs=[proof],
        allow_demo_identity_change=True)
    assert verdict["status"] == "inconsistent", \
        verdict["findings"]
    assert "archive_latest_record_not_active_generation:demo" \
        in verdict["blocked_findings"], verdict["findings"]
    assert verdict["live_allowed"] is False
