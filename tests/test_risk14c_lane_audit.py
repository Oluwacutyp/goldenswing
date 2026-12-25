"""Risk round14 slice C: demo-gate interplay / risk state
persistence+exports.

Beyond round13 (preflight/monitor/reporting/reset): halt
state save/load twins in encoded dress (base64/hex/base32
``halted=false`` beside ``allow_live``, rot13/atbash twins in
the export strict parse), dressed demo ``trade_mode`` twins
(encoded/prefixed keys and KV dissent beside a proven demo
0), allow-live pin ratchet disarm surviving pin-attribute /
registry deletion, harvest exporting the LIVE
``mt5_risk_state.json`` (not only the stale legacy file),
reversed/rot13 secret shapes in export redaction and the
state secret seam, and symlink/hardlink write-through pins
(scratch only).  Demo default stays absolute; dressed
governance never arms live; honest vocabulary (registry
names, token_count, pin_bar, session_*, fencing_token,
margin_*, stop_loss, <redacted>) survives every expansion.
"""
import base64
import codecs
import json
import os
from types import SimpleNamespace as NS

import pytest

from goldenswing import state_io
from goldenswing.alerts import commands as cmd
from goldenswing.execution import mt5 as mt5_mod
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

SECRET = "".join(["sk", "-live-", "A1b2C3d4",  # noqa: FLY002
                  "E5f6G7h8", "I9j0K1l2"])


def _b64(text):
    return base64.b64encode(text.encode()).decode()


# ---------------- halt state twins: encoded halted=false
@pytest.mark.parametrize("twin_key", [
    _b64("halted"),                       # base64
    b"halted".hex(),              # hex
    base64.b32encode(b"halted").decode(),  # base32
    "h=61lted",                           # quoted-printable
    "unygrq",                             # rot13
    "szogvw",                             # atbash
    "detlah",                             # reversed
])
def test_encoded_halted_false_twin_never_loads(twin_key):
    text = json.dumps({"halted": True, "allow_live": True,
                       twin_key: False})
    with pytest.raises(ValueError):
        state_io.loads_state_json(text)
    with pytest.raises(ValueError):
        cmd._strict_json_loads(text)


@pytest.mark.parametrize("twin_key", [
    _b64("allow_live"), "YWxsb3dfbGl2ZQ==",
    codecs.encode("allow_live", "rot_13"),
    _b64("trade_mode"),
    codecs.encode("trade_mode", "rot_13"),
    _b64("consecutive_losses"),
])
def test_encoded_authority_twin_never_loads(twin_key):
    plain = {"allow_live": False, "trade_mode": 0,
             "consecutive_losses": 6}
    text = json.dumps(dict(plain, **{twin_key: True}))
    with pytest.raises(ValueError):
        state_io.loads_state_json(text)


def test_honest_state_and_names_survive_load():
    state = {"halted": False, "consecutive_losses": 1,
             "token_count": 5, "pin_bar": True,
             "session_open": "09:00", "fencing_token": 7,
             "margin_level": 200.0, "stop_loss": 2.6,
             "trade_mode": 0, "allow_live": False}
    assert state_io.loads_state_json(
        json.dumps(state)) == state
    assert cmd._strict_json_loads(json.dumps(state)) == state
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert cmd._export_redact(name) == name, name
        assert not state_io.secret_bearing({"note": name}), name


# ---------------- symlink / hardlink write-through (scratch)
def test_atomic_write_never_through_final_symlink_or_hardlink(
        tmp_path):
    target = tmp_path / "victim.json"
    target.write_text("ORIGINAL", encoding="utf-8")
    link = tmp_path / "mt5_risk_state.json"
    link.symlink_to(target)
    state_io.atomic_write_text(link, '{"halted": true}')
    assert target.read_text(encoding="utf-8") == "ORIGINAL"
    assert not link.is_symlink()
    assert json.loads(link.read_text(
        encoding="utf-8")) == {"halted": True}
    hard = tmp_path / "hard.json"
    os.link(target, hard)
    state_io.atomic_write_text(hard, '{"halted": true}')
    assert target.read_text(encoding="utf-8") == "ORIGINAL"


def test_quarantine_symlink_never_moves_target(tmp_path):
    target = tmp_path / "victim.json"
    target.write_text("ORIGINAL", encoding="utf-8")
    link = tmp_path / "mt5_risk_state.json"
    link.symlink_to(target)
    state_io.quarantine(link)
    assert target.read_text(encoding="utf-8") == "ORIGINAL"


# ---------------- dressed demo trade_mode
def _acct(**kw):
    fields = {
        "balance": 1000.0, "equity": 1000.0, "free_margin": 900.0,
        "currency": "USD", "connected": True, "login": 123456,
        "leverage": 100, "trade_mode": 0, "trade_allowed": True,
        "trade_expert": True, "server": "Srv", "company": "Co",
        "name": "n", "margin_mode": 2}
    fields.update(kw)
    return NS(**fields)


