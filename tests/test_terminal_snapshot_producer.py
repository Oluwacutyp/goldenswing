"""Producer proof: injected fake can only rehearse, never go live."""
from collections import namedtuple
from datetime import datetime, timezone

import pytest

from goldenswing.execution.terminal_snapshot import (
    capture_snapshot, produce_manifest)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
KEY = "test-identity-key"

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
