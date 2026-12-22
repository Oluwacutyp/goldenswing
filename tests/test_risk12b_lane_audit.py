"""Risk round12 slice B: runner/startup/callback send-gate.

New dress beyond risk11b: plain-English PHRASE dissent beside
proven demo/healthy fields ("account is real", "not a demo",
"halted", "do not trade", "kill switch on" in note/message/
status/warning), nested meta/detail/account wrappers
contradicting the judged row, generator/set dissent dropped,
halt/kill synonym fields and currency twins (currencies/ccy)
placing, a flip during the LAST book read at both send
boundaries (stale snapshot sent), max_positions loosened by
callback between guard check and send, kill-file plain
phrases ("kill switch on", "halt trading", "STOP NOW",
"halted.txt") beside the guards' KILL placing, huge-int
margin_level/leverage at the callback, and a multiword
plain-phrase secret leaking its tail through refusal text.
Honest dress (demo note, "Real Trader" name, ready status,
session flags, currencies=USD, halted=False, honest kill
neighbours, token_count, password-policy prose) must keep
placing — overreach refusing honest sends is a bug.
"""
from types import SimpleNamespace as NS

import pytest
from test_risk11b_lane_audit import (
    GOOD,
    _acct_obj,
    _alert,
    _Exec,
    _gate,
    _handler,
    _pend,
    _pos,
    _req,
    _runner,
)

from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution.executor import OrderResult

WORDS = " ".join(  # noqa: FLY002 - runtime-assembled
    ("blue", "river", "stone", "falcon"))


def _cb(tmp_path, extra):
    ex = _Exec(_acct_obj(**extra))
    h = _handler(tmp_path, ex)
    return ex, h.handle(AlertAction.EXECUTE, _alert())


# ------------------------------------- composed rehearsal
def test_composed_phrase_kill_halt_cap_honest(tmp_path):
    r = _runner(tmp_path, acct=dict(GOOD, note="demo account"))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    # Manual naked book fills exposure: exact guard + numbers.
    r.executor._positions = [_pos(1), _pos(2)]
    r.executor._pendings = [_pend(3)]
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-2"))
    assert res.ok is False and len(r.executor.orders) == 1
    assert res.reason_code == "path.max_positions"
    assert "3 slots used of 3" in res.message
    r.executor._positions = []
    r.executor._pendings = []
    (tmp_path / "kill switch on").write_text("owner stop")
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-3"))
    assert res.ok is False and len(r.executor.orders) == 1
    (tmp_path / "kill switch on").unlink()
    r.guards.note_balance(10000.0)
    r.guards.note_equity(8000.0, balance=10000.0)
    assert r.guards.halted is True
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-4"))
    assert res.ok is False and res.reason_code == "path.halt"


def test_composed_callback_retry_halt_and_kill(tmp_path):
    # Halt latching (equity collapsed too) or a kill file
    # landing during a failed first send refuses the retry.
    for mode in ("halt", "kill"):
        sub = tmp_path / mode
        sub.mkdir()
        ex = _Exec()
        h = _handler(sub, ex)
        calls = [0]

        def place(request, mode=mode, calls=calls, ex=ex,
                  h=h, sub=sub):
            calls[0] += 1
            if calls[0] == 1:
                if mode == "halt":
                    ex.acct.equity = 8000.0
                    ex.acct.free_margin = 8000.0
                    h.guards.note_equity(
                        8000.0, balance=10000.0)
                else:
                    (sub / "STOP NOW").write_text("stop")
                return OrderResult(False, message="rejected")
            ex.orders.append(request)
            return OrderResult(True, ticket=1, price=2000.0,
                               volume=request.volume)

        ex.place_order = place
        h.handle(AlertAction.EXECUTE, _alert("R9"))
        out = h.handle(AlertAction.EXECUTE, _alert("R9"))
        assert calls[0] == 1 and ex.orders == [], (mode, out)
        assert "refused" in out


