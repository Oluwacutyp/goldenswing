"""Size13b lane audit (Kelly only): round13 degenerate shapes.

Headlines: short base32/base64 twin keys (pnl/win/ts) and a
base32 "loss" value evaded the decode length floors; Cherokee/
Lisu homoglyph verdicts claimed nothing; duplicate-key JSON
strings (meta='{"r_net":2,"r_net":-1}') hid a second verdict
in text; a dict-subclass row/nested dict carried result="loss"
as a class attribute / property descriptor the stored-items
read never saw; identity twins (uuid/guid/ref/external_id/
client_order_id/ticket_id/order_number/signal_id/...) replayed
one trade under fresh alert_ids; population twins (account_id/
login/currency_pair/margin_currency/symbol_name/asset/
strategy_id/environment_name/data_source/...) pooled two
populations; foreign timestamp names (epoch/unix_time/
timestamp_ms/event_time/server_time/...) and forms (RFC2822,
ISO-week, ordinal, dotted, Excel serial, Windows FILETIME)
carried future-dated rows; antonym/reversed/double-negated/
contracted verdict words ("defeat", "ssol", "not not a loss",
"isn't profitable", "in the red" in notes) claimed the wrong
class or none; secret tails (x_sk_live_..., a_ghp_..., a bare
credential tail as fencing_token/notes value) were retained
in the process-lifetime canon/field/word caches.  Honest
fields survive: session_*/pin_bar/token_count/fencing_token/
sweep_index/planned_targets (over a loss too)/margin_*/
currency_*/stop_loss/<redacted> and every one of the 139
registry names as the playbook.
"""
from __future__ import annotations

import base64
import codecs
import time
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import sizing
from goldenswing.live.sizing import kelly_fraction


def _rows(extra=None, r=2.0, n=20):
    out = []
    for i in range(n):
        d = {"r_net": r, "alert_id": f"a-{i}"}
        if extra is not None:
            d.update(extra(i) if callable(extra) else extra)
        out.append(d)
    return out


def _cold(extra=None, r=2.0, n=20, override=None):
    ev = kelly_fraction(
        override if override is not None
        else _rows(extra, r=r, n=n), cap=0.02)
    assert ev["n"] == 0 and ev["skipped"] == n, extra
    assert ev["source"] == "cold_start", extra
    return ev


def _earn(extra=None, r=2.0, n=20, override=None):
    ev = kelly_fraction(
        override if override is not None
        else _rows(extra, r=r, n=n), cap=0.02)
    assert ev["n"] == n and ev["skipped"] == 0, extra
    if r > 0:
        assert ev["fraction"] == pytest.approx(0.02), extra
    return ev


def test_honest_fields_and_registry_names_survive():
    honest = {
        "session_id": "s1", "session_name": "london",
        "session_open": True, "session_count": 3,
        "pin_bar": True, "token_count": 123,
        "fencing_token": 7, "sweep_index": 2,
        "planned_targets": [2700.0, 2750.0],
        "margin_used": 100.0, "margin_free": 900.0,
        "margin_level": 500.0, "margin_call_level": 100.0,
        "currency": "USD", "currency_pair": "XAUUSD",
        "currency_code": "USD", "stop_loss": 2590.0,
        "<redacted>": "<redacted>"}
    _earn(honest)
    # Planned targets are geometry, not a signed verdict:
    # they survive over a loss and a breakeven too.
    _earn(honest, r=-1.0)
    _earn({"planned_targets": [2700.0], "tags": [1, 2]}, r=-1.0)
    _earn({"planned_targets": [{"price": 2700.0}]}, r=-1.0)
    # Honest variation: sessions/fencing/sweeps/margin move.
    _earn(lambda i: {"session_id": f"s{i % 3}",
                     "fencing_token": i, "sweep_index": i,
                     "margin_used": 50.0 + i,
                     "token_count": i, "pin_bar": bool(i % 2)})
    _earn({"meta": {"session_id": "s1", "pin_bar": True,
                    "token_count": 5, "fencing_token": 2,
                    "sweep_index": 1,
                    "planned_targets": [2700.0],
                    "margin_used": 50.0, "currency": "USD",
                    "stop_loss": 2590.0,
                    "<redacted>": "<redacted>"}})
    # All 139 registry names survive as the playbook.
    names = [spec.name for spec in PLAYBOOK_REGISTRY]
    assert len(names) == 139
    assert len(set(names)) == 139
    for name in names:
        _earn({"playbook": name})


