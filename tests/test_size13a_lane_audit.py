"""Size13a lane audit: NEW degenerate shapes past round 12
(core sizing + min-lot).

Headlines: JSON/quoted/encoded/word-number plain-English
dissent ('{"volume_max":0.01}' duplicate-key JSON, base64/
rot13/hex 'insufficient margin', 'volume max is .01/+0.01/
fifty', 'margin: insufficient') sized clean; secret text in a
note extra and encoded/homoglyph secret dress in describe's
log leaked; describe's key canon missed homoglyph/encoded
(rot13/base64/base32/hex) twin + secret keys that sizing
already caught; namedtuple field-name dissent walked as bare
values; descriptor flipping AFTER the snapshot gate (spec/
constraints/result lots) sized/read ok at the pre-flip value;
Fraction hairs past caps/floors rounded INTO the envelope at
prec60 (risk past 1e15, stop below tick, volume_max past
1e7, quantize_down emitting above raw) and prec60 eff-min
addition emitting a non-step lot; min-lot float hairs
(Decimal equity past 1e15 / target+free-margin a hair below
min risk / 15%+10% boundaries / describe lots a hair above
0.01) accepted/rendered; evil-int guards equality forgery.
Honest fencing_token/session_*/pin_bar/token_count/
sweep_index/planned_targets/margin_*/currency_*/stop_loss/
<redacted>, exact-Fraction dress, honest datetime extras and
all 139 registry names must survive; minimum lot still
trades rather than abandoning the setup.
"""
from __future__ import annotations

import base64
import codecs
from collections import namedtuple
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal as Dec
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest

from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import (
    SizingResult,
    VolumeConstraints,
    quantize_down,
    size_for_risk,
)


def _spec(**extra):
    return NS(tick_size=0.01, tick_value=1.0, volume_min=0.01,
              volume_max=50.0, volume_step=0.01, **extra)


def _sized(**extra):
    return size_for_risk(20, 5, _spec(**extra))


def _decision(**extra):
    dec = evaluate_min_lot(sl_distance=5, target_risk=1, equity=100)
    dec.update(extra)
    return dec


HONEST = {"session_high": 3800.0, "session_volume": 12345,
          "pin_bar": True, "token_count": 42,
          "fencing_token": 7, "sweep_index": 3,
          "planned_targets": [3700.0, 3650.0],
          "margin_free": 90.0, "margin_level": 250.0,
          "currency_pair": "XAUUSD", "currency_code": "USD",
          "stop_loss": 3695.0, "note": "<redacted>"}


def test_json_encoded_word_phrase_dissent_declines():
    notes = [
        '{"volume_max":0.01}',
        '{"volume_max":50,"volume_max":0.01}',
        '{"decision":"skip"}',
        "'volume_max': 0.01",
        '"volume_max" = 0.01',
        "volume max is .01",
        "volume max is +0.01",
        "volume max is five",
        "volume max equals 0.01",
        "maximum volume of 0.01",
        "volume capped at 0.01",
        "margin: insufficient",
        "trading is disabled",
        "market is closed",
        "no margin",
        "volume\u200bmax is 0.01",
        base64.b64encode(b"insufficient margin").decode(),
        codecs.encode("insufficient margin", "rot13"),
        b"insufficient margin".hex(),
        base64.b32encode(b"insufficient margin").decode(),
        "password=hunter2secret",
        "seed phrase alpha bravo charlie",
    ]
    for note in notes:
        assert not _sized(note=note).ok, note
    result = _sized()
    result.note = "password=hunter2secret"
    assert not result.ok
    # Coherent JSON / honest dress still sizes.
    assert _sized(note='{"volume_max":50}').ok
    assert _sized(note="volume max is fifty").ok


def test_describe_encoded_homoglyph_twin_and_secret_keys():
    dissent = [
        {base64.b64encode(b"lots").decode(): 50},
        {codecs.encode("lots", "rot13"): 50},
        {b"lots".hex(): 50},
        {base64.b32encode(b"lots").decode(): 50},
        {"l\u043ets": 50},
        {"detail": {"l\u043ets": 50}},
        {base64.b64encode(b"password").decode(): "hunter2secret"},
        {"note": '{"decision":"skip"}'},
        {"note": '{"lots":0.01,"lots":50}'},
        {"note": base64.b64encode(
            b"insufficient margin").decode()},
        {"note": "lots is .5"},
        {"note": "lots is +50"},
        {"note": "lots is fifty"},
    ]
    for extra in dissent:
        assert describe_min_lot(
            _decision(**extra), equity=100) == "Risk: min lot n/a", extra
    # Coherent encoded twin still renders.
    assert describe_min_lot(_decision(
        **{base64.b64encode(b"lots").decode(): 0.01}),
        equity=100).startswith("Risk: min lot 0.01")


