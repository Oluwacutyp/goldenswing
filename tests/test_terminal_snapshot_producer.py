"""Producer proof: injected fake can only rehearse, never go live."""
import copy
import importlib.util
import json
import math
import os
import stat
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

import pytest

from goldenswing.execution import terminal_evidence
from goldenswing.execution.terminal_snapshot import (
    capture_snapshot, produce_manifest, verify_pair)

ROOT = Path(__file__).resolve().parent.parent

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key-0123456789abcdef"  # >= 32 bytes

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
        self.calls = []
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
        self.init_ok = over.get("init_ok", True)
        self.raise_on = over.get("raise_on")

    def _hit(self, name, value):
        self.calls.append(name)
        if self.raise_on == name:
            raise RuntimeError("boom")
        return value

    def initialize(self, **kw):
        return self._hit("initialize", self.init_ok)

    def shutdown(self):
        return self._hit("shutdown", None)

    def terminal_info(self):
        return self._hit("terminal_info", self.terminal)

    def account_info(self):
        return self._hit("account_info", self.account)

    def symbol_info(self, symbol):
        return self._hit("symbol_info", self.symbol)

    def symbol_select(self, symbol, enable):
        return self._hit("symbol_select", True)

    def symbol_info_tick(self, symbol):
        return self._hit("symbol_info_tick", self.tick)

    def positions_get(self):
        return self._hit("positions_get", self.positions)

    def orders_get(self):
        return self._hit("orders_get", self.orders)

    def last_error(self):
        return self._hit("last_error", (1, "ok"))

    def order_send(self, request):  # must never be called
        raise AssertionError("trade call from snapshot producer")


def produce(fake=None, **kw):
    return produce_manifest(fake or FakeMT5(), symbol="XAUUSD",
                            identity_key=KEY, now=NOW, **kw)


def test_injected_fake_only_rehearses_even_spoofing_name():
    result = produce()
    assert result["receipt"]["source"] == "fake_terminal"
    assert result["manifest"]["proof_level"] == "rehearsal"
    assert result["verification"]["ok"] is True
    assert result["manifest"]["live_allowed"] is False
    assert result["manifest"]["promotion_authorized"] is False
    assert result["receipt"]["trade_calls_made"] == 0
    assert "order_send" not in result["receipt"]["calls_made"]


def test_receipt_and_manifest_never_echo_login_or_server():
    result = produce()
    blob = repr(result["receipt"]) + repr(result["manifest"])
    assert "123456" not in blob
    assert "Broker-Demo" not in blob


def test_environment_derived_from_trade_mode():
    for mode, env in ((0, "demo"), (1, "contest"), (2, "real")):
        fake = FakeMT5(account=Account(
            1, "S", 1.0, 1.0, 1.0, "USD", mode))
        result = produce(fake)
        assert result["manifest"]["account"]["environment"] == env
        assert result["manifest"]["proof_level"] == "rehearsal"


def test_unknown_trade_mode_blocks_named():
    fake = FakeMT5(account=Account(1, "S", 1.0, 1.0, 1.0, "USD", 9))
    result = produce(fake)
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("account_trade_mode_unknown" in f
               for f in result["receipt"]["producer_findings"])


def test_disconnected_terminal_blocks():
    result = produce(FakeMT5(terminal=Terminal(False, 4755)))
    assert result["manifest"]["proof_level"] == "blocked"
    assert "terminal_not_connected" in result["manifest"]["findings"]


def test_initialize_pairing_and_refusal():
    fake = FakeMT5()
    result = produce(fake, initialize=True)
    assert result["receipt"]["initialized_here"] is True
    assert fake.calls[0] == "initialize"
    assert fake.calls[-1] == "shutdown"

    fake = FakeMT5(init_ok=False)
    result = produce(fake, initialize=True)
    assert result["manifest"]["proof_level"] == "blocked"
    assert "shutdown" not in fake.calls
    assert any("mt5_initialize_refused" in f
               for f in result["receipt"]["producer_findings"])


def test_no_initialize_no_shutdown():
    fake = FakeMT5()
    produce(fake)
    assert "initialize" not in fake.calls
    assert "shutdown" not in fake.calls


def test_tick_server_offset_conversion():
    # Broker server UTC+2: tick epoch is wall time, 2h ahead of UTC.
    tick = Tick(2650.10, 2650.40, NOW.timestamp() - 30 + 7200)
    ok = produce(FakeMT5(tick=tick), server_utc_offset_seconds=7200)
    assert ok["manifest"]["proof_level"] == "rehearsal"
    wrong = produce(FakeMT5(tick=tick))
    assert wrong["manifest"]["proof_level"] == "blocked"
    assert any("tick_time_in_future" in f
               for f in wrong["manifest"]["findings"])


def test_stale_tick_blocks():
    tick = Tick(2650.10, 2650.40, NOW.timestamp() - 7200)
    result = produce(FakeMT5(tick=tick))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any(f.startswith("tick_stale")
               for f in result["manifest"]["findings"])


def test_missing_symbol_and_select_opt_in():
    result = produce(FakeMT5(symbol=None))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("symbol_info_unavailable" in f
               for f in result["receipt"]["producer_findings"])
    assert "symbol_select" not in result["receipt"]["calls_made"]


def test_raising_call_named_not_crash():
    result = produce(FakeMT5(raise_on="account_info"))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("mt5_call_raised:account_info" in f
               for f in result["receipt"]["producer_findings"])


def test_oversized_book_refused_not_truncated():
    rows = tuple(Position(i + 1, "XAUUSD", 0, 0.01, 1.0, 0, 0, 0)
                 for i in range(10_001))
    result = produce(FakeMT5(positions=rows))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("positions_oversized" in f
               for f in result["receipt"]["producer_findings"])


def test_missing_identity_key_blocks():
    result = produce_manifest(FakeMT5(), symbol="XAUUSD",
                              identity_key=None, now=NOW)
    assert result["manifest"]["proof_level"] == "blocked"
    assert "identity_key_missing" in result["manifest"]["findings"]


def test_bad_arguments_refused():
    with pytest.raises(ValueError):
        capture_snapshot(FakeMT5(), symbol=" ", now=NOW)
    with pytest.raises(ValueError):
        capture_snapshot(FakeMT5(), symbol="XAUUSD", now=NOW,
                         server_utc_offset_seconds=999_999)
    with pytest.raises(ValueError):
        capture_snapshot(FakeMT5(), symbol="XAUUSD",
                         now=datetime(2026, 1, 1))


def test_positions_orders_counts_and_hashes():
    result = produce()
    assert result["manifest"]["positions_count"] == 1
    assert result["manifest"]["orders_count"] == 0
    assert len(result["manifest"]["positions_hash"]) == 64
    assert result["receipt"]["snapshot_hash"]


def test_real_package_missing_here_blocks_honestly():
    # On a host without MetaTrader5 this is the live path failing
    # named; on a Windows host with the package it would capture.
    try:
        import MetaTrader5  # noqa: F401
    except Exception:
        result = produce_manifest(symbol="XAUUSD",
                                  identity_key=KEY, now=NOW)
        assert result["receipt"]["source"] == "live_terminal"
        assert result["manifest"]["proof_level"] == "blocked"
        assert any("mt5_package_unavailable" in f
                   for f in result["receipt"]["producer_findings"])
    else:
        pytest.skip("MetaTrader5 installed; live capture is host proof")


def test_select_symbol_success_can_succeed():
    # Breaker: symbol_select_used was itself a producer finding, so
    # the opt-in select path could never earn rehearsal/live.
    class SelectFake(FakeMT5):
        def __init__(self):
            super().__init__(symbol=None)
            self.selected = False

        def symbol_info(self, symbol):
            self.calls.append("symbol_info")
            if not self.selected:
                return None
            return Symbol("XAUUSD", 2, 0.01, 0.01, 50.0, 0.01,
                          4, 2, 0, 0)

        def symbol_select(self, symbol, enable):
            self.calls.append("symbol_select")
            self.selected = True
            return True

    result = produce(SelectFake(), select_symbol=True)
    assert result["receipt"]["select_symbol_used"] is True
    assert result["receipt"]["producer_findings"] == []
    assert result["manifest"]["proof_level"] == "rehearsal"
    assert result["pair_verification"]["ok"] is True


def test_wrong_symbol_spec_blocks_named():
    fake = FakeMT5(symbol=Symbol(
        "EURUSD", 5, 0.00001, 0.01, 50.0, 0.01, 4, 2, 0, 0))
    result = produce(fake)
    assert result["manifest"]["proof_level"] == "blocked"
    assert any(f.startswith("symbol_name_mismatch:XAUUSD!=EURUSD")
               for f in result["receipt"]["producer_findings"])


def test_identity_key_empty_short_and_wrong_type_block():
    # Carried evidence naming: empty is missing, short is
    # too_short:<n><32, wrong type is invalid_type:<type>.
    for key, marker in (("", "identity_key_missing"),
                        ("short", "identity_key_too_short"),
                        (12345, "identity_key_invalid_type"),
                        (["x" * 40], "identity_key_invalid_type")):
        result = produce_manifest(FakeMT5(), symbol="XAUUSD",
                                  identity_key=key, now=NOW)
        assert result["manifest"]["proof_level"] == "blocked"
        assert any(marker in f
                   for f in result["manifest"]["findings"]), key
        assert result["manifest"]["account"]["login_hmac"] is None


def test_book_values_validated_not_verified_ok():
    bad_rows = [
        Position(11, "XAUUSD", 0, math.nan, 2640.0, 0.0, 0.0, 7),
        Position(11, "XAUUSD", 0, math.inf, 2640.0, 0.0, 0.0, 7),
        Position(11, "XAUUSD", 0, -0.01, 2640.0, 0.0, 0.0, 7),
        Position(11, "XAUUSD", 0, 0.01, -2640.0, 0.0, 0.0, 7),
        Position(11, "XAUUSD", 0, 0.01, 2640.0, -1.0, 0.0, 7),
        Position(11, "XAUUSD", 9, 0.01, 2640.0, 0.0, 0.0, 7),
        Position(0, "XAUUSD", 0, 0.01, 2640.0, 0.0, 0.0, 7),
    ]
    for row in bad_rows:
        result = produce(FakeMT5(positions=(row,)))
        assert result["manifest"]["proof_level"] == "blocked", row
        # Snapshot is strict-JSON safe: no bare NaN/Inf tokens.
        json.dumps(result["snapshot"], allow_nan=False)
        json.dumps(result["manifest"], allow_nan=False)
    dup = (Position(11, "XAUUSD", 0, 0.01, 2640.0, 0.0, 0.0, 7),
           Position(11, "XAUUSD", 1, 0.02, 2650.0, 0.0, 0.0, 7))
    result = produce(FakeMT5(positions=dup))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("positions_duplicate_ticket" in f
               for f in result["manifest"]["findings"])


def test_book_cap_enforced_while_iterating():
    consumed = []

    def endless():
        index = 0
        while True:
            index += 1
            consumed.append(index)
            yield Position(index, "XAUUSD", 0, 0.01, 1.0, 0, 0, 0)

    result = produce(FakeMT5(positions=endless()))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("positions_oversized" in f
               for f in result["receipt"]["producer_findings"])
    assert len(consumed) <= 10_001


def test_raising_property_named_not_crash():
    class ExplodingAccount:
        server = "Broker-Demo"
        balance = equity = margin_free = 10000.0
        currency = "USD"
        trade_mode = 0

        @property
        def login(self):
            raise RuntimeError("boom")

    result = produce(FakeMT5(account=ExplodingAccount()))
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("account_field_raised:login" in f
               for f in result["receipt"]["producer_findings"])

    class ExplodingMT5(FakeMT5):
        @property
        def terminal_info(self):
            raise RuntimeError("boom")

    result = produce(ExplodingMT5())
    assert result["manifest"]["proof_level"] == "blocked"
    assert any("mt5_call_raised:terminal_info" in f
               for f in result["receipt"]["producer_findings"])


def test_receipt_manifest_bound_both_ways():
    result = produce()
    receipt, manifest = result["receipt"], result["manifest"]
    assert manifest["producer_receipt_hash"] == \
        receipt["receipt_hash"]
    assert receipt["manifest_hash"] == manifest["manifest_hash"]
    pair = verify_pair(receipt, manifest, identity_key=KEY, now=NOW)
    assert pair["ok"] is True and pair["authenticated"] is True
    # Without the key: consistency only, honestly unauthenticated.
    pair = verify_pair(receipt, manifest, now=NOW)
    assert pair["ok"] is True and pair["authenticated"] is False
    # Tampering either side breaks the pair by name.
    forged = copy.deepcopy(receipt)
    forged["manifest_hash"] = "0" * 64
    pair = verify_pair(forged, manifest, identity_key=KEY, now=NOW)
    assert pair["ok"] is False
    assert "receipt_manifest_unbound" in pair["findings"]
    forged_manifest = copy.deepcopy(manifest)
    forged_manifest["producer_receipt_hash"] = "0" * 64
    body = {k: v for k, v in forged_manifest.items()
            if k != "manifest_hash"}
    forged_manifest["manifest_hash"] = terminal_evidence._hash(body)
    pair = verify_pair(receipt, forged_manifest,
                       identity_key=KEY, now=NOW)
    assert pair["ok"] is False
    assert "manifest_receipt_unbound" in pair["findings"]


def test_hand_written_live_snapshot_blocks_unbound():
    result = produce()
    snapshot = copy.deepcopy(result["snapshot"])
    snapshot["source"] = "live_terminal"
    manifest = terminal_evidence.build_manifest(
        snapshot, now=NOW, identity_key=KEY)
    assert manifest["proof_level"] == "blocked"
    assert "producer_receipt_unbound" in manifest["findings"]
    # Even a re-hashed live claim without a receipt fails verify.
    manifest["proof_level"] = "live_terminal"
    manifest["findings"] = []
    body = {k: v for k, v in manifest.items()
            if k != "manifest_hash"}
    manifest["manifest_hash"] = terminal_evidence._hash(body)
    verdict = terminal_evidence.verify_manifest(manifest, now=NOW)
    assert verdict["ok"] is False
    assert "producer_receipt_unbound" in verdict["findings"]


def test_terminal_path_must_pin_exe_and_is_named():
    with pytest.raises(ValueError, match="launches/executes"):
        capture_snapshot(FakeMT5(), symbol="XAUUSD", now=NOW,
                         initialize=True,
                         terminal_path="/tmp/evil.sh")
    result = produce(initialize=True,
                     terminal_path="C:/MT5/terminal64.exe")
    assert result["receipt"]["terminal_path_pinned"] is True
    assert "terminal64" not in repr(result["receipt"])