def test_short_encoded_twin_keys_and_values():
    future = time.time() + 86400 * 365
    for name, val in (("pnl", -5.0), ("win", False),
                      ("ts", future), ("result", "loss"),
                      ("did_win", False),
                      ("amount_lost", 5.0)):
        for key in (
                base64.b32encode(name.encode()).decode(),
                base64.b32encode(name.encode()).decode()
                .lower().rstrip("="),
                base64.b64encode(name.encode()).decode()
                .rstrip("="),
                codecs.encode(name, "rot_13"),
                name.encode().hex()):
            _cold({key: val})
    # Base32/whitespace-dressed encoded verdict values.
    for val in (base64.b32encode(b"loss").decode(),
                base64.b32encode(b"loss").decode()
                .lower().rstrip("="),
                "bG9z cw==", "NRXX G4Y="):
        _cold({"result": val})
        _cold({"notes": val})
        _cold({"meta": val})
    _earn({"result": "win", "notes": "clean breakout"})


def test_homoglyph_verdicts():
    # Cherokee lookalikes read LOSS / WIN / RESULT to a human.
    _cold({"result": "ᏞᎾᏚᏚ"})
    _cold({"notes": "ᏞᎾᏚᏚ"})
    _cold({"ᏒᎬᏚᏬᏞᎢ": "loss"})
    ev = kelly_fraction(_rows({"result": "ᏔᎥᏁ"}, r=-1.0),
                        cap=0.02)
    assert ev["n"] == 0
    _earn({"result": "ᏔᎥᏁ"})


def test_duplicate_key_json_strings():
    for field in ("meta", "notes", "detail", "extra",
                  "audit", "payload", "record", "journal",
                  "comment", "result", "status"):
        _cold({field: '{"r_net": 2.0, "r_net": -1.0}'})
        _cold({field: '{"result": "win", "result": "loss"}'})
        _cold({field: '{"pnl": 5, "pnl": -5}'})
        _cold({field: '{"result": "loss"}'})
        _cold({field: '["loss"]'})
    # Honest JSON text survives.
    _earn({"notes": '{"score": 80, "session": "london"}',
           "meta": '{"result": "win"}'})


def test_descriptor_and_class_attr_flipping():
    class AttrRow(dict):
        result = "loss"

    class PropRow(dict):
        @property
        def result(self):
            return "loss"

    class AttrNested(dict):
        result = "loss"

    class PropNested(dict):
        @property
        def result(self):
            return "loss"

    for cls in (AttrRow, PropRow):
        _cold(override=[cls(r_net=2.0, alert_id=f"a-{i}")
                        for i in range(20)])
    _cold({"meta": AttrNested(score=80)})
    _cold({"meta": PropNested(score=80)})
    # Container/generator dissent never mints (pinned).
    _cold({"meta": (x for x in ["loss"])})
    _cold({"status": (x for x in ["loss"])})
    ev = kelly_fraction(
        ({"r_net": 2.0, "alert_id": f"a-{i}",
          **({"result": "loss"} if i == 19 else {})}
         for i in range(20)), cap=0.02)
    assert ev["n"] == 19 and ev["skipped"] == 1
    assert ev["source"] == "cold_start"


