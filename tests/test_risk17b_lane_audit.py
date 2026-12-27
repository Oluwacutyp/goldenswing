"""Risk round17b: transformed secret head + nested config.

A caesar/reversed password label read clean to the
secret judge and sealed_<caesar pass> leaked through
display cleaning.  A tighter limit stated in a nested
config container/object/descriptor (meta dict/list/
object, sealed dict, value object beside other fields)
governed at the looser calibrated default.  Honest
secret telemetry stands; looser nested never loosens.
"""
import codecs
import json
from datetime import date

import pytest

from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    _clean_display,
    _exec16_secret_hit,
)

TODAY = date(2026, 12, 16)
SECRET = "".join(["hun", "ter2", "xyz99"])  # noqa: FLY002


def _raw(**over):
    raw = {"day": "2026-12-16",
           "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51",
           "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, cfg=None):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    return RiskGuards(path, cfg, today_fn=lambda: TODAY)


def _check(g, open_count=0):
    return g.check_new_trade(
        balance=10_000.0, open_risk_money=0.0,
        new_risk_money=10.0, open_count=open_count)


def _caesar(text, shift=1):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97) for c in text)


_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


@pytest.mark.parametrize("label", [
    _caesar("password"), _caesar("password", 3),
    "password".translate(_ATBASH), "password"[::-1],
    codecs.encode("password", "rot_13"),
    _caesar("pass"), "sealed_" + _caesar("pass"),
    "accepted_" + _caesar("password", 5)])
def test_transformed_secret_label_binds(label):
    text = f"{label}={SECRET}"
    assert _exec16_secret_hit(text)
    assert SECRET not in _clean_display(
        f"note {text} end")


def test_honest_secret_telemetry_stands():
    for note in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "sealed_volume=3",
                 "registered_agent=x"):
        assert _clean_display(note) == note
        assert not _exec16_secret_hit(note)


class _Obj:
    pass


@pytest.mark.parametrize("extra", [
    {"meta": {"sealed_max_positions": 1}},
    {"meta": {"max_positions": 1}},
    {"meta": [{"sealed_max_positions": 1}]},
    {"sealed": {"max_positions": 1}},
    {"telemetry": {"inner": {"max_positions": 1}}},
])
def test_nested_stored_config_tighter_binds(
        tmp_path, extra):
    cfg = RiskConfig()
    cfg.__dict__.update(extra)
    assert not _check(_g(tmp_path, cfg), 1).allowed
    assert _check(_g(tmp_path, cfg), 0).allowed


def test_nested_object_config_tighter_binds(tmp_path):
    obj = _Obj()
    obj.sealed_max_positions = 1
    cfg = RiskConfig()
    cfg.__dict__["meta"] = obj
    assert not _check(_g(tmp_path, cfg), 1).allowed
    value = _Obj()
    value.sealed_max_positions = 1
    value.other = 2
    cfg = RiskConfig()
    cfg.max_positions = value
    assert not _check(_g(tmp_path, cfg), 1).allowed


def test_descriptor_meta_config_tighter_binds(tmp_path):
    class Cfg(RiskConfig):
        @property
        def meta(self):
            return {"sealed_max_positions": 1}

    assert not _check(_g(tmp_path, Cfg()), 1).allowed
    assert _check(_g(tmp_path, Cfg()), 0).allowed


def test_nested_looser_config_never_loosens(tmp_path):
    cfg = RiskConfig()
    cfg.__dict__["meta"] = {"sealed_max_positions": 99}
    assert not _check(_g(tmp_path, cfg), 3).allowed
    assert _check(_g(tmp_path, cfg), 2).allowed
