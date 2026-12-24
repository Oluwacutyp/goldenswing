"""Risk round13 slice B: runner/startup/callback send-gate.

New dress beyond risk12b: confusable-script twins
(Cherokee/Coptic/Armenian/Canadian/IPA) and invisible-tag
letters spelling halted/trade_mode/is_demo beside proven
demo fields placed at gated/callback/startup boundaries;
encoded plain-phrase dissent (atbash/rot13/reversed/
base32/base64/hex/quoted-printable "account is real") in a
note placed everywhere, encoded/duplicate-key JSON kv
dissent placed at callback/startup (atbash/QP at gated);
a callback inside place_order arming cfg.allow_live (and
loosening a tightened cap) armed the NEXT send on a real
account; confusable/tag secret labels and atbash/QP
parenthetical dress leaked the multiword tail through
runner/callback/startup/isolated/worker scrubbers.
Honest dress (demo note, encoded demo note, session_*/
pin_bar/margin_*/currency_* fields, token_count,
fencing_token, sweep_index, planned_targets, stop_loss,
"Real Trader") must keep placing/surviving, explicit
allow_live at construction must still reach the gate, and
the demo-only default stays absolute.
"""
import base64
import codecs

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
from goldenswing.execution import callbacks as _cb_mod
from goldenswing.execution import mt5_isolated as _iso
from goldenswing.execution import mt5_runner as _mr
from goldenswing.execution import mt5_worker as _wk
from goldenswing.execution import startup_gate as _sg
from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import MT5RunnerConfig

WORDS = " ".join(  # noqa: FLY002 - runtime-assembled
    ("blue", "river", "stone", "falcon"))


def _cb(tmp_path, extra):
    ex = _Exec(_acct_obj(**extra))
    h = _handler(tmp_path, ex)
    return ex, h.handle(AlertAction.EXECUTE, _alert())


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if "a" <= c <= "z"
        else chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in text)


# ------------------------------------- composed rehearsal
def test_composed_honest_real_halt_cap(tmp_path):
    r = _runner(tmp_path, acct=dict(GOOD, note="demo account"))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    # Real account refuses named, no second dispatch.
    r.feed.account_state = lambda: dict(GOOD, trade_mode=2)
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-2"))
    assert res.ok is False and len(r.executor.orders) == 1
    assert "demo" in res.message.lower()
    # Unknown mode refuses too.
    r.feed.account_state = lambda: dict(GOOD, trade_mode=7)
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-3"))
    assert res.ok is False and len(r.executor.orders) == 1
    # Cap + halt named guards on the demo account again.
    r.feed.account_state = lambda: dict(GOOD)
    r.executor._positions = [_pos(1), _pos(2)]
    r.executor._pendings = [_pend(3)]
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-4"))
    assert res.ok is False
    assert res.reason_code == "path.max_positions"
    r.executor._positions = []
    r.executor._pendings = []
    r.guards.note_balance(10000.0)
    r.guards.note_equity(8000.0, balance=10000.0)
    assert r.guards.halted is True
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-5"))
    assert res.ok is False and res.reason_code == "path.halt"
    assert len(r.executor.orders) == 1


def test_take_only_after_dispatch(tmp_path):
    # A refused dispatch never narrates a fill/TAKE.
    ex = _Exec()
    ex.place_order = lambda request: OrderResult(
        False, message="broker rejected")
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == []
    assert "TAKE" not in out and "filled" not in out.lower()


# --------------------------- confusable / invisible twins
_TWINS = [
    {"\u13bbalted": True},            # Cherokee H
    {"h\u2c81lted": True},            # Coptic a
    {"halt\u0565d": True},            # Armenian e
    {"trade_m\u2c9fde": 2},           # Coptic o
    {"is_d\u2c89mo": False},          # Coptic e
    {"is_\u1401emo": False},          # Canadian e
    {"\u140balted": True},            # Canadian a
    {"halt\u0259d": True},            # IPA schwa
    {"halt\U000e0065d": True},        # invisible tag e
    {"halted\ufe0f": True},           # variation selector
    {"\u202ehalted": True},           # bidi control
    {"d\u2c89mo": False},
    {"h\u0561lted": True},            # Armenian a
    {"note": "h\u2c81lted"},          # phrase in costume
    {"note": "account is re\u2c81l"},
    {"note": "halt\U000e0065d"},
]