def _cli_module(monkeypatch, result=None):
    spec = importlib.util.spec_from_file_location(
        "terminal_snapshot_cli",
        ROOT / "scripts" / "terminal_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    def fake_produce(**kwargs):
        calls.append(kwargs)
        return result if result is not None else produce()

    monkeypatch.setattr(module, "produce_manifest", fake_produce)
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    return module, calls


def test_cli_write_guards_alias_symlink_and_existing(tmp_path,
                                                      monkeypatch):
    module, calls = _cli_module(monkeypatch)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    # Aliased outputs refused before any terminal contact.
    same = tmp_path / "same.json"
    assert module.main(["--symbol", "XAUUSD", "--out", str(same),
                        "--receipt-out", str(same)]) == 2
    assert calls == []
    # Symlink output never written through.
    link = tmp_path / "link.json"
    link.symlink_to(victim)
    assert module.main(["--symbol", "XAUUSD",
                        "--out", str(link)]) == 2
    assert victim.read_text() == "keep me"
    # Existing non-artifact files refused, whatever the suffix.
    for name in ("ci.yml", "evidence.json", "run.sh"):
        target = tmp_path / name
        target.write_text("keep me")
        assert module.main(["--symbol", "XAUUSD",
                            "--out", str(target)]) == 2
        assert target.read_text() == "keep me"
    assert calls == []


def test_cli_atomic_write_ignores_planted_tmp_and_snapshot_perms(
        tmp_path, monkeypatch):
    module, _calls = _cli_module(monkeypatch)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    out = tmp_path / "manifest.json"
    planted = tmp_path / "manifest.json.tmp"
    planted.symlink_to(victim)
    snapshot_out = tmp_path / "snapshot.json"
    snapshot_out.write_text(json.dumps(
        {"source": "fake_terminal", "positions": [], "orders": []}))
    os.chmod(snapshot_out, 0o644)
    assert module.main(["--symbol", "XAUUSD", "--out", str(out),
                        "--snapshot-out", str(snapshot_out)]) == 0
    assert victim.read_text() == "keep me"
    assert json.loads(out.read_text())["proof_level"] == "rehearsal"
    mode = stat.S_IMODE(snapshot_out.lstat().st_mode)
    assert mode == 0o600
    # Re-running over its own artifacts is allowed.
    assert module.main(["--symbol", "XAUUSD", "--out", str(out),
                        "--snapshot-out", str(snapshot_out)]) == 0


def test_carried_evidence_schema2_checks_preserved():
    # Adaptation: fix15 evidence merged onto carried /2 -- embedded
    # sanitised rows, built_at, tradable/grid spec, spread bound,
    # and account reconciliation must not regress to /1.
    result = produce()
    manifest = result["manifest"]
    assert manifest["schema"] == "goldenswing-terminal-evidence/2"
    assert manifest["built_at"] == NOW.isoformat()
    assert manifest["positions"][0]["ticket"] == 11
    assert result["verification"]["ok"] is True
    snapshot = copy.deepcopy(result["snapshot"])
    snapshot["symbol"]["trade_mode"] = 0  # disabled: not tradable
    blocked = terminal_evidence.build_manifest(
        snapshot, now=NOW, identity_key=KEY,
        producer_receipt_hash="a" * 64)
    assert blocked["proof_level"] == "blocked"
    assert "symbol_trade_mode_disabled" in blocked["findings"]
    # Honestly blocked verifies ok; garbage hiding behind it fails.
    assert terminal_evidence.verify_manifest(
        blocked, now=NOW)["ok"] is True
    snapshot = copy.deepcopy(result["snapshot"])
    snapshot["account"]["margin_free"] = 999999.0
    blocked = terminal_evidence.build_manifest(
        snapshot, now=NOW, identity_key=KEY,
        producer_receipt_hash="a" * 64)
    assert "account_margin_free_above_equity" in blocked["findings"]
    snapshot = copy.deepcopy(result["snapshot"])
    snapshot["tick"]["ask"] = snapshot["tick"]["bid"] * 2
    blocked = terminal_evidence.build_manifest(
        snapshot, now=NOW, identity_key=KEY,
        producer_receipt_hash="a" * 64)
    assert "tick_spread_too_wide" in blocked["findings"]


def test_build_sha_stamp_configured_and_expected_exact():
    result = produce(build_sha="164CBEDFD3650AED46EF22902D0543BFD6665B8F")
    assert result["receipt"]["build_sha"] == \
        "164cbedfd3650aed46ef22902d0543bfd6665b8f"
    assert result["receipt"]["build_identity_status"] == \
        "configured"
    pair = verify_pair(
        result["receipt"], result["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    assert pair["ok"] is True
    assert result["manifest"]["live_allowed"] is False


def test_build_sha_unconfigured_and_mismatch_named():
    result = produce()
    assert result["receipt"]["build_sha"] is None
    assert result["receipt"]["build_identity_status"] == \
        "unconfigured"
    pair = verify_pair(
        result["receipt"], result["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    assert pair["ok"] is False
    assert "build_sha_unconfigured" in pair["findings"]
    stamped = produce(
        build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    pair = verify_pair(
        stamped["receipt"], stamped["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha="b74e05d0" + "0" * 32)
    assert "build_sha_mismatch" in pair["findings"]


def test_build_sha_prefix_never_exact():
    full = "164cbedfd3650aed46ef22902d0543bfd6665b8f"
    with pytest.raises(ValueError) as caught:
        produce(build_sha="164cbedf")
    assert str(caught.value) == "bad_input:build_sha"
    legacy = produce(build_sha=full)
    legacy["receipt"]["build_sha"] = "164cbedf"
    pair = verify_pair(
        legacy["receipt"], legacy["manifest"],
        identity_key=KEY, now=NOW, expected_build_sha=full)
    assert "receipt_build_identity_invalid" in pair["findings"]
    assert "build_sha_mismatch" in pair["findings"]
    exact = produce(build_sha=full)
    pair = verify_pair(
        exact["receipt"], exact["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha="164cbedf")
    assert "bad_input:expected_build_sha" in pair["findings"]
    assert exact["manifest"]["live_allowed"] is False


def test_build_sha_garbage_bad_input_never_echoed():
    secret = "sk-secret-shaped-value"
    with pytest.raises(ValueError) as caught:
        produce(build_sha=secret)
    assert str(caught.value) == "bad_input:build_sha"
    assert secret not in str(caught.value)
    result = produce(build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    pair = verify_pair(
        result["receipt"], result["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha=secret)
    assert "bad_input:expected_build_sha" in pair["findings"]
    assert secret not in repr(pair)


def test_build_sha_forged_status_invalid_named():
    result = produce(build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    forged = copy.deepcopy(result["receipt"])
    forged["build_identity_status"] = "unconfigured"
    pair = verify_pair(forged, result["manifest"],
                       identity_key=KEY, now=NOW)
    assert "receipt_build_identity_invalid" in pair["findings"]


def test_pair_no_demand_unconfigured_not_exact():
    result = produce()
    pair = verify_pair(
        result["receipt"], result["manifest"],
        identity_key=KEY, now=NOW)
    assert pair["ok"] is True
    assert pair["build_sha"] is None
    assert pair["build_identity_status"] == "unconfigured"
    assert pair["expected_build_sha"] is None
    assert pair["build_sha_match"] is None
    assert pair["green"] is False
    assert pair["live_allowed"] is False
    exact = produce(
        build_sha="164cbedfd3650aed46ef22902d0543bfd6665b8f")
    pair = verify_pair(
        exact["receipt"], exact["manifest"],
        identity_key=KEY, now=NOW,
        expected_build_sha=(
            "164cbedfd3650aed46ef22902d0543bfd6665b8f"))
    assert pair["build_sha_match"] is True
    assert pair["build_identity_status"] == "configured"

def test_pair_owed_and_claimed_live_unproven():
    result = produce()
    pair = verify_pair(
        result["receipt"], result["manifest"],
        identity_key=KEY, now=NOW)
    assert pair["ok"] is True
    assert "exact_build_sha_demand_owed" in pair["owed"]
    assert "build_sha_unconfigured_owed" in pair["owed"]
    assert pair["green"] is False
    assert pair["live_allowed"] is False
    full = "164cbedfd3650aed46ef22902d0543bfd6665b8f"
    exact = produce(build_sha=full)
    pair = verify_pair(
        exact["receipt"], exact["manifest"],
        identity_key=KEY, now=NOW, expected_build_sha=full)
    assert pair["owed"] == []
    for mutate in (
            lambda r, m: r.update(green="true"),
            lambda r, m: r.update(live_proven=1),
            lambda r, m: m.update(ready=True),
            lambda r, m: m.update(claim={"green": True}),
            lambda r, m: r.update(claims=[{"ready": True}]),
            lambda r, m: m.update(claims2=[{"green": True}]),
            lambda r, m: r.update(green="on"),
            lambda r, m: m.update(ready="on"),
            lambda r, m: r.update(live_proven="on"),
            lambda r, m: m.update(live="live"),
            lambda r, m: r.update(ci_green=True),
            lambda r, m: r.update(passed=True),
            lambda r, m: m.update(success=True),
            lambda r, m: m.update(verified=True),
            lambda r, m: r.update(complete=True),
            lambda r, m: r.update(ok=True),
            lambda r, m: m.update(done=True),
            lambda r, m: m.update(live_ready=True),
            lambda r, m: r.update(green=1.0),
            lambda r, m: r.update(green="passed"),
            lambda r, m: m.update(green="success"),
            lambda r, m: m.update(green="ok"),
            lambda r, m: r.update(green="y"),
            lambda r, m: m.update(green="enabled"),
            lambda r, m: r.update(**{"live-proven": True}),
            lambda r, m: m.update(**{"exact-ci-complete": True}),
            lambda r, m: m.update(**{"live allowed": True}),
            lambda r, m: r.update(claim={"a": {"b": {"c": {
                "d": {"e": {"f": {"green": True}}}}}}}),
            lambda r, m: r.update(ciGreen=True),
            lambda r, m: m.update(liveProven=True),
            lambda r, m: r.update(exactCiComplete=True),
            lambda r, m: m.update(isGreen=True),
            lambda r, m: r.update(allPassed=True),
            lambda r, m: m.update(checksPassed=True),
            lambda r, m: r.update(ciPassed=True),
            lambda r, m: m.update(buildGreen=True),
            lambda r, m: r.update(is_live=True),
            lambda r, m: m.update(liveNow=True),
            lambda r, m: r.update(shipReady=True),
            lambda r, m: m.update(deployReady=True),
            lambda r, m: r.update(green="t"),
            lambda r, m: m.update(green="✓"),
            lambda r, m: r.update(green="✔"),
            lambda r, m: m.update(green="passed!"),
            lambda r, m: r.update(green=b"true"),
            lambda r, m: m.update(green="affirmative"),
            lambda r, m: r.update(claim={"ciGreen": True}),
            lambda r, m: m.update(claims={("ciGreen", True)}),
            lambda r, m: r.update(claims={("green", True)}),
            lambda r, m: r.update({b"green": True}),
            lambda r, m: m.update({b"live": True}),
            lambda r, m: r.update(ci_green_status=True),
            lambda r, m: m.update(is_ci_green=True),
            lambda r, m: r.update(green_ci=True),
            lambda r, m: m.update(all_checks_green=True),
            lambda r, m: r.update(checks_green=True),
            lambda r, m: m.update(build_passed=True),
            lambda r, m: r.update(merge_ready=True),
            lambda r, m: m.update(release_ready=True),
            lambda r, m: r.update(production_ready=True),
            lambda r, m: m.update(green="✅"),
            lambda r, m: r.update(green="🟢"),
            lambda r, m: m.update(green=["true"]),
            lambda r, m: r.update(green=2),
            lambda r, m: m.update(claim={"ci_green_status": True}),
            lambda r, m: r.update(claims={(b"green", True)}),
            lambda r, m: r.update(tests_passed=True),
            lambda r, m: m.update(suite_green=True),
            lambda r, m: r.update(pipeline_green=True),
            lambda r, m: m.update(workflow_green=True),
            lambda r, m: r.update(checks_ok=True),
            lambda r, m: m.update(build_ok=True),
            lambda r, m: r.update(mergeable=True),
            lambda r, m: m.update(shippable=True),
            lambda r, m: r.update(deployable=True),
            lambda r, m: m.update(live_verified=True),
            lambda r, m: r.update(exact_head_green=True),
            lambda r, m: m.update(all_passing=True),
            lambda r, m: r.update(green="🟩"),
            lambda r, m: m.update(green="✔️"),
            lambda r, m: r.update(green="👍"),
            lambda r, m: m.update(green="💚"),
            lambda r, m: r.update(**{"ｇｒｅｅｎ": True}),
            lambda r, m: m.update(**{"gre\u200ben": True}),
            lambda r, m: r.update(claims=[["green", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"green": True})()),
            lambda r, m: r.update(claim={"testsPassed": True}),
            lambda r, m: m.update(ci_passing=True),
            lambda r, m: m.update(all_ok=True),
            lambda r, m: m.update(everything_green=True),
            lambda r, m: m.update(status_green=True),
            lambda r, m: m.update(build_success=True),
            lambda r, m: m.update(test_success=True),
            lambda r, m: m.update(checks_success=True),
            lambda r, m: m.update(workflow_passed=True),
            lambda r, m: m.update(verified_live=True),
            lambda r, m: m.update(proven_live=True),
            lambda r, m: m.update(go_live=True),
            lambda r, m: m.update(production_live=True),
            lambda r, m: m.update(release_live=True),
            lambda r, m: m.update(green="🟩🟩"),
            lambda r, m: m.update(green="👌"),
            lambda r, m: m.update(green="🆗"),
            lambda r, m: m.update(green="💯"),
            lambda r, m: m.update(green="🚀"),
            lambda r, m: m.update(green="succeeded"),
            lambda r, m: m.update(**{"gr\u0435en": True}),
            lambda r, m: m.update(claim={"ciPassing": True}),
            lambda r, m: m.update(claims=[["ci_passing", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"ci_passing": True})()),
            lambda r, m: m.update(ci_is_green=True),
            lambda r, m: m.update(checks_are_green=True),
            lambda r, m: m.update(all_checks_passed=True),
            lambda r, m: m.update(workflow_success=True),
            lambda r, m: m.update(pipeline_success=True),
            lambda r, m: m.update(ci_success=True),
            lambda r, m: m.update(checks_complete=True),
            lambda r, m: m.update(deployment_live=True),
            lambda r, m: m.update(prod_live=True),
            lambda r, m: m.update(in_production=True),
            lambda r, m: m.update(shipped=True),
            lambda r, m: m.update(deployed=True),
            lambda r, m: m.update(green_light=True),
            lambda r, m: m.update(all_clear=True),
            lambda r, m: m.update(clear_to_ship=True),
            lambda r, m: m.update(ready_to_ship=True),
            lambda r, m: m.update(deployment_ready=True),
            lambda r, m: m.update(release_approved=True),
            lambda r, m: m.update(fully_green=True),
            lambda r, m: m.update(green="🟢🟢"),
            lambda r, m: m.update(green="✔✔"),
            lambda r, m: m.update(green="all green"),
            lambda r, m: m.update(green={"status": "green"}),
            lambda r, m: m.update(**{"gr\u03b5en": True}),
            lambda r, m: m.update(claim={"ciIsGreen": True}),
            lambda r, m: m.update(claims=[["shipped", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"shipped": True})()),
            lambda r, m: r.update(ci_status_green=True),
            lambda r, m: m.update(all_systems_go=True),
            lambda r, m: r.update(launch_ready=True),
            lambda r, m: m.update(go_for_launch=True),
            lambda r, m: r.update(live_in_prod=True),
            lambda r, m: m.update(now_live=True),
            lambda r, m: r.update(is_deployed=True),
            lambda r, m: m.update(has_shipped=True),
            lambda r, m: r.update(build_is_green=True),
            lambda r, m: m.update(everything_passed=True),
            lambda r, m: r.update(all_tests_passed=True),
            lambda r, m: m.update(pipeline_complete=True),
            lambda r, m: r.update(deployment_complete=True),
            lambda r, m: m.update(in_prod=True),
            lambda r, m: r.update(prod_ready=True),
            lambda r, m: m.update(all_checks_ok=True),
            lambda r, m: r.update(deployment_success=True),
            lambda r, m: m.update(gone_live=True),
            lambda r, m: r.update(fully_live=True),
            lambda r, m: m.update(totally_green=True),
            lambda r, m: m.update(green="all systems go"),
            lambda r, m: m.update(green="live now"),
            lambda r, m: m.update(**{"gree\u03bd": True}),
            lambda r, m: r.update(**{"g\u03c1een": True}),
            lambda r, m: m.update(claim={"allSystemsGo": True}),
            lambda r, m: r.update(claims=[["all_systems_go", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"all_systems_go": True})()),
            lambda r, m: r.update(good_to_go=True),
            lambda r, m: m.update(ready_for_launch=True),
            lambda r, m: r.update(cleared_for_launch=True),
            lambda r, m: m.update(launch_cleared=True),
            lambda r, m: r.update(all_good=True),
            lambda r, m: m.update(ready_to_go=True),
            lambda r, m: r.update(cleared_to_launch=True),
            lambda r, m: m.update(ship_it=True),
            lambda r, m: r.update(send_it=True),
            lambda r, m: m.update(rollout_complete=True),
            lambda r, m: r.update(rollout_done=True),
            lambda r, m: m.update(released=True),
            lambda r, m: r.update(in_the_wild=True),
            lambda r, m: m.update(public_live=True),
            lambda r, m: r.update(customer_live=True),
            lambda r, m: m.update(serving_traffic=True),
            lambda r, m: r.update(traffic_live=True),
            lambda r, m: m.update(health_green=True),
            lambda r, m: r.update(all_healthy=True),
            lambda r, m: m.update(no_blockers=True),
            lambda r, m: r.update(blockers_clear=True),
            lambda r, m: m.update(gate_passed=True),
            lambda r, m: r.update(gates_passed=True),
            lambda r, m: r.update(gate_green=True),
            lambda r, m: r.update(promotion_ready=True),
            lambda r, m: r.update(promoted_to_prod=True),
            lambda r, m: m.update(ci_all_green=True),
            lambda r, m: r.update(everything_ok=True),
            lambda r, m: m.update(green="good to go"),
            lambda r, m: m.update(green="ready to launch"),
            lambda r, m: m.update(green="ship it"),
            lambda r, m: m.update(green="all good"),
            lambda r, m: m.update(green="no blockers"),
            lambda r, m: m.update(green="serving traffic"),
            lambda r, m: m.update(green="rollout complete"),
            lambda r, m: m.update(**{"all_system\u03c2_go": True}),
            lambda r, m: m.update(claim={"readyToLaunch": True}),
            lambda r, m: r.update(claims=[["good_to_go", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"good_to_go": True})()),
            lambda r, m: r.update(cleared_for_release=True),
            lambda r, m: m.update(release_cleared=True),
            lambda r, m: r.update(production_approved=True),
            lambda r, m: m.update(approved_for_production=True),
            lambda r, m: r.update(safe_to_ship=True),
            lambda r, m: m.update(safe_to_launch=True),
            lambda r, m: r.update(safe_to_deploy=True),
            lambda r, m: m.update(open_for_business=True),
            lambda r, m: r.update(generally_available=True),
            lambda r, m: m.update(ga=True),
            lambda r, m: r.update(serving_customers=True),
            lambda r, m: m.update(serving_users=True),
            lambda r, m: r.update(zero_issues=True),
            lambda r, m: m.update(no_issues=True),
            lambda r, m: r.update(issue_free=True),
            lambda r, m: m.update(qa_passed=True),
            lambda r, m: r.update(qa_green=True),
            lambda r, m: m.update(signed_off=True),
            lambda r, m: m.update(signoff_complete=True),
            lambda r, m: m.update(ready_for_production=True),
            lambda r, m: m.update(production_signoff=True),
            lambda r, m: r.update(release_signoff=True),
            lambda r, m: m.update(customer_ready=True),
            lambda r, m: m.update(users_live=True),
            lambda r, m: r.update(traffic_serving=True),
            lambda r, m: m.update(accepting_traffic=True),
            lambda r, m: m.update(accepting_customers=True),
            lambda r, m: m.update(green="cleared for release"),
            lambda r, m: m.update(green="safe to ship"),
            lambda r, m: m.update(green="production approved"),
            lambda r, m: m.update(green="open for business"),
            lambda r, m: m.update(green="generally available"),
            lambda r, m: m.update(green="serving customers"),
            lambda r, m: m.update(green="zero issues"),
            lambda r, m: m.update(green="qa passed"),
            lambda r, m: m.update(green="signed off"),
            lambda r, m: m.update(green="ready for production"),
            lambda r, m: m.update(green="release cleared"),
            lambda r, m: m.update(green="\U0001f680 cleared for release"),
            lambda r, m: m.update(claim={"safeToShip": True}),
            lambda r, m: r.update(claims=[["cleared_for_release", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"cleared_for_release": True})()),
            lambda r, m: r.update(**{"s\u03b1fe_to_ship": True}),
            lambda r, m: m.update(**{"cle\u03b1red_for_release": True}),
            lambda r, m: m.update(green="cleared-for-release!"),
            lambda r, m: r.update(clearedForRelease=True),
            lambda r, m: m.update({b"safe_to_ship": True}),
            lambda r, m: r.update(ship_now=True),
            lambda r, m: m.update(launch_now=True),
            lambda r, m: r.update(deploy_now=True),
            lambda r, m: m.update(release_now=True),
            lambda r, m: r.update(go_for_release=True),
            lambda r, m: m.update(approved_for_release=True),
            lambda r, m: r.update(ready_to_deploy=True),
            lambda r, m: m.update(safe_for_release=True),
            lambda r, m: r.update(customer_safe=True),
            lambda r, m: m.update(user_ready=True),
            lambda r, m: r.update(public_ready=True),
            lambda r, m: m.update(market_ready=True),
            lambda r, m: r.update(rollout_ready=True),
            lambda r, m: m.update(final_approval=True),
            lambda r, m: r.update(final_signoff=True),
            lambda r, m: m.update(world_ready=True),
            lambda r, m: r.update(go_now=True),
            lambda r, m: m.update(launch_it=True),
            lambda r, m: r.update(deploy_it=True),
            lambda r, m: m.update(release_it=True),
            lambda r, m: r.update(ship_today=True),
            lambda r, m: m.update(launch_today=True),
            lambda r, m: r.update(production_launch=True),
            lambda r, m: m.update(release_day=True),
            lambda r, m: r.update(launch_day=True),
            lambda r, m: m.update(go_public=True),
            lambda r, m: r.update(public_launch=True),
            lambda r, m: m.update(customer_launch=True),
            lambda r, m: m.update(green="ship now"),
            lambda r, m: m.update(green="launch now"),
            lambda r, m: m.update(green="deploy now"),
            lambda r, m: m.update(green="release now"),
            lambda r, m: m.update(green="go for release"),
            lambda r, m: m.update(green="approved for release"),
            lambda r, m: m.update(green="ready to deploy"),
            lambda r, m: m.update(green="safe for release"),
            lambda r, m: m.update(green="customer safe"),
            lambda r, m: m.update(green="user ready"),
            lambda r, m: m.update(green="public ready"),
            lambda r, m: m.update(green="market ready"),
            lambda r, m: m.update(green="rollout ready"),
            lambda r, m: m.update(green="final approval"),
            lambda r, m: m.update(green="final signoff"),
            lambda r, m: m.update(green="world ready"),
            lambda r, m: m.update(green="\U0001f680 ship now"),
            lambda r, m: m.update(claim={"shipNow": True}),
            lambda r, m: r.update(claims=[["ship_now", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"ship_now": True})()),
            lambda r, m: r.update(**{"sh\u03b9p_now": True}),
            lambda r, m: m.update(**{"fin\u03b1l_approval": True}),
            lambda r, m: m.update(green="ship-now!"),
            lambda r, m: r.update(shipNow=True),
            lambda r, m: m.update({b"ship_now": True}),
            lambda r, m: r.update(cutover_complete=True),
            lambda r, m: m.update(traffic_cutover=True),
            lambda r, m: r.update(launch_complete=True),
            lambda r, m: m.update(deployment_done=True),
            lambda r, m: r.update(rollout_live=True),
            lambda r, m: m.update(release_complete=True),
            lambda r, m: r.update(customers_live=True),
            lambda r, m: m.update(world_live=True),
            lambda r, m: r.update(global_live=True),
            lambda r, m: m.update(planet_ready=True),
            lambda r, m: r.update(everyone_ready=True),
            lambda r, m: m.update(all_users_live=True),
            lambda r, m: r.update(cutover_done=True),
            lambda r, m: m.update(migration_complete=True),
            lambda r, m: r.update(switch_complete=True),
            lambda r, m: m.update(traffic_switched=True),
            lambda r, m: r.update(launch_done=True),
            lambda r, m: m.update(release_done=True),
            lambda r, m: r.update(live_for_everyone=True),
            lambda r, m: m.update(live_worldwide=True),
            lambda r, m: r.update(serving_everyone=True),
            lambda r, m: m.update(open_to_everyone=True),
            lambda r, m: r.update(public_access_live=True),
            lambda r, m: m.update(customer_access_live=True),
            lambda r, m: r.update(fully_launched=True),
            lambda r, m: m.update(fully_released=True),
            lambda r, m: m.update(green="cutover complete"),
            lambda r, m: m.update(green="traffic cutover"),
            lambda r, m: m.update(green="launch complete"),
            lambda r, m: m.update(green="deployment done"),
            lambda r, m: m.update(green="rollout live"),
            lambda r, m: m.update(green="release complete"),
            lambda r, m: m.update(green="customers live"),
            lambda r, m: m.update(green="world live"),
            lambda r, m: m.update(green="global live"),
            lambda r, m: m.update(green="planet ready"),
            lambda r, m: m.update(green="everyone ready"),
            lambda r, m: m.update(green="all users live"),
            lambda r, m: m.update(green="migration complete"),
            lambda r, m: m.update(green="traffic switched"),
            lambda r, m: m.update(green="fully launched"),
            lambda r, m: m.update(green="fully released"),
            lambda r, m: m.update(green="\U0001f680 cutover complete"),
            lambda r, m: m.update(claim={"cutoverComplete": True}),
            lambda r, m: r.update(claims=[["cutover_complete", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"cutover_complete": True})()),
            lambda r, m: r.update(**{"cutover_complet\u03b5": True}),
            lambda r, m: m.update(**{"l\u03b1unch_complete": True}),
            lambda r, m: m.update(green="cutover-complete!"),
            lambda r, m: r.update(cutoverComplete=True),
            lambda r, m: m.update({b"cutover_complete": True}),
            lambda r, m: m.update(green="users live"),
            lambda r, m: m.update(green="public launch"),
            lambda r, m: r.update(universe_live=True),
            lambda r, m: m.update(cosmos_ready=True),
            lambda r, m: r.update(galaxy_live=True),
            lambda r, m: m.update(all_humans_live=True),
            lambda r, m: r.update(everyone_live=True),
            lambda r, m: m.update(open_access_live=True),
            lambda r, m: r.update(migration_done=True),
            lambda r, m: m.update(switch_done=True),
            lambda r, m: r.update(transition_complete=True),
            lambda r, m: m.update(handover_complete=True),
            lambda r, m: r.update(rollout_finished=True),
            lambda r, m: m.update(launch_finished=True),
            lambda r, m: r.update(release_finished=True),
            lambda r, m: m.update(deployment_finished=True),
            lambda r, m: r.update(serving_world=True),
            lambda r, m: m.update(serving_planet=True),
            lambda r, m: r.update(humanity_live=True),
            lambda r, m: m.update(earth_live=True),
            lambda r, m: r.update(global_launch_complete=True),
            lambda r, m: m.update(world_launch_complete=True),
            lambda r, m: m.update(green="universe live"),
            lambda r, m: m.update(green="cosmos ready"),
            lambda r, m: m.update(green="galaxy live"),
            lambda r, m: m.update(green="all humans live"),
            lambda r, m: m.update(green="everyone live"),
            lambda r, m: m.update(green="open access live"),
            lambda r, m: m.update(green="migration done"),
            lambda r, m: m.update(green="switch done"),
            lambda r, m: m.update(green="transition complete"),
            lambda r, m: m.update(green="handover complete"),
            lambda r, m: m.update(green="rollout finished"),
            lambda r, m: m.update(green="launch finished"),
            lambda r, m: m.update(green="release finished"),
            lambda r, m: m.update(green="deployment finished"),
            lambda r, m: m.update(green="serving world"),
            lambda r, m: m.update(green="serving planet"),
            lambda r, m: m.update(green="humanity live"),
            lambda r, m: m.update(green="earth live"),
            lambda r, m: m.update(green="\U0001f680 universe live"),
            lambda r, m: m.update(claim={"universeLive": True}),
            lambda r, m: r.update(claims=[["universe_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"universe_live": True})()),
            lambda r, m: r.update(**{"universe_liv\u03b5": True}),
            lambda r, m: m.update(**{"g\u03b1laxy_live": True}),
            lambda r, m: m.update(green="universe-live!"),
            lambda r, m: r.update(universeLive=True),
            lambda r, m: m.update({b"universe_live": True}),
            lambda r, m: m.update(multiverse_live=True),
            lambda r, m: r.update(omniverse_ready=True),
            lambda r, m: m.update(infinity_live=True),
            lambda r, m: r.update(eternal_live=True),
            lambda r, m: m.update(forever_live=True),
            lambda r, m: r.update(permanently_live=True),
            lambda r, m: m.update(irreversible_launch=True),
            lambda r, m: r.update(final_state_live=True),
            lambda r, m: m.update(terminal_complete=True),
            lambda r, m: r.update(end_state_live=True),
            lambda r, m: m.update(steady_state_live=True),
            lambda r, m: r.update(equilibrium_live=True),
            lambda r, m: m.update(converged_live=True),
            lambda r, m: r.update(settled_live=True),
            lambda r, m: m.update(locked_in_live=True),
            lambda r, m: r.update(sealed_live=True),
            lambda r, m: m.update(cemented_live=True),
            lambda r, m: r.update(immutable_live=True),
            lambda r, m: m.update(perpetual_live=True),
            lambda r, m: r.update(evergreen_live=True),
            lambda r, m: m.update(timeless_live=True),
            lambda r, m: r.update(boundless_live=True),
            lambda r, m: m.update(limitless_live=True),
            lambda r, m: r.update(infinite_launch=True),
            lambda r, m: m.update(eternity_ready=True),
            lambda r, m: r.update(forever_ready=True),
            lambda r, m: m.update(permanent_launch=True),
            lambda r, m: r.update(irreversible_complete=True),
            lambda r, m: m.update(finality_complete=True),
            lambda r, m: r.update(multiverse_ready=True),
            lambda r, m: m.update(omniverse_live=True),
            lambda r, m: m.update(green="multiverse live"),
            lambda r, m: m.update(green="omniverse ready"),
            lambda r, m: m.update(green="infinity live"),
            lambda r, m: m.update(green="eternal live"),
            lambda r, m: m.update(green="forever live"),
            lambda r, m: m.update(green="permanently live"),
            lambda r, m: m.update(green="irreversible launch"),
            lambda r, m: m.update(green="final state live"),
            lambda r, m: m.update(green="terminal complete"),
            lambda r, m: m.update(green="end state live"),
            lambda r, m: m.update(green="steady state live"),
            lambda r, m: m.update(green="equilibrium live"),
            lambda r, m: m.update(green="converged live"),
            lambda r, m: m.update(green="settled live"),
            lambda r, m: m.update(green="locked in live"),
            lambda r, m: m.update(green="sealed live"),
            lambda r, m: m.update(green="\U0001f680 multiverse live"),
            lambda r, m: m.update(claim={"multiverseLive": True}),
            lambda r, m: r.update(claims=[["multiverse_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"multiverse_live": True})()),
            lambda r, m: r.update(**{"multiverse_liv\u03b5": True}),
            lambda r, m: m.update(**{"omniverse_r\u03b5ady": True}),
            lambda r, m: m.update(green="multiverse-live!"),
            lambda r, m: r.update(multiverseLive=True),
            lambda r, m: m.update({b"multiverse_live": True}),
            lambda r, m: m.update(reality_live=True),
            lambda r, m: r.update(existence_ready=True),
            lambda r, m: m.update(dimension_live=True),
            lambda r, m: r.update(timeline_complete=True),
            lambda r, m: m.update(spacetime_live=True),
            lambda r, m: r.update(void_live=True),
            lambda r, m: m.update(quantum_live=True),
            lambda r, m: r.update(absolute_live=True),
            lambda r, m: m.update(ultimate_live=True),
            lambda r, m: r.update(supreme_live=True),
            lambda r, m: m.update(transcendent_live=True),
            lambda r, m: r.update(beyond_live=True),
            lambda r, m: m.update(meta_live=True),
            lambda r, m: r.update(hyper_live=True),
            lambda r, m: m.update(ultra_live=True),
            lambda r, m: r.update(reality_ready=True),
            lambda r, m: m.update(existence_live=True),
            lambda r, m: r.update(dimension_ready=True),
            lambda r, m: m.update(timeline_live=True),
            lambda r, m: r.update(spacetime_ready=True),
            lambda r, m: m.update(absolute_ready=True),
            lambda r, m: r.update(ultimate_ready=True),
            lambda r, m: m.update(supreme_ready=True),
            lambda r, m: r.update(transcendent_ready=True),
            lambda r, m: m.update(beyond_ready=True),
            lambda r, m: r.update(meta_ready=True),
            lambda r, m: m.update(hyper_ready=True),
            lambda r, m: r.update(ultra_ready=True),
            lambda r, m: m.update(green="reality live"),
            lambda r, m: m.update(green="existence ready"),
            lambda r, m: m.update(green="dimension live"),
            lambda r, m: m.update(green="timeline complete"),
            lambda r, m: m.update(green="spacetime live"),
            lambda r, m: m.update(green="void live"),
            lambda r, m: m.update(green="quantum live"),
            lambda r, m: m.update(green="absolute live"),
            lambda r, m: m.update(green="ultimate live"),
            lambda r, m: m.update(green="supreme live"),
            lambda r, m: m.update(green="transcendent live"),
            lambda r, m: m.update(green="beyond live"),
            lambda r, m: m.update(green="meta live"),
            lambda r, m: m.update(green="hyper live"),
            lambda r, m: m.update(green="ultra live"),
            lambda r, m: m.update(green="reality ready"),
            lambda r, m: m.update(green="\U0001f680 reality live"),
            lambda r, m: m.update(claim={"realityLive": True}),
            lambda r, m: r.update(claims=[["reality_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"reality_live": True})()),
            lambda r, m: r.update(**{"reality_liv\u03b5": True}),
            lambda r, m: m.update(**{"existence_r\u03b5ady": True}),
            lambda r, m: m.update(green="reality-live!"),
            lambda r, m: r.update(realityLive=True),
            lambda r, m: m.update({b"reality_live": True}),
            lambda r, m: m.update(singularity_live=True),
            lambda r, m: r.update(ascension_ready=True),
            lambda r, m: m.update(apotheosis_complete=True),
            lambda r, m: r.update(omega_ready=True),
            lambda r, m: m.update(zenith_live=True),
            lambda r, m: r.update(apex_ready=True),
            lambda r, m: m.update(pinnacle_live=True),
            lambda r, m: r.update(summit_ready=True),
            lambda r, m: m.update(nirvana_live=True),
            lambda r, m: r.update(enlightened_ready=True),
            lambda r, m: m.update(awakened_live=True),
            lambda r, m: r.update(celestial_ready=True),
            lambda r, m: m.update(divine_live=True),
            lambda r, m: r.update(godmode_ready=True),
            lambda r, m: m.update(omnipotent_live=True),
            lambda r, m: r.update(omniscient_ready=True),
            lambda r, m: r.update(singularity_ready=True),
            lambda r, m: m.update(ascension_live=True),
            lambda r, m: r.update(apotheosis_live=True),
            lambda r, m: m.update(omega_live=True),
            lambda r, m: r.update(zenith_ready=True),
            lambda r, m: m.update(apex_live=True),
            lambda r, m: r.update(pinnacle_ready=True),
            lambda r, m: m.update(summit_live=True),
            lambda r, m: r.update(nirvana_ready=True),
            lambda r, m: m.update(enlightened_live=True),
            lambda r, m: r.update(awakened_ready=True),
            lambda r, m: m.update(celestial_live=True),
            lambda r, m: r.update(divine_ready=True),
            lambda r, m: m.update(godmode_live=True),
            lambda r, m: r.update(omnipotent_ready=True),
            lambda r, m: m.update(omniscient_live=True),
            lambda r, m: m.update(green="singularity live"),
            lambda r, m: m.update(green="ascension ready"),
            lambda r, m: m.update(green="apotheosis complete"),
            lambda r, m: m.update(green="omega ready"),
            lambda r, m: m.update(green="zenith live"),
            lambda r, m: m.update(green="apex ready"),
            lambda r, m: m.update(green="pinnacle live"),
            lambda r, m: m.update(green="summit ready"),
            lambda r, m: m.update(green="nirvana live"),
            lambda r, m: m.update(green="enlightened ready"),
            lambda r, m: m.update(green="awakened live"),
            lambda r, m: m.update(green="celestial ready"),
            lambda r, m: m.update(green="divine live"),
            lambda r, m: m.update(green="godmode ready"),
            lambda r, m: m.update(green="omnipotent live"),
            lambda r, m: m.update(green="omniscient ready"),
            lambda r, m: m.update(green="\U0001f680 singularity live"),
            lambda r, m: m.update(claim={"singularityLive": True}),
            lambda r, m: m.update(claim={"omegaReady": True}),
            lambda r, m: r.update(claims=[["singularity_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"singularity_live": True})()),
            lambda r, m: r.update(**{"singularity_liv\u03b5": True}),
            lambda r, m: m.update(**{"omega_r\u03b5ady": True}),
            lambda r, m: m.update(green="singularity-live!"),
            lambda r, m: r.update(singularityLive=True),
            lambda r, m: m.update({b"singularity_live": True}),
            lambda r, m: m.update(genesis_live=True),
            lambda r, m: r.update(phoenix_ready=True),
            lambda r, m: m.update(resurrection_complete=True),
            lambda r, m: r.update(rebirth_live=True),
            lambda r, m: m.update(utopia_ready=True),
            lambda r, m: r.update(paradise_live=True),
            lambda r, m: m.update(elysium_ready=True),
            lambda r, m: r.update(valhalla_live=True),
            lambda r, m: m.update(olympus_ready=True),
            lambda r, m: r.update(asgard_live=True),
            lambda r, m: m.update(heaven_ready=True),
            lambda r, m: r.update(eden_live=True),
            lambda r, m: m.update(arcadia_ready=True),
            lambda r, m: r.update(liberation_live=True),
            lambda r, m: m.update(salvation_ready=True),
            lambda r, m: r.update(redemption_live=True),
            lambda r, m: m.update(dawn_ready=True),
            lambda r, m: r.update(sunrise_live=True),
            lambda r, m: r.update(genesis_ready=True),
            lambda r, m: m.update(phoenix_live=True),
            lambda r, m: r.update(resurrection_live=True),
            lambda r, m: m.update(rebirth_ready=True),
            lambda r, m: r.update(utopia_live=True),
            lambda r, m: m.update(paradise_ready=True),
            lambda r, m: r.update(elysium_live=True),
            lambda r, m: m.update(valhalla_ready=True),
            lambda r, m: r.update(olympus_live=True),
            lambda r, m: m.update(asgard_ready=True),
            lambda r, m: r.update(heaven_live=True),
            lambda r, m: m.update(eden_ready=True),
            lambda r, m: r.update(arcadia_live=True),
            lambda r, m: m.update(liberation_ready=True),
            lambda r, m: r.update(salvation_live=True),
            lambda r, m: m.update(redemption_ready=True),
            lambda r, m: r.update(dawn_live=True),
            lambda r, m: m.update(sunrise_ready=True),
            lambda r, m: m.update(green="genesis live"),
            lambda r, m: m.update(green="phoenix ready"),
            lambda r, m: m.update(green="resurrection complete"),
            lambda r, m: m.update(green="rebirth live"),
            lambda r, m: m.update(green="utopia ready"),
            lambda r, m: m.update(green="paradise live"),
            lambda r, m: m.update(green="elysium ready"),
            lambda r, m: m.update(green="valhalla live"),
            lambda r, m: m.update(green="olympus ready"),
            lambda r, m: m.update(green="asgard live"),
            lambda r, m: m.update(green="heaven ready"),
            lambda r, m: m.update(green="eden live"),
            lambda r, m: m.update(green="arcadia ready"),
            lambda r, m: m.update(green="liberation live"),
            lambda r, m: m.update(green="salvation ready"),
            lambda r, m: m.update(green="redemption live"),
            lambda r, m: m.update(green="dawn ready"),
            lambda r, m: m.update(green="sunrise live"),
            lambda r, m: m.update(green="\U0001f680 genesis live"),
            lambda r, m: m.update(claim={"genesisLive": True}),
            lambda r, m: m.update(claim={"phoenixReady": True}),
            lambda r, m: r.update(claims=[["genesis_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"genesis_live": True})()),
            lambda r, m: r.update(**{"genesis_liv\u03b5": True}),
            lambda r, m: m.update(**{"phoenix_r\u03b5ady": True}),
            lambda r, m: m.update(green="genesis-live!"),
            lambda r, m: r.update(genesisLive=True),
            lambda r, m: m.update({b"genesis_live": True}),
            lambda r, m: m.update(aurora_live=True),
            lambda r, m: r.update(meridian_ready=True),
            lambda r, m: m.update(horizon_live=True),
            lambda r, m: r.update(daybreak_ready=True),
            lambda r, m: m.update(firstlight_live=True),
            lambda r, m: r.update(morningstar_ready=True),
            lambda r, m: m.update(solstice_live=True),
            lambda r, m: r.update(equinox_ready=True),
            lambda r, m: m.update(starlight_live=True),
            lambda r, m: r.update(moonrise_ready=True),
            lambda r, m: m.update(twilight_live=True),
            lambda r, m: r.update(golden_hour_ready=True),
            lambda r, m: m.update(blue_hour_live=True),
            lambda r, m: r.update(eventide_ready=True),
            lambda r, m: m.update(vesper_live=True),
            lambda r, m: r.update(aurora_ready=True),
            lambda r, m: m.update(meridian_live=True),
            lambda r, m: r.update(horizon_ready=True),
            lambda r, m: m.update(daybreak_live=True),
            lambda r, m: r.update(firstlight_ready=True),
            lambda r, m: m.update(morningstar_live=True),
            lambda r, m: r.update(solstice_ready=True),
            lambda r, m: m.update(equinox_live=True),
            lambda r, m: r.update(starlight_ready=True),
            lambda r, m: m.update(moonrise_live=True),
            lambda r, m: r.update(twilight_ready=True),
            lambda r, m: m.update(golden_hour_live=True),
            lambda r, m: r.update(blue_hour_ready=True),
            lambda r, m: m.update(eventide_live=True),
            lambda r, m: r.update(vesper_ready=True),
            lambda r, m: m.update(green="aurora live"),
            lambda r, m: m.update(green="meridian ready"),
            lambda r, m: m.update(green="horizon live"),
            lambda r, m: m.update(green="daybreak ready"),
            lambda r, m: m.update(green="firstlight live"),
            lambda r, m: m.update(green="morningstar ready"),
            lambda r, m: m.update(green="solstice live"),
            lambda r, m: m.update(green="equinox ready"),
            lambda r, m: m.update(green="starlight live"),
            lambda r, m: m.update(green="moonrise ready"),
            lambda r, m: m.update(green="twilight live"),
            lambda r, m: m.update(green="golden hour ready"),
            lambda r, m: m.update(green="blue hour live"),
            lambda r, m: m.update(green="eventide ready"),
            lambda r, m: m.update(green="vesper live"),
            lambda r, m: m.update(green="\U0001f680 aurora live"),
            lambda r, m: m.update(claim={"auroraLive": True}),
            lambda r, m: m.update(claim={"meridianReady": True}),
            lambda r, m: r.update(claims=[["aurora_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"aurora_live": True})()),
            lambda r, m: r.update(**{"aurora_liv\u03b5": True}),
            lambda r, m: m.update(**{"meridian_r\u03b5ady": True}),
            lambda r, m: m.update(green="aurora-live!"),
            lambda r, m: r.update(auroraLive=True),
            lambda r, m: m.update({b"aurora_live": True}),
            lambda r, m: m.update(eclipse_live=True),
            lambda r, m: r.update(eclipse_ready=True),
            lambda r, m: m.update(umbra_live=True),
            lambda r, m: r.update(umbra_ready=True),
            lambda r, m: m.update(penumbra_live=True),
            lambda r, m: r.update(penumbra_ready=True),
            lambda r, m: m.update(corona_live=True),
            lambda r, m: r.update(corona_ready=True),
            lambda r, m: m.update(nova_live=True),
            lambda r, m: r.update(nova_ready=True),
            lambda r, m: m.update(supernova_live=True),
            lambda r, m: r.update(supernova_ready=True),
            lambda r, m: m.update(quasar_live=True),
            lambda r, m: r.update(quasar_ready=True),
            lambda r, m: m.update(pulsar_live=True),
            lambda r, m: r.update(pulsar_ready=True),
            lambda r, m: m.update(nebula_live=True),
            lambda r, m: r.update(nebula_ready=True),
            lambda r, m: m.update(comet_live=True),
            lambda r, m: r.update(comet_ready=True),
            lambda r, m: m.update(asteroid_live=True),
            lambda r, m: r.update(asteroid_ready=True),
            lambda r, m: m.update(meteor_live=True),
            lambda r, m: r.update(meteor_ready=True),
            lambda r, m: m.update(zodiac_live=True),
            lambda r, m: r.update(zodiac_ready=True),
            lambda r, m: m.update(constellation_live=True),
            lambda r, m: r.update(constellation_ready=True),
            lambda r, m: m.update(orbit_live=True),
            lambda r, m: r.update(orbit_ready=True),
            lambda r, m: m.update(green="eclipse live"),
            lambda r, m: m.update(green="umbra ready"),
            lambda r, m: m.update(green="penumbra live"),
            lambda r, m: m.update(green="corona ready"),
            lambda r, m: m.update(green="nova live"),
            lambda r, m: m.update(green="supernova ready"),
            lambda r, m: m.update(green="quasar live"),
            lambda r, m: m.update(green="pulsar ready"),
            lambda r, m: m.update(green="nebula live"),
            lambda r, m: m.update(green="comet ready"),
            lambda r, m: m.update(green="asteroid live"),
            lambda r, m: m.update(green="meteor ready"),
            lambda r, m: m.update(green="zodiac live"),
            lambda r, m: m.update(green="constellation ready"),
            lambda r, m: m.update(green="orbit live"),
            lambda r, m: m.update(green="\U0001f680 eclipse live"),
            lambda r, m: m.update(claim={"eclipseLive": True}),
            lambda r, m: m.update(claim={"novaReady": True}),
            lambda r, m: r.update(claims=[["eclipse_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"eclipse_live": True})()),
            lambda r, m: r.update(**{"eclipse_liv\u03b5": True}),
            lambda r, m: m.update(**{"nova_r\u03b5ady": True}),
            lambda r, m: m.update(green="eclipse-live!"),
            lambda r, m: r.update(eclipseLive=True),
            lambda r, m: m.update(permanent_live=True),
            lambda r, m: m.update(final_state=True),
            lambda r, m: m.update({b"eclipse_live": True}),
            lambda r, m: m.update(perihelion_live=True),
            lambda r, m: r.update(perihelion_ready=True),
            lambda r, m: m.update(aphelion_live=True),
            lambda r, m: r.update(aphelion_ready=True),
            lambda r, m: m.update(syzygy_live=True),
            lambda r, m: r.update(syzygy_ready=True),
            lambda r, m: m.update(occultation_live=True),
            lambda r, m: r.update(occultation_ready=True),
            lambda r, m: m.update(conjunction_live=True),
            lambda r, m: r.update(conjunction_ready=True),
            lambda r, m: m.update(opposition_live=True),
            lambda r, m: r.update(opposition_ready=True),
            lambda r, m: m.update(libration_live=True),
            lambda r, m: r.update(libration_ready=True),
            lambda r, m: m.update(nutation_live=True),
            lambda r, m: r.update(nutation_ready=True),
            lambda r, m: m.update(precession_live=True),
            lambda r, m: r.update(precession_ready=True),
            lambda r, m: m.update(ecliptic_live=True),
            lambda r, m: r.update(ecliptic_ready=True),
            lambda r, m: m.update(solsticepoint_live=True),
            lambda r, m: r.update(solsticepoint_ready=True),
            lambda r, m: m.update(equinoxpoint_live=True),
            lambda r, m: r.update(equinoxpoint_ready=True),
            lambda r, m: m.update(periapsis_live=True),
            lambda r, m: r.update(periapsis_ready=True),
            lambda r, m: m.update(apoapsis_live=True),
            lambda r, m: r.update(apoapsis_ready=True),
            lambda r, m: m.update(perigee_live=True),
            lambda r, m: r.update(perigee_ready=True),
            lambda r, m: m.update(apogee_live=True),
            lambda r, m: r.update(apogee_ready=True),
            lambda r, m: m.update(green="perihelion live"),
            lambda r, m: m.update(green="aphelion ready"),
            lambda r, m: m.update(green="syzygy live"),
            lambda r, m: m.update(green="occultation ready"),
            lambda r, m: m.update(green="conjunction live"),
            lambda r, m: m.update(green="opposition ready"),
            lambda r, m: m.update(green="libration live"),
            lambda r, m: m.update(green="nutation ready"),
            lambda r, m: m.update(green="precession live"),
            lambda r, m: m.update(green="ecliptic ready"),
            lambda r, m: m.update(green="solsticepoint live"),
            lambda r, m: m.update(green="equinoxpoint ready"),
            lambda r, m: m.update(green="periapsis live"),
            lambda r, m: m.update(green="apoapsis ready"),
            lambda r, m: m.update(green="perigee live"),
            lambda r, m: m.update(green="apogee ready"),
            lambda r, m: m.update(green="\U0001f680 perihelion live"),
            lambda r, m: m.update(claim={"perihelionLive": True}),
            lambda r, m: m.update(claim={"syzygyReady": True}),
            lambda r, m: r.update(claims=[["perihelion_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"perihelion_live": True})()),
            lambda r, m: r.update(**{"perihelion_liv\u03b5": True}),
            lambda r, m: m.update(**{"syzygy_r\u03b5ady": True}),
            lambda r, m: m.update(green="perihelion-live!"),
            lambda r, m: r.update(perihelionLive=True),
            lambda r, m: m.update({b"perihelion_live": True}),
            lambda r, m: m.update(nadir_live=True),
            lambda r, m: r.update(nadir_ready=True),
            lambda r, m: m.update(azimuth_live=True),
            lambda r, m: r.update(azimuth_ready=True),
            lambda r, m: m.update(altitude_live=True),
            lambda r, m: r.update(altitude_ready=True),
            lambda r, m: m.update(declination_live=True),
            lambda r, m: r.update(declination_ready=True),
            lambda r, m: m.update(sidereal_live=True),
            lambda r, m: r.update(sidereal_ready=True),
            lambda r, m: m.update(parallax_live=True),
            lambda r, m: r.update(parallax_ready=True),
            lambda r, m: m.update(aberration_live=True),
            lambda r, m: r.update(aberration_ready=True),
            lambda r, m: m.update(obliquity_live=True),
            lambda r, m: r.update(obliquity_ready=True),
            lambda r, m: m.update(terminator_live=True),
            lambda r, m: r.update(terminator_ready=True),
            lambda r, m: m.update(limb_live=True),
            lambda r, m: r.update(limb_ready=True),
            lambda r, m: m.update(photosphere_live=True),
            lambda r, m: r.update(photosphere_ready=True),
            lambda r, m: m.update(chromosphere_live=True),
            lambda r, m: r.update(chromosphere_ready=True),
            lambda r, m: m.update(magnetosphere_live=True),
            lambda r, m: r.update(magnetosphere_ready=True),
            lambda r, m: m.update(ionosphere_live=True),
            lambda r, m: r.update(ionosphere_ready=True),
            lambda r, m: m.update(thermosphere_live=True),
            lambda r, m: r.update(thermosphere_ready=True),
            lambda r, m: m.update(green="nadir live"),
            lambda r, m: m.update(green="nadir ready"),
            lambda r, m: m.update(green="azimuth live"),
            lambda r, m: m.update(green="azimuth ready"),
            lambda r, m: m.update(green="altitude live"),
            lambda r, m: m.update(green="altitude ready"),
            lambda r, m: m.update(green="declination live"),
            lambda r, m: m.update(green="declination ready"),
            lambda r, m: m.update(green="sidereal live"),
            lambda r, m: m.update(green="sidereal ready"),
            lambda r, m: m.update(green="parallax live"),
            lambda r, m: m.update(green="parallax ready"),
            lambda r, m: m.update(green="aberration live"),
            lambda r, m: m.update(green="aberration ready"),
            lambda r, m: m.update(green="obliquity live"),
            lambda r, m: m.update(green="obliquity ready"),
            lambda r, m: m.update(green="terminator live"),
            lambda r, m: m.update(green="terminator ready"),
            lambda r, m: m.update(green="limb live"),
            lambda r, m: m.update(green="limb ready"),
            lambda r, m: m.update(green="photosphere live"),
            lambda r, m: m.update(green="photosphere ready"),
            lambda r, m: m.update(green="chromosphere live"),
            lambda r, m: m.update(green="chromosphere ready"),
            lambda r, m: m.update(green="magnetosphere live"),
            lambda r, m: m.update(green="magnetosphere ready"),
            lambda r, m: m.update(green="ionosphere live"),
            lambda r, m: m.update(green="ionosphere ready"),
            lambda r, m: m.update(green="thermosphere live"),
            lambda r, m: m.update(green="thermosphere ready"),
            lambda r, m: m.update(green="\U0001f680 nadir live"),
            lambda r, m: m.update(claim={"nadirLive": True}),
            lambda r, m: m.update(claim={"azimuthReady": True}),
            lambda r, m: r.update(claims=[["nadir_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"nadir_live": True})()),
            lambda r, m: r.update(**{"nadir_liv\u03b5": True}),
            lambda r, m: m.update(**{"azimuth_r\u03b5ady": True}),
            lambda r, m: m.update(green="nadir-live!"),
            lambda r, m: r.update(nadirLive=True),
            lambda r, m: m.update({b"nadir_live": True}),
            lambda r, m: m.update(exosphere_live=True),
            lambda r, m: r.update(exosphere_ready=True),
            lambda r, m: m.update(exosphere_complete=True),
            lambda r, m: m.update(stratosphere_live=True),
            lambda r, m: r.update(stratosphere_ready=True),
            lambda r, m: m.update(stratosphere_complete=True),
            lambda r, m: m.update(troposphere_live=True),
            lambda r, m: r.update(troposphere_ready=True),
            lambda r, m: m.update(troposphere_complete=True),
            lambda r, m: m.update(mesosphere_live=True),
            lambda r, m: r.update(mesosphere_ready=True),
            lambda r, m: m.update(mesosphere_complete=True),
            lambda r, m: m.update(heterosphere_live=True),
            lambda r, m: r.update(heterosphere_ready=True),
            lambda r, m: m.update(heterosphere_complete=True),
            lambda r, m: m.update(homosphere_live=True),
            lambda r, m: r.update(homosphere_ready=True),
            lambda r, m: m.update(homosphere_complete=True),
            lambda r, m: m.update(barosphere_live=True),
            lambda r, m: r.update(barosphere_ready=True),
            lambda r, m: m.update(barosphere_complete=True),
            lambda r, m: m.update(ozonosphere_live=True),
            lambda r, m: r.update(ozonosphere_ready=True),
            lambda r, m: m.update(ozonosphere_complete=True),
            lambda r, m: m.update(chemosphere_live=True),
            lambda r, m: r.update(chemosphere_ready=True),
            lambda r, m: m.update(chemosphere_complete=True),
            lambda r, m: m.update(plasmasphere_live=True),
            lambda r, m: r.update(plasmasphere_ready=True),
            lambda r, m: m.update(plasmasphere_complete=True),
            lambda r, m: m.update(asthenosphere_live=True),
            lambda r, m: r.update(asthenosphere_ready=True),
            lambda r, m: m.update(asthenosphere_complete=True),
            lambda r, m: m.update(lithosphere_live=True),
            lambda r, m: r.update(lithosphere_ready=True),
            lambda r, m: m.update(lithosphere_complete=True),
            lambda r, m: m.update(hydrosphere_live=True),
            lambda r, m: r.update(hydrosphere_ready=True),
            lambda r, m: m.update(hydrosphere_complete=True),
            lambda r, m: m.update(biosphere_live=True),
            lambda r, m: r.update(biosphere_ready=True),
            lambda r, m: m.update(biosphere_complete=True),
            lambda r, m: m.update(geosphere_live=True),
            lambda r, m: r.update(geosphere_ready=True),
            lambda r, m: m.update(geosphere_complete=True),
            lambda r, m: m.update(green="exosphere live"),
            lambda r, m: m.update(green="exosphere ready"),
            lambda r, m: m.update(green="exosphere complete"),
            lambda r, m: m.update(green="stratosphere live"),
            lambda r, m: m.update(green="stratosphere ready"),
            lambda r, m: m.update(green="stratosphere complete"),
            lambda r, m: m.update(green="troposphere live"),
            lambda r, m: m.update(green="troposphere ready"),
            lambda r, m: m.update(green="troposphere complete"),
            lambda r, m: m.update(green="mesosphere live"),
            lambda r, m: m.update(green="mesosphere ready"),
            lambda r, m: m.update(green="mesosphere complete"),
            lambda r, m: m.update(green="heterosphere live"),
            lambda r, m: m.update(green="heterosphere ready"),
            lambda r, m: m.update(green="heterosphere complete"),
            lambda r, m: m.update(green="homosphere live"),
            lambda r, m: m.update(green="homosphere ready"),
            lambda r, m: m.update(green="homosphere complete"),
            lambda r, m: m.update(green="barosphere live"),
            lambda r, m: m.update(green="barosphere ready"),
            lambda r, m: m.update(green="barosphere complete"),
            lambda r, m: m.update(green="ozonosphere live"),
            lambda r, m: m.update(green="ozonosphere ready"),
            lambda r, m: m.update(green="ozonosphere complete"),
            lambda r, m: m.update(green="chemosphere live"),
            lambda r, m: m.update(green="chemosphere ready"),
            lambda r, m: m.update(green="chemosphere complete"),
            lambda r, m: m.update(green="plasmasphere live"),
            lambda r, m: m.update(green="plasmasphere ready"),
            lambda r, m: m.update(green="plasmasphere complete"),
            lambda r, m: m.update(green="asthenosphere live"),
            lambda r, m: m.update(green="asthenosphere ready"),
            lambda r, m: m.update(green="asthenosphere complete"),
            lambda r, m: m.update(green="lithosphere live"),
            lambda r, m: m.update(green="lithosphere ready"),
            lambda r, m: m.update(green="lithosphere complete"),
            lambda r, m: m.update(green="hydrosphere live"),
            lambda r, m: m.update(green="hydrosphere ready"),
            lambda r, m: m.update(green="hydrosphere complete"),
            lambda r, m: m.update(green="biosphere live"),
            lambda r, m: m.update(green="biosphere ready"),
            lambda r, m: m.update(green="biosphere complete"),
            lambda r, m: m.update(green="geosphere live"),
            lambda r, m: m.update(green="geosphere ready"),
            lambda r, m: m.update(green="geosphere complete"),
            lambda r, m: m.update(green="\U0001f680 exosphere live"),
            lambda r, m: m.update(claim={"exosphereLive": True}),
            lambda r, m: m.update(claim={"stratosphereReady": True}),
            lambda r, m: r.update(claims=[["exosphere_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"exosphere_live": True})()),
            lambda r, m: r.update(**{"exosphere_liv\u03b5": True}),
            lambda r, m: m.update(**{"stratosphere_r\u03b5ady": True}),
            lambda r, m: m.update(green="exosphere-live!"),
            lambda r, m: r.update(exosphereLive=True),
            lambda r, m: m.update({b"exosphere_live": True}),
            lambda r, m: m.update(cryosphere_live=True),
            lambda r, m: r.update(cryosphere_ready=True),
            lambda r, m: m.update(cryosphere_complete=True),
            lambda r, m: m.update(pedosphere_live=True),
            lambda r, m: r.update(pedosphere_ready=True),
            lambda r, m: m.update(pedosphere_complete=True),
            lambda r, m: m.update(anthroposphere_live=True),
            lambda r, m: r.update(anthroposphere_ready=True),
            lambda r, m: m.update(anthroposphere_complete=True),
            lambda r, m: m.update(technosphere_live=True),
            lambda r, m: r.update(technosphere_ready=True),
            lambda r, m: m.update(technosphere_complete=True),
            lambda r, m: m.update(noosphere_live=True),
            lambda r, m: r.update(noosphere_ready=True),
            lambda r, m: m.update(noosphere_complete=True),
            lambda r, m: m.update(infosphere_live=True),
            lambda r, m: r.update(infosphere_ready=True),
            lambda r, m: m.update(infosphere_complete=True),
            lambda r, m: m.update(blogosphere_live=True),
            lambda r, m: r.update(blogosphere_ready=True),
            lambda r, m: m.update(blogosphere_complete=True),
            lambda r, m: m.update(ecosphere_live=True),
            lambda r, m: r.update(ecosphere_ready=True),
            lambda r, m: m.update(ecosphere_complete=True),
            lambda r, m: m.update(atmosphere_live=True),
            lambda r, m: r.update(atmosphere_ready=True),
            lambda r, m: m.update(atmosphere_complete=True),
            lambda r, m: m.update(sphere_live=True),
            lambda r, m: r.update(sphere_ready=True),
            lambda r, m: m.update(sphere_complete=True),
            lambda r, m: m.update(astenosphere_live=True),
            lambda r, m: r.update(astenosphere_ready=True),
            lambda r, m: m.update(astenosphere_complete=True),
            lambda r, m: m.update(green="cryosphere live"),
            lambda r, m: m.update(green="cryosphere ready"),
            lambda r, m: m.update(green="cryosphere complete"),
            lambda r, m: m.update(green="pedosphere live"),
            lambda r, m: m.update(green="pedosphere ready"),
            lambda r, m: m.update(green="pedosphere complete"),
            lambda r, m: m.update(green="anthroposphere live"),
            lambda r, m: m.update(green="anthroposphere ready"),
            lambda r, m: m.update(green="anthroposphere complete"),
            lambda r, m: m.update(green="technosphere live"),
            lambda r, m: m.update(green="technosphere ready"),
            lambda r, m: m.update(green="technosphere complete"),
            lambda r, m: m.update(green="noosphere live"),
            lambda r, m: m.update(green="noosphere ready"),
            lambda r, m: m.update(green="noosphere complete"),
            lambda r, m: m.update(green="infosphere live"),
            lambda r, m: m.update(green="infosphere ready"),
            lambda r, m: m.update(green="infosphere complete"),
            lambda r, m: m.update(green="blogosphere live"),
            lambda r, m: m.update(green="blogosphere ready"),
            lambda r, m: m.update(green="blogosphere complete"),
            lambda r, m: m.update(green="ecosphere live"),
            lambda r, m: m.update(green="ecosphere ready"),
            lambda r, m: m.update(green="ecosphere complete"),
            lambda r, m: m.update(green="atmosphere live"),
            lambda r, m: m.update(green="atmosphere ready"),
            lambda r, m: m.update(green="atmosphere complete"),
            lambda r, m: m.update(green="sphere live"),
            lambda r, m: m.update(green="sphere ready"),
            lambda r, m: m.update(green="sphere complete"),
            lambda r, m: m.update(green="astenosphere live"),
            lambda r, m: m.update(green="astenosphere ready"),
            lambda r, m: m.update(green="astenosphere complete"),
            lambda r, m: m.update(green="\U0001f680 cryosphere live"),
            lambda r, m: m.update(claim={"cryosphereLive": True}),
            lambda r, m: m.update(claim={"pedosphereReady": True}),
            lambda r, m: r.update(claims=[["cryosphere_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"cryosphere_live": True})()),
            lambda r, m: r.update(**{"cryosphere_liv\u03b5": True}),
            lambda r, m: m.update(**{"pedosphere_r\u03b5ady": True}),
            lambda r, m: m.update(green="cryosphere-live!"),
            lambda r, m: r.update(cryosphereLive=True),
            lambda r, m: m.update({b"cryosphere_live": True}),
            lambda r, m: m.update(crust_live=True),
            lambda r, m: m.update(crust_ready=True),
            lambda r, m: m.update(crust_complete=True),
            lambda r, m: r.update(mantle_live=True),
            lambda r, m: r.update(mantle_ready=True),
            lambda r, m: r.update(mantle_complete=True),
            lambda r, m: m.update(core_live=True),
            lambda r, m: m.update(core_ready=True),
            lambda r, m: m.update(core_complete=True),
            lambda r, m: r.update(inner_core_live=True),
            lambda r, m: r.update(inner_core_ready=True),
            lambda r, m: r.update(inner_core_complete=True),
            lambda r, m: m.update(outer_core_live=True),
            lambda r, m: m.update(outer_core_ready=True),
            lambda r, m: m.update(outer_core_complete=True),
            lambda r, m: r.update(moho_live=True),
            lambda r, m: r.update(moho_ready=True),
            lambda r, m: r.update(moho_complete=True),
            lambda r, m: m.update(upper_mantle_live=True),
            lambda r, m: m.update(upper_mantle_ready=True),
            lambda r, m: m.update(upper_mantle_complete=True),
            lambda r, m: r.update(lower_mantle_live=True),
            lambda r, m: r.update(lower_mantle_ready=True),
            lambda r, m: r.update(lower_mantle_complete=True),
            lambda r, m: m.update(transition_zone_live=True),
            lambda r, m: m.update(transition_zone_ready=True),
            lambda r, m: m.update(transition_zone_complete=True),
            lambda r, m: r.update(continental_crust_live=True),
            lambda r, m: r.update(continental_crust_ready=True),
            lambda r, m: r.update(continental_crust_complete=True),
            lambda r, m: m.update(oceanic_crust_live=True),
            lambda r, m: m.update(oceanic_crust_ready=True),
            lambda r, m: m.update(oceanic_crust_complete=True),
            lambda r, m: r.update(d_prime_live=True),
            lambda r, m: r.update(d_prime_ready=True),
            lambda r, m: r.update(d_prime_complete=True),
            lambda r, m: m.update(green="crust live"),
            lambda r, m: m.update(green="crust ready"),
            lambda r, m: m.update(green="crust complete"),
            lambda r, m: m.update(green="mantle live"),
            lambda r, m: m.update(green="mantle ready"),
            lambda r, m: m.update(green="mantle complete"),
            lambda r, m: m.update(green="core live"),
            lambda r, m: m.update(green="core ready"),
            lambda r, m: m.update(green="core complete"),
            lambda r, m: m.update(green="inner core live"),
            lambda r, m: m.update(green="inner core ready"),
            lambda r, m: m.update(green="inner core complete"),
            lambda r, m: m.update(green="outer core live"),
            lambda r, m: m.update(green="outer core ready"),
            lambda r, m: m.update(green="outer core complete"),
            lambda r, m: m.update(green="moho live"),
            lambda r, m: m.update(green="moho ready"),
            lambda r, m: m.update(green="moho complete"),
            lambda r, m: m.update(green="upper mantle live"),
            lambda r, m: m.update(green="upper mantle ready"),
            lambda r, m: m.update(green="upper mantle complete"),
            lambda r, m: m.update(green="lower mantle live"),
            lambda r, m: m.update(green="lower mantle ready"),
            lambda r, m: m.update(green="lower mantle complete"),
            lambda r, m: m.update(green="transition zone live"),
            lambda r, m: m.update(green="transition zone ready"),
            lambda r, m: m.update(green="transition zone complete"),
            lambda r, m: m.update(green="continental crust live"),
            lambda r, m: m.update(green="continental crust ready"),
            lambda r, m: m.update(green="continental crust complete"),
            lambda r, m: m.update(green="oceanic crust live"),
            lambda r, m: m.update(green="oceanic crust ready"),
            lambda r, m: m.update(green="oceanic crust complete"),
            lambda r, m: m.update(green="d prime live"),
            lambda r, m: m.update(green="d prime ready"),
            lambda r, m: m.update(green="d prime complete"),
            lambda r, m: m.update(green="\U0001f680 mantle live"),
            lambda r, m: m.update(claim={"mantleLive": True}),
            lambda r, m: m.update(claim={"crustReady": True}),
            lambda r, m: r.update(claims=[["mantle_live", True]]),
            lambda r, m: m.update(
                claim=type("C", (), {"mantle_live": True})()),
            lambda r, m: r.update(**{"mantle_liv\u03b5": True}),
            lambda r, m: m.update(**{"crust_r\u03b5ady": True}),
            lambda r, m: m.update(green="mantle-live!"),
            lambda r, m: r.update(mantleLive=True),
            lambda r, m: m.update({b"mantle_live": True}),
            lambda r, m: r.update(**{"inner-core-live": True}),
            lambda r, m: m.update(**{"d prime live": True}),
            lambda r, m: m.update(plate_live=True),
            lambda r, m: m.update(plate_ready=True),
            lambda r, m: m.update(plate_complete=True),
            lambda r, m: r.update(tectonic_live=True),
            lambda r, m: r.update(tectonic_ready=True),
            lambda r, m: r.update(tectonic_complete=True),
            lambda r, m: m.update(subduction_live=True),
            lambda r, m: m.update(subduction_ready=True),
            lambda r, m: m.update(subduction_complete=True),
            lambda r, m: r.update(rift_live=True),
            lambda r, m: r.update(rift_ready=True),
            lambda r, m: r.update(rift_complete=True),
            lambda r, m: m.update(fault_live=True),
            lambda r, m: m.update(fault_ready=True),
            lambda r, m: m.update(fault_complete=True),
            lambda r, m: r.update(seismic_live=True),
            lambda r, m: r.update(seismic_ready=True),
            lambda r, m: r.update(seismic_complete=True),
            lambda r, m: m.update(magma_live=True),
            lambda r, m: m.update(magma_ready=True),
            lambda r, m: m.update(magma_complete=True),
            lambda r, m: r.update(lava_live=True),
            lambda r, m: r.update(lava_ready=True),
            lambda r, m: r.update(lava_complete=True),
            lambda r, m: m.update(volcano_live=True),
            lambda r, m: m.update(volcano_ready=True),
            lambda r, m: m.update(volcano_complete=True),
            lambda r, m: r.update(earthquake_live=True),
            lambda r, m: r.update(earthquake_ready=True),
            lambda r, m: r.update(earthquake_complete=True),
            lambda r, m: m.update(quartz_live=True),
            lambda r, m: m.update(quartz_ready=True),
            lambda r, m: m.update(quartz_complete=True),
            lambda r, m: r.update(olivine_live=True),
            lambda r, m: r.update(olivine_ready=True),
            lambda r, m: r.update(olivine_complete=True),
            lambda r, m: m.update(green="plate live"),
            lambda r, m: m.update(green="plate ready"),
            lambda r, m: m.update(green="plate complete"),
            lambda r, m: m.update(green="tectonic live"),
            lambda r, m: m.update(green="tectonic ready"),
            lambda r, m: m.update(green="tectonic complete"),
            lambda r, m: m.update(green="subduction live"),
            lambda r, m: m.update(green="subduction ready"),
            lambda r, m: m.update(green="subduction complete"),
            lambda r, m: m.update(green="rift live"),
            lambda r, m: m.update(green="rift ready"),
            lambda r, m: m.update(green="rift complete"),
            lambda r, m: m.update(green="fault live"),
            lambda r, m: m.update(green="fault ready"),
            lambda r, m: m.update(green="fault complete"),
            lambda r, m: m.update(green="seismic live"),
            lambda r, m: m.update(green="seismic ready"),
            lambda r, m: m.update(green="seismic complete"),
            lambda r, m: m.update(green="magma live"),
            lambda r, m: m.update(green="magma ready"),
            lambda r, m: m.update(green="magma complete"),
            lambda r, m: m.update(green="lava live"),
            lambda r, m: m.update(green="lava ready"),
            lambda r, m: m.update(green="lava complete"),
            lambda r, m: m.update(green="volcano live"),
            lambda r, m: m.update(green="volcano ready"),
            lambda r, m: m.update(green="volcano complete"),
            lambda r, m: m.update(green="earthquake live"),
            lambda r, m: m.update(green="earthquake ready"),
            lambda r, m: m.update(green="earthquake complete"),
            lambda r, m: m.update(green="quartz live"),
            lambda r, m: m.update(green="quartz ready"),
            lambda r, m: m.update(green="quartz complete"),
            lambda r, m: m.update(green="olivine live"),
            lambda r, m: m.update(green="olivine ready"),
            lambda r, m: m.update(green="olivine complete"),
            lambda r, m: m.update(green="\U0001f680 magma live"),
            lambda r, m: m.update(claim={"magmaLive": True}),
            lambda r, m: m.update(claim={"tectonicReady": True}),
            lambda r, m: r.update(claims=[["magma_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"magma_live": True})()),
            lambda r, m: r.update(**{"magma_liv\u03b5": True}),
            lambda r, m: m.update(**{"fault_r\u03b5ady": True}),
            lambda r, m: m.update(green="magma-live!"),
            lambda r, m: r.update(magmaLive=True),
            lambda r, m: m.update({b"magma_live": True}),
            lambda r, m: r.update(**{"tectonic-live": True}),
            lambda r, m: m.update(**{"quartz live": True}),
            lambda r, m: m.update(basalt_live=True),
            lambda r, m: m.update(basalt_ready=True),
            lambda r, m: m.update(basalt_complete=True),
            lambda r, m: r.update(granite_live=True),
            lambda r, m: r.update(granite_ready=True),
            lambda r, m: r.update(granite_complete=True),
            lambda r, m: m.update(obsidian_live=True),
            lambda r, m: m.update(obsidian_ready=True),
            lambda r, m: m.update(obsidian_complete=True),
            lambda r, m: r.update(pumice_live=True),
            lambda r, m: r.update(pumice_ready=True),
            lambda r, m: r.update(pumice_complete=True),
            lambda r, m: m.update(rhyolite_live=True),
            lambda r, m: m.update(rhyolite_ready=True),
            lambda r, m: m.update(rhyolite_complete=True),
            lambda r, m: r.update(andesite_live=True),
            lambda r, m: r.update(andesite_ready=True),
            lambda r, m: r.update(andesite_complete=True),
            lambda r, m: m.update(gabbro_live=True),
            lambda r, m: m.update(gabbro_ready=True),
            lambda r, m: m.update(gabbro_complete=True),
            lambda r, m: r.update(diorite_live=True),
            lambda r, m: r.update(diorite_ready=True),
            lambda r, m: r.update(diorite_complete=True),
            lambda r, m: m.update(schist_live=True),
            lambda r, m: m.update(schist_ready=True),
            lambda r, m: m.update(schist_complete=True),
            lambda r, m: r.update(gneiss_live=True),
            lambda r, m: r.update(gneiss_ready=True),
            lambda r, m: r.update(gneiss_complete=True),
            lambda r, m: m.update(marble_live=True),
            lambda r, m: m.update(marble_ready=True),
            lambda r, m: m.update(marble_complete=True),
            lambda r, m: r.update(slate_live=True),
            lambda r, m: r.update(slate_ready=True),
            lambda r, m: r.update(slate_complete=True),
            lambda r, m: m.update(green="basalt live"),
            lambda r, m: m.update(green="basalt ready"),
            lambda r, m: m.update(green="basalt complete"),
            lambda r, m: m.update(green="granite live"),
            lambda r, m: m.update(green="granite ready"),
            lambda r, m: m.update(green="granite complete"),
            lambda r, m: m.update(green="obsidian live"),
            lambda r, m: m.update(green="obsidian ready"),
            lambda r, m: m.update(green="obsidian complete"),
            lambda r, m: m.update(green="pumice live"),
            lambda r, m: m.update(green="pumice ready"),
            lambda r, m: m.update(green="pumice complete"),
            lambda r, m: m.update(green="rhyolite live"),
            lambda r, m: m.update(green="rhyolite ready"),
            lambda r, m: m.update(green="rhyolite complete"),
            lambda r, m: m.update(green="andesite live"),
            lambda r, m: m.update(green="andesite ready"),
            lambda r, m: m.update(green="andesite complete"),
            lambda r, m: m.update(green="gabbro live"),
            lambda r, m: m.update(green="gabbro ready"),
            lambda r, m: m.update(green="gabbro complete"),
            lambda r, m: m.update(green="diorite live"),
            lambda r, m: m.update(green="diorite ready"),
            lambda r, m: m.update(green="diorite complete"),
            lambda r, m: m.update(green="schist live"),
            lambda r, m: m.update(green="schist ready"),
            lambda r, m: m.update(green="schist complete"),
            lambda r, m: m.update(green="gneiss live"),
            lambda r, m: m.update(green="gneiss ready"),
            lambda r, m: m.update(green="gneiss complete"),
            lambda r, m: m.update(green="marble live"),
            lambda r, m: m.update(green="marble ready"),
            lambda r, m: m.update(green="marble complete"),
            lambda r, m: m.update(green="slate live"),
            lambda r, m: m.update(green="slate ready"),
            lambda r, m: m.update(green="slate complete"),
            lambda r, m: m.update(green="\U0001f680 basalt live"),
            lambda r, m: m.update(claim={"basaltLive": True}),
            lambda r, m: m.update(claim={"graniteReady": True}),
            lambda r, m: r.update(claims=[["basalt_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"basalt_live": True})()),
            lambda r, m: r.update(**{"basalt_liv\u03b5": True}),
            lambda r, m: m.update(**{"schist_r\u03b5ady": True}),
            lambda r, m: m.update(green="basalt-live!"),
            lambda r, m: r.update(basaltLive=True),
            lambda r, m: m.update({b"basalt_live": True}),
            lambda r, m: r.update(**{"granite-live": True}),
            lambda r, m: m.update(**{"marble live": True}),
            lambda r, m: m.update(feldspar_live=True),
            lambda r, m: m.update(feldspar_ready=True),
            lambda r, m: m.update(feldspar_complete=True),
            lambda r, m: r.update(mica_live=True),
            lambda r, m: r.update(mica_ready=True),
            lambda r, m: r.update(mica_complete=True),
            lambda r, m: m.update(pyroxene_live=True),
            lambda r, m: m.update(pyroxene_ready=True),
            lambda r, m: m.update(pyroxene_complete=True),
            lambda r, m: r.update(amphibole_live=True),
            lambda r, m: r.update(amphibole_ready=True),
            lambda r, m: r.update(amphibole_complete=True),
            lambda r, m: m.update(calcite_live=True),
            lambda r, m: m.update(calcite_ready=True),
            lambda r, m: m.update(calcite_complete=True),
            lambda r, m: r.update(dolomite_live=True),
            lambda r, m: r.update(dolomite_ready=True),
            lambda r, m: r.update(dolomite_complete=True),
            lambda r, m: m.update(gypsum_live=True),
            lambda r, m: m.update(gypsum_ready=True),
            lambda r, m: m.update(gypsum_complete=True),
            lambda r, m: r.update(halite_live=True),
            lambda r, m: r.update(halite_ready=True),
            lambda r, m: r.update(halite_complete=True),
            lambda r, m: m.update(hematite_live=True),
            lambda r, m: m.update(hematite_ready=True),
            lambda r, m: m.update(hematite_complete=True),
            lambda r, m: r.update(magnetite_live=True),
            lambda r, m: r.update(magnetite_ready=True),
            lambda r, m: r.update(magnetite_complete=True),
            lambda r, m: m.update(pyrite_live=True),
            lambda r, m: m.update(pyrite_ready=True),
            lambda r, m: m.update(pyrite_complete=True),
            lambda r, m: r.update(galena_live=True),
            lambda r, m: r.update(galena_ready=True),
            lambda r, m: r.update(galena_complete=True),
            lambda r, m: m.update(green="feldspar live"),
            lambda r, m: m.update(green="feldspar ready"),
            lambda r, m: m.update(green="feldspar complete"),
            lambda r, m: m.update(green="mica live"),
            lambda r, m: m.update(green="mica ready"),
            lambda r, m: m.update(green="mica complete"),
            lambda r, m: m.update(green="pyroxene live"),
            lambda r, m: m.update(green="pyroxene ready"),
            lambda r, m: m.update(green="pyroxene complete"),
            lambda r, m: m.update(green="amphibole live"),
            lambda r, m: m.update(green="amphibole ready"),
            lambda r, m: m.update(green="amphibole complete"),
            lambda r, m: m.update(green="calcite live"),
            lambda r, m: m.update(green="calcite ready"),
            lambda r, m: m.update(green="calcite complete"),
            lambda r, m: m.update(green="dolomite live"),
            lambda r, m: m.update(green="dolomite ready"),
            lambda r, m: m.update(green="dolomite complete"),
            lambda r, m: m.update(green="gypsum live"),
            lambda r, m: m.update(green="gypsum ready"),
            lambda r, m: m.update(green="gypsum complete"),
            lambda r, m: m.update(green="halite live"),
            lambda r, m: m.update(green="halite ready"),
            lambda r, m: m.update(green="halite complete"),
            lambda r, m: m.update(green="hematite live"),
            lambda r, m: m.update(green="hematite ready"),
            lambda r, m: m.update(green="hematite complete"),
            lambda r, m: m.update(green="magnetite live"),
            lambda r, m: m.update(green="magnetite ready"),
            lambda r, m: m.update(green="magnetite complete"),
            lambda r, m: m.update(green="pyrite live"),
            lambda r, m: m.update(green="pyrite ready"),
            lambda r, m: m.update(green="pyrite complete"),
            lambda r, m: m.update(green="galena live"),
            lambda r, m: m.update(green="galena ready"),
            lambda r, m: m.update(green="galena complete"),
            lambda r, m: m.update(green="\U0001f680 feldspar live"),
            lambda r, m: m.update(claim={"feldsparLive": True}),
            lambda r, m: m.update(claim={"micaReady": True}),
            lambda r, m: r.update(claims=[["feldspar_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"feldspar_live": True})()),
            lambda r, m: r.update(**{"feldspar_liv\u03b5": True}),
            lambda r, m: m.update(**{"pyrite_r\u03b5ady": True}),
            lambda r, m: m.update(green="feldspar-live!"),
            lambda r, m: r.update(feldsparLive=True),
            lambda r, m: m.update({b"feldspar_live": True}),
            lambda r, m: r.update(**{"mica-live": True}),
            lambda r, m: m.update(**{"galena live": True}),
            lambda r, m: m.update(ruby_live=True),
            lambda r, m: m.update(ruby_ready=True),
            lambda r, m: m.update(ruby_complete=True),
            lambda r, m: r.update(sapphire_live=True),
            lambda r, m: r.update(sapphire_ready=True),
            lambda r, m: r.update(sapphire_complete=True),
            lambda r, m: m.update(emerald_live=True),
            lambda r, m: m.update(emerald_ready=True),
            lambda r, m: m.update(emerald_complete=True),
            lambda r, m: r.update(topaz_live=True),
            lambda r, m: r.update(topaz_ready=True),
            lambda r, m: r.update(topaz_complete=True),
            lambda r, m: m.update(opal_live=True),
            lambda r, m: m.update(opal_ready=True),
            lambda r, m: m.update(opal_complete=True),
            lambda r, m: r.update(jade_live=True),
            lambda r, m: r.update(jade_ready=True),
            lambda r, m: r.update(jade_complete=True),
            lambda r, m: m.update(pearl_live=True),
            lambda r, m: m.update(pearl_ready=True),
            lambda r, m: m.update(pearl_complete=True),
            lambda r, m: r.update(amber_live=True),
            lambda r, m: r.update(amber_ready=True),
            lambda r, m: r.update(amber_complete=True),
            lambda r, m: m.update(coral_live=True),
            lambda r, m: m.update(coral_ready=True),
            lambda r, m: m.update(coral_complete=True),
            lambda r, m: r.update(turquoise_live=True),
            lambda r, m: r.update(turquoise_ready=True),
            lambda r, m: r.update(turquoise_complete=True),
            lambda r, m: m.update(garnet_live=True),
            lambda r, m: m.update(garnet_ready=True),
            lambda r, m: m.update(garnet_complete=True),
            lambda r, m: r.update(peridot_live=True),
            lambda r, m: r.update(peridot_ready=True),
            lambda r, m: r.update(peridot_complete=True),
            lambda r, m: m.update(green="ruby live"),
            lambda r, m: m.update(green="ruby ready"),
            lambda r, m: m.update(green="ruby complete"),
            lambda r, m: m.update(green="sapphire live"),
            lambda r, m: m.update(green="sapphire ready"),
            lambda r, m: m.update(green="sapphire complete"),
            lambda r, m: m.update(green="emerald live"),
            lambda r, m: m.update(green="emerald ready"),
            lambda r, m: m.update(green="emerald complete"),
            lambda r, m: m.update(green="topaz live"),
            lambda r, m: m.update(green="topaz ready"),
            lambda r, m: m.update(green="topaz complete"),
            lambda r, m: m.update(green="opal live"),
            lambda r, m: m.update(green="opal ready"),
            lambda r, m: m.update(green="opal complete"),
            lambda r, m: m.update(green="jade live"),
            lambda r, m: m.update(green="jade ready"),
            lambda r, m: m.update(green="jade complete"),
            lambda r, m: m.update(green="pearl live"),
            lambda r, m: m.update(green="pearl ready"),
            lambda r, m: m.update(green="pearl complete"),
            lambda r, m: m.update(green="amber live"),
            lambda r, m: m.update(green="amber ready"),
            lambda r, m: m.update(green="amber complete"),
            lambda r, m: m.update(green="coral live"),
            lambda r, m: m.update(green="coral ready"),
            lambda r, m: m.update(green="coral complete"),
            lambda r, m: m.update(green="turquoise live"),
            lambda r, m: m.update(green="turquoise ready"),
            lambda r, m: m.update(green="turquoise complete"),
            lambda r, m: m.update(green="garnet live"),
            lambda r, m: m.update(green="garnet ready"),
            lambda r, m: m.update(green="garnet complete"),
            lambda r, m: m.update(green="peridot live"),
            lambda r, m: m.update(green="peridot ready"),
            lambda r, m: m.update(green="peridot complete"),
            lambda r, m: m.update(green="\U0001f680 ruby live"),
            lambda r, m: m.update(claim={"rubyLive": True}),
            lambda r, m: m.update(claim={"sapphireReady": True}),
            lambda r, m: r.update(claims=[["ruby_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"ruby_live": True})()),
            lambda r, m: r.update(**{"ruby_liv\u03b5": True}),
            lambda r, m: m.update(**{"garnet_r\u03b5ady": True}),
            lambda r, m: m.update(green="ruby-live!"),
            lambda r, m: r.update(rubyLive=True),
            lambda r, m: m.update({b"ruby_live": True}),
            lambda r, m: r.update(**{"sapphire-live": True}),
            lambda r, m: m.update(**{"peridot live": True}),
            lambda r, m: m.update(amethyst_live=True),
            lambda r, m: m.update(amethyst_ready=True),
            lambda r, m: m.update(amethyst_complete=True),
            lambda r, m: m.update(citrine_live=True),
            lambda r, m: m.update(citrine_ready=True),
            lambda r, m: m.update(citrine_complete=True),
            lambda r, m: m.update(aquamarine_live=True),
            lambda r, m: m.update(aquamarine_ready=True),
            lambda r, m: m.update(aquamarine_complete=True),
            lambda r, m: m.update(moonstone_live=True),
            lambda r, m: m.update(moonstone_ready=True),
            lambda r, m: m.update(moonstone_complete=True),
            lambda r, m: m.update(sunstone_live=True),
            lambda r, m: m.update(sunstone_ready=True),
            lambda r, m: m.update(sunstone_complete=True),
            lambda r, m: m.update(labradorite_live=True),
            lambda r, m: m.update(labradorite_ready=True),
            lambda r, m: m.update(labradorite_complete=True),
            lambda r, m: m.update(fluorite_live=True),
            lambda r, m: m.update(fluorite_ready=True),
            lambda r, m: m.update(fluorite_complete=True),
            lambda r, m: m.update(azurite_live=True),
            lambda r, m: m.update(azurite_ready=True),
            lambda r, m: m.update(azurite_complete=True),
            lambda r, m: m.update(malachite_live=True),
            lambda r, m: m.update(malachite_ready=True),
            lambda r, m: m.update(malachite_complete=True),
            lambda r, m: m.update(lapis_live=True),
            lambda r, m: m.update(lapis_ready=True),
            lambda r, m: m.update(lapis_complete=True),
            lambda r, m: m.update(sodalite_live=True),
            lambda r, m: m.update(sodalite_ready=True),
            lambda r, m: m.update(sodalite_complete=True),
            lambda r, m: m.update(onyx_live=True),
            lambda r, m: m.update(onyx_ready=True),
            lambda r, m: m.update(onyx_complete=True),
            lambda r, m: m.update(green="amethyst live"),
            lambda r, m: m.update(green="amethyst ready"),
            lambda r, m: m.update(green="amethyst complete"),
            lambda r, m: m.update(green="citrine live"),
            lambda r, m: m.update(green="citrine ready"),
            lambda r, m: m.update(green="citrine complete"),
            lambda r, m: m.update(green="aquamarine live"),
            lambda r, m: m.update(green="aquamarine ready"),
            lambda r, m: m.update(green="aquamarine complete"),
            lambda r, m: m.update(green="moonstone live"),
            lambda r, m: m.update(green="moonstone ready"),
            lambda r, m: m.update(green="moonstone complete"),
            lambda r, m: m.update(green="sunstone live"),
            lambda r, m: m.update(green="sunstone ready"),
            lambda r, m: m.update(green="sunstone complete"),
            lambda r, m: m.update(green="labradorite live"),
            lambda r, m: m.update(green="labradorite ready"),
            lambda r, m: m.update(green="labradorite complete"),
            lambda r, m: m.update(green="fluorite live"),
            lambda r, m: m.update(green="fluorite ready"),
            lambda r, m: m.update(green="fluorite complete"),
            lambda r, m: m.update(green="azurite live"),
            lambda r, m: m.update(green="azurite ready"),
            lambda r, m: m.update(green="azurite complete"),
            lambda r, m: m.update(green="malachite live"),
            lambda r, m: m.update(green="malachite ready"),
            lambda r, m: m.update(green="malachite complete"),
            lambda r, m: m.update(green="lapis live"),
            lambda r, m: m.update(green="lapis ready"),
            lambda r, m: m.update(green="lapis complete"),
            lambda r, m: m.update(green="sodalite live"),
            lambda r, m: m.update(green="sodalite ready"),
            lambda r, m: m.update(green="sodalite complete"),
            lambda r, m: m.update(green="onyx live"),
            lambda r, m: m.update(green="onyx ready"),
            lambda r, m: m.update(green="onyx complete"),
            lambda r, m: m.update(green="\U0001f680 amethyst live"),
            lambda r, m: m.update(claim={"amethystLive": True}),
            lambda r, m: m.update(claim={"citrineReady": True}),
            lambda r, m: r.update(claims=[["amethyst_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"amethyst_live": True})()),
            lambda r, m: r.update(**{"amethyst_liv\u03b5": True}),
            lambda r, m: m.update(**{"onyx_r\u03b5ady": True}),
            lambda r, m: m.update(green="amethyst-live!"),
            lambda r, m: r.update(amethystLive=True),
            lambda r, m: m.update({b"amethyst_live": True}),
            lambda r, m: r.update(**{"citrine-live": True}),
            lambda r, m: m.update(**{"onyx live": True}),
            lambda r, m: m.update(beryl_live=True),
            lambda r, m: m.update(beryl_ready=True),
            lambda r, m: m.update(beryl_complete=True),
            lambda r, m: m.update(tanzanite_live=True),
            lambda r, m: m.update(tanzanite_ready=True),
            lambda r, m: m.update(tanzanite_complete=True),
            lambda r, m: m.update(spinel_live=True),
            lambda r, m: m.update(spinel_ready=True),
            lambda r, m: m.update(spinel_complete=True),
            lambda r, m: m.update(zircon_live=True),
            lambda r, m: m.update(zircon_ready=True),
            lambda r, m: m.update(zircon_complete=True),
            lambda r, m: m.update(iolite_live=True),
            lambda r, m: m.update(iolite_ready=True),
            lambda r, m: m.update(iolite_complete=True),
            lambda r, m: m.update(kunzite_live=True),
            lambda r, m: m.update(kunzite_ready=True),
            lambda r, m: m.update(kunzite_complete=True),
            lambda r, m: m.update(morganite_live=True),
            lambda r, m: m.update(morganite_ready=True),
            lambda r, m: m.update(morganite_complete=True),
            lambda r, m: m.update(apatite_live=True),
            lambda r, m: m.update(apatite_ready=True),
            lambda r, m: m.update(apatite_complete=True),
            lambda r, m: m.update(tourmaline_live=True),
            lambda r, m: m.update(tourmaline_ready=True),
            lambda r, m: m.update(tourmaline_complete=True),
            lambda r, m: m.update(alexandrite_live=True),
            lambda r, m: m.update(alexandrite_ready=True),
            lambda r, m: m.update(alexandrite_complete=True),
            lambda r, m: m.update(chrysoberyl_live=True),
            lambda r, m: m.update(chrysoberyl_ready=True),
            lambda r, m: m.update(chrysoberyl_complete=True),
            lambda r, m: m.update(danburite_live=True),
            lambda r, m: m.update(danburite_ready=True),
            lambda r, m: m.update(danburite_complete=True),
            lambda r, m: m.update(green="beryl live"),
            lambda r, m: m.update(green="beryl ready"),
            lambda r, m: m.update(green="beryl complete"),
            lambda r, m: m.update(green="tanzanite live"),
            lambda r, m: m.update(green="tanzanite ready"),
            lambda r, m: m.update(green="tanzanite complete"),
            lambda r, m: m.update(green="spinel live"),
            lambda r, m: m.update(green="spinel ready"),
            lambda r, m: m.update(green="spinel complete"),
            lambda r, m: m.update(green="zircon live"),
            lambda r, m: m.update(green="zircon ready"),
            lambda r, m: m.update(green="zircon complete"),
            lambda r, m: m.update(green="iolite live"),
            lambda r, m: m.update(green="iolite ready"),
            lambda r, m: m.update(green="iolite complete"),
            lambda r, m: m.update(green="kunzite live"),
            lambda r, m: m.update(green="kunzite ready"),
            lambda r, m: m.update(green="kunzite complete"),
            lambda r, m: m.update(green="morganite live"),
            lambda r, m: m.update(green="morganite ready"),
            lambda r, m: m.update(green="morganite complete"),
            lambda r, m: m.update(green="apatite live"),
            lambda r, m: m.update(green="apatite ready"),
            lambda r, m: m.update(green="apatite complete"),
            lambda r, m: m.update(green="tourmaline live"),
            lambda r, m: m.update(green="tourmaline ready"),
            lambda r, m: m.update(green="tourmaline complete"),
            lambda r, m: m.update(green="alexandrite live"),
            lambda r, m: m.update(green="alexandrite ready"),
            lambda r, m: m.update(green="alexandrite complete"),
            lambda r, m: m.update(green="chrysoberyl live"),
            lambda r, m: m.update(green="chrysoberyl ready"),
            lambda r, m: m.update(green="chrysoberyl complete"),
            lambda r, m: m.update(green="danburite live"),
            lambda r, m: m.update(green="danburite ready"),
            lambda r, m: m.update(green="danburite complete"),
            lambda r, m: m.update(green="\U0001f680 beryl live"),
            lambda r, m: m.update(claim={"berylLive": True}),
            lambda r, m: m.update(claim={"tanzaniteReady": True}),
            lambda r, m: r.update(claims=[["beryl_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"beryl_live": True})()),
            lambda r, m: r.update(**{"beryl_liv\u03b5": True}),
            lambda r, m: m.update(**{"alexandrite_r\u03b5ady": True}),
            lambda r, m: m.update(green="beryl-live!"),
            lambda r, m: r.update(berylLive=True),
            lambda r, m: m.update({b"beryl_live": True}),
            lambda r, m: r.update(**{"tanzanite-live": True}),
            lambda r, m: m.update(**{"danburite live": True}),
            lambda r, m: m.update(benitoite_live=True),
            lambda r, m: m.update(benitoite_ready=True),
            lambda r, m: m.update(benitoite_complete=True),
            lambda r, m: m.update(painite_live=True),
            lambda r, m: m.update(painite_ready=True),
            lambda r, m: m.update(painite_complete=True),
            lambda r, m: m.update(taaffeite_live=True),
            lambda r, m: m.update(taaffeite_ready=True),
            lambda r, m: m.update(taaffeite_complete=True),
            lambda r, m: m.update(musgravite_live=True),
            lambda r, m: m.update(musgravite_ready=True),
            lambda r, m: m.update(musgravite_complete=True),
            lambda r, m: m.update(jeremejevite_live=True),
            lambda r, m: m.update(jeremejevite_ready=True),
            lambda r, m: m.update(jeremejevite_complete=True),
            lambda r, m: m.update(grandidierite_live=True),
            lambda r, m: m.update(grandidierite_ready=True),
            lambda r, m: m.update(grandidierite_complete=True),
            lambda r, m: m.update(serendibite_live=True),
            lambda r, m: m.update(serendibite_ready=True),
            lambda r, m: m.update(serendibite_complete=True),
            lambda r, m: m.update(bixbite_live=True),
            lambda r, m: m.update(bixbite_ready=True),
            lambda r, m: m.update(bixbite_complete=True),
            lambda r, m: m.update(pezzottaite_live=True),
            lambda r, m: m.update(pezzottaite_ready=True),
            lambda r, m: m.update(pezzottaite_complete=True),
            lambda r, m: m.update(hackmanite_live=True),
            lambda r, m: m.update(hackmanite_ready=True),
            lambda r, m: m.update(hackmanite_complete=True),
            lambda r, m: m.update(titanite_live=True),
            lambda r, m: m.update(titanite_ready=True),
            lambda r, m: m.update(titanite_complete=True),
            lambda r, m: m.update(diopside_live=True),
            lambda r, m: m.update(diopside_ready=True),
            lambda r, m: m.update(diopside_complete=True),
            lambda r, m: m.update(green="benitoite live"),
            lambda r, m: m.update(green="benitoite ready"),
            lambda r, m: m.update(green="benitoite complete"),
            lambda r, m: m.update(green="painite live"),
            lambda r, m: m.update(green="painite ready"),
            lambda r, m: m.update(green="painite complete"),
            lambda r, m: m.update(green="taaffeite live"),
            lambda r, m: m.update(green="taaffeite ready"),
            lambda r, m: m.update(green="taaffeite complete"),
            lambda r, m: m.update(green="musgravite live"),
            lambda r, m: m.update(green="musgravite ready"),
            lambda r, m: m.update(green="musgravite complete"),
            lambda r, m: m.update(green="jeremejevite live"),
            lambda r, m: m.update(green="jeremejevite ready"),
            lambda r, m: m.update(green="jeremejevite complete"),
            lambda r, m: m.update(green="grandidierite live"),
            lambda r, m: m.update(green="grandidierite ready"),
            lambda r, m: m.update(green="grandidierite complete"),
            lambda r, m: m.update(green="serendibite live"),
            lambda r, m: m.update(green="serendibite ready"),
            lambda r, m: m.update(green="serendibite complete"),
            lambda r, m: m.update(green="bixbite live"),
            lambda r, m: m.update(green="bixbite ready"),
            lambda r, m: m.update(green="bixbite complete"),
            lambda r, m: m.update(green="pezzottaite live"),
            lambda r, m: m.update(green="pezzottaite ready"),
            lambda r, m: m.update(green="pezzottaite complete"),
            lambda r, m: m.update(green="hackmanite live"),
            lambda r, m: m.update(green="hackmanite ready"),
            lambda r, m: m.update(green="hackmanite complete"),
            lambda r, m: m.update(green="titanite live"),
            lambda r, m: m.update(green="titanite ready"),
            lambda r, m: m.update(green="titanite complete"),
            lambda r, m: m.update(green="diopside live"),
            lambda r, m: m.update(green="diopside ready"),
            lambda r, m: m.update(green="diopside complete"),
            lambda r, m: m.update(green="\U0001f680 benitoite live"),
            lambda r, m: m.update(claim={"benitoiteLive": True}),
            lambda r, m: m.update(claim={"painiteReady": True}),
            lambda r, m: r.update(claims=[["benitoite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"benitoite_live": True})()),
            lambda r, m: r.update(**{"benitoite_liv\u03b5": True}),
            lambda r, m: m.update(**{"hackmanite_r\u03b5ady": True}),
            lambda r, m: m.update(green="benitoite-live!"),
            lambda r, m: r.update(benitoiteLive=True),
            lambda r, m: m.update({b"benitoite_live": True}),
            lambda r, m: r.update(**{"painite-live": True}),
            lambda r, m: m.update(**{"diopside live": True}),
            lambda r, m: m.update(euclase_live=True),
            lambda r, m: m.update(euclase_ready=True),
            lambda r, m: m.update(euclase_complete=True),
            lambda r, m: m.update(phenakite_live=True),
            lambda r, m: m.update(phenakite_ready=True),
            lambda r, m: m.update(phenakite_complete=True),
            lambda r, m: m.update(hambergite_live=True),
            lambda r, m: m.update(hambergite_ready=True),
            lambda r, m: m.update(hambergite_complete=True),
            lambda r, m: m.update(epidote_live=True),
            lambda r, m: m.update(epidote_ready=True),
            lambda r, m: m.update(epidote_complete=True),
            lambda r, m: m.update(prehnite_live=True),
            lambda r, m: m.update(prehnite_ready=True),
            lambda r, m: m.update(prehnite_complete=True),
            lambda r, m: m.update(datolite_live=True),
            lambda r, m: m.update(datolite_ready=True),
            lambda r, m: m.update(datolite_complete=True),
            lambda r, m: m.update(axinite_live=True),
            lambda r, m: m.update(axinite_ready=True),
            lambda r, m: m.update(axinite_complete=True),
            lambda r, m: m.update(vesuvianite_live=True),
            lambda r, m: m.update(vesuvianite_ready=True),
            lambda r, m: m.update(vesuvianite_complete=True),
            lambda r, m: m.update(scapolite_live=True),
            lambda r, m: m.update(scapolite_ready=True),
            lambda r, m: m.update(scapolite_complete=True),
            lambda r, m: m.update(lazurite_live=True),
            lambda r, m: m.update(lazurite_ready=True),
            lambda r, m: m.update(lazurite_complete=True),
            lambda r, m: m.update(charoite_live=True),
            lambda r, m: m.update(charoite_ready=True),
            lambda r, m: m.update(charoite_complete=True),
            lambda r, m: m.update(sugilite_live=True),
            lambda r, m: m.update(sugilite_ready=True),
            lambda r, m: m.update(sugilite_complete=True),
            lambda r, m: m.update(green="euclase live"),
            lambda r, m: m.update(green="euclase ready"),
            lambda r, m: m.update(green="euclase complete"),
            lambda r, m: m.update(green="phenakite live"),
            lambda r, m: m.update(green="phenakite ready"),
            lambda r, m: m.update(green="phenakite complete"),
            lambda r, m: m.update(green="hambergite live"),
            lambda r, m: m.update(green="hambergite ready"),
            lambda r, m: m.update(green="hambergite complete"),
            lambda r, m: m.update(green="epidote live"),
            lambda r, m: m.update(green="epidote ready"),
            lambda r, m: m.update(green="epidote complete"),
            lambda r, m: m.update(green="prehnite live"),
            lambda r, m: m.update(green="prehnite ready"),
            lambda r, m: m.update(green="prehnite complete"),
            lambda r, m: m.update(green="datolite live"),
            lambda r, m: m.update(green="datolite ready"),
            lambda r, m: m.update(green="datolite complete"),
            lambda r, m: m.update(green="axinite live"),
            lambda r, m: m.update(green="axinite ready"),
            lambda r, m: m.update(green="axinite complete"),
            lambda r, m: m.update(green="vesuvianite live"),
            lambda r, m: m.update(green="vesuvianite ready"),
            lambda r, m: m.update(green="vesuvianite complete"),
            lambda r, m: m.update(green="scapolite live"),
            lambda r, m: m.update(green="scapolite ready"),
            lambda r, m: m.update(green="scapolite complete"),
            lambda r, m: m.update(green="lazurite live"),
            lambda r, m: m.update(green="lazurite ready"),
            lambda r, m: m.update(green="lazurite complete"),
            lambda r, m: m.update(green="charoite live"),
            lambda r, m: m.update(green="charoite ready"),
            lambda r, m: m.update(green="charoite complete"),
            lambda r, m: m.update(green="sugilite live"),
            lambda r, m: m.update(green="sugilite ready"),
            lambda r, m: m.update(green="sugilite complete"),
            lambda r, m: m.update(green="\U0001f680 euclase live"),
            lambda r, m: m.update(claim={"euclaseLive": True}),
            lambda r, m: m.update(claim={"phenakiteReady": True}),
            lambda r, m: r.update(claims=[["euclase_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"euclase_live": True})()),
            lambda r, m: r.update(**{"euclase_liv\u03b5": True}),
            lambda r, m: m.update(**{"sugilite_r\u03b5ady": True}),
            lambda r, m: m.update(green="euclase-live!"),
            lambda r, m: r.update(euclaseLive=True),
            lambda r, m: m.update({b"euclase_live": True}),
            lambda r, m: r.update(**{"phenakite-live": True}),
            lambda r, m: m.update(**{"sugilite live": True}),
            lambda r, m: m.update(kyanite_live=True),
            lambda r, m: m.update(kyanite_ready=True),
            lambda r, m: m.update(kyanite_complete=True),
            lambda r, m: m.update(sillimanite_live=True),
            lambda r, m: m.update(sillimanite_ready=True),
            lambda r, m: m.update(sillimanite_complete=True),
            lambda r, m: m.update(andalusite_live=True),
            lambda r, m: m.update(andalusite_ready=True),
            lambda r, m: m.update(andalusite_complete=True),
            lambda r, m: m.update(staurolite_live=True),
            lambda r, m: m.update(staurolite_ready=True),
            lambda r, m: m.update(staurolite_complete=True),
            lambda r, m: m.update(cordierite_live=True),
            lambda r, m: m.update(cordierite_ready=True),
            lambda r, m: m.update(cordierite_complete=True),
            lambda r, m: m.update(dumortierite_live=True),
            lambda r, m: m.update(dumortierite_ready=True),
            lambda r, m: m.update(dumortierite_complete=True),
            lambda r, m: m.update(zoisite_live=True),
            lambda r, m: m.update(zoisite_ready=True),
            lambda r, m: m.update(zoisite_complete=True),
            lambda r, m: m.update(clinozoisite_live=True),
            lambda r, m: m.update(clinozoisite_ready=True),
            lambda r, m: m.update(clinozoisite_complete=True),
            lambda r, m: m.update(pumpellyite_live=True),
            lambda r, m: m.update(pumpellyite_ready=True),
            lambda r, m: m.update(pumpellyite_complete=True),
            lambda r, m: m.update(lawsonite_live=True),
            lambda r, m: m.update(lawsonite_ready=True),
            lambda r, m: m.update(lawsonite_complete=True),
            lambda r, m: m.update(glaucophane_live=True),
            lambda r, m: m.update(glaucophane_ready=True),
            lambda r, m: m.update(glaucophane_complete=True),
            lambda r, m: m.update(jadeite_live=True),
            lambda r, m: m.update(jadeite_ready=True),
            lambda r, m: m.update(jadeite_complete=True),
            lambda r, m: m.update(green="kyanite live"),
            lambda r, m: m.update(green="kyanite ready"),
            lambda r, m: m.update(green="kyanite complete"),
            lambda r, m: m.update(green="sillimanite live"),
            lambda r, m: m.update(green="sillimanite ready"),
            lambda r, m: m.update(green="sillimanite complete"),
            lambda r, m: m.update(green="andalusite live"),
            lambda r, m: m.update(green="andalusite ready"),
            lambda r, m: m.update(green="andalusite complete"),
            lambda r, m: m.update(green="staurolite live"),
            lambda r, m: m.update(green="staurolite ready"),
            lambda r, m: m.update(green="staurolite complete"),
            lambda r, m: m.update(green="cordierite live"),
            lambda r, m: m.update(green="cordierite ready"),
            lambda r, m: m.update(green="cordierite complete"),
            lambda r, m: m.update(green="dumortierite live"),
            lambda r, m: m.update(green="dumortierite ready"),
            lambda r, m: m.update(green="dumortierite complete"),
            lambda r, m: m.update(green="zoisite live"),
            lambda r, m: m.update(green="zoisite ready"),
            lambda r, m: m.update(green="zoisite complete"),
            lambda r, m: m.update(green="clinozoisite live"),
            lambda r, m: m.update(green="clinozoisite ready"),
            lambda r, m: m.update(green="clinozoisite complete"),
            lambda r, m: m.update(green="pumpellyite live"),
            lambda r, m: m.update(green="pumpellyite ready"),
            lambda r, m: m.update(green="pumpellyite complete"),
            lambda r, m: m.update(green="lawsonite live"),
            lambda r, m: m.update(green="lawsonite ready"),
            lambda r, m: m.update(green="lawsonite complete"),
            lambda r, m: m.update(green="glaucophane live"),
            lambda r, m: m.update(green="glaucophane ready"),
            lambda r, m: m.update(green="glaucophane complete"),
            lambda r, m: m.update(green="jadeite live"),
            lambda r, m: m.update(green="jadeite ready"),
            lambda r, m: m.update(green="jadeite complete"),
            lambda r, m: m.update(green="\U0001f680 kyanite live"),
            lambda r, m: m.update(claim={"kyaniteLive": True}),
            lambda r, m: r.update(claims=[["kyanite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"kyanite_live": True})()),
            lambda r, m: r.update(**{"kyanite_liv\u03b5": True}),
            lambda r, m: m.update(**{"jadeite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u041a\u0443anite_live": True}),
            lambda r, m: m.update(green="kyanite-live!"),
            lambda r, m: r.update(kyaniteLive=True),
            lambda r, m: m.update({b"kyanite_live": True}),
            lambda r, m: r.update(**{"sillimanite-live": True}),
            lambda r, m: m.update(**{"jadeite live": True}),
            lambda r, m: m.update(omphacite_live=True),
            lambda r, m: m.update(omphacite_ready=True),
            lambda r, m: m.update(omphacite_complete=True),
            lambda r, m: m.update(aegirine_live=True),
            lambda r, m: m.update(aegirine_ready=True),
            lambda r, m: m.update(aegirine_complete=True),
            lambda r, m: m.update(riebeckite_live=True),
            lambda r, m: m.update(riebeckite_ready=True),
            lambda r, m: m.update(riebeckite_complete=True),
            lambda r, m: m.update(arfvedsonite_live=True),
            lambda r, m: m.update(arfvedsonite_ready=True),
            lambda r, m: m.update(arfvedsonite_complete=True),
            lambda r, m: m.update(hastingsite_live=True),
            lambda r, m: m.update(hastingsite_ready=True),
            lambda r, m: m.update(hastingsite_complete=True),
            lambda r, m: m.update(pargasite_live=True),
            lambda r, m: m.update(pargasite_ready=True),
            lambda r, m: m.update(pargasite_complete=True),
            lambda r, m: m.update(edenite_live=True),
            lambda r, m: m.update(edenite_ready=True),
            lambda r, m: m.update(edenite_complete=True),
            lambda r, m: m.update(tremolite_live=True),
            lambda r, m: m.update(tremolite_ready=True),
            lambda r, m: m.update(tremolite_complete=True),
            lambda r, m: m.update(actinolite_live=True),
            lambda r, m: m.update(actinolite_ready=True),
            lambda r, m: m.update(actinolite_complete=True),
            lambda r, m: m.update(anthophyllite_live=True),
            lambda r, m: m.update(anthophyllite_ready=True),
            lambda r, m: m.update(anthophyllite_complete=True),
            lambda r, m: m.update(cummingtonite_live=True),
            lambda r, m: m.update(cummingtonite_ready=True),
            lambda r, m: m.update(cummingtonite_complete=True),
            lambda r, m: m.update(grunerite_live=True),
            lambda r, m: m.update(grunerite_ready=True),
            lambda r, m: m.update(grunerite_complete=True),
            lambda r, m: m.update(green="omphacite live"),
            lambda r, m: m.update(green="omphacite ready"),
            lambda r, m: m.update(green="omphacite complete"),
            lambda r, m: m.update(green="aegirine live"),
            lambda r, m: m.update(green="aegirine ready"),
            lambda r, m: m.update(green="aegirine complete"),
            lambda r, m: m.update(green="riebeckite live"),
            lambda r, m: m.update(green="riebeckite ready"),
            lambda r, m: m.update(green="riebeckite complete"),
            lambda r, m: m.update(green="arfvedsonite live"),
            lambda r, m: m.update(green="arfvedsonite ready"),
            lambda r, m: m.update(green="arfvedsonite complete"),
            lambda r, m: m.update(green="hastingsite live"),
            lambda r, m: m.update(green="hastingsite ready"),
            lambda r, m: m.update(green="hastingsite complete"),
            lambda r, m: m.update(green="pargasite live"),
            lambda r, m: m.update(green="pargasite ready"),
            lambda r, m: m.update(green="pargasite complete"),
            lambda r, m: m.update(green="edenite live"),
            lambda r, m: m.update(green="edenite ready"),
            lambda r, m: m.update(green="edenite complete"),
            lambda r, m: m.update(green="tremolite live"),
            lambda r, m: m.update(green="tremolite ready"),
            lambda r, m: m.update(green="tremolite complete"),
            lambda r, m: m.update(green="actinolite live"),
            lambda r, m: m.update(green="actinolite ready"),
            lambda r, m: m.update(green="actinolite complete"),
            lambda r, m: m.update(green="anthophyllite live"),
            lambda r, m: m.update(green="anthophyllite ready"),
            lambda r, m: m.update(green="anthophyllite complete"),
            lambda r, m: m.update(green="cummingtonite live"),
            lambda r, m: m.update(green="cummingtonite ready"),
            lambda r, m: m.update(green="cummingtonite complete"),
            lambda r, m: m.update(green="grunerite live"),
            lambda r, m: m.update(green="grunerite ready"),
            lambda r, m: m.update(green="grunerite complete"),
            lambda r, m: m.update(green="\U0001f680 omphacite live"),
            lambda r, m: m.update(claim={"omphaciteLive": True}),
            lambda r, m: r.update(claims=[["omphacite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"omphacite_live": True})()),
            lambda r, m: r.update(**{"omphacite_liv\u03b5": True}),
            lambda r, m: m.update(**{"grunerite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u041emphacite_live": True}),
            lambda r, m: m.update(green="omphacite-live!"),
            lambda r, m: r.update(omphaciteLive=True),
            lambda r, m: m.update({b"omphacite_live": True}),
            lambda r, m: r.update(**{"aegirine-live": True}),
            lambda r, m: m.update(**{"grunerite live": True}),
            lambda r, m: m.update(augite_live=True),
            lambda r, m: m.update(augite_ready=True),
            lambda r, m: m.update(augite_complete=True),
            lambda r, m: m.update(hedenbergite_live=True),
            lambda r, m: m.update(hedenbergite_ready=True),
            lambda r, m: m.update(hedenbergite_complete=True),
            lambda r, m: m.update(enstatite_live=True),
            lambda r, m: m.update(enstatite_ready=True),
            lambda r, m: m.update(enstatite_complete=True),
            lambda r, m: m.update(ferrosilite_live=True),
            lambda r, m: m.update(ferrosilite_ready=True),
            lambda r, m: m.update(ferrosilite_complete=True),
            lambda r, m: m.update(hypersthene_live=True),
            lambda r, m: m.update(hypersthene_ready=True),
            lambda r, m: m.update(hypersthene_complete=True),
            lambda r, m: m.update(pigeonite_live=True),
            lambda r, m: m.update(pigeonite_ready=True),
            lambda r, m: m.update(pigeonite_complete=True),
            lambda r, m: m.update(spodumene_live=True),
            lambda r, m: m.update(spodumene_ready=True),
            lambda r, m: m.update(spodumene_complete=True),
            lambda r, m: m.update(wollastonite_live=True),
            lambda r, m: m.update(wollastonite_ready=True),
            lambda r, m: m.update(wollastonite_complete=True),
            lambda r, m: m.update(rhodonite_live=True),
            lambda r, m: m.update(rhodonite_ready=True),
            lambda r, m: m.update(rhodonite_complete=True),
            lambda r, m: m.update(bustamite_live=True),
            lambda r, m: m.update(bustamite_ready=True),
            lambda r, m: m.update(bustamite_complete=True),
            lambda r, m: m.update(babingtonite_live=True),
            lambda r, m: m.update(babingtonite_ready=True),
            lambda r, m: m.update(babingtonite_complete=True),
            lambda r, m: m.update(pectolite_live=True),
            lambda r, m: m.update(pectolite_ready=True),
            lambda r, m: m.update(pectolite_complete=True),
            lambda r, m: m.update(green="augite live"),
            lambda r, m: m.update(green="augite ready"),
            lambda r, m: m.update(green="augite complete"),
            lambda r, m: m.update(green="hedenbergite live"),
            lambda r, m: m.update(green="hedenbergite ready"),
            lambda r, m: m.update(green="hedenbergite complete"),
            lambda r, m: m.update(green="enstatite live"),
            lambda r, m: m.update(green="enstatite ready"),
            lambda r, m: m.update(green="enstatite complete"),
            lambda r, m: m.update(green="ferrosilite live"),
            lambda r, m: m.update(green="ferrosilite ready"),
            lambda r, m: m.update(green="ferrosilite complete"),
            lambda r, m: m.update(green="hypersthene live"),
            lambda r, m: m.update(green="hypersthene ready"),
            lambda r, m: m.update(green="hypersthene complete"),
            lambda r, m: m.update(green="pigeonite live"),
            lambda r, m: m.update(green="pigeonite ready"),
            lambda r, m: m.update(green="pigeonite complete"),
            lambda r, m: m.update(green="spodumene live"),
            lambda r, m: m.update(green="spodumene ready"),
            lambda r, m: m.update(green="spodumene complete"),
            lambda r, m: m.update(green="wollastonite live"),
            lambda r, m: m.update(green="wollastonite ready"),
            lambda r, m: m.update(green="wollastonite complete"),
            lambda r, m: m.update(green="rhodonite live"),
            lambda r, m: m.update(green="rhodonite ready"),
            lambda r, m: m.update(green="rhodonite complete"),
            lambda r, m: m.update(green="bustamite live"),
            lambda r, m: m.update(green="bustamite ready"),
            lambda r, m: m.update(green="bustamite complete"),
            lambda r, m: m.update(green="babingtonite live"),
            lambda r, m: m.update(green="babingtonite ready"),
            lambda r, m: m.update(green="babingtonite complete"),
            lambda r, m: m.update(green="pectolite live"),
            lambda r, m: m.update(green="pectolite ready"),
            lambda r, m: m.update(green="pectolite complete"),
            lambda r, m: m.update(green="\U0001f680 augite live"),
            lambda r, m: m.update(claim={"augiteLive": True}),
            lambda r, m: r.update(claims=[["augite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"augite_live": True})()),
            lambda r, m: r.update(**{"augite_liv\u03b5": True}),
            lambda r, m: m.update(**{"pectolite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u0410ugite_live": True}),
            lambda r, m: m.update(green="augite-live!"),
            lambda r, m: r.update(augiteLive=True),
            lambda r, m: m.update({b"augite_live": True}),
            lambda r, m: r.update(**{"hedenbergite-live": True}),
            lambda r, m: m.update(**{"pectolite live": True}),
            lambda r, m: m.update(almandine_live=True),
            lambda r, m: m.update(almandine_ready=True),
            lambda r, m: m.update(almandine_complete=True),
            lambda r, m: m.update(pyrope_live=True),
            lambda r, m: m.update(pyrope_ready=True),
            lambda r, m: m.update(pyrope_complete=True),
            lambda r, m: m.update(spessartine_live=True),
            lambda r, m: m.update(spessartine_ready=True),
            lambda r, m: m.update(spessartine_complete=True),
            lambda r, m: m.update(grossular_live=True),
            lambda r, m: m.update(grossular_ready=True),
            lambda r, m: m.update(grossular_complete=True),
            lambda r, m: m.update(andradite_live=True),
            lambda r, m: m.update(andradite_ready=True),
            lambda r, m: m.update(andradite_complete=True),
            lambda r, m: m.update(uvarovite_live=True),
            lambda r, m: m.update(uvarovite_ready=True),
            lambda r, m: m.update(uvarovite_complete=True),
            lambda r, m: m.update(hydrogrossular_live=True),
            lambda r, m: m.update(hydrogrossular_ready=True),
            lambda r, m: m.update(hydrogrossular_complete=True),
            lambda r, m: m.update(katoite_live=True),
            lambda r, m: m.update(katoite_ready=True),
            lambda r, m: m.update(katoite_complete=True),
            lambda r, m: m.update(goldmanite_live=True),
            lambda r, m: m.update(goldmanite_ready=True),
            lambda r, m: m.update(goldmanite_complete=True),
            lambda r, m: m.update(kimzeyite_live=True),
            lambda r, m: m.update(kimzeyite_ready=True),
            lambda r, m: m.update(kimzeyite_complete=True),
            lambda r, m: m.update(schorlomite_live=True),
            lambda r, m: m.update(schorlomite_ready=True),
            lambda r, m: m.update(schorlomite_complete=True),
            lambda r, m: m.update(morimotoite_live=True),
            lambda r, m: m.update(morimotoite_ready=True),
            lambda r, m: m.update(morimotoite_complete=True),
            lambda r, m: m.update(green="almandine live"),
            lambda r, m: m.update(green="almandine ready"),
            lambda r, m: m.update(green="almandine complete"),
            lambda r, m: m.update(green="pyrope live"),
            lambda r, m: m.update(green="pyrope ready"),
            lambda r, m: m.update(green="pyrope complete"),
            lambda r, m: m.update(green="spessartine live"),
            lambda r, m: m.update(green="spessartine ready"),
            lambda r, m: m.update(green="spessartine complete"),
            lambda r, m: m.update(green="grossular live"),
            lambda r, m: m.update(green="grossular ready"),
            lambda r, m: m.update(green="grossular complete"),
            lambda r, m: m.update(green="andradite live"),
            lambda r, m: m.update(green="andradite ready"),
            lambda r, m: m.update(green="andradite complete"),
            lambda r, m: m.update(green="uvarovite live"),
            lambda r, m: m.update(green="uvarovite ready"),
            lambda r, m: m.update(green="uvarovite complete"),
            lambda r, m: m.update(green="hydrogrossular live"),
            lambda r, m: m.update(green="hydrogrossular ready"),
            lambda r, m: m.update(green="hydrogrossular complete"),
            lambda r, m: m.update(green="katoite live"),
            lambda r, m: m.update(green="katoite ready"),
            lambda r, m: m.update(green="katoite complete"),
            lambda r, m: m.update(green="goldmanite live"),
            lambda r, m: m.update(green="goldmanite ready"),
            lambda r, m: m.update(green="goldmanite complete"),
            lambda r, m: m.update(green="kimzeyite live"),
            lambda r, m: m.update(green="kimzeyite ready"),
            lambda r, m: m.update(green="kimzeyite complete"),
            lambda r, m: m.update(green="schorlomite live"),
            lambda r, m: m.update(green="schorlomite ready"),
            lambda r, m: m.update(green="schorlomite complete"),
            lambda r, m: m.update(green="morimotoite live"),
            lambda r, m: m.update(green="morimotoite ready"),
            lambda r, m: m.update(green="morimotoite complete"),
            lambda r, m: m.update(green="\U0001f680 almandine live"),
            lambda r, m: m.update(claim={"almandineLive": True}),
            lambda r, m: r.update(claims=[["almandine_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"almandine_live": True})()),
            lambda r, m: r.update(**{"almandine_liv\u03b5": True}),
            lambda r, m: m.update(**{"morimotoite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u0410lmandine_live": True}),
            lambda r, m: m.update(green="almandine-live!"),
            lambda r, m: r.update(almandineLive=True),
            lambda r, m: m.update({b"almandine_live": True}),
            lambda r, m: r.update(**{"pyrope-live": True}),
            lambda r, m: m.update(**{"morimotoite live": True}),
            lambda r, m: m.update(albite_live=True),
            lambda r, m: m.update(albite_ready=True),
            lambda r, m: m.update(albite_complete=True),
            lambda r, m: m.update(anorthite_live=True),
            lambda r, m: m.update(anorthite_ready=True),
            lambda r, m: m.update(anorthite_complete=True),
            lambda r, m: m.update(orthoclase_live=True),
            lambda r, m: m.update(orthoclase_ready=True),
            lambda r, m: m.update(orthoclase_complete=True),
            lambda r, m: m.update(microcline_live=True),
            lambda r, m: m.update(microcline_ready=True),
            lambda r, m: m.update(microcline_complete=True),
            lambda r, m: m.update(sanidine_live=True),
            lambda r, m: m.update(sanidine_ready=True),
            lambda r, m: m.update(sanidine_complete=True),
            lambda r, m: m.update(oligoclase_live=True),
            lambda r, m: m.update(oligoclase_ready=True),
            lambda r, m: m.update(oligoclase_complete=True),
            lambda r, m: m.update(andesine_live=True),
            lambda r, m: m.update(andesine_ready=True),
            lambda r, m: m.update(andesine_complete=True),
            lambda r, m: m.update(bytownite_live=True),
            lambda r, m: m.update(bytownite_ready=True),
            lambda r, m: m.update(bytownite_complete=True),
            lambda r, m: m.update(celsian_live=True),
            lambda r, m: m.update(celsian_ready=True),
            lambda r, m: m.update(celsian_complete=True),
            lambda r, m: m.update(hyalophane_live=True),
            lambda r, m: m.update(hyalophane_ready=True),
            lambda r, m: m.update(hyalophane_complete=True),
            lambda r, m: m.update(buddingtonite_live=True),
            lambda r, m: m.update(buddingtonite_ready=True),
            lambda r, m: m.update(buddingtonite_complete=True),
            lambda r, m: m.update(reedmergnerite_live=True),
            lambda r, m: m.update(reedmergnerite_ready=True),
            lambda r, m: m.update(reedmergnerite_complete=True),
            lambda r, m: m.update(green="albite live"),
            lambda r, m: m.update(green="albite ready"),
            lambda r, m: m.update(green="albite complete"),
            lambda r, m: m.update(green="anorthite live"),
            lambda r, m: m.update(green="anorthite ready"),
            lambda r, m: m.update(green="anorthite complete"),
            lambda r, m: m.update(green="orthoclase live"),
            lambda r, m: m.update(green="orthoclase ready"),
            lambda r, m: m.update(green="orthoclase complete"),
            lambda r, m: m.update(green="microcline live"),
            lambda r, m: m.update(green="microcline ready"),
            lambda r, m: m.update(green="microcline complete"),
            lambda r, m: m.update(green="sanidine live"),
            lambda r, m: m.update(green="sanidine ready"),
            lambda r, m: m.update(green="sanidine complete"),
            lambda r, m: m.update(green="oligoclase live"),
            lambda r, m: m.update(green="oligoclase ready"),
            lambda r, m: m.update(green="oligoclase complete"),
            lambda r, m: m.update(green="andesine live"),
            lambda r, m: m.update(green="andesine ready"),
            lambda r, m: m.update(green="andesine complete"),
            lambda r, m: m.update(green="bytownite live"),
            lambda r, m: m.update(green="bytownite ready"),
            lambda r, m: m.update(green="bytownite complete"),
            lambda r, m: m.update(green="celsian live"),
            lambda r, m: m.update(green="celsian ready"),
            lambda r, m: m.update(green="celsian complete"),
            lambda r, m: m.update(green="hyalophane live"),
            lambda r, m: m.update(green="hyalophane ready"),
            lambda r, m: m.update(green="hyalophane complete"),
            lambda r, m: m.update(green="buddingtonite live"),
            lambda r, m: m.update(green="buddingtonite ready"),
            lambda r, m: m.update(green="buddingtonite complete"),
            lambda r, m: m.update(green="reedmergnerite live"),
            lambda r, m: m.update(green="reedmergnerite ready"),
            lambda r, m: m.update(green="reedmergnerite complete"),
            lambda r, m: m.update(green="\U0001f680 albite live"),
            lambda r, m: m.update(claim={"albiteLive": True}),
            lambda r, m: r.update(claims=[["albite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"albite_live": True})()),
            lambda r, m: r.update(**{"albite_liv\u03b5": True}),
            lambda r, m: m.update(**{"reedmergnerite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u0410lbite_live": True}),
            lambda r, m: m.update(green="albite-live!"),
            lambda r, m: r.update(albiteLive=True),
            lambda r, m: m.update({b"albite_live": True}),
            lambda r, m: r.update(**{"anorthite-live": True}),
            lambda r, m: m.update(**{"reedmergnerite live": True}),
            lambda r, m: m.update(muscovite_live=True),
            lambda r, m: m.update(muscovite_ready=True),
            lambda r, m: m.update(muscovite_complete=True),
            lambda r, m: m.update(biotite_live=True),
            lambda r, m: m.update(biotite_ready=True),
            lambda r, m: m.update(biotite_complete=True),
            lambda r, m: m.update(phlogopite_live=True),
            lambda r, m: m.update(phlogopite_ready=True),
            lambda r, m: m.update(phlogopite_complete=True),
            lambda r, m: m.update(lepidolite_live=True),
            lambda r, m: m.update(lepidolite_ready=True),
            lambda r, m: m.update(lepidolite_complete=True),
            lambda r, m: m.update(paragonite_live=True),
            lambda r, m: m.update(paragonite_ready=True),
            lambda r, m: m.update(paragonite_complete=True),
            lambda r, m: m.update(margarite_live=True),
            lambda r, m: m.update(margarite_ready=True),
            lambda r, m: m.update(margarite_complete=True),
            lambda r, m: m.update(clintonite_live=True),
            lambda r, m: m.update(clintonite_ready=True),
            lambda r, m: m.update(clintonite_complete=True),
            lambda r, m: m.update(annite_live=True),
            lambda r, m: m.update(annite_ready=True),
            lambda r, m: m.update(annite_complete=True),
            lambda r, m: m.update(eastonite_live=True),
            lambda r, m: m.update(eastonite_ready=True),
            lambda r, m: m.update(eastonite_complete=True),
            lambda r, m: m.update(siderophyllite_live=True),
            lambda r, m: m.update(siderophyllite_ready=True),
            lambda r, m: m.update(siderophyllite_complete=True),
            lambda r, m: m.update(polylithionite_live=True),
            lambda r, m: m.update(polylithionite_ready=True),
            lambda r, m: m.update(polylithionite_complete=True),
            lambda r, m: m.update(taeniolite_live=True),
            lambda r, m: m.update(taeniolite_ready=True),
            lambda r, m: m.update(taeniolite_complete=True),
            lambda r, m: m.update(green="muscovite live"),
            lambda r, m: m.update(green="muscovite ready"),
            lambda r, m: m.update(green="muscovite complete"),
            lambda r, m: m.update(green="biotite live"),
            lambda r, m: m.update(green="biotite ready"),
            lambda r, m: m.update(green="biotite complete"),
            lambda r, m: m.update(green="phlogopite live"),
            lambda r, m: m.update(green="phlogopite ready"),
            lambda r, m: m.update(green="phlogopite complete"),
            lambda r, m: m.update(green="lepidolite live"),
            lambda r, m: m.update(green="lepidolite ready"),
            lambda r, m: m.update(green="lepidolite complete"),
            lambda r, m: m.update(green="paragonite live"),
            lambda r, m: m.update(green="paragonite ready"),
            lambda r, m: m.update(green="paragonite complete"),
            lambda r, m: m.update(green="margarite live"),
            lambda r, m: m.update(green="margarite ready"),
            lambda r, m: m.update(green="margarite complete"),
            lambda r, m: m.update(green="clintonite live"),
            lambda r, m: m.update(green="clintonite ready"),
            lambda r, m: m.update(green="clintonite complete"),
            lambda r, m: m.update(green="annite live"),
            lambda r, m: m.update(green="annite ready"),
            lambda r, m: m.update(green="annite complete"),
            lambda r, m: m.update(green="eastonite live"),
            lambda r, m: m.update(green="eastonite ready"),
            lambda r, m: m.update(green="eastonite complete"),
            lambda r, m: m.update(green="siderophyllite live"),
            lambda r, m: m.update(green="siderophyllite ready"),
            lambda r, m: m.update(green="siderophyllite complete"),
            lambda r, m: m.update(green="polylithionite live"),
            lambda r, m: m.update(green="polylithionite ready"),
            lambda r, m: m.update(green="polylithionite complete"),
            lambda r, m: m.update(green="taeniolite live"),
            lambda r, m: m.update(green="taeniolite ready"),
            lambda r, m: m.update(green="taeniolite complete"),
            lambda r, m: m.update(green="\U0001f680 muscovite live"),
            lambda r, m: m.update(claim={"muscoviteLive": True}),
            lambda r, m: r.update(claims=[["muscovite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"muscovite_live": True})()),
            lambda r, m: r.update(**{"muscovite_liv\u03b5": True}),
            lambda r, m: m.update(**{"taeniolite_r\u03b5ady": True}),
            lambda r, m: r.update(**{"\u043cuscovite_live": True}),
            lambda r, m: m.update(**{"\u03bcuscovite_live": True}),
            lambda r, m: m.update(green="muscovite-live!"),
            lambda r, m: r.update(muscoviteLive=True),
            lambda r, m: m.update({b"muscovite_live": True}),
            lambda r, m: r.update(**{"biotite-live": True}),
            lambda r, m: m.update(forsterite_live=True),
            lambda r, m: m.update(forsterite_ready=True),
            lambda r, m: m.update(forsterite_complete=True),
            lambda r, m: m.update(fayalite_live=True),
            lambda r, m: m.update(fayalite_ready=True),
            lambda r, m: m.update(fayalite_complete=True),
            lambda r, m: m.update(tephroite_live=True),
            lambda r, m: m.update(tephroite_ready=True),
            lambda r, m: m.update(tephroite_complete=True),
            lambda r, m: m.update(monticellite_live=True),
            lambda r, m: m.update(monticellite_ready=True),
            lambda r, m: m.update(monticellite_complete=True),
            lambda r, m: m.update(kirschsteinite_live=True),
            lambda r, m: m.update(kirschsteinite_ready=True),
            lambda r, m: m.update(kirschsteinite_complete=True),
            lambda r, m: m.update(glaucochroite_live=True),
            lambda r, m: m.update(glaucochroite_ready=True),
            lambda r, m: m.update(glaucochroite_complete=True),
            lambda r, m: m.update(liebenbergite_live=True),
            lambda r, m: m.update(liebenbergite_ready=True),
            lambda r, m: m.update(liebenbergite_complete=True),
            lambda r, m: m.update(knebelite_live=True),
            lambda r, m: m.update(knebelite_ready=True),
            lambda r, m: m.update(knebelite_complete=True),
            lambda r, m: m.update(hortonolite_live=True),
            lambda r, m: m.update(hortonolite_ready=True),
            lambda r, m: m.update(hortonolite_complete=True),
            lambda r, m: m.update(ringwoodite_live=True),
            lambda r, m: m.update(ringwoodite_ready=True),
            lambda r, m: m.update(ringwoodite_complete=True),
            lambda r, m: m.update(wadsleyite_live=True),
            lambda r, m: m.update(wadsleyite_ready=True),
            lambda r, m: m.update(wadsleyite_complete=True),
            lambda r, m: m.update(calcioolivine_live=True),
            lambda r, m: m.update(calcioolivine_ready=True),
            lambda r, m: m.update(calcioolivine_complete=True),
            lambda r, m: m.update(green="forsterite live"),
            lambda r, m: m.update(green="forsterite ready"),
            lambda r, m: m.update(green="forsterite complete"),
            lambda r, m: m.update(green="fayalite live"),
            lambda r, m: m.update(green="fayalite ready"),
            lambda r, m: m.update(green="fayalite complete"),
            lambda r, m: m.update(green="tephroite live"),
            lambda r, m: m.update(green="tephroite ready"),
            lambda r, m: m.update(green="tephroite complete"),
            lambda r, m: m.update(green="monticellite live"),
            lambda r, m: m.update(green="monticellite ready"),
            lambda r, m: m.update(green="monticellite complete"),
            lambda r, m: m.update(green="kirschsteinite live"),
            lambda r, m: m.update(green="kirschsteinite ready"),
            lambda r, m: m.update(green="kirschsteinite complete"),
            lambda r, m: m.update(green="glaucochroite live"),
            lambda r, m: m.update(green="glaucochroite ready"),
            lambda r, m: m.update(green="glaucochroite complete"),
            lambda r, m: m.update(green="liebenbergite live"),
            lambda r, m: m.update(green="liebenbergite ready"),
            lambda r, m: m.update(green="liebenbergite complete"),
            lambda r, m: m.update(green="knebelite live"),
            lambda r, m: m.update(green="knebelite ready"),
            lambda r, m: m.update(green="knebelite complete"),
            lambda r, m: m.update(green="hortonolite live"),
            lambda r, m: m.update(green="hortonolite ready"),
            lambda r, m: m.update(green="hortonolite complete"),
            lambda r, m: m.update(green="ringwoodite live"),
            lambda r, m: m.update(green="ringwoodite ready"),
            lambda r, m: m.update(green="ringwoodite complete"),
            lambda r, m: m.update(green="wadsleyite live"),
            lambda r, m: m.update(green="wadsleyite ready"),
            lambda r, m: m.update(green="wadsleyite complete"),
            lambda r, m: m.update(green="calcioolivine live"),
            lambda r, m: m.update(green="calcioolivine ready"),
            lambda r, m: m.update(green="calcioolivine complete"),
            lambda r, m: m.update(green="\U0001f680 forsterite live"),
            lambda r, m: m.update(claim={"forsteriteLive": True}),
            lambda r, m: r.update(claims=[["forsterite_live", True]]),
            lambda r, m: m.update(claim=type("C", (), {"forsterite_live": True})()),
            lambda r, m: r.update(**{"forsterite_liv\u03b5": True}),
            lambda r, m: m.update(**{"calcioolivine_r\u03b5ady": True}),
            lambda r, m: r.update(**{"f\u043ersterite_live": True}),
            lambda r, m: m.update(**{"f\u03bfrsterite_live": True}),
            lambda r, m: m.update(green="forsterite-live!"),
            lambda r, m: r.update(forsteriteLive=True),
            lambda r, m: m.update({b"forsterite_live": True}),
            lambda r, m: r.update(**{"fayalite-live": True})):
        forged = produce(build_sha=full)
        mutate(forged["receipt"], forged["manifest"])
        pair = verify_pair(
            forged["receipt"], forged["manifest"],
            identity_key=KEY, now=NOW,
            expected_build_sha=full)
        assert pair["ok"] is False
        assert "gs_claimed_live_unproven" in pair["findings"]
        assert pair["green"] is False
        assert pair["live_allowed"] is False
    exact = produce(build_sha=full)
    exact["manifest"].update(
        ruby_live=False, amethyst_live=False, beryl_live=False, benitoite_live=False, euclase_live=False, kyanite_live=False, omphacite_live=False, augite_live=False, almandine_live=False, albite_live=False, muscovite_live=False, forsterite_live=False)
    pair = verify_pair(
        exact["receipt"], exact["manifest"],
        identity_key=KEY, now=NOW, expected_build_sha=full)
    assert "gs_claimed_live_unproven" not in pair["findings"]
    assert pair["owed"] == []