def test_namedtuple_and_datetime_containers():
    nt = namedtuple("NT", ["volume_max"])
    assert not _sized(detail=nt(0.01)).ok
    assert _sized(detail=nt(50.0)).ok
    nt_lots = namedtuple("NL", ["lots"])
    assert describe_min_lot(_decision(detail=nt_lots(50)),
                             equity=100) == "Risk: min lot n/a"
    # Honest time extras survive; evil tzinfo is never consulted.
    class EvilTz(tzinfo):
        def __init__(self):
            self.volume_max = 0.01

        def utcoffset(self, dt):
            raise AssertionError("tz consulted")

        def tzname(self, dt):
            raise AssertionError("tz consulted")

        def dst(self, dt):
            raise AssertionError("tz consulted")

    assert _sized(at=datetime(2026, 1, 1,
                              tzinfo=timezone.utc)).ok
    assert _sized(age=timedelta(hours=1)).ok
    assert _sized(at=datetime(2026, 1, 1, tzinfo=EvilTz())).ok
    assert not _sized(detail=NS(tz=EvilTz())).ok
    assert describe_min_lot(
        _decision(at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
        equity=100).startswith("Risk: min lot 0.01")


def test_descriptor_flipping_after_gate():
    # Spec volume_max flips to 0.01 right after the snapshot
    # gate's reads; a final re-read must catch the dissent.
    class FlipSpec:
        tick_size = 0.01
        tick_value = 1.0
        volume_min = 0.01
        volume_step = 0.01

        def __init__(self):
            self.n = 0

        @property
        def volume_max(self):
            self.n += 1
            return 50.0 if self.n <= 4 else 0.01

    assert not size_for_risk(100000, 5, FlipSpec()).ok
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(FlipSpec())

    class FlipCons:
        min_volume = Dec("0.01")
        step = Dec("0.01")
        limit = None

        def __init__(self):
            self.n = 0

        @property
        def max_volume(self):
            self.n += 1
            return Dec(50) if self.n <= 4 else Dec("0.01")

    assert not size_for_risk(
        100000, 5, _spec(), constraints=FlipCons()).ok

    class FlipResult(SizingResult):
        def __init__(self):
            self._n = 0
            super().__init__("ok", Dec("0.04"), Dec(50),
                             Dec(100000), Dec(20),
                             Dec(99980))

        @property
        def lots(self):
            self._n += 1
            return Dec("0.04") if self._n <= 1 else Dec(50)

        @lots.setter
        def lots(self, value):
            self._stored = value

    assert not FlipResult().ok


def test_fraction_decimal_hairs_past_caps_floors():
    hair = Fraction(1, 10 ** 70)
    # Inexact Fraction dress rounds into the envelope at
    # prec60: past-cap risk, sub-tick stop, past-ceiling
    # volume_max / tick_value all sized clean.
    assert not size_for_risk(
        Fraction(10 ** 15) + hair, 5, _spec()).ok
    assert not size_for_risk(
        20, Fraction(1, 100) - hair, _spec()).ok
    spec = _spec()
    spec.volume_max = Fraction(10 ** 7) + hair
    assert not size_for_risk(10 ** 12, 5, spec).ok
    spec = _spec()
    spec.tick_value = Fraction(10 ** 6) + hair
    assert not size_for_risk(20, 5, spec).ok
    with pytest.raises(ValueError):
        quantize_down(Fraction(1, 100) - hair, Dec("0.01"))
    with pytest.raises(ValueError):
        quantize_down(Dec("0.01"), Fraction(1, 100) + hair)
    # Exact Fraction dress still sizes (min floor trades).
    assert size_for_risk(Fraction(1, 2), 5, _spec()).lots \
        == Dec("0.01")
    assert quantize_down(Fraction(1, 25), Fraction(1, 100)) \
        == Dec("0.04")
    # Prec60 eff-min addition emitted a non-step lot.
    step = Dec("0.010000000000000000000000000000000000000000"
               "00000000000000000001")
    cons = VolumeConstraints(step + Dec("1e-62"), Dec(50), step)
    result = size_for_risk(Dec("0.001"), 5, _spec(),
                           constraints=cons)
    assert result.ok and result.lots >= cons.min_volume
    assert (Fraction(result.lots) / Fraction(step)).denominator == 1
    # Forged result hairs past the realized/ratio caps.
    forged = SizingResult(
        "ok", Dec("0.04"), Dec("0.04"), Dec(20),
        Dec("20.00000000000000000000000000000000000000000000000002"), Dec("-2e-50"))
    assert not forged.ok
    realized = Dec("100000.00000000000000000000000000000000001")
    forged = SizingResult(
        "ok", Dec(50), Dec("0.01"), Dec(20), realized,
        Dec(20) - realized, True)
    assert not forged.ok


def test_min_lot_exact_boundary_hairs():
    # Decimal hairs float() erases: equity past the money
    # ceiling, target/free-margin a hair below min risk,
    # 15% halt + 10% fixed-lots boundaries a hair past.
    assert evaluate_min_lot(
        sl_distance=5, target_risk=1,
        equity=Dec("1000000000000000.01"))["decision"] == "skip"
    dec = evaluate_min_lot(
        sl_distance=5, target_risk=Dec("4.999999999999999999"),
        equity=100)
    assert dec["decision"] == "accept" and dec["lots"] == 0.01
    assert evaluate_min_lot(
        sl_distance=5, target_risk=1, equity=100,
        free_margin=Dec("4.999999999999999999"))["decision"] \
        == "skip"
    assert evaluate_min_lot(
        sl_distance=15, target_risk=1,
        equity=Dec("99.999999999999999999"))[
            "exceeds_halt_allowance"] is True
    dec = evaluate_min_lot(
        sl_distance=10, target_risk=1,
        equity=Dec("99.999999999999999999"), mode="FIXED_LOTS")
    assert "fixed-lots mode" in dec["log"]
    # Encoded mode respellings reach the guard, not unknown.
    for mode in (codecs.encode("FIXED_LOTS", "rot13"),
                 base64.b32encode(b"FIXED_LOTS").decode()):
        assert evaluate_min_lot(
            sl_distance=5, target_risk=1, equity=12, mode=mode,
            open_trades=1)["decision"] == "skip"
    # Describe: lots a hair above the minimum, evil-int guards.
    assert describe_min_lot(
        _decision(lots=Dec("0.0100000000000000001")),
        equity=100) == "Risk: min lot n/a"

    class EvilInt(int):
        def __eq__(self, other):
            return True

        __hash__ = int.__hash__

    guards = {"max_trades": EvilInt(99), "no_layering": True,
              "no_scaling_in": True, "margin_shield": True}
    assert describe_min_lot(_decision(guards=guards),
                             equity=100) == "Risk: min lot n/a"


def test_describe_secret_dress_never_leaks():
    skip = evaluate_min_lot(sl_distance=5, target_risk=1,
                            equity=100, free_margin=0)
    logs = [
        "passwd hunter2secret",
        "pwd=hunter2secret",
        "api-key is hunter2secret",
        "seed phrase alpha bravo charlie",
        "pass\u200bword=hunter2secret",
        "p\u0430ssword=hunter2secret",
        base64.b64encode(b"password=hunter2secret").decode(),
        codecs.encode("password=hunter2secret", "rot13"),
        "session cookie hunter2secret",
        "private key hunter2secret",
    ]
    for log in logs:
        line = describe_min_lot({**skip, "log": log}, equity=100)
        assert "hunter2secret" not in line, log
        assert "alpha bravo" not in line, log
    # Honest redacted / token_count dress survives verbatim.
    line = describe_min_lot(
        {**skip, "log": "margin shield token_count=42 "
                        "password=<redacted> fencing_token=7"},
        equity=100)
    assert "token_count=42" in line and "fencing_token=7" in line


def test_honest_fields_and_registry_names_survive():
    assert _sized(**HONEST).ok
    assert describe_min_lot(_decision(**HONEST),
                             equity=100).startswith(
                                 "Risk: min lot 0.01")
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _sized(**{name: True}).ok, name
        assert describe_min_lot(_decision(**{name: True}),
                                 equity=100).startswith(
                                     "Risk: min lot 0.01"), name


def test_composed_owner_min_lot_rehearsal():
    # $12 account, honest extras + registry name + encoded
    # fixed-lots mode: minimum trades, never abandoned, and
    # describe renders the same decision.
    dec = evaluate_min_lot(
        sl_distance=5, target_risk=1, equity=12,
        mode=codecs.encode("FIXED_LOTS", "rot13"),
        free_margin=12, margin_required=2)
    assert dec["decision"] == "accept" and dec["lots"] == 0.01
    assert dec["mode"] == "FIXED_LOTS"
    line = describe_min_lot(
        {**dec, **HONEST, "sweep_reversal": True}, equity=12)
    assert line.startswith("Risk: min lot 0.01")
    result = size_for_risk(Dec("0.24"), 5, _spec(**HONEST))
    assert result.ok and result.lots == Dec("0.01")
    assert result.min_override is True