def test_honest_demo_still_proven():
    assert MT5Executor(None)._demo_refusal(_acct()) is None


@pytest.mark.parametrize("extra", [
    {"account_trade_mode": 2},
    {"trade_mode_value": 2},
    {"tradeMode2": 2},
    {_b64("trade_mode"): 2},
    {codecs.encode("trade_mode", "rot_13"): 2},
    {"edom_edart": 2},
    {"note": "trade_mode=2 real account"},
    {"note": "trade-mode: 1 contest"},
    {"note": _b64("trade_mode=2")},
])
def test_dressed_trade_mode_dissent_never_proves_demo(extra):
    refusal = MT5Executor(None)._demo_refusal(_acct(**extra))
    assert refusal is not None, extra
    assert refusal.reason_code == "order.not_demo"


@pytest.mark.parametrize("mode", [
    2, 1, "0", 0.0, False, None, "demo",
])
def test_dressed_trade_mode_value_never_proves_demo(mode):
    refusal = MT5Executor(None)._demo_refusal(
        _acct(trade_mode=mode))
    assert refusal is not None, mode


def test_executor_registry_deletion_never_arms_live():
    ex = MT5Executor(None)
    ex.allow_live = True
    ex._allow_live_pinned = True
    assert ex._demo_refusal(
        _acct(trade_mode=2)) is not None
    mt5_mod._EXECUTOR_PINS.pop(ex, None)
    # Registry gone: the attribute mirror is not authority —
    # demo-only default is absolute again.
    assert ex._demo_refusal(
        _acct(trade_mode=2)) is not None
    assert ex._demo_refusal(_acct()) is None


def test_explicit_allow_live_executor_still_reaches_gate():
    ex = MT5Executor(None, allow_live=True)
    assert ex._demo_refusal(_acct(trade_mode=2)) is None
    ex.allow_live = False  # disarm still binds
    assert ex._demo_refusal(
        _acct(trade_mode=2)) is not None


# ---------------- allow-live pin ratchet disarm
def _bare_runner(allow_live):
    runner = object.__new__(MT5Runner)
    runner.cfg = NS(allow_live=allow_live)
    runner._allow_live_pin13 = allow_live is True
    return runner


def test_runner_pin_delete_never_rearms_after_disarm():
    runner = _bare_runner(True)
    assert runner._allow_live_effective() is True
    runner.cfg.allow_live = False
    assert runner._allow_live_effective() is False
    runner.cfg.allow_live = True
    assert runner._allow_live_effective() is False
    del runner._allow_live_pin13
    assert runner._allow_live_effective() is False
    runner.cfg = NS(allow_live=True)  # cfg swap neither
    assert runner._allow_live_effective() is False


def test_runner_pin_delete_never_arms_demo_default():
    runner = _bare_runner(False)
    assert runner._allow_live_effective() is False
    runner.cfg.allow_live = True
    assert runner._allow_live_effective() is False
    del runner._allow_live_pin13
    assert runner._allow_live_effective() is False


def test_runner_explicit_allow_live_still_effective():
    runner = _bare_runner(True)
    assert runner._allow_live_effective() is True
    assert runner._allow_live_effective() is True


# ---------------- risk exports: live state + redaction
def test_harvest_exports_live_mt5_risk_state(tmp_path):
    (tmp_path / "trade_journal.jsonl").write_text(
        '{"type": "note"}\n', encoding="utf-8")
    (tmp_path / "risk_state.json").write_text(
        '{"halted": false}', encoding="utf-8")
    (tmp_path / "mt5_risk_state.json").write_text(
        '{"halted": true}', encoding="utf-8")
    ctx = NS(journal_path=str(tmp_path / "trade_journal.jsonl"))
    _data_dir, candidates = cmd._harvest_candidates(ctx)
    names = [p.name for p in candidates]
    assert "mt5_risk_state.json" in names, names
    state_names = [p.name for p in
                   cmd._harvest_filter(candidates, "state")]
    assert "mt5_risk_state.json" in state_names, state_names


@pytest.mark.parametrize("dressed", [
    SECRET,
    SECRET[::-1],
    codecs.encode(SECRET, "rot_13"),
    _b64(SECRET),
    base64.b32encode(SECRET.encode()).decode(),
    SECRET.encode().hex(),
    "token=" + SECRET,
])
def test_export_redaction_secret_dress_never_leaks(dressed):
    out = cmd._export_redact("note " + dressed)
    assert SECRET not in out
    assert dressed not in out
    assert state_io.secret_bearing({"note": dressed})


def test_export_redaction_honest_names_survive():
    text = ("token_count 5 pin_bar 3 session_open 09:00 "
            "fencing_token 7 margin_level 200 stop_loss 2.6 "
            "halted false allow_live false <redacted>")
    assert cmd._export_redact(text) == text
    assert not state_io.secret_bearing({"note": text})