def test_identity_twins_replay_one_trade():
    for field in ("uuid", "guid", "uid", "reference", "ref",
                  "external_id", "client_order_id",
                  "order_ref", "trade_ref", "position_ref",
                  "ticket_id", "order_number", "trade_number",
                  "signal_id", "candidate_id", "entry_id",
                  "exit_id", "journal_id", "record_id",
                  "row_id", "unique_id", "idempotency_key",
                  "comment_id"):
        ev = kelly_fraction(_rows({field: "same-1"}), cap=0.02)
        assert ev["n"] == 1 and ev["skipped"] == 19, field
        ev = kelly_fraction(_rows({field: 777}), cap=0.02)
        assert ev["n"] == 1 and ev["skipped"] == 19, field
        _earn(lambda i, f=field: {f: f"id-{i}"})
    # Magic/setup/session identity is shared honestly.
    _earn({"magic_number": 4242, "setup_id": "bos",
           "session_id": "s1"})


def test_population_twins_pool():
    for field, a, b in (
            ("account_id", "demo1", "live1"),
            ("user_id", "u1", "u2"),
            ("trader_id", "t1", "t2"),
            ("trader", "alice", "bob"),
            ("owner_id", "o1", "o2"), ("owner", "o1", "o2"),
            ("desk", "d1", "d2"), ("portfolio", "p1", "p2"),
            ("fund", "f1", "f2"), ("wallet", "w1", "w2"),
            ("login", "111", "222"),
            ("mt5_login", "111", "222"),
            ("currency_pair", "EURUSD", "XAUUSD"),
            ("currency_code", "EUR", "USD"),
            ("quote_currency", "EUR", "USD"),
            ("base_currency", "EUR", "USD"),
            ("account_currency", "EUR", "USD"),
            ("margin_currency", "EUR", "USD"),
            ("profit_currency", "EUR", "USD"),
            ("symbol_name", "EURUSD", "XAUUSD"),
            ("pair_name", "EURUSD", "XAUUSD"),
            ("instrument_name", "EURUSD", "XAUUSD"),
            ("asset", "EURUSD", "XAUUSD"),
            ("product", "eurusd", "xauusd"),
            ("contract", "EURUSD", "XAUUSD"),
            ("strategy_id", "s1", "s2"),
            ("playbook_id", "p1", "p2"),
            ("sleeve_id", "s1", "s2"),
            ("environment_name", "demo", "live"),
            ("phase_name", "demo", "live"),
            ("mode_name", "demo", "live"),
            ("source_name", "backtest", "mt5"),
            ("data_source", "backtest", "mt5"),
            ("origin", "backtest", "live"),
            ("feed", "demo", "live"),
            ("channel", "demo", "live")):
        ev = kelly_fraction(
            _rows(lambda i, f=field, a=a, b=b:
                  {f: a if i % 2 else b}), cap=0.02)
        assert ev["n"] == 10 and ev["skipped"] == 10, field
        _earn({field: b})


def test_foreign_timestamps_future_skip():
    future = time.time() + 86400 * 365
    for field in ("epoch", "unix_time", "timestamp_ms",
                  "close_timestamp", "exit_epoch",
                  "event_time", "finish_time", "closed_epoch",
                  "close_epoch", "epoch_ms", "unix", "time_ms",
                  "ts_ms", "close_ts_ms", "when_closed",
                  "moment", "instant", "datetime_utc",
                  "utc_time", "gmt_time", "server_time",
                  "broker_time"):
        _cold({field: future})
        _earn({field: 1700000000})
    for val in ("Fri, 01 Jan 2099 00:00:00 GMT",
                "2099-W01-1", "2099-001", "2099.01.01",
                80000, 157469184000000000,
                Decimal(str(int(future))),
                Fraction(int(future), 1),
                str(int(future)), "+365d", "next year"):
        _cold({"closed_on": val})
        _cold({"ts": val})
    _earn({"closed_on": "2020-01-01", "ts": 1700000000,
           "epoch": 1700000000, "server_time": 1700000000})


