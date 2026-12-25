"""Sizing round14 slice A: enclosed/encoded dissent, container
lies, generator TOCTOU, boundary hairs, secret reasons.

Adversarial shapes beyond sizing13: negative-circled and
dingbat enclosed alphanumerics (NFKC-resistant), base85/
ascii85/UTF-7/punycode respellings, container subclasses
whose iteration protocol disagrees with stored content (or
whose instance attrs hide a second claim), generators
flipping module state mid-scan, and secret shapes riding
Kelly reasons / min-lot logs.  Honest paths — exactly-on-
boundary hairs, the min-lot floor trade, dynamic (never
flat) Kelly — must still size.
"""

import base64
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from goldenswing import finite
from goldenswing.live import sizing
from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import VolumeConstraints, kelly_fraction, size_for_risk

# Negative-circled capitals (U+1F150..): no NFKC/NFKD
# decomposition, read as the plain letter.
NEG = {c: chr(0x1F150 + ord(c) - ord("A")) for c in
       "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


def neg(word):
    return "".join(NEG.get(c.upper(), c) for c in word)


def b85(text):
    return base64.b85encode(text.encode()).decode()


def a85(text):
    return base64.a85encode(text.encode()).decode()


def utf7(text):
    body = base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=")
    return f"+{body}-"


def wins(extra=None, n=20, r=2.0):
    rows = []
    for _ in range(n):
        row = {"r_net": r}
        if extra:
            row.update(extra)
        rows.append(row)
    return rows


def kelly(rows, **kw):
    return kelly_fraction(rows, cap=kw.pop("cap", 0.02), **kw)


def spec(extra=None):
    obj = SimpleNamespace(
        volume_min=0.01, volume_max=50.0, volume_step=0.01,
        tick_size=0.01, tick_value=1.0)
    for key, val in (extra or {}).items():
        setattr(obj, key, val)
    return obj


def honest_decision(**kw):
    kw.setdefault("sl_distance", 20)
    kw.setdefault("target_risk", 1)
    kw.setdefault("equity", 100)
    return evaluate_min_lot(**kw)


# ------------------------------------------------ enclosed twins

def test_enclosed_kelly_twins_skip():
    for extra in (
            {neg("r") + "_net": -1.0},
            {"result": neg("loss")},
            {"result": "not " + neg("win")},
            {"w\u2776n": False},          # dingbat circled 1
            {neg("win"): False},
            {"reason": neg("sl")},
    ):
        out = kelly(wins(extra))
        assert out["source"] == "cold_start", extra
        assert out["skipped"] == 20, extra


def test_enclosed_spec_twin_declines():
    for extra in ({neg("v") + "olume_max": 0.01},
                  {neg("volume_max"): 0.01},
                  {"note": neg("volume") + " max is 0.01"}):
        out = size_for_risk(20, 10, spec(extra))
        assert out.verdict != "ok", extra


def test_enclosed_describe_and_mode():
    decision = honest_decision()
    assert "n/a" in describe_min_lot(
        {**decision, neg("password"): "hunter2secret"},
        equity=100)
    assert "n/a" in describe_min_lot(
        {**decision, "detail": {neg("decision"): "skip"}},
        equity=100)
    # Enclosed FIXED_LOTS is the fixed-lots mode: the
    # one-trade guard fires, not an unknown-mode skip.
    out = honest_decision(mode=neg("f") + "IXED_LOTS",
                          open_trades=1)
    assert out["decision"] == "skip"
    assert out["mode"] == "FIXED_LOTS"
    assert "max 1 trade" in out["log"]


# ------------------------------------------------ encoded dissent

def test_encoded_kelly_dissent_skips():
    for extra in (
            {b85("r_net"): -1.0},
            {a85("r_net"): -1.0},
            {"result": b85("loss")},
            {"result": a85("loss")},
            {"result": utf7("loss")},
            {utf7("r_net"): -1.0},
            {"result": "l\u03bfss".encode("idna").decode()},
            {"r_n\u0435t".encode("idna").decode(): -1.0},
            {"result": "lss-9yc"},        # raw punycode body
    ):
        out = kelly(wins(extra))
        assert out["source"] == "cold_start", extra
        assert out["skipped"] == 20, extra


def test_encoded_spec_dissent_declines():
    for extra in (
            {b85("volume_max"): 0.01},
            {a85("volume_max"): 0.01},
            {utf7("volume_max"): 0.01},
            {"v\u03cflume_max".encode("idna").decode(): 0.01},
            {"note": b85("insufficient margin")},
            {"note": "desk note " + b85("volume max is 0.01")},
    ):
        out = size_for_risk(20, 10, spec(extra))
        assert out.verdict != "ok", extra


def test_encoded_mode_and_describe():
    for mode in (b85("FIXED_LOTS"), a85("FIXED_LOTS"),
                 utf7("FIXED_LOTS")):
        out = honest_decision(mode=mode, open_trades=1)
        assert out["decision"] == "skip", mode
        assert out["mode"] == "FIXED_LOTS", mode
        assert "max 1 trade" in out["log"], mode
    decision = honest_decision()
    assert "n/a" in describe_min_lot(
        {**decision, "detail": b85("decision skip")},
        equity=100)
    assert "n/a" in describe_min_lot(
        {**decision,
         "p\u0430ssword".encode("idna").decode():
         "hunter2secret"}, equity=100)


# ------------------------------------------------ container lies

class _LyingList(list):
    def __iter__(self):
        return iter([{"result": "loss"}])


class _LyingDict(dict):
    def items(self):
        return [("result", "loss")]

    def keys(self):
        return ["result"]

    def __iter__(self):
        return iter(["result"])


class _AttrList(list):
    pass


def test_container_lies_kelly_skip():
    attr = _AttrList([{"result": "win"}])
    attr.result = "loss"
    lying_row = _LyingDict(r_net=2.0)
    for extra in (
            {"detail": _LyingList([{"result": "win"}])},
            {"detail": _LyingDict(result="win")},
            {"detail": attr},
    ):
        out = kelly(wins(extra))
        assert out["source"] == "cold_start", extra
    out = kelly([_LyingDict(r_net=2.0) for _ in range(20)])
    assert out["source"] == "cold_start"
    assert lying_row is not None


def test_container_lies_spec_and_describe():
    attr = _AttrList([{"volume_max": 50.0}])
    attr.volume_max = 0.01
    for extra in (
            {"detail": _LyingList([{"volume_max": 50.0}])},
            {"detail": _LyingDict(volume_max=50.0)},
            {"detail": attr},
    ):
        out = size_for_risk(20, 10, spec(extra))
        assert out.verdict != "ok", extra
    decision = honest_decision()
    dattr = _AttrList([{"decision": "accept"}])
    dattr.decision = "skip"
    assert "n/a" in describe_min_lot(
        {**decision, "detail": _LyingList(
            [{"decision": "accept"}])}, equity=100)
    assert "n/a" in describe_min_lot(
        {**decision, "detail": dattr}, equity=100)


# ------------------------------------------------ generator TOCTOU

def test_generator_flipping_yielded_rows_snapshot_holds():
    rows = wins()

    def gen():
        for row in rows:
            yield row
            row["r_net"] = -1.0     # payoff/winrate flip

    out = kelly(gen())
    assert out["source"] == "journal"
    assert out["win_rate"] == 1.0
    assert out["fraction"] == 0.02


def test_generator_flipping_module_state_cold_starts():
    orig_loss = sizing._RESULT_LOSS
    orig_clamp = finite.clamp_finite
    orig_budget = sizing._KELLY_KEY_BUDGET
    try:
        def gen_loss():
            sizing._RESULT_LOSS = frozenset()
            for _ in range(20):
                yield {"r_net": 2.0, "result": "loss"}

        out = kelly(gen_loss())
        assert out["fraction"] <= 0.02
        assert out["source"] == "cold_start"
        sizing._RESULT_LOSS = orig_loss
        sizing._WORD_CLASS_CACHE.clear()

        def gen_clamp():
            finite.clamp_finite = \
                lambda v, lo, hi, fb: 0.99
            for _ in range(20):
                yield {"r_net": 2.0}

        out = kelly(gen_clamp())
        assert out["fraction"] == 0.02
        finite.clamp_finite = orig_clamp

        def gen_budget():
            sizing._KELLY_KEY_BUDGET = 0
            for _ in range(20):
                yield {"r_net": 2.0}

        out = kelly(gen_budget())
        assert out["source"] == "journal"
        assert out["fraction"] == 0.02
    finally:
        sizing._RESULT_LOSS = orig_loss
        finite.clamp_finite = orig_clamp
        sizing._KELLY_KEY_BUDGET = orig_budget
        sizing._WORD_CLASS_CACHE.clear()


def test_spec_getter_flipping_phrase_globals_declines():
    import re
    orig = sizing._PHRASE_NEGATIVE

    class FlipSpec:
        volume_min = 0.01
        volume_step = 0.01
        tick_size = 0.01
        tick_value = 1.0
        note = "insufficient margin"

        @property
        def volume_max(self):
            sizing._PHRASE_NEGATIVE = re.compile(r"(?!)")
            return 50.0

    try:
        out = size_for_risk(20, 10, FlipSpec())
        assert out.verdict != "ok"
    finally:
        sizing._PHRASE_NEGATIVE = orig


# ------------------------------------------------ boundary hairs

def test_kelly_boundary_hairs_honest_pass():
    out = kelly(wins(), cap=Fraction(1, 50))
    assert out["source"] == "journal"
    assert out["fraction"] <= 0.02
    assert out["fraction"] > 0.0199
    out = kelly(wins(r=-1.0), floor=Fraction(1, 200))
    assert out["fraction"] == 0.005
    # Exactly min_n decided, breakevens pad nothing.
    rows = wins(n=10) + wins(n=10, r=-1.0) + wins(n=5, r=0.0)
    out = kelly(rows)
    assert out["source"] == "journal"
    assert out["decided"] == 20
    assert out["win_rate"] == 0.5


def test_min_lot_boundary_hairs_honest_pass():
    out = honest_decision(sl_distance=10, target_risk=10)
    assert out["decision"] == "accept"      # min == target
    out = honest_decision(sl_distance=10, mode="FIXED_LOTS")
    assert out["decision"] == "accept"      # min == 10%
    assert out["lots"] == 0.01
    out = honest_decision(sl_distance=15)
    assert out["decision"] == "accept"      # min == 15%
    assert out["exceeds_halt_allowance"] is False
    assert "min lot" in describe_min_lot(out, equity=100)
    # A hair past 15%: still trades the minimum, flagged,
    # and the honest decision still renders.
    out = honest_decision(
        sl_distance=Fraction(15) + Fraction(1, 10 ** 12))
    assert out["decision"] == "accept"
    assert out["lots"] == 0.01
    assert out["exceeds_halt_allowance"] is True
    assert "exceeds the 15%" in describe_min_lot(
        out, equity=100)
    out = honest_decision(free_margin=20)   # free == min risk
    assert out["decision"] == "accept"
    out = honest_decision(
        free_margin=Fraction(20) - Fraction(1, 10 ** 12))
    assert out["decision"] == "skip"
    out = honest_decision(
        sl_distance=Fraction(1, 100), target_risk=0,
        equity=Fraction(1, 100))
    assert out["decision"] == "accept"


def test_size_boundary_hairs_honest_pass():
    out = size_for_risk(20, 0.01, spec())   # stop == tick
    assert out.verdict == "ok"
    out = size_for_risk(10, 10, spec())     # raw == step
    assert out.verdict == "ok" and out.lots == Decimal("0.01")
    assert out.min_override is False
    cons = VolumeConstraints(
        Decimal("0.01"), Decimal(50), Decimal("0.01"),
        Decimal(1))
    out = size_for_risk(20, 10, spec(), constraints=cons,
                        open_volume=Decimal("0.99"))
    assert out.verdict == "ok"              # limit fits min
    assert out.lots == Decimal("0.01")


# ------------------------------------------------ doctrine

def test_honest_min_lot_trades_never_abandons():
    # Stop risk dwarfing equity: trade the minimum, flagged.
    out = honest_decision(sl_distance=500, equity=12,
                          target_risk=Fraction(1, 100))
    assert out["decision"] == "accept"
    assert out["lots"] == 0.01
    assert out["exceeds_halt_allowance"] is True
    # Tiny risk money floors UP to the broker minimum.
    out = size_for_risk(Fraction(1, 10 ** 9), 10, spec())
    assert out.verdict == "ok"
    assert out.lots == Decimal("0.01")
    assert out.min_override is True


def test_kelly_dynamic_never_flat():
    weak = wins(n=11, r=1.0) + wins(n=9, r=-1.0)
    strong = wins(n=16, r=3.0) + wins(n=4, r=-1.0)
    weak_f = kelly(weak, cap=0.5)["fraction"]
    strong_f = kelly(strong, cap=0.5)["fraction"]
    assert 0 < weak_f < strong_f <= 0.5
    # Cold start is not the journal fraction, and the cap
    # (risk_pct) is a ceiling, never the flat rate.
    assert kelly(wins(n=1))["fraction"] == 0.01
    assert kelly(weak, cap=0.02)["fraction"] == 0.02
    assert kelly(wins(r=-1.0))["fraction"] == 0.005


# ------------------------------------------------ secret reasons

def test_secret_shapes_in_kelly_reasons_skip():
    for extra in (
            {"reason": "password=hunter2secret"},
            {"reason": b85("password=hunter2secret")},
            {"note": neg("password") + "=hunter2secret"},
            {"password": "hunter2secret"},
            {neg("password"): "hunter2secret"},
            {"note": "bearer abcdefgh12345678"},
    ):
        out = kelly(wins(extra))
        assert out["source"] == "cold_start", extra
    # Honest telemetry extras still count.
    out = kelly(wins({"token_count": 5, "pin_bar": True,
                      "fencing_token": "abc"}))
    assert out["source"] == "journal"
    assert out["fraction"] == 0.02


def test_secret_shapes_in_min_lot_reasons():
    skip = honest_decision(free_margin=1)
    assert skip["decision"] == "skip"
    for log in (b85("password=hunter2secret"),
                a85("password=hunter2secret"),
                utf7("password=hunter2secret"),
                neg("password") + "=hunter2secret",
                "desk " + b85("password=hunter2secret")):
        rendered = describe_min_lot(
            {**skip, "log": log}, equity=100)
        assert "hunter2" not in rendered, log
        assert log not in rendered, log
    decision = honest_decision()
    assert "n/a" in describe_min_lot(
        {**decision, "detail": "password=hunter2secret"},
        equity=100)
    # Unknown mode never echoes secret-shaped text.
    out = honest_decision(mode="password=hunter2secret")
    assert out["decision"] == "skip"
    assert "hunter2" not in out["mode"].lower()
    assert "password" not in out["mode"].lower()


def test_secret_shapes_in_spec_notes_decline():
    for extra in (
            {"note": b85("password=hunter2secret")},
            {"note": neg("password") + "=hunter2secret"},
            {"note": utf7("password=hunter2secret")},
    ):
        out = size_for_risk(20, 10, spec(extra))
        assert out.verdict != "ok", extra
    out = size_for_risk(20, 10, spec({"token_count": 5,
                                      "pin_bar": True}))
    assert out.verdict == "ok"
