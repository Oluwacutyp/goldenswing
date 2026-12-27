"""Terminal evidence manifest: rehearsal can never dress as live."""
import hmac
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    SCHEMA, _hash, build_manifest, verify_manifest)
from goldenswing.execution.terminal_snapshot import (
    capture_snapshot, verify_pair)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key-0123456789abcdef"  # >= 32 bytes (#15 floor)


def _snapshot(**over):
    snap = {
        "source": "live_terminal",
        "captured_at": NOW.isoformat(),
        "terminal": {"connected": True, "build": 3815,
                     "server": "Broker-Live01"},
        "account": {"environment": "demo", "currency": "USD",
                    "login": 12345678, "balance": 10000.0,
                    "equity": 10010.0, "margin_free": 9990.0},
        "symbol": {"name": "XAUUSDm", "digits": 3, "point": 0.001,
                   "volume_min": 0.01, "volume_max": 50.0,
                   "volume_step": 0.01, "trade_mode": 4,
                   "filling_mode": 3, "trade_stops_level": 0,
                   "trade_freeze_level": 0},
        "tick": {"bid": 3733.76, "ask": 3734.00,
                 "time": NOW.isoformat()},
        "positions": [{"ticket": 1, "symbol": "XAUUSDm"}],
        "orders": [],
    }
    snap.update(over)
    return snap


# --- #15 bound-pair fixture for legit-live-intent manifests ---
# A hand-written live snapshot built directly now blocks
# producer_receipt_unbound: live proof must carry the capturing
# producer's receipt hash, bound both ways.  Capture through the
# producer with an injected fake mirroring _snapshot, declare the
# live source the fake cannot earn, then rebuild the manifest with
# build_manifest(producer_receipt_hash=...) and bind the receipt
# to it exactly as produce_manifest does.  Still a fixture, not
# live proof -- but in the current bound schema, so the evidence
# classifier is tested against the real shapes.  Forged-live tests
# below stay forged (no receipt) and assert the block.
_Terminal = namedtuple("Terminal", "connected build")
_Account = namedtuple(
    "Account",
    "login server balance equity margin_free currency trade_mode")
_Symbol = namedtuple(
    "Symbol",
    "name digits point volume_min volume_max volume_step "
    "trade_mode filling_mode trade_stops_level trade_freeze_level")
_Tick = namedtuple("Tick", "bid ask time")
_Position = namedtuple(
    "Position", "ticket symbol type volume price_open sl tp magic")
_RECEIPT_BINDING_KEYS = {"manifest_hash", "manifest_binding_hash",
                         "receipt_binding_hmac", "key_id",
                         "receipt_binding_version"}


class _FakeMT5:
    __name__ = "MetaTrader5"  # spoof attempt: still fake

    def __init__(self, captured_at, symbol_trade_mode):
        self.terminal = _Terminal(True, 3815)
        self.account = _Account(
            12345678, "Broker-Live01", 10000.0, 10010.0, 9990.0,
            "USD", 0)  # trade_mode 0 -> demo
        self.symbol = _Symbol(
            "XAUUSDm", 3, 0.001, 0.01, 50.0, 0.01,
            symbol_trade_mode, 3, 0, 0)
        self.tick = _Tick(3733.76, 3734.00, captured_at.timestamp())
        self.positions = (_Position(
            1, "XAUUSDm", 0, 0.01, 3733.76, 0.0, 0.0, 0),)
        self.orders = ()

    def terminal_info(self):
        return self.terminal

    def account_info(self):
        return self.account

    def symbol_info(self, symbol):
        return self.symbol

    def symbol_info_tick(self, symbol):
        return self.tick

    def positions_get(self):
        return self.positions

    def orders_get(self):
        return self.orders

    def last_error(self):
        return (1, "ok")

    def order_send(self, request):  # must never be called
        raise AssertionError("trade call from snapshot producer")


