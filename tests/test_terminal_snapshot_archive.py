"""Archive audit proof: chronology/continuity/index, never live.

A forged archive of live-shaped bundles can audit consistent --
the stated honesty bound, tested here so nobody upgrades the
claim.  Live proof remains the host run, demo first, kept.
"""
import copy
import hashlib
import hmac
import json
import os
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index)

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

    def __init__(self, at, **over):
        self.terminal = over.get("terminal", Terminal(True, 4755))
        self.account = over.get("account", Account(
            123456, "Broker-Demo", 10000.0, 10010.0, 9990.0,
            "USD", 0))
        self.symbol = over.get(
            "symbol", Symbol("XAUUSD", 2, 0.01, 0.01, 50.0, 0.01,
                             4, 2, 0, 0))
        self.tick = over.get(
            "tick", Tick(2650.10, 2650.40, at.timestamp() - 30))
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


def bundle(at=NOW, fake=None, with_snapshot=False,
           symbol_name="XAUUSD", **kw):
    result = produce_manifest(fake or FakeMT5(at),
                              symbol=symbol_name,
                              identity_key=KEY, now=at, **kw)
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
    """Recompute checksums + #15 pair binding (forgery move).

    receipt_hash binds the core receipt (binding fields
    excluded); manifest carries producer_receipt_hash; receipt
    carries manifest_hash/manifest_binding_hash and the binding
    HMAC recomputed with KEY -- this forger holds the identity
    key, the stated honesty bound.  Legit bundles come from
    produce_manifest, never from this helper.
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


def forged_live(at, trade_mode=0, login=123456, server="Broker",
                symbol="XAUUSD"):
    fake = FakeMT5(at, account=Account(
        login, server, 10000.0, 10010.0, 9990.0, "USD",
        trade_mode), symbol=Symbol(
            symbol, 2, 0.01, 0.01, 50.0, 0.01, 4, 2, 0, 0))
    kept = bundle(at, fake, with_snapshot=True,
                  symbol_name=symbol)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    return rehash(kept)


def demo_real_archive():
    return [forged_live(NOW, 0),
            forged_live(NOW + timedelta(hours=2), 2)]


def test_demo_then_real_archive_complete_and_expired_named():
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert index["entry_count"] == 2
    assert [e["environment"] for e in index["entries"]] == \
        ["demo", "real"]
    assert index["entries"][1]["prev_entry_hash"] == \
        index["entries"][0]["entry_hash"]
    assert "123456" not in repr(index)
    assert "Broker" not in repr(index)
    # Audited a week later: bundles are expired evidence, and
    # the audit says so instead of failing them as stale.
    verdict = audit_archive(
        bundles, index=index, now=NOW + timedelta(days=7),
        identity_key=KEY, require_index=True,
        require_live_demo=True)
    assert verdict["status"] == "complete"
    assert verdict["ok"] is True
    assert verdict["expired_at_audit"] == 2
    assert verdict["fresh_at_audit"] == 0
    assert verdict["demo_first"]["satisfied"] is True
    assert verdict["demo_first"]["scope"] == \
        "demo_reverified_at_capture_by_archive"
    # Demo generation stated in the archive summary, not
    # implied-by-complete.
    assert verdict["demo_first"][
        "demo_identity_binding_version"] == 3
    assert verdict["index"]["ok"] is True
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False
    assert verdict["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert verdict["capture_authenticity_proven"] is False
    assert "capture_authenticity_owed" in verdict["owed"]


def test_real_before_or_without_demo_blocks_named():
    real_only = [forged_live(NOW, 2)]
    verdict = audit_archive(real_only, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert "demo_before_first_real_missing" in \
        verdict["blocked_findings"]
    # Demo captured after the real bundle does not cure it.
    late_demo = [forged_live(NOW, 2),
                 forged_live(NOW + timedelta(hours=1), 0)]
    verdict = audit_archive(late_demo, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["demo_first"]["satisfied"] is False
    # Same-instant demo is not strictly before.
    same = [forged_live(NOW, 0), forged_live(NOW, 2)]
    verdict = audit_archive(same, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["demo_first"]["satisfied"] is False
    # A rehearsal demo is not a live demo.
    rehearsal = [bundle(NOW), forged_live(
        NOW + timedelta(hours=1), 2)]
    verdict = audit_archive(rehearsal, now=NOW + timedelta(hours=3), identity_key=KEY,
                            require_live_demo=True)
    assert verdict["status"] == "blocked"
    assert "live_demo_required_missing" in \
        verdict["blocked_findings"]


def test_tampered_and_future_bundles_inconsistent():
    bundles = demo_real_archive()
    bundles[1]["manifest"]["account"]["balance"] = 1.0
    verdict = audit_archive(bundles, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("manifest_hash_mismatch" in f
               for f in verdict["inconsistent_findings"])
    future = [bundle(NOW + timedelta(days=1))]
    verdict = audit_archive(future, now=NOW, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.endswith("captured_in_future")
               for f in verdict["inconsistent_findings"])


def test_duplicate_bundle_blocks_and_collision_inconsistent():
    kept = bundle(NOW)
    verdict = audit_archive([kept, copy.deepcopy(kept)], now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any(f.startswith("duplicate_bundle_in_archive")
               for f in verdict["blocked_findings"])
    # Same manifest, different receipt: a collision, not a copy.
    # Under the #15 bound pair a legit rebind would change the
    # manifest (producer_receipt_hash), so the collision shape
    # is a forged receipt re-bound to the original manifest
    # hash while the manifest still points at the old receipt.
    other = copy.deepcopy(kept)
    other["receipt"]["server_utc_offset_seconds"] = 3600
    other = rehash(other)
    other["manifest"] = copy.deepcopy(kept["manifest"])
    other["receipt"]["manifest_hash"] = \
        kept["manifest"]["manifest_hash"]
    other["receipt"]["manifest_binding_hash"] = _hash({
        "receipt_hash": other["receipt"]["receipt_hash"],
        "manifest_hash": kept["manifest"]["manifest_hash"]})
    other["receipt"]["receipt_binding_hmac"] = hmac.new(
        KEY.encode(),
        f"goldenswing-terminal-receipt-binding-v2:{other['receipt']['key_id']}:{other['receipt']['receipt_hash']}"
        f":{kept['manifest']['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    verdict = audit_archive([kept, other], now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("manifest_hash_collision")
               for f in verdict["inconsistent_findings"])
    assert any("manifest_receipt_unbound" in f
               for f in verdict["inconsistent_findings"])


def test_identity_and_symbol_continuity_per_environment():
    # Demo -> real legitimately changes account; within demo a
    # second login is an owner decision, named blocked.
    bundles = [forged_live(NOW, 0, login=111),
               forged_live(NOW + timedelta(hours=1), 0, login=222),
               forged_live(NOW + timedelta(hours=2), 2, login=333)]
    verdict = audit_archive(bundles, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert "account_identity_changed_in_archive:demo" in \
        verdict["blocked_findings"]
    assert verdict["continuity"]["demo"][
        "distinct_login_hmacs"] == 2
    assert "111" not in repr(verdict["findings"])
    # Demo symbol binding is exact (#16): a broker-suffix demo
    # does not prove the unsuffixed real bundle, named blocked.
    suffix = [forged_live(NOW, 0, symbol="XAUUSD.m"),
              forged_live(NOW + timedelta(hours=1), 2)]
    verdict = audit_archive(suffix, now=NOW + timedelta(hours=3), identity_key=KEY,
                            expected_symbol="XAUUSD")
    assert verdict["status"] == "blocked"
    assert any("demo_proof_symbol_mismatch" in f
               for f in verdict["blocked_findings"])
    changed = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(hours=1), 2,
                           symbol="EURUSD")]
    verdict = audit_archive(changed, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any(f.startswith("symbol_changed_in_archive")
               for f in verdict["blocked_findings"])


def test_gap_and_retention_bounds_named_never_deleted():
    bundles = [bundle(NOW), bundle(NOW + timedelta(days=3))]
    verdict = audit_archive(
        bundles, now=NOW + timedelta(days=30), identity_key=KEY,
        max_gap_seconds=86400,
        max_retention_seconds=7 * 86400)
    assert verdict["status"] == "blocked"
    assert any(f.startswith("capture_gap_exceeded")
               for f in verdict["blocked_findings"])
    assert sum(f.startswith("retention_exceeded")
               for f in verdict["blocked_findings"]) == 2
    assert verdict["max_capture_gap_seconds"] == 3 * 86400
    assert len(bundles) == 2  # audit deleted nothing


def test_index_tamper_missing_unindexed_and_backdating():
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    # Edited entry breaks its hash and the chain.
    edited = copy.deepcopy(index)
    edited["entries"][0]["environment"] = "real"
    verdict = audit_archive(bundles, index=edited, now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("hash_mismatch" in f
               for f in verdict["inconsistent_findings"])
    # Re-hashed forgery still disagrees with the bundles.
    forged = copy.deepcopy(index)
    forged["entries"][0]["status_at_capture"] = "blocked"
    forged["entries"][0]["entry_hash"] = _hash({
        k: v for k, v in forged["entries"][0].items()
        if k != "entry_hash"})
    forged["entries"][1]["prev_entry_hash"] = \
        forged["entries"][0]["entry_hash"]
    forged["entries"][1]["entry_hash"] = _hash({
        k: v for k, v in forged["entries"][1].items()
        if k != "entry_hash"})
    forged["head_entry_hash"] = forged["entries"][1]["entry_hash"]
    forged["index_hash"] = _hash({
        k: v for k, v in forged.items() if k != "index_hash"})
    verdict = audit_archive(bundles, index=forged, now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("status_at_capture_mismatch" in f
               for f in verdict["inconsistent_findings"])
    # Dropped bundle and extra bundle both named.
    verdict = audit_archive(bundles[:1], index=index, now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert any(f.startswith("index_entry_without_bundle")
               for f in verdict["inconsistent_findings"])
    extra = bundles + [bundle(NOW + timedelta(hours=5))]
    verdict = audit_archive(extra, index=index, now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert any(f.startswith("unindexed_bundle")
               for f in verdict["inconsistent_findings"])
    # The builder refuses to backdate an index.
    try:
        build_archive_index(bundles, created_at=NOW,
                            identity_key=KEY)
        raise AssertionError("backdated index built")
    except ValueError as exc:
        assert "before_last_capture" in str(exc)
    # Promotion claim in an index is inconsistent, rehash or not.
    claimed = copy.deepcopy(index)
    claimed["promotion_authorized"] = True
    claimed["index_hash"] = _hash({
        k: v for k, v in claimed.items() if k != "index_hash"})
    verdict = audit_archive(bundles, index=claimed, now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert "index_promotion_claimed" in \
        verdict["inconsistent_findings"]
    assert verdict["promotion_authorized"] is False


def test_duplicate_bundle_in_index_inconsistent():
    kept = bundle(NOW)
    index = build_archive_index(
        [kept, copy.deepcopy(kept)],
        created_at=NOW + timedelta(hours=1), identity_key=KEY)
    verdict = audit_archive(
        [kept, copy.deepcopy(kept)], index=index,
        now=NOW + timedelta(hours=1), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.endswith("duplicate_bundle_hash")
               for f in verdict["inconsistent_findings"])


def test_snapshot_privacy_and_recompute_requirement():
    kept = bundle(NOW, with_snapshot=True)
    verdict = audit_archive([kept], now=NOW, identity_key=KEY,
                            require_snapshot_recompute=True)
    assert verdict["status"] == "complete"
    assert "private_snapshot_storage_owed" in verdict["owed"]
    assert "123456" not in repr(verdict)
    assert "Broker-Demo" not in repr(verdict)
    # Without the snapshot, recompute-required blocks named.
    verdict = audit_archive([bundle(NOW)], now=NOW,
                            identity_key=KEY,
                            require_snapshot_recompute=True)
    assert verdict["status"] == "blocked"
    assert any(f.endswith("snapshot_recompute_required")
               for f in verdict["blocked_findings"])
    assert "snapshot_recompute_owed" in verdict["owed"]


def test_rehearsal_archive_complete_but_live_owed():
    verdict = audit_archive([bundle(NOW)], now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "complete"
    assert "host_live_capture_owed" in verdict["owed"]
    assert "archive_index_owed" in verdict["owed"]
    verdict = audit_archive([bundle(NOW)], now=NOW,
                            identity_key=KEY, require_index=True)
    assert verdict["status"] == "blocked"
    assert "archive_index_required_missing" in \
        verdict["blocked_findings"]
    verdict = audit_archive([], now=NOW, identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert "archive_empty" in verdict["blocked_findings"]


def test_forged_archive_consistency_only_honesty_bound():
    # The bound, stated as a test: unkeyed hashes + self-declared
    # source cannot prove any bundle touched a terminal.
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    verdict = audit_archive(bundles, index=index, now=NOW + timedelta(hours=3),
                            identity_key=KEY, require_index=True,
                            require_live_demo=True)
    assert verdict["status"] == "complete"
    assert "authenticity" in verdict["honesty_bound"]
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False


def test_input_order_sorted_and_named():
    bundles = demo_real_archive()[::-1]
    verdict = audit_archive(bundles, now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete"
    assert "input_not_chronological_sorted_for_audit" in \
        verdict["notes"]
    assert [e["environment"] for e in verdict["entries"]] == \
        ["demo", "real"]


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_archive.py"),
         *argv], capture_output=True, text=True, env=env)


def test_cli_build_index_then_audit_exit_codes(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    archive = tmp / "archive"
    archive.mkdir()
    past = NOW - timedelta(days=2)
    for name, kept in (("a-demo.json", forged_live(past, 0)),
                       ("b-real.json", forged_live(
                           past + timedelta(hours=2), 2))):
        (archive / name).write_text(json.dumps(kept))
    index_path = archive / "index.json"
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--out", str(index_path))
    assert run.returncode == 0, run.stderr
    built = json.loads(index_path.read_text())
    assert built["entry_count"] == 2
    # The index inside the archive dir is not read as a bundle.
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path), "--require-index",
               "--require-live-demo")
    assert run.returncode == 0, run.stderr
    verdict = json.loads(run.stdout)
    assert verdict["status"] == "complete"
    assert verdict["bundle_count"] == 2
    # Tamper a kept bundle: audit must refuse named, exit 3.
    kept = json.loads((archive / "b-real.json").read_text())
    kept["manifest"]["account"]["balance"] = 1.0
    (archive / "b-real.json").write_text(json.dumps(kept))
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path), "--require-index")
    assert run.returncode == 3
    assert json.loads(run.stdout)["status"] == "inconsistent"
    # Duplicate JSON keys and missing inputs are usage, exit 2.
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("--bundle", str(bad))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    run = _cli("--archive-dir", str(tmp / "missing"))
    assert run.returncode == 2
    run = _cli("--build-index", "--index", str(index_path),
               "--archive-dir", str(archive))
    assert run.returncode == 2
    # Repeatable --bundle works; a symlinked bundle is refused.
    one = tmp / "one.json"
    one.write_text(json.dumps(bundle(
        NOW - timedelta(days=2))))
    run = _cli("--bundle", str(one), "--bundle", str(one))
    assert run.returncode == 3  # duplicate bundle, named
    assert "duplicate_bundle_in_archive" in run.stdout
    link = tmp / "link.json"
    try:
        link.symlink_to(one)
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("--bundle", str(link))
        assert run.returncode == 2


def test_garbage_archive_and_index_never_crash():
    for bundles, index in (
            ("not-a-list", None),
            ([None, 42, "x", {"manifest": []}], None),
            ([bundle(NOW)], "not-an-index"),
            ([bundle(NOW)], {"entries": "nope"}),
            ([bundle(NOW)], {"entries": [None, {"x": [1]}],
                             "live_allowed": True}),
            ([{"manifest": {"captured_at": {"x": 1},
                            "account": [], "symbol": "x"},
              "receipt": []}], None)):
        verdict = audit_archive(bundles, index=index, now=NOW + timedelta(hours=3),
                                identity_key=KEY)
        assert verdict["status"] in ("blocked", "inconsistent")
        assert verdict["ok"] is False
        json.dumps(verdict)
    # Mutation fuzz over a real archive + index.
    import random
    rng = random.Random(20261226)
    base_bundles = demo_real_archive()
    base_index = build_archive_index(
        base_bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    for _ in range(300):
        bundles = copy.deepcopy(base_bundles)
        index = copy.deepcopy(base_index)
        target = rng.choice([bundles[0]["manifest"],
                             bundles[1]["receipt"],
                             index, index["entries"][0]])
        key = rng.choice(list(target))
        target[key] = rng.choice(
            [None, 0, "x", [], {}, float("nan"), True])
        verdict = audit_archive(bundles, index=index, now=NOW + timedelta(hours=3),
                                identity_key=KEY)
        assert verdict["status"] in (
            "complete", "blocked", "inconsistent")
        assert verdict["live_allowed"] is False
        json.dumps(verdict, default=str)
        assert "123456" not in repr(verdict["findings"])


# --- carry14-21 fix17 regressions (PR #17 only) ---

def _write_archive(tmp, pairs):
    archive = tmp / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    for name, kept in pairs:
        path = archive / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(kept))
    return archive


def _past_demo_real():
    past = NOW - timedelta(days=2)
    return [("a-demo.json", forged_live(past, 0)),
            ("b-real.json", forged_live(past + timedelta(hours=2), 2))]


def test_every_archive_file_accounted_and_path_bound():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    past = NOW - timedelta(days=2)
    archive = _write_archive(tmp, [
        ("a-demo.json", forged_live(past, 0)),
        ("nested/b-real.JSON",
         forged_live(past + timedelta(hours=2), 2))])
    index_path = archive / "index.json"
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--out", str(index_path))
    assert run.returncode == 0, run.stderr
    built = json.loads(index_path.read_text())
    assert [e["bundle_path"] for e in built["entries"]] == \
        ["a-demo.json", "nested/b-real.JSON"]
    assert all(len(e["login_hmac"]) == 64
               and len(e["server_hmac"]) == 64
               for e in built["entries"])
    assert built["sent"] is False
    assert built["external_send"] is False
    assert built["deleted"] is False
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path), "--require-index")
    assert run.returncode == 0, run.stderr
    # Renaming a kept bundle after indexing breaks path binding.
    (archive / "nested/b-real.JSON").rename(
        archive / "nested/c-real.JSON")
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path), "--require-index")
    assert run.returncode == 3
    assert "bundle_path_mismatch" in run.stdout
    # Non-JSON and empty subdirectories are refused, not skipped.
    (archive / "README.txt").write_text("hi")
    run = _cli("--archive-dir", str(archive))
    assert run.returncode == 2
    assert "unaccounted_archive_entry:README.txt:non_json_file" \
        in run.stderr
    (archive / "README.txt").unlink()
    (archive / "empty").mkdir()
    run = _cli("--archive-dir", str(archive))
    assert run.returncode == 2
    assert "empty_directory" in run.stderr


def test_require_flags_refused_in_build_and_rehearsal_not_exit0():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    archive = _write_archive(
        tmp, [("a.json", bundle(NOW - timedelta(days=2)))])
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--require-live-demo")
    assert run.returncode == 2
    assert "audit-only flags refused" in run.stderr
    run = _cli("--archive-dir", str(archive))
    assert run.returncode == 3
    assert "live_demo_required_missing" in run.stdout
    run = _cli("--archive-dir", str(archive),
               "--allow-rehearsal-only")
    assert run.returncode == 0, run.stderr
    out = tmp / "index.json"
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--out", str(out))
    assert run.returncode == 3
    assert "live_demo_required_missing" in run.stderr
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--allow-rehearsal-only",
               "--out", str(tmp / "index2.json"))
    assert run.returncode == 0, run.stderr


def test_out_never_destroys_input_or_existing_and_tmp_symlink():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    archive = _write_archive(tmp, _past_demo_real())
    index_path = archive / "index.json"
    run = _cli("--archive-dir", str(archive), "--build-index",
               "--out", str(index_path))
    assert run.returncode == 0, run.stderr
    before = index_path.read_bytes()
    for target in (index_path, archive / "a-demo.json"):
        victim = target.read_bytes()
        run = _cli("--archive-dir", str(archive),
                   "--index", str(index_path),
                   "--out", str(target))
        assert run.returncode == 2
        assert "out_resolves_to_input" in run.stderr
        assert target.read_bytes() == victim
    existing = tmp / "verdict.json"
    existing.write_text("keep me")
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path),
               "--out", str(existing))
    assert run.returncode == 2
    assert "out_already_exists" in run.stderr
    assert existing.read_text() == "keep me"
    assert index_path.read_bytes() == before
    # Planted predictable .tmp symlink is never followed.
    victim = tmp / "victim.txt"
    victim.write_text("victim")
    out = tmp / "new-verdict.json"
    try:
        Path(str(out) + ".tmp").symlink_to(victim)
    except (OSError, NotImplementedError):
        pass
    run = _cli("--archive-dir", str(archive),
               "--index", str(index_path), "--out", str(out))
    assert run.returncode == 0, run.stderr
    assert victim.read_text() == "victim"
    assert json.loads(out.read_text())["status"] == "complete"


def test_index_honesty_exact_and_no_anchor_bound_stated():
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    forged = copy.deepcopy(index)
    forged["honesty_bound"] = "trust me, live proven"
    forged["created_at"] = (NOW + timedelta(hours=2)).isoformat()
    forged["index_hash"] = _hash(
        {k: v for k, v in forged.items() if k != "index_hash"})
    verdict = audit_archive(
        bundles, index=forged, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "index_honesty_bound_mismatch" in \
        verdict["inconsistent_findings"]
    # Even a perfectly re-hashed index carries the no-anchor
    # bound in the verdict and owes the external anchor.
    verdict = audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["index_anchor"]["anchored"] is False
    assert "backdate" in verdict["index_anchor"]["bound"]
    assert "external_index_anchor_owed" in verdict["owed"]
    assert "index_created_at_self_declared_no_anchor" in \
        verdict["notes"]
    assert verdict["sent"] is False
    assert verdict["external_send"] is False
    assert verdict["deleted"] is False


def test_demo_proof_expires_and_binds_identity():
    old_demo = [forged_live(NOW - timedelta(days=3650), 0),
                forged_live(NOW, 2)]
    verdict = audit_archive(old_demo, now=NOW + timedelta(hours=1),
                            identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any("demo_proof_expired" in f
               for f in verdict["blocked_findings"])
    other_server = [forged_live(NOW, 0, server="Other-Demo"),
                    forged_live(NOW + timedelta(hours=1), 2)]
    verdict = audit_archive(other_server,
                            now=NOW + timedelta(hours=2),
                            identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any("demo_proof_server_mismatch" in f
               for f in verdict["blocked_findings"])
    other_login = [forged_live(NOW, 0, login=999),
                   forged_live(NOW + timedelta(hours=1), 2)]
    verdict = audit_archive(other_login,
                            now=NOW + timedelta(hours=2),
                            identity_key=KEY)
    assert any("demo_proof_login_mismatch" in f
               for f in verdict["blocked_findings"])
    # Declared demo/real identity change completes, named.
    verdict = audit_archive(
        other_server, now=NOW + timedelta(hours=2),
        identity_key=KEY, allow_demo_identity_change=True)
    assert verdict["status"] == "complete"
    assert any("demo_identity_change_declared_by_caller" in n
               for n in verdict["notes"])
    # Absent binding fields are named, never a silent pass.
    from goldenswing.execution.terminal_snapshot_archive import (
        _demo_binding)
    demo = {"captured": NOW, "symbol": None,
            "server_hmac": None, "login_hmac": "a" * 64}
    real = {"captured": NOW + timedelta(hours=1),
            "symbol": "XAUUSD", "server_hmac": "b" * 64,
            "login_hmac": "a" * 64}
    reasons = _demo_binding(demo, real, 7 * 86400, False)
    assert "demo_proof_unbound:symbol_absent" in reasons
    assert "demo_proof_unbound:server_absent" in reasons


def test_garbage_caps_before_load_named_exits():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    deep = tmp / "deep.json"
    deep.write_text("[" * 100000 + "]" * 100000)
    run = _cli("--bundle", str(deep))
    assert run.returncode == 2
    assert "malformed_json" in run.stderr
    assert "Traceback" not in run.stderr
    huge_int = tmp / "huge.json"
    huge_int.write_text('{"manifest": ' + "9" * 100000 + "}")
    run = _cli("--bundle", str(huge_int))
    assert run.returncode == 2
    assert "Traceback" not in run.stderr
    if hasattr(os, "mkfifo"):
        fifo = tmp / "pipe.json"
        os.mkfifo(fifo)
        run = _cli("--bundle", str(fifo))
        assert run.returncode == 2
        assert "not_regular_file" in run.stderr
    # Total-size cap is checked from stat, before loading.
    archive = tmp / "big"
    archive.mkdir()
    for i in range(14):
        path = archive / f"b{i:02d}.json"
        with open(path, "wb") as handle:
            handle.truncate(5_000_000)
    run = _cli("--archive-dir", str(archive))
    assert run.returncode == 2
    assert "input_total_too_large" in run.stderr
    # Oversized index refused before iteration/hash.
    verdict = audit_archive(
        [bundle(NOW)], index={"entries": [{}] * 1001},
        now=NOW, identity_key=KEY)
    assert verdict["inconsistent_findings"] == \
        ["index_too_many_entries"]
    # Oversized archive refused before verification.
    verdict = audit_archive([{}] * 1001, now=NOW,
                            identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["bundle_count"] == 1001
    assert verdict["entries"] == []
    assert any(f.startswith("archive_too_large")
               for f in verdict["blocked_findings"])


def test_secret_values_scanned_never_echoed():
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    forged = copy.deepcopy(index)
    forged["entries"][0]["symbol"] = "token=hunter2secret"
    forged["entries"][0]["entry_hash"] = _hash({
        k: v for k, v in forged["entries"][0].items()
        if k != "entry_hash"})
    forged["entries"][1]["prev_entry_hash"] = \
        forged["entries"][0]["entry_hash"]
    forged["entries"][1]["entry_hash"] = _hash({
        k: v for k, v in forged["entries"][1].items()
        if k != "entry_hash"})
    forged["head_entry_hash"] = forged["entries"][1]["entry_hash"]
    forged["index_hash"] = _hash({
        k: v for k, v in forged.items() if k != "index_hash"})
    verdict = audit_archive(bundles, index=forged,
                            now=NOW + timedelta(hours=3),
                            identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith("secret_shaped_value")
               for f in verdict["inconsistent_findings"])
    assert "hunter2secret" not in repr(verdict)
    # Secret-shaped bundle symbol is redacted from the verdict.
    kept = bundle(NOW)
    kept["manifest"]["symbol"]["name"] = "password=hunter2secret"
    kept = rehash(kept)
    verdict = audit_archive([kept], now=NOW, identity_key=KEY)
    assert "hunter2secret" not in repr(verdict)


def test_explicit_external_bundles_named_and_windows_scope():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    past = NOW - timedelta(days=2)
    paths = []
    for name, kept in _past_demo_real():
        path = tmp / name
        path.write_text(json.dumps(kept))
        paths.append(path)
    run = _cli("--bundle", str(paths[0]),
               "--bundle", str(paths[1]))
    assert run.returncode == 0, run.stderr
    verdict = json.loads(run.stdout)
    assert [e["bundle_path"] for e in verdict["entries"]] == \
        ["external:a-demo.json", "external:b-real.json"]
    assert any(n.startswith("explicit_bundle_outside_archive:")
               for n in verdict["notes"])
    # Same external basename from two dirs is ambiguous: refused.
    other = tmp / "other"
    other.mkdir()
    (other / "a-demo.json").write_text(
        json.dumps(forged_live(past, 0)))
    run = _cli("--bundle", str(paths[0]),
               "--bundle", str(other / "a-demo.json"))
    assert run.returncode == 2
    assert "duplicate_explicit_bundle_name" in run.stderr
    script = (ROOT / "scripts"
              / "terminal_snapshot_archive.py").read_text()
    assert "O_NOFOLLOW unavailable" in script
    assert "FILE_ATTRIBUTE_REPARSE_POINT" in script


def test_demo_expiry_gates_first_real_not_later_continuity():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(hours=2), 2),
               forged_live(NOW + timedelta(days=30), 2)]
    verdict = audit_archive(bundles, now=NOW + timedelta(days=31),
                            identity_key=KEY)
    assert verdict["status"] == "complete"


def test_archive_key_id_labelling_and_rotation_grouping():
    from goldenswing.execution.terminal_evidence import (
        identity_key_id)
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)
    label = identity_key_id(KEY.encode())
    assert [e["key_id"] for e in index["entries"]] == [label] * 2
    verdict = audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] == "complete"
    assert verdict["continuity"]["demo"]["key_ids"] == [label]
    assert [e["key_id"] for e in verdict["entries"]] == [label] * 2
    # Legacy index (pre-key_id era: no key_id, build, or
    # symbol spec; chain rehashed) dual-accepted, spec
    # unbound owed by name, never relabelled.
    legacy = copy.deepcopy(index)
    prev = None
    for entry in legacy["entries"]:
        del entry["key_id"]
        del entry["terminal_build"]
        del entry["symbol_digits"]
        del entry["symbol_point"]
        del entry["identity_binding_version"]
        del entry["demo_identity_binding_version"]
        entry["prev_entry_hash"] = prev
        entry["entry_hash"] = _hash(
            {k: v for k, v in entry.items()
             if k != "entry_hash"})
        prev = entry["entry_hash"]
    legacy["head_entry_hash"] = prev
    legacy["index_hash"] = _hash(
        {k: v for k, v in legacy.items() if k != "index_hash"})
    verdict = audit_archive(
        bundles, index=legacy, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] == "complete", verdict["findings"]
    assert "index_symbol_spec_unbound_legacy" in \
        verdict["owed"]
    assert verdict["index"]["symbol_spec_bound_entries"] == 0
    # Transplanted label mismatches the bundle by name.
    forged = copy.deepcopy(index)
    forged["entries"][0]["key_id"] = identity_key_id(
        b"x" * 40)
    prev = None
    for entry in forged["entries"]:
        entry["prev_entry_hash"] = prev
        entry["entry_hash"] = _hash(
            {k: v for k, v in entry.items()
             if k != "entry_hash"})
        prev = entry["entry_hash"]
    forged["head_entry_hash"] = prev
    forged["index_hash"] = _hash(
        {k: v for k, v in forged.items() if k != "index_hash"})
    verdict = audit_archive(
        bundles, index=forged, now=NOW + timedelta(hours=3),
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("key_id_mismatch" in f
               for f in verdict["inconsistent_findings"])
