"""Risk round15 slice C: chunked encoded key twins
(b64/hex/b32/b32hex seamed by _ . / : ; |), NATO
alfa/whisky and separated braille key twins must refuse
at both JSON loaders; the demo gates (runner proven-demo
and mt5 trade_mode dissent) refuse chunked/NATO/braille
trade_mode twins and forged genuine_/actual_/official_/
verified_ + demo/connected/healthy/ok/live extras beside
trade_mode=0; honest deque/mappingproxy extras stand;
bare pass/pwd and pass_rate=/pwd_index=/token_count=
secret dress is secret-bearing and redacted, honest
numeric counters stand; atomic_write_json refuses pass
secrets and official_demo/genuine_live mints, writes
honest pwd_index.  Registry stays 139, demo-only
absolute.  Secrets assembled at runtime only.
"""
from __future__ import annotations

import base64
import json
from collections import deque
from types import MappingProxyType
from types import SimpleNamespace as NS

import pytest

from goldenswing import state_io as sio
from goldenswing.alerts.commands import (
    _export_redact,
    _strict_json_loads,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import _is_proven_demo
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

VAL = "".join(["hunter", "2-", "secret", "-x9"])  # noqa: FLY002
SEPS = ("_", ".", "/", ":", ";", "|")
AUTH_PRE = ("genuine", "actual", "official", "verified")
AUTH_SUF = ("demo", "connected", "healthy", "ok", "live")
HONEST = ({"pass_rate": 0.9}, {"pwd_index": 3},
          {"token_count": 5},
          {"official_session": "london"},
          {"actual_volume": 0.10})

_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO["_"] = "underscore"
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_BRAILLE["_"] = "⠸"


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


def _twin_keys(field):
    keys = [_chunk(e, s) for e in _enc(field) for s in SEPS]
    keys += [_nato(field, s) for s in (" ", "-", "_")]
    keys += [_braille(field, s) for s in
             ("", " ", ".", "|", ":", ";", "/", "_", "-")]
    return keys


# ------------------------------------------------------- loaders
def test_chunked_nato_braille_key_twins_refuse_load():
    for field, value in (("halted", True),
                         ("allow_live", True),
                         ("trade_mode", 2)):
        for key in _twin_keys(field):
            doc = json.dumps({field: value, key: value})
            with pytest.raises(ValueError):
                sio.loads_state_json(doc)
            with pytest.raises(ValueError):
                _strict_json_loads(doc)
    honest = {}
    for extra in HONEST:
        honest.update(extra)
    assert sio.loads_state_json(json.dumps(honest)) == honest
    assert _strict_json_loads(json.dumps(honest)) == honest


# ----------------------------------------------------- demo gate
def _acct(extra):
    acct = NS(trade_mode=0, login=123, connected=True,
              currency="USD", balance=1000.0, equity=1000.0,
              free_margin=1000.0, leverage=100, server="s",
              company="c", name="n", margin_mode=0,
              trade_allowed=True, trade_expert=True)
    for key, value in extra.items():
        setattr(acct, key, value)
    return acct


def test_demo_gates_refuse_dressed_twins_and_forged():
    base = {"trade_mode": 0, "login": 123,
            "connected": True}
    assert _is_proven_demo(dict(base)) is True
    assert _is_proven_demo({**base, "trade_mode": 2}) \
        is False
    assert MT5Executor._trade_mode_dissent(_acct({})) \
        is False
    for key in _twin_keys("trade_mode"):
        assert _is_proven_demo({**base, key: 2}) is False, key
        assert MT5Executor._trade_mode_dissent(
            _acct({key: 2})) is True, key
    for pre in AUTH_PRE:
        for suf in AUTH_SUF:
            key = f"{pre}_{suf}"
            assert _is_proven_demo(
                {**base, key: True}) is False, key
            assert MT5Executor._trade_mode_dissent(
                _acct({key: True})) is True, key
    honest_extras = list(HONEST) + [
        {"meta": deque(["session"])},
        {"meta": deque([{"session_label": "london"}])},
        {"meta": MappingProxyType(
            {"session_label": "london"})},
        {"note": deque(["london"])},
        {"detail": MappingProxyType({"session": "london"})},
    ]
    for extra in honest_extras:
        assert _is_proven_demo({**base, **extra}) is True, \
            extra
        assert MT5Executor._trade_mode_dissent(
            _acct(extra)) is False, extra
    # Dressed dissent inside honest containers still binds.
    for extra in ({"meta": deque(["trade_mode=2"])},
                  {"meta": MappingProxyType(
                      {"official_ok": True})}):
        assert MT5Executor._trade_mode_dissent(
            _acct(extra)) is True, extra


# -------------------------------------------------------- secret
def test_pass_dress_secret_bearing_and_redact():
    for text in (f"pass {VAL}", f"pass is {VAL}",
                 f"pwd {VAL}", f"pass_rate={VAL}",
                 f"pwd_index={VAL}", f"token_count={VAL}"):
        assert sio.secret_bearing({"note": text}) is True, \
            text
        assert VAL not in _export_redact(text), text
    for text in ("pass_rate=0.9", "pass_rate is 0.9",
                 "pwd_index=3", "pwd_index 3",
                 "token_count=5", "official_session london",
                 "actual_volume 0.1"):
        assert sio.secret_bearing({"note": text}) is False, \
            text
        assert _export_redact(text) == text, text
    for extra in HONEST:
        assert sio.secret_bearing(dict(extra)) is False, extra
    for key in ("pass_rate", "pwd_index", "token_count"):
        assert sio.secret_bearing({key: VAL}) is True, key
    for value in ({"meta": deque([f"pass {VAL}"])},
                  {"meta": MappingProxyType(
                      {"note": f"pass {VAL}"})}):
        assert sio.secret_bearing(value) is True, value
    for value in ({"meta": deque(["session"])},
                  {"meta": MappingProxyType(
                      {"session_label": "london"})}):
        assert sio.secret_bearing(value) is False, value


# -------------------------------------------------------- atomic
def test_atomic_write_json_pass_and_forged_mints(tmp_path):
    path = tmp_path / "state.json"
    for obj in ({"note": f"pass {VAL}"},
                {"note": f"pass_rate={VAL}"},
                {"official_demo": True},
                {"genuine_live": True},
                *({f"{p}_{s}": True}
                  for p in AUTH_PRE for s in AUTH_SUF)):
        with pytest.raises(ValueError):
            sio.atomic_write_json(path, obj)
        assert not path.exists(), obj
    for extra in HONEST:
        sio.atomic_write_json(path, dict(extra))
        assert json.loads(
            path.read_text(encoding="utf-8")) == extra


def test_registry_139():
    assert len(PLAYBOOK_NAMES) == 139
