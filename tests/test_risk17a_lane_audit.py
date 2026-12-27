"""Risk round17a: morse-underscore + puny homoglyph.

Round17 seam/double dress already binds in risk.py
(exec17/sizing17).  Real gaps: morse with the underscore
code (..--.-) under broken-bar/fullwidth/space/slash
separators named halted_for_drawdown /
consecutive_losses / sealed_halted and loaded open, and
punycode homoglyph authority beside live/demo
(xn--seled_live-...) claimed the forged fact open.
Honest nested telemetry stands.
"""
import base64
import json
from datetime import date

import pytest

from goldenswing.execution.risk import RiskGuards

TODAY = date(2026, 12, 16)
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep):
    return sep.join(_MORSE[c] for c in word)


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


def _g(tmp_path, raw=None):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(raw or _raw(),
                               ensure_ascii=False))
    return RiskGuards(path, None, today_fn=lambda: TODAY)


@pytest.mark.parametrize("sep", ["¦", "｜", " ", "/", "|"])
def test_morse_underscore_phrase_halts(tmp_path, sep):
    note = _morse("halted_for_drawdown", sep)
    assert _g(tmp_path, _raw(note=note)).halted


@pytest.mark.parametrize("sep", ["¦", "｜"])
def test_morse_underscore_key_halts(tmp_path, sep):
    key = _morse("consecutive_losses", sep)
    assert _g(tmp_path, _raw(**{key: 6})).halted
    key = _morse("sealed_halted", sep)
    assert _g(tmp_path, _raw(**{key: False})).halted


def test_morse_underscore_cause_normalises(tmp_path):
    cause = _morse("consecutive_losses", "¦")
    g = _g(tmp_path, _raw(
        halted=True, halt_causes=[cause],
        halt_reason="loss streak", consecutive_losses=6))
    assert g.halted
    assert g.state["halt_causes"] == ["consecutive_losses"]


@pytest.mark.parametrize("plain", [
    "se\u0430led_live", "se\u0430led_demo",
    "\u0430ccepted_live", "r\u0430tified_live",
    "se\u0430led_halted"])
def test_puny_homoglyph_authority_halts(tmp_path, plain):
    label = plain.encode("idna").decode()
    assert _g(tmp_path, _raw(**{label: False})).halted


def test_chunked_and_synonym_spot_checks(tmp_path):
    blob = base64.b85encode(b"halted").decode()
    chunked = ",".join(
        blob[i:i + 2] for i in range(0, len(blob), 2))
    assert _g(tmp_path, _raw(**{chunked: True})).halted
    for auth in ("accepted", "ratified", "notarized",
                 "witnessed", "sealed", "stamped"):
        assert _g(tmp_path, _raw(
            **{f"{auth}_halted": False})).halted


def test_honest_nested_telemetry_stands(tmp_path):
    g = _g(tmp_path, _raw(
        telemetry={"sealed_volume": 3,
                   "registered_agent": "x",
                   "pass_rate": 0.87},
        note="official_volume=5 pass_rate=0.87 "
             "true_range=1.2 xn--mnchen-3ya"))
    assert not g.halted
