"""Risk round16a: double-dress births fail closed.

Exec16 single-layer births already bind; composed dress
(base85-of-base85, base64-of-base85, caesar/reversed/uu of
base85, ascii85 seam-chunked) named the halt and loaded
open.  Authority/secret double dress likewise.  Honest
telemetry stands.
"""
import base64
import binascii
import json
from datetime import date

import pytest

from goldenswing.execution.risk import RiskGuards, _clean_display

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["xK9", "fQ2", "mZ7", "pL4", "wR8"])


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, raw=None):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(raw or _raw(),
                               ensure_ascii=False))
    return RiskGuards(path, None, today_fn=lambda: TODAY)


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97) for i in range(26))))


_B85_HALTED = base64.b85encode(b"halted").decode()
_DOUBLE = [
    base64.b85encode(_B85_HALTED.encode()).decode(),
    base64.b64encode(_B85_HALTED.encode()).decode(),
    base64.a85encode(_B85_HALTED.encode()).decode(),
    _caesar(_B85_HALTED),
    _B85_HALTED[::-1],
    binascii.b2a_uu(_B85_HALTED.encode()).decode().strip(),
    ":".join(base64.a85encode(b"halted").decode()[i:i + 2]
             for i in range(0, 8, 2)),
    ";".join(_B85_HALTED[i:i + 2] for i in range(0, 8, 2)),
]


@pytest.mark.parametrize("key", _DOUBLE)
def test_double_dress_halted_key_halts(tmp_path, key):
    assert _g(tmp_path, _raw(**{key: True})).halted


@pytest.mark.parametrize("key", _DOUBLE)
def test_double_dress_halted_false_never_opens(tmp_path, key):
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0,
        **{key: False}))
    assert g.halted


def test_double_dress_phrase_halts(tmp_path):
    note = base64.b85encode(base64.b85encode(
        b"halted for drawdown")).decode()
    assert _g(tmp_path, _raw(note=note)).halted


def test_double_dress_cause_recovers(tmp_path):
    cause = base64.b64encode(
        base64.b85encode(b"drawdown")).decode()
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=[cause],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0))
    assert g.halted
    assert g.state["halt_causes"] == ["drawdown"]
    assert g.note_equity(9_500.0, balance=9_500.0) is True
    assert not g.halted


def test_double_dress_authority_beside_stem(tmp_path):
    auth = base64.b85encode(
        base64.b85encode(b"official")).decode()
    g = _g(tmp_path, _raw(**{auth + "_halted": False}))
    assert g.halted


def test_double_dress_secret_label_redacted():
    label = base64.b85encode(
        base64.b85encode(b"password")).decode()
    out = _clean_display(
        f"{label}={SECRET} pass_rate=0.87 official_volume=5")
    assert SECRET not in out
    assert "pass_rate=0.87" in out
    assert "official_volume=5" in out


def test_honest_telemetry_stands(tmp_path):
    g = _g(tmp_path, _raw(
        note="official_volume=5 pass_rate=0.87 "
             "true_range=1.2 xn--mnchen-3ya",
        validated_session="london"))
    assert not g.halted
