"""Size10a lane audit: NEW degenerate shapes past rounds 4-9 (core).

Headlines: respelled numeric strings (underscore / whitespace /
unicode digits) parsed as money by D(); D() error messages echoing
the rejected input verbatim into logs/journals; real numpy
datetime64/timedelta64 scalars minting as risk money through
_numpy_plain's item(); forged SizingResult with float/string-typed
fields reading ok, and a forged min-override whose realized/risk
ratio contradicts its lots/raw ratio (50 lots over raw 0.01);
_tick_ok ratio rounding INTO the envelope at 62-64 digit
boundaries; VolumeConstraints.from_spec minting corrupt
constraints (negative min, min>max, zero/negative step) other
callers might trust; quantize_down of a negative raw returning a
more-negative step multiple; secret-shaped verdict / lying
Decimal-subclass repr leaking through dataclass reprs.
Pins: BaseException from forged getters propagates, ordinary
exceptions decline; generator/bytes/tuple/dict inputs decline;
honest Exness sizing and the min-lot floor still trade.
"""
from __future__ import annotations

import enum
from decimal import Decimal as Dec
from types import SimpleNamespace

import pytest

from goldenswing.live.sizing import (
    D,
    SizingResult,
    VolumeConstraints,
    quantize_down,
    size_for_risk,
)

# Exness XAUUSD: tick 0.01, tick_value $1/lot; $10 stop at
# 0.01 lot risks $10 (0.01 lot = 1oz, $1 move = $1).
SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                       volume_min=0.01, volume_max=50.0,
                       volume_step=0.01)


def test_respelled_numeric_strings_refused():
    for bad in ("1_000", " 5", "5 ", "\t5\n", "٥", "５",
                "٥.٥", "1_0.5", "inf", "-Infinity", "nan"):
        with pytest.raises(ValueError):
            D(bad)
    # Honest decimal spellings still parse.
    assert D("20") == 20 and D("0.02") == Dec("0.02")
    assert D("+5") == 5 and D(".5") == Dec("0.5")
    assert D("5.") == 5 and D("1e2") == 100
    assert D("-0.01") == Dec("-0.01")
    # Respelled risk money declines, never sizes at the respelling.
    assert size_for_risk("2_0", 10, SPEC).verdict != "ok"
    assert size_for_risk("٢٠", 10, SPEC).verdict != "ok"


def test_d_error_messages_do_not_echo_input():
    marker = "ZZMARKERZZ"
    for bad in (marker, marker + "123", b"ZZMARKERZZ"):
        with pytest.raises(ValueError) as exc:
            D(bad)
        assert marker not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        VolumeConstraints.from_spec(SPEC, limit=Dec(-1))
    assert "-1" not in str(exc.value)


def test_numpy_non_numeric_scalars_do_not_mint():
    np = pytest.importorskip("numpy")
    for bad in (np.datetime64(20, "ns"), np.timedelta64(20, "ns"),
                np.str_("2_0"), np.bytes_(b"20")):
        with pytest.raises(ValueError):
            D(bad)
        assert size_for_risk(bad, 10, SPEC).verdict != "ok"
    # Honest numpy numerics still size at their stored value.
    assert D(np.float64(20)) == 20
    assert D(np.int64(20)) == 20
    assert size_for_risk(np.float64(20), 10, SPEC).lots == Dec("0.02")


def test_forged_result_field_types_not_ok():
    assert not SizingResult("ok", 0.02, 0.02, 20.0, 20.0, 0.0).ok
    assert not SizingResult(
        "ok", "0.02", "0.02", "20", "20", "0").ok
    assert not SizingResult(
        "ok", Dec("0.02"), Dec("0.02"), Dec(20),
        Dec(20), 0.0).ok
    # Exposure alias refuses forged field types instead of parsing.
    forged = SizingResult("ok", Dec("0.02"), Dec("0.02"),
                          Dec(20), "20", Dec(0))
    with pytest.raises(ValueError):
        _ = forged.estimated_stop_exposure


def test_forged_result_ratio_incoherence_not_ok():
    # Min-override claim: 50 lots over raw 0.01 must carry
    # realized/risk == lots/raw == 5000x, not 500x.
    assert not SizingResult(
        "ok", Dec(50), Dec("0.01"), Dec(10),
        Dec(5000), Dec(-4990), True).ok
    # Floor lots above raw but realized == risk: impossible.
    assert not SizingResult(
        "ok", Dec("0.05"), Dec("0.01"), Dec(20),
        Dec(20), Dec(0), True).ok
    # Honest shapes keep reading ok (incl. min floor).
    assert SizingResult(
        "ok", Dec("0.02"), Dec("0.02"), Dec(20),
        Dec("20.0"), Dec("0.0")).ok
    assert SizingResult(
        "ok", Dec("0.01"), Dec("0.000001"), Dec("0.001"),
        Dec("10.0"), Dec("-9.999"), True).ok