@pytest.mark.parametrize("extra", _TWINS)
def test_gated_confusable_twin_refuses(tmp_path, extra):
    r = _runner(tmp_path, acct=dict(GOOD, **extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], extra


@pytest.mark.parametrize("extra", _TWINS)
def test_callback_confusable_twin_refuses(tmp_path, extra):
    ex, out = _cb(tmp_path, extra)
    assert "refused" in out and ex.orders == [], extra


@pytest.mark.parametrize("extra", _TWINS)
def test_startup_confusable_twin_blocks(tmp_path, extra):
    verdict = _gate(tmp_path, _Exec(dict(GOOD, **extra)))
    assert verdict.ready is False, extra


def test_startup_getattr_halted_blocks(tmp_path):
    class Acct:
        balance = 10000.0
        equity = 10000.0
        free_margin = 10000.0
        currency = "USD"
        trade_mode = 0
        login = 111

        def __getattr__(self, name):
            if name == "halted":
                return True
            raise AttributeError(name)

    assert _gate(tmp_path, _Exec(Acct())).ready is False


# --------------------------------- encoded phrase dissent
_PHRASE = "account is real"
_ENCODED_PHRASES = [
    _atbash(_PHRASE),
    codecs.encode(_PHRASE, "rot_13"),
    _PHRASE[::-1],
    base64.b32encode(_PHRASE.encode()).decode(),
    base64.b64encode(_PHRASE.encode()).decode(),
    _PHRASE.encode().hex(),
    "account=20is=20real",
    "account%20is%20real",
    _atbash("halted"),
    codecs.encode("do not trade", "rot_13"),
]


@pytest.mark.parametrize("note", _ENCODED_PHRASES)
def test_gated_encoded_phrase_refuses(tmp_path, note):
    r = _runner(tmp_path, acct=dict(GOOD, note=note))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], note


@pytest.mark.parametrize("note", _ENCODED_PHRASES)
def test_callback_encoded_phrase_refuses(tmp_path, note):
    ex, out = _cb(tmp_path, {"note": note})
    assert "refused" in out and ex.orders == [], note


@pytest.mark.parametrize("note", _ENCODED_PHRASES)
def test_startup_encoded_phrase_blocks(tmp_path, note):
    verdict = _gate(
        tmp_path, _Exec(dict(GOOD, note=note)))
    assert verdict.ready is False, note


# ------------------------------ encoded / duplicate kv
_KV = "trade_mode=2"
_ENCODED_KV = [
    _atbash(_KV),
    codecs.encode(_KV, "rot_13"),
    _KV[::-1],
    base64.b32encode(_KV.encode()).decode(),
    base64.b64encode(_KV.encode()).decode(),
    _KV.encode().hex(),
    "trade_mode=3D2",
    '{"trade_mode":0,"trade_mode":2}',
    '{"halted":false,"halted":true}',
    _atbash('{"trade_mode":2}'),
]


@pytest.mark.parametrize("note", _ENCODED_KV)
def test_gated_encoded_kv_refuses(tmp_path, note):
    r = _runner(tmp_path, acct=dict(GOOD, note=note))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == [], note


@pytest.mark.parametrize("note", _ENCODED_KV)
def test_callback_encoded_kv_refuses(tmp_path, note):
    ex, out = _cb(tmp_path, {"note": note})
    assert "refused" in out and ex.orders == [], note


@pytest.mark.parametrize("note", _ENCODED_KV)
def test_startup_encoded_kv_blocks(tmp_path, note):
    verdict = _gate(
        tmp_path, _Exec(dict(GOOD, note=note)))
    assert verdict.ready is False, note


# --------------------- callback arming the next send
def test_callback_cannot_arm_allow_live_next_send(tmp_path):
    r = _runner(tmp_path)
    orig = r.executor.place_order

    def place(request):
        r.cfg.allow_live = True
        return orig(request)

    r.executor.place_order = place
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    r.executor.place_order = orig
    r.feed.account_state = lambda: dict(GOOD, trade_mode=2)
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-9"))
    assert res.ok is False and len(r.executor.orders) == 1, (
        res.message)


def test_explicit_allow_live_at_construction_reaches_gate(
        tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False, allow_live=True)
    assert cfg.allow_live is True
    from types import SimpleNamespace as NS

    from goldenswing.execution.mt5_runner import MT5Runner
    ex = _Exec()
    feed = NS(
        account_state=lambda: dict(GOOD, trade_mode=2),
        order_margin=lambda **k: 4.0)
    runner = MT5Runner(cfg, feed=feed, executor=ex)
    runner._last_tick = {"mid": 2000.0, "bid": 1999.85,
                         "ask": 2000.15, "spread": 0.30}
    runner._send_alert = lambda *a, **k: None
    res = runner._place_order_gated(ex, _req())
    assert res.ok is True and len(ex.orders) == 1, res.message
    # Disarming after construction still binds (fail-closed).
    cfg.allow_live = False
    res = runner._place_order_gated(
        ex, _req(alert_id="MT5-fvg_midline-8"))
    assert res.ok is False and len(ex.orders) == 1