def _bound_live_pair(captured_at=NOW, built_at=NOW,
                     symbol_trade_mode=4):
    snapshot, receipt = capture_snapshot(
        _FakeMT5(captured_at, symbol_trade_mode),
        symbol="XAUUSDm", now=captured_at)
    assert receipt["producer_findings"] == [], receipt
    snapshot["source"] = "live_terminal"
    receipt["source"] = "live_terminal"
    receipt["snapshot_hash"] = _hash(snapshot)
    receipt["receipt_hash"] = _hash({
        k: v for k, v in receipt.items()
        if k != "receipt_hash" and k not in _RECEIPT_BINDING_KEYS})
    manifest = build_manifest(
        snapshot, now=built_at, identity_key=KEY,
        producer_receipt_hash=receipt["receipt_hash"])
    assert manifest["proof_level"] == "live_terminal", manifest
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
        "sha256").hexdigest()
    return {"manifest": manifest, "receipt": receipt,
            "snapshot": snapshot}


def _bound_live_manifest(**kw):
    return _bound_live_pair(**kw)["manifest"]


def test_live_demo_is_terminal_evidence_never_promotion():
    pair = _bound_live_pair()
    manifest, receipt = pair["manifest"], pair["receipt"]
    assert manifest["proof_level"] == "live_terminal"
    assert manifest["account"]["environment"] == "demo"
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False
    assert manifest["producer_receipt_hash"] == \
        receipt["receipt_hash"]
    assert verify_manifest(manifest, now=NOW)["ok"]
    verdict = verify_pair(receipt, manifest, identity_key=KEY,
                          now=NOW)
    assert verdict["ok"] is True
    assert verdict["authenticated"] is True
    # The same snapshot hand-written, without a producer receipt,
    # blocks named and never earns live proof (#15 supersession).
    hand_written = build_manifest(_snapshot(), now=NOW,
                                  identity_key=KEY)
    assert hand_written["proof_level"] == "blocked"
    assert hand_written["findings"] == ["producer_receipt_unbound"]
    assert hand_written["live_allowed"] is False
    assert hand_written["promotion_authorized"] is False
    assert verify_manifest(hand_written, now=NOW)["ok"]


def test_login_and_server_hashed_never_echoed():
    manifest = _bound_live_manifest()
    text = str(manifest)
    assert "12345678" not in text and "Broker-Live01" not in text
    assert manifest["account"]["login_hmac"]
    assert manifest["terminal"]["server_hmac"]