def test_tick_ratio_boundary_exact():
    # tick_value a hair past ratio_max * tick_size at digit 62+:
    # 60-digit division rounded the ratio INTO the envelope.
    spec = SimpleNamespace(
        tick_size=Dec("1e-8"),
        tick_value=Dec("100." + "0" * 58 + "1"),
        volume_min=0.01, volume_max=50.0, volume_step=0.01)
    assert size_for_risk(20, Dec("0.01"), spec).verdict != "ok"
    # Exactly at the ceiling still sizes.
    spec.tick_value = Dec(100)
    assert size_for_risk(20, Dec("0.01"), spec).verdict == "ok"


def test_from_spec_corrupt_constraints_refused():
    for vmin, vmax, step in ((-5, 1, 0.01), (10, 1, 0.01),
                             (0.01, 50, 0), (0.01, 50, -0.01),
                             (0, 50, 0.01), (0.01, Dec("1e8"), 0.01)):
        spec = SimpleNamespace(volume_min=vmin, volume_max=vmax,
                               volume_step=step)
        with pytest.raises(ValueError):
            VolumeConstraints.from_spec(spec)
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(SPEC, limit=Dec("1e8"))
    cons = VolumeConstraints.from_spec(SPEC, limit=Dec(10))
    assert cons.min_volume == Dec("0.01") and cons.limit == 10


def test_quantize_down_negative_raw_refused():
    for raw in (Dec("-0.005"), Dec(-5), Dec("-5e-327")):
        with pytest.raises(ValueError):
            quantize_down(raw, Dec("0.01"))
    assert quantize_down(Dec(0), Dec("0.01")) == 0
    assert quantize_down(Dec("0.029"), Dec("0.01")) == Dec("0.02")


def test_repr_does_not_leak_forged_text():
    marker = "ZZMARKERZZ"
    result = SizingResult(marker, None, Dec(0), Dec(0),
                          Dec(0), Dec(0))
    assert marker not in repr(result)

    class LyingDec(Dec):
        def __repr__(self):
            return "ZZMARKERZZ"

    cons = VolumeConstraints(LyingDec("0.01"), LyingDec("50"),
                             LyingDec("0.01"))
    assert marker not in repr(cons)
    honest = size_for_risk(20, 10, SPEC)
    assert "verdict='ok'" in repr(honest)
    assert "lots=Decimal('0.02')" in repr(honest)


def test_base_exception_from_getters_propagates():
    class Boom:
        tick_value = 1.0
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01

        def __init__(self, exc):
            self._exc = exc

        @property
        def tick_size(self):
            raise self._exc

    for exc in (KeyboardInterrupt(), SystemExit(3)):
        with pytest.raises(type(exc)):
            size_for_risk(20, 10, Boom(exc))
    # Ordinary getter failure declines named, never raises.
    assert size_for_risk(
        20, 10, Boom(RuntimeError("x"))).verdict != "ok"


def test_generator_bytes_tuple_dict_inputs_decline():
    assert size_for_risk((x for x in [20]), 10, SPEC).verdict != "ok"
    assert size_for_risk(iter([20]), 10, SPEC).verdict != "ok"
    assert size_for_risk(b"20", 10, SPEC).verdict != "ok"
    assert size_for_risk((20,), 10, SPEC).verdict != "ok"
    assert size_for_risk(20, 10, {"tick_size": 0.01}).verdict != "ok"
    assert size_for_risk(
        20, 10, SPEC, constraints={"min_volume": 0.01}
    ).verdict != "ok"
    assert size_for_risk(
        20, 10, SPEC, open_volume=(x for x in [0])).verdict != "ok"


def test_int_enum_and_aliasing_pins():
    class Risk(enum.IntEnum):
        TWENTY = 20

    assert size_for_risk(Risk.TWENTY, 10, SPEC).lots == Dec("0.02")
    spec = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                           volume_min=0.01, volume_max=50.0,
                           volume_step=0.01)
    before = dict(vars(spec))
    result = size_for_risk(20, 10, spec)
    assert vars(spec) == before  # caller object untouched
    assert type(result.lots) is Dec
    result.lots = Dec(99)  # mutating result cannot reach spec
    assert vars(spec) == before


def test_honest_and_min_floor_controls():
    honest = size_for_risk(20, 10, SPEC)
    assert honest.ok and honest.lots == Dec("0.02")
    assert honest.realized_risk == 20 and not honest.min_override
    # Min-lot floor doctrine: tiny risk trades the minimum.
    floored = size_for_risk(Dec("0.001"), 10, SPEC)
    assert floored.ok and floored.lots == Dec("0.01")
    assert floored.min_override
    # Step above min: floor lands on the step multiple.
    coarse = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                             volume_min=0.01, volume_max=50.0,
                             volume_step=0.05)
    floored = size_for_risk(Dec("0.001"), 10, coarse)
    assert floored.ok and floored.lots == Dec("0.05")
    # Sub-tick stop (spread exceeds stop) declines; one tick sizes.
    assert size_for_risk(20, Dec("0.009"), SPEC).verdict != "ok"
    assert size_for_risk(20, Dec("0.01"), SPEC).verdict == "ok"
    # Limit that cannot fit the minimum is a broker refusal.
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"),
                             Dec("0.01"))
    limited = size_for_risk(20, 10, SPEC, constraints=cons,
                            open_volume=Dec("0.01"))
    assert limited.verdict == "decline_volume_limit"