def test_callback_cannot_loosen_tightened_cap(tmp_path):
    r = _runner(tmp_path)
    r.guards.cfg.max_positions = 1
    r.executor._positions = [_pos(1)]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    # Callback loosens the tightened cap; next send judged
    # under the tightened cap, never the loosened one.
    r.guards.cfg.max_positions = 3
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-7"))
    assert res.ok is False and r.executor.orders == [], (
        res.message)


def test_callback_handler_cannot_loosen_tightened_cap(
        tmp_path):
    ex = _Exec(positions=[_pos(1, magic=260101)])
    h = _handler(tmp_path, ex)
    h.guards.cfg.max_positions = 1
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []
    h.guards.cfg.max_positions = 3
    out = h.handle(AlertAction.EXECUTE, _alert("A2"))
    assert "refused" in out and ex.orders == [], out


# --------------------------------------- secret dress
_SECRET_DRESS = [
    "p\u2c81ssword is {s}",
    "pass\U000e0077ord is {s}",
    "p\u13bbassword is {s}",
    "password\ufe0f is {s}",
    "passw\u0585rd is {s}",
    "password (atbash) is {s}",
    "password (quoted-printable) is {s}",
]


@pytest.mark.parametrize("dress", _SECRET_DRESS)
def test_secret_dress_never_leaks(dress):
    text = dress.format(s=WORDS)
    outs = [
        _iso._scrub_text(text),
        _wk._scrub_error(text, None),
        _sg._redact(text),
        _mr._redact_secret_dress(text),
        _cb_mod._redact_secret_dress(text),
    ]
    for out in outs:
        for word in WORDS.split():
            assert word not in out, (dress, out)


def test_secret_key_twins_and_honest_keys():
    for key in ("p\u2c81ssword", "pass\U000e0077ord"):
        assert _iso._is_secret_key(key) is True, key
        assert _wk._is_secret_key(key) is True, key
    for key in ("token_count", "fencing_token",
                "session_open", "pin_bar", "sweep_index"):
        assert _iso._is_secret_key(key) is False, key
        assert _wk._is_secret_key(key) is False, key


def test_honest_secret_prose_survives_scrubbers():
    text = ("token_count=3 session_open pin_bar "
            "fencing_token sweep_index planned_targets "
            "margin_level=500 currency_digits=2 "
            "stop_loss=1990 ticket 9001")
    for out in (_iso._scrub_text(text),
                _wk._scrub_error(text, None),
                _sg._redact(text)):
        assert "token_count=3" in out, out
        assert "pin_bar" in out, out
        assert "stop_loss=1990" in out, out


# ----------------------------------------- honest dress
@pytest.mark.parametrize("extra", [
    {"note": "demo account, all good"},
    {"note": base64.b64encode(b"demo account").decode()},
    {"note": codecs.encode("demo account", "rot_13")},
    {"note": _atbash("demo account")},
    {"name": "Real Trader"},
    {"status": "ready"},
    {"flags": ["session_london", "pin_bar"]},
    {"meta": {"session": "london", "margin_level": 500.0,
              "sweep_index": 3,
              "planned_targets": [2030.0]}},
    {"halted": False},
    {"margin_level": 500.0, "currency_digits": 2,
     "margin_so_mode": 0, "session_score": 1.0,
     "token_count": 3, "fencing_token": 7},
])
def test_gated_honest_dress_places(tmp_path, extra):
    r = _runner(tmp_path, acct=dict(GOOD, **extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1, (
        extra, res.message)


@pytest.mark.parametrize("extra", [
    {"note": "demo account, all good"},
    {"note": base64.b64encode(b"demo account").decode()},
    {"name": "Real Trader"},
    {"flags": ["session_london", "pin_bar"]},
    {"halted": False},
    {"margin_level": 500.0, "token_count": 3},
])
def test_callback_honest_dress_places(tmp_path, extra):
    ex, out = _cb(tmp_path, extra)
    assert len(ex.orders) == 1, (extra, out)


def test_registry_still_139():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES)
    assert len(PLAYBOOK_NAMES) == 139