# --------------------------------- phrase / nested dissent
@pytest.mark.parametrize("extra", [
    {"note": "account is real"},
    {"message": "not a demo account"},
    {"status": "halted - do not trade"},
    {"warning": "kill switch on"},
    {"detail": "account is real"},
    {"state": "do not trade"},
    {"status": "real account"},
    {"meta": {"trade_mode": 2}},
    {"meta": {"is_demo": False}},
    {"detail": {"halted": True}},
    {"account": {"note": "real money"}},
    {"wrapper": {"meta": {"live": True}}},
    {"flags": {"halted"}},
    {"halted": True},
    {"do_not_trade": True},
    {"kill_switch": True},
    {"kill_switch_on": "yes"},
    {"trading_halted": True},
    {"is_halted": True},
    {"currencies": "JPY"},
    {"ccy": "JPY"},
])
def test_gated_phrase_nested_dissent_refuses(tmp_path, extra):
    r = _runner(tmp_path, acct=dict(GOOD, **extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], extra


@pytest.mark.parametrize("extra", [
    {"note": "account is real"},
    {"message": "not a demo account"},
    {"status": "halted"},
    {"warning": "kill switch on"},
    {"meta": {"trade_mode": 2}},
    {"detail": {"halted": True}},
    {"account": {"trade_mode": 2}},
    {"wrapper": {"meta": {"live": True}}},
    {"flags": {"halted"}},
    {"halted": True},
    {"do_not_trade": True},
    {"kill_switch_on": True},
    {"currencies": "JPY"},
    {"ccy": "JPY"},
    {"environment": "real account"},
    {"margin_level": 10 ** 400},
    {"leverage": 10 ** 400},
])
def test_callback_phrase_nested_dissent_refuses(tmp_path, extra):
    ex, out = _cb(tmp_path, extra)
    assert "refused" in out and ex.orders == [], extra


def test_generator_dissent_refuses_both(tmp_path):
    ex, out = _cb(tmp_path, {
        "flags": (x for x in ["halted"])})
    assert "refused" in out and ex.orders == []
    r = _runner(tmp_path, acct=dict(
        GOOD, tags=(x for x in ["do not trade"])))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("extra", [
    {"note": "account is real"},
    {"halted": True},
    {"currencies": "JPY"},
    {"ccy": "JPY"},
    {"flags": {"halted"}},
    {"status": "do not trade"},
    {"meta": {"note": "kill switch on"}},
])
def test_startup_phrase_dissent_blocks(tmp_path, extra):
    verdict = _gate(tmp_path, _Exec(dict(GOOD, **extra)))
    assert verdict.ready is False, extra


@pytest.mark.parametrize("extra", [
    {"note": "demo account, all good"},
    {"note": "kill switch off, not halted"},
    {"name": "Real Trader"},
    {"status": "ready"},
    {"flags": ["session_london", "pin_bar"]},
    {"meta": {"session": "london", "margin_level": 500.0}},
    {"detail": {"sweep_index": 3, "planned_targets": [2030.0]}},
    {"currencies": "USD"},
    {"ccy": "usd"},
    {"halted": False},
    {"kill_switch_on": False},
    {"margin_level": 500.0, "currency_digits": 2,
     "margin_so_mode": 0, "session_score": 1.0},
])
def test_gated_honest_phrase_dress_places(tmp_path, extra):
    r = _runner(tmp_path, acct=dict(GOOD, **extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1, (
        extra, res.message)


@pytest.mark.parametrize("extra", [
    {"note": "demo account, all good"},
    {"name": "Real Trader"},
    {"status": "ready"},
    {"flags": ["session_london"]},
    {"currencies": "USD"},
    {"halted": False},
    {"margin_level": 500.0},
])
def test_callback_honest_phrase_dress_places(tmp_path, extra):
    ex, out = _cb(tmp_path, extra)
    assert len(ex.orders) == 1, (extra, out)


# --------------------------------------- last-read TOCTOU
def test_callback_flip_during_last_book_refuses(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    orig = ex.positions
    calls = [0]

    def positions(symbol=None):
        calls[0] += 1
        if calls[0] == 3:      # the final book read
            ex.acct.trade_mode = 2
            ex.acct.free_margin = 0.0
        return orig(symbol)

    ex.positions = positions
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == [], out


def test_gated_flip_during_last_book_refuses(tmp_path):
    acct = dict(GOOD)
    r = _runner(tmp_path, acct=acct)
    orig = r.executor.positions
    calls = [0]

    def positions(symbol=None):
        calls[0] += 1
        if calls[0] == 6:      # final book read, 2nd pass
            acct["trade_mode"] = 2
        return orig(symbol)

    r.executor.positions = positions
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], res


def test_callback_cap_loosened_mid_send_refuses(tmp_path):
    # max_positions=1 judged, callback loosens to 3 during
    # the book read: the judged cap binds the send.
    ex = _Exec(positions=[_pos(1, magic=260101)])
    h = _handler(tmp_path, ex)
    h.guards.cfg.max_positions = 1
    orig = ex.positions

    def positions(symbol=None):
        h.guards.cfg.max_positions = 3
        return orig(symbol)

    ex.positions = positions
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == [], out


def test_gated_cap_loosened_mid_send_refuses(tmp_path):
    r = _runner(tmp_path)
    r.guards.cfg.max_positions = 1
    r.executor._positions = [_pos(1), _pos(2)]
    orig = r.executor.positions

    def positions(symbol=None):
        r.guards.cfg.max_positions = 3
        return orig(symbol)

    r.executor.positions = positions
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# -------------------------------------------- kill phrases
@pytest.mark.parametrize("name", [
    "kill switch on", "halt trading.txt", "STOP NOW",
    "emergency.txt", "no trading", "trading halted",
    "DO_NOT_TRADE_NOW.txt", "stop-trading-now",
    "killswitch_on.txt", "halted.txt", "paused.txt",
    "freeze.txt", "stand down.txt", "abort.txt",
])
def test_kill_phrase_file_refuses_both(tmp_path, name):
    r = _runner(tmp_path)
    (tmp_path / name).write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], name
    (tmp_path / name).unlink()
    ex = _Exec()
    h = _handler(tmp_path, ex)
    (tmp_path / name).write_text("stop")
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == [], name


@pytest.mark.parametrize("name", [
    "stop_loss_notes.txt", "halt_history.json",
    "pause_state.json", "killzone_map.json",
    "emergency_fund_notes.txt", "freeze_frame.png",
])
def test_honest_kill_neighbours_place(tmp_path, name):
    r = _runner(tmp_path)
    (tmp_path / name).write_text("notes")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1, name


def test_kill_phrase_past_scan_bound_refuses(tmp_path):
    # Plain phrase buried past the 8192-entry scan bound:
    # targeted probes must still find it.
    for i in range(8300):
        (tmp_path / f"filler_{i:05d}.log").write_text("x")
    (tmp_path / "STOP NOW").write_text("stop")
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# --------------------------------- plain-phrase secrets
@pytest.mark.parametrize("dress", [
    "password is {s}", "my secret phrase is {s}",
    "seed phrase is {s}", "recovery phrase is {s}",
    "pass code is {s}",
])
def test_plain_phrase_secret_tail_never_rides(tmp_path, dress):
    ex = _Exec()
    ex.place_order = lambda request: OrderResult(
        False, message=dress.format(s=WORDS))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    for word in WORDS.split():
        assert word not in out, dress
        assert all(word not in str(n)
                   for n in h.journal.notes), dress
    r = _runner(tmp_path)
    r._startup_gate_block = dress.format(s=WORDS)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False
    for word in WORDS.split():
        assert word not in res.message, dress


def test_honest_secret_prose_survives(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    h.guards.check_new_trade = lambda **kw: NS(
        allowed=False,
        reason="token_count=3 password policy updated "
               "ticket 9001")
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "token_count=3" in out
    assert "password policy" in out


def test_registry_still_139():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139


# --------------------------------- battery79 absent-mode seam
def test_absent_trade_mode_legacy_seam_places_once(tmp_path):
    # Battery79 root: the stability fingerprint repr()'d
    # _read_account's per-read absent sentinel, so an executor
    # not reporting trade_mode (legacy stub seam: balance +
    # currency only) never stabilised and every honest EXECUTE
    # refused stale.  Absent is stable, not a flip.
    ex = _Exec(NS(balance=10000.0, currency="USD"))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


def test_trade_mode_toggling_present_absent_refuses(tmp_path):
    # The other half: a trade_mode appearing/disappearing on
    # every read is a flip — the fingerprint must keep
    # changing and the send must refuse, never place.
    ex = _Exec()
    reads = [0]

    def account_state():
        reads[0] += 1
        if reads[0] % 2:
            return NS(balance=10000.0, equity=10000.0,
                      free_margin=10000.0, currency="USD",
                      trade_mode=0)
        return NS(balance=10000.0, equity=10000.0,
                  free_margin=10000.0, currency="USD")

    ex.account_state = account_state
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == [], out
    assert "refused" in out