def test_verdict_word_shapes():
    for word in ("defeat", "defeated", "beaten", "wipeout",
                 "busted", "tanked", "ssol", "in the red",
                 "red ink", "below water", "gave it back",
                 "isn't profitable", "isnt profitable",
                 "wasn't a win", "didn't win", "cannot win",
                 "no longer profitable",
                 "not not a loss"):
        _cold({"reason": word})
        _cold({"notes": word})
    # Double negation cancels: a win claim over a win earns,
    # over a loss it dissents.
    for word in ("not not profitable", "not not a win",
                 "never not profitable"):
        _earn({"reason": word})
        ev = kelly_fraction(_rows({"reason": word}, r=-1.0),
                            cap=0.02)
        assert ev["n"] == 0, word
    _earn({"notes": "in the green", "reason": "tp"})


def test_decimal_hairs_fail_closed():
    _cold({"amount_lost": Decimal("1e-400")})
    _cold({"pnl": Decimal("-1e-400")})
    _cold({"pnl": Fraction(-1, 10 ** 400)})
    _cold({"net_r": Decimal("-1e-400")})
    _cold(override=[{"r_net": Decimal("-1e-400"),
                     "alert_id": f"a-{i}"} for i in range(20)])
    ev = kelly_fraction(
        _rows(), cap=Decimal("0.01999999999999999999"))
    assert ev["fraction"] < 0.02
    _earn({"amount_lost": Decimal(0), "pnl": Decimal(20)})


def test_secret_tails_not_retained_in_caches():
    sizing._FIELD_KIND_CACHE.clear()
    sizing._KEY_CLASS_CACHE.clear()
    sizing._WORD_CLASS_CACHE.clear()
    sizing._canon_variants_exact.cache_clear()
    tails = ("x_sk_live_abcdefghij", "a_ghp_abcdefghijklmnop",
             "zzAKIAIOSFODNN7EXAMPLE",
             "fencing_abcdefghijklmnop",
             "tok_abcdefghijklmnopqr",
             "abc123def456ghi789jkl0",
             "skliveabcdefghijklmnop")
    for tail in tails:
        _earn({tail: 1})
        _earn({"fencing_token": tail})
        _earn({"notes": tail})
    for tail in tails:
        assert tail not in sizing._FIELD_KIND_CACHE, tail
        assert tail not in sizing._KEY_CLASS_CACHE, tail
        assert (tail, True) not in sizing._WORD_CLASS_CACHE
        assert (tail, False) not in sizing._WORD_CLASS_CACHE
    # Honest names still cache (perf shape unchanged).
    _earn({"was_profitable": True})
    assert "was_profitable" in sizing._FIELD_KIND_CACHE


def test_composed_rehearsal():
    rows = _rows(lambda i: {
        "ticket": 100 + i, "exit": 2650.0, "reason": "tp",
        "pnl_money": 20.0, "status": "closed",
        "session_id": "s1", "planned_targets": [2700.0],
        "meta": {"phase": "live"}}, n=19)
    bad = {"r_net": 2.0, "alert_id": "bad",
           "uuid": "same-1",
           "meta": '{"r_net": 2.0, "r_net": -1.0}',
           "epoch": time.time() + 86400 * 365}
    ev = kelly_fraction(rows + [bad], cap=0.02)
    assert ev["n"] == 19 and ev["skipped"] == 1
    assert ev["source"] == "cold_start"
    assert ev["fraction"] == pytest.approx(0.01)
    good = {"r_net": 2.0, "alert_id": "good", "exit": 2650.0,
            "reason": "tp", "pnl_money": 20.0,
            "status": "closed", "session_id": "s1",
            "planned_targets": [2700.0],
            "meta": {"phase": "live"}}
    ev = kelly_fraction(rows + [good], cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    assert ev["fraction"] == pytest.approx(0.02)