def test_fake_terminal_complete_snapshot_stays_rehearsal():
    manifest = build_manifest(
        _snapshot(source="fake_terminal"), now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "rehearsal"


def test_stale_disconnected_and_incomplete_block_named():
    stale = build_manifest(_snapshot(
        captured_at=(NOW - timedelta(hours=2)).isoformat()), now=NOW, identity_key=KEY)
    assert stale["proof_level"] == "blocked"
    assert any(f.startswith("snapshot_stale")
               for f in stale["findings"])
    down = build_manifest(_snapshot(
        terminal={"connected": False, "build": 3815,
                               "server": "Broker-Live01"}), now=NOW,
        identity_key=KEY)
    assert "terminal_not_connected" in down["findings"]
    bare = build_manifest({}, now=NOW, identity_key=KEY)
    assert bare["proof_level"] == "blocked" and bare["findings"]


def test_tamper_and_promotion_claim_fail_named():
    manifest = _bound_live_manifest()
    manifest["positions_count"] = 99
    assert "manifest_hash_mismatch" in \
        verify_manifest(manifest, now=NOW)["findings"]
    forged = _bound_live_manifest()
    forged["promotion_authorized"] = True
    findings = verify_manifest(forged, now=NOW)["findings"]
    assert "promotion_claimed" in findings


def test_environment_never_blurred():
    manifest = build_manifest(_snapshot(account={
        "environment": "live-ish", "currency": "USD",
        "login": 12345678, "balance": 1.0, "equity": 1.0,
        "margin_free": 1.0}), now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    assert any("account_environment_unknown" in f
               for f in manifest["findings"])


# --- Striker Breaker canaries (PR #9 narrow Broken) ---

def _rehash(manifest):
    from goldenswing.execution.terminal_evidence import _hash
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    return manifest


def test_forged_live_flip_fails_verify_even_rehashed():
    manifest = build_manifest(_snapshot(source="fake_terminal"),
                              now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "rehearsal"
    manifest["proof_level"] = "live_terminal"
    manifest["findings"] = ["terminal_not_connected"]
    manifest["positions_count"] = 99
    manifest["account"]["environment"] = "real"
    manifest["age_seconds"] = 999999
    result = verify_manifest(_rehash(manifest), now=NOW)
    assert not result["ok"]
    assert "live_proof_from_non_live_source" in result["findings"]
    assert "proof_with_findings" in result["findings"]
    assert "age_seconds_inconsistent" in result["findings"]
    # Declaring the live source too still fails even rehashed:
    # no producer receipt is bound, so the live claim is unbound.
    declared = build_manifest(_snapshot(source="fake_terminal"),
                              now=NOW, identity_key=KEY)
    declared["source"] = "live_terminal"
    declared["proof_level"] = "live_terminal"
    declared["findings"] = []
    result = verify_manifest(_rehash(declared), now=NOW)
    assert not result["ok"]
    assert result["findings"] == ["producer_receipt_unbound"]
    assert declared["live_allowed"] is False
    assert declared["promotion_authorized"] is False


def test_minimal_manifest_fails_verify_even_rehashed():
    minimal = _rehash({"schema": SCHEMA,
                       "live_allowed": False,
                       "promotion_authorized": False})
    result = verify_manifest(minimal, now=NOW)
    assert not result["ok"]
    assert "manifest_keys_mismatch" in result["findings"]


def test_verify_expires_stale_manifest():
    manifest = _bound_live_manifest()
    later = NOW + timedelta(hours=2)
    result = verify_manifest(manifest, now=later)
    assert not result["ok"]
    assert any(f.startswith("manifest_expired")
               for f in result["findings"])


def test_tick_time_bound_and_fresh():
    for bad_time in ("2020-01-01T00:00:00+00:00",
                     "2030-01-01T00:00:00+00:00"):
        manifest = build_manifest(_snapshot(tick={
            "bid": 3733.76, "ask": 3734.0, "time": bad_time}),
            now=NOW, identity_key=KEY)
        assert manifest["proof_level"] == "blocked", bad_time
        assert any(f.startswith(("tick_stale", "tick_time_in_future"))
                   for f in manifest["findings"])
    good = _bound_live_manifest()
    assert good["proof_level"] == "live_terminal"
    assert good["tick"]["time"] == NOW.isoformat()


def test_identity_required_and_key_bound():
    snap = _snapshot()
    snap["terminal"] = {"connected": True, "build": 3815}
    snap["account"] = {k: v for k, v in snap["account"].items()
                       if k != "login"}
    manifest = build_manifest(snap, now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    assert "terminal_server_missing" in manifest["findings"]
    assert "account_login_missing" in manifest["findings"]
    unkeyed = build_manifest(_snapshot(), now=NOW)
    assert unkeyed["proof_level"] == "blocked"
    assert "identity_key_missing" in unkeyed["findings"]
    assert unkeyed["account"]["login_hmac"] is None


def test_nonsense_spec_and_garbage_book_block():
    snap = _snapshot()
    snap["symbol"] = {"name": "XAUUSDm", "digits": -2.5, "point": 0,
                      "volume_min": 100, "volume_max": 0.01,
                      "volume_step": -1, "trade_mode": 999,
                      "filling_mode": 3, "trade_stops_level": 0,
                      "trade_freeze_level": 0}
    snap["positions"] = ["garbage", 123]
    snap["orders"] = [None]
    manifest = build_manifest(snap, now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    for finding in ("symbol_digits_not_int",
                    "symbol_point_not_positive",
                    "symbol_volume_max_below_min",
                    "symbol_volume_step_not_positive",
                    "symbol_trade_mode_unknown",
                    "positions_shape_invalid:0",
                    "positions_shape_invalid:1",
                    "orders_shape_invalid:0"):
        assert finding in manifest["findings"], finding


def test_fake_stale_disconnected_is_blocked_not_rehearsal():
    snap = _snapshot(source="fake_terminal",
                     captured_at=(NOW - timedelta(days=30)).isoformat(),
                     terminal={"connected": False, "build": 3815,
                               "server": "Broker-Live01"})
    manifest = build_manifest(snap, now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    assert "terminal_not_connected" in manifest["findings"]


# --- verdict7-10 #9 residual canaries ---

def _account(**over):
    account = {"environment": "demo", "currency": "USD",
               "login": 12345678, "balance": 10000.0,
               "equity": 10010.0, "margin_free": 9990.0}
    account.update(over)
    return account


def _symbol(**over):
    symbol = {"name": "XAUUSDm", "digits": 3, "point": 0.001,
              "volume_min": 0.01, "volume_max": 50.0,
              "volume_step": 0.01, "trade_mode": 4,
              "filling_mode": 3, "trade_stops_level": 0,
              "trade_freeze_level": 0}
    symbol.update(over)
    return symbol


def test_empty_short_and_wrong_typed_identity_key_refused_named():
    for key, finding in (("", "identity_key_missing"),
                         (b"", "identity_key_missing"),
                         ("   ", "identity_key_missing"),
                         ("short", "identity_key_too_short:5<32"),
                         (b"123456789012345",
                          "identity_key_too_short:15<32"),
                         (12345678901234567890,
                          "identity_key_invalid_type:int"),
                         (["k"] * 20,
                          "identity_key_invalid_type:list")):
        manifest = build_manifest(_snapshot(), now=NOW,
                                  identity_key=key)
        assert manifest["proof_level"] == "blocked", key
        # Hand-written live snapshot: unbound on top of the key
        # finding, exactly -- no other findings hide here.
        assert set(manifest["findings"]) == \
            {finding, "producer_receipt_unbound"}, (key, manifest)
        assert manifest["account"]["login_hmac"] is None
        assert manifest["terminal"]["server_hmac"] is None
        assert manifest["live_allowed"] is False
        assert manifest["promotion_authorized"] is False
        # An honestly blocked manifest verifies as an honest block.
        assert verify_manifest(manifest, now=NOW)["ok"], key


def test_nonsense_account_amounts_block_named():
    cases = [
        (_account(balance=-10000.0, equity=-5.0, margin_free=0.0),
         {"account_balance_negative", "account_equity_negative"}),
        (_account(balance=100.0, equity=100.0, margin_free=999999.0),
         {"account_margin_free_above_equity"}),
        (_account(margin_free=-1.0),
         {"account_margin_free_negative"}),
    ]
    for account, expected in cases:
        manifest = build_manifest(_snapshot(account=account),
                                  now=NOW, identity_key=KEY)
        assert manifest["proof_level"] == "blocked"
        assert expected <= set(manifest["findings"]), manifest
        assert verify_manifest(manifest, now=NOW)["ok"]


def test_nonsense_spec_blocks_named():
    cases = [
        (_symbol(trade_mode=0), "symbol_trade_mode_disabled"),
        (_symbol(trade_mode=3), "symbol_trade_mode_close_only"),
        (_symbol(digits=3, point=0.01),
         "symbol_digits_point_mismatch"),
        (_symbol(volume_step=10.0),
         "symbol_volume_min_off_step_grid"),
        (_symbol(volume_max=50.005),
         "symbol_volume_max_off_step_grid"),
    ]
    for symbol, finding in cases:
        manifest = build_manifest(_snapshot(symbol=symbol),
                                  now=NOW, identity_key=KEY)
        assert manifest["proof_level"] == "blocked", finding
        assert finding in manifest["findings"], manifest
    # Long-only/short-only are tradable modes, not nonsense.
    for mode in (1, 2, 4):
        manifest = _bound_live_manifest(symbol_trade_mode=mode)
        assert manifest["proof_level"] == "live_terminal", mode
        assert manifest["live_allowed"] is False
        assert manifest["promotion_authorized"] is False


def test_huge_spread_blocks_named():
    manifest = build_manifest(_snapshot(tick={
        "bid": 100.0, "ask": 10000.0, "time": NOW.isoformat()}),
        now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    assert "tick_spread_too_wide" in manifest["findings"]


def test_garbage_book_rows_and_duplicate_tickets_block_named():
    manifest = build_manifest(_snapshot(positions=[
        {"ticket": 1, "symbol": "EURUSD", "volume": -5,
         "type": "banana"},
        {"ticket": 1, "symbol": "XAUUSDm",
         "profit": float("nan")}]), now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    for finding in ("positions_duplicate_ticket",
                    "positions_row_invalid:0:volume",
                    "positions_row_invalid:0:type",
                    "positions_row_invalid:1:profit"):
        assert finding in manifest["findings"], finding
    # Raw garbage is never echoed into the embedded rows.
    assert "banana" not in str(manifest)
    assert verify_manifest(manifest, now=NOW)["ok"]
    cross = build_manifest(_snapshot(
        positions=[{"ticket": 7, "symbol": "XAUUSDm"}],
        orders=[{"ticket": 7, "symbol": "XAUUSDm", "type": 2,
                 "volume": 0.01, "price_open": 3700.0}]),
        now=NOW, identity_key=KEY)
    assert "book_duplicate_ticket" in cross["findings"]
    unknown = build_manifest(_snapshot(positions=[
        {"ticket": 1, "symbol": "XAUUSDm", "surprise": {"x": 1}}]),
        now=NOW, identity_key=KEY)
    assert "positions_row_unknown_fields:0" in unknown["findings"]
    assert "surprise" not in str(unknown)


def test_verify_binds_age_count_and_hash_even_rehashed():
    captured = NOW - timedelta(seconds=800)
    manifest = _bound_live_manifest(captured_at=captured,
                                    built_at=NOW)
    assert manifest["proof_level"] == "live_terminal"
    assert manifest["age_seconds"] == 800
    forged_age = _rehash(dict(manifest, age_seconds=0))
    result = verify_manifest(forged_age, now=NOW)
    assert not result["ok"]
    assert "age_seconds_inconsistent" in result["findings"]
    forged_book = _rehash(dict(
        manifest, positions_count=99, positions_hash="a" * 64,
        orders_count=7, orders_hash="b" * 64))
    result = verify_manifest(forged_book, now=NOW)
    assert not result["ok"]
    for finding in ("positions_count_inconsistent",
                    "positions_hash_inconsistent",
                    "orders_count_inconsistent",
                    "orders_hash_inconsistent"):
        assert finding in result["findings"], finding
    forged_rows = _bound_live_manifest()
    forged_rows["positions"] = [
        {"ticket": 1, "symbol": "XAUUSDm", "volume": -5},
        {"ticket": 1, "symbol": "XAUUSDm"}]
    forged_rows["positions_count"] = 2
    from goldenswing.execution.terminal_evidence import _hash
    forged_rows["positions_hash"] = _hash(forged_rows["positions"])
    result = verify_manifest(_rehash(forged_rows), now=NOW)
    assert not result["ok"]
    assert "positions_duplicate_ticket" in result["findings"]
    assert "positions_row_invalid:0:volume" in result["findings"]


def test_blocked_garbage_fails_verify_named():
    manifest = _bound_live_manifest()
    manifest.update(
        proof_level="blocked", findings=["whatever"],
        positions_count=-5,
        tick={"bid": -1, "ask": -2, "spread": 99, "time": None,
              "age_at_capture_seconds": None})
    result = verify_manifest(_rehash(manifest), now=NOW)
    assert not result["ok"]
    for finding in ("positions_count_invalid", "tick_invalid",
                    "tick_spread_inconsistent", "tick_time_missing"):
        assert finding in result["findings"], finding
    # The same garbage honestly named verifies as an honest block,
    # and still never as live proof.
    honest = build_manifest(_snapshot(
        tick={"bid": -1, "ask": -2, "time": NOW.isoformat()}),
        now=NOW, identity_key=KEY)
    assert honest["proof_level"] == "blocked"
    assert verify_manifest(honest, now=NOW)["ok"]
    assert honest["live_allowed"] is False
    assert honest["promotion_authorized"] is False


def test_unhashable_and_secret_values_never_crash_or_echo():
    for over in ({"source": ["live_terminal"]},
                 {"source": {"x": 1}},
                 {"account": _account(environment=["demo"])},
                 {"account": _account(environment={"x": 1})}):
        manifest = build_manifest(_snapshot(**over), now=NOW,
                                  identity_key=KEY)
        assert manifest["proof_level"] == "blocked", over
        assert verify_manifest(manifest, now=NOW)["ok"], over
    secret = build_manifest(_snapshot(source="SECRET_TOKEN_VALUE"),
                            now=NOW, identity_key=KEY)
    assert secret["findings"] == ["source_unknown"]
    assert "SECRET_TOKEN_VALUE" not in str(secret)
    forged = _bound_live_manifest()
    forged["source"] = ["live_terminal"]
    forged["account"]["environment"] = ["demo"]
    result = verify_manifest(_rehash(forged), now=NOW)
    assert not result["ok"]
    assert "source_unknown" in result["findings"]
    assert "account_environment_unknown" in result["findings"]
    deep = {}
    cursor = deep
    for _ in range(3000):
        cursor["x"] = {}
        cursor = cursor["x"]
    nested = build_manifest(_snapshot(positions=[
        {"ticket": 1, "symbol": "XAUUSDm", "x": deep}]),
        now=NOW, identity_key=KEY)
    assert nested["proof_level"] == "blocked"
    assert "positions_row_unknown_fields:0" in nested["findings"]


def test_script_input_errors_named_exit3_and_empty_env_missing():
    import json
    import os
    import subprocess
    import sys
    import tempfile
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] \
        / "scripts" / "terminal_evidence.py"
    env = dict(os.environ)
    env.pop("GOLDENSWING_EVIDENCE_HMAC_KEY", None)
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.json"
        bad.write_text("{not json")
        missing = Path(tmp) / "missing.json"
        for argv in (["--verify", str(bad)],
                     ["--verify", str(missing)],
                     ["--snapshot", str(bad)],
                     ["--snapshot", str(missing)]):
            run = subprocess.run(
                [sys.executable, str(script), *argv],
                capture_output=True, text=True, env=env)
            assert run.returncode == 3, (argv, run.stdout, run.stderr)
            assert "Traceback" not in run.stderr
            payload = json.loads(run.stdout)
            assert payload["findings"] == [
                "input_unreadable_or_malformed_json"], argv
        snap = Path(tmp) / "snap.json"
        snap.write_text(json.dumps(_snapshot()))
        for value in ("", "   "):
            run = subprocess.run(
                [sys.executable, str(script), "--snapshot", str(snap)],
                capture_output=True, text=True,
                env=dict(env, GOLDENSWING_EVIDENCE_HMAC_KEY=value))
            assert run.returncode == 0, run.stderr
            manifest = json.loads(run.stdout)
            assert manifest["proof_level"] == "blocked"
            # Hand-written snapshot via CLI: no producer receipt
            # can be bound here, so unbound blocks alongside the
            # missing key (snapshot may also read stale vs the
            # real clock, hence subset not exact list).
            assert {"identity_key_missing",
                    "producer_receipt_unbound"} <= \
                set(manifest["findings"])
            assert manifest["live_allowed"] is False
            assert manifest["promotion_authorized"] is False


def test_key_id_labels_rotation_and_legacy():
    from goldenswing.execution.terminal_evidence import (
        identity_key_id as terminal_key_id)
    from goldenswing.forecast.provenance import (
        identity_key_id as forecast_key_id)
    pair = _bound_live_pair()
    manifest, receipt = pair["manifest"], pair["receipt"]
    # Same generation name across systems for same key.
    assert manifest["key_id"] == forecast_key_id(KEY)
    assert manifest["key_id"] == terminal_key_id(KEY.encode())
    # Receipt from capture is unlabelled until produce
    # binds it; pair verification under the same key ok.
    assert verify_pair(receipt, manifest, identity_key=KEY,
                       now=NOW)["ok"] is True
    # Rotated key: named generation mismatch, not tamper.
    rotated = verify_pair(
        receipt, manifest, identity_key="r" * 40, now=NOW)
    assert rotated["ok"] is False
    assert rotated["findings"] == [
        "identity_key_generation_mismatch"]
    # Legacy unlabelled manifest verifies as unknown
    # generation (consistency only, nothing gained).
    legacy = {k: v for k, v in manifest.items()
              if k not in ("key_id",
                           "identity_binding_hmac")}
    legacy["manifest_hash"] = _hash(
        {k: v for k, v in legacy.items()
         if k != "manifest_hash"})
    verdict = verify_manifest(legacy, now=NOW)
    assert verdict["ok"] is True
    assert verdict["key_id"] is None
    # Malformed label is a named finding, never echoed raw.
    forged = dict(manifest, key_id="gsik1-XYZ")
    forged["manifest_hash"] = _hash(
        {k: v for k, v in forged.items()
         if k != "manifest_hash"})
    verdict = verify_manifest(forged, now=NOW)
    assert verdict["ok"] is False
    assert "identity_key_id_malformed" in verdict["findings"]
    # Unkeyed build: label None beside unbound HMACs.
    unkeyed = build_manifest(_snapshot(), now=NOW)
    assert unkeyed["key_id"] is None
