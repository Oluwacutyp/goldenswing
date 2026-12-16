"""Geometry round6 slice C audit: lying subclasses (stored !=
claimed), TOCTOU flipping reads, lying containers, duplicate /
respelled keys, masked/Decimal/Fraction shapes on the validity,
entry-validator, exit-geometry and geometry-variants surfaces.

Every defect test is RED on base b36c1dd; honest controls pin the
working paths (valid candidate validates, dead state stays dead,
honest exit plan / variant summary unchanged).
"""
from __future__ import annotations

import json
import os
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.entry import validator as EV
from goldenswing.execution import validity as V
from goldenswing.live import exit as EX


# ------------------------------------------------------------ lying types
class LF(float):
    """Float subclass: stored value is real, __float__ claims."""

    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __float__(self):
        return float(self._claimed)


class FlipF(float):
    """TOCTOU float: each __float__ read flips sane -> inverted."""

    def __new__(cls, stored, seq):
        obj = super().__new__(cls, stored)
        obj._seq = list(seq)
        return obj

    def __float__(self):
        return float(self._seq.pop(0)) if self._seq else float(
            float.__float__(self))


class LI(int):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __int__(self):
        return int(self._claimed)

    def __float__(self):
        return float(self._claimed)

    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class LS(str):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class LD(dict):
    """Dict subclass whose get/items/keys claim, stored differs."""

    def __init__(self, stored, claimed):
        super().__init__(stored)
        self._claimed = claimed

    def get(self, k, d=None):
        return self._claimed.get(k, d)

    def items(self):
        return list(self._claimed.items())

    def keys(self):
        return list(self._claimed.keys())

    def __contains__(self, k):
        return k in self._claimed


class LL(list):
    def __init__(self, stored, claimed):
        super().__init__(stored)
        self._claimed = claimed

    def __iter__(self):
        return iter(list(self._claimed))

    def __getitem__(self, i):
        return self._claimed[i]


# ------------------------------------------------------------ validity
def test_evidence_lying_float_value_reads_stored():
    # Stored -1 (kill) claiming +1 support must argue stored.
    ev = V.Evidence("structure", LF(-1.0, 1.0), "", LF(-4.0, 4.0))
    assert ev.value == -1.0 and ev.force == -4.0
    ev2 = V.Evidence("structure", LF(1.0, -1.0))
    assert ev2.value == 1.0


def test_validity_ctx_lying_scalars_read_stored():
    # Direction stored -1 claiming +1; price stored through the
    # invalidation claiming intact: breach must fire.
    ctx = {"direction": LI(-1, 1), "level": LF(3700.0, 3700.0),
           "invalidation": LF(3710.0, 3690.0),
           "price": LF(3715.0, 3705.0), "atr": LF(5.0, 500.0)}
    evs = {e.name: e for e in V.gather_evidence(ctx)}
    assert evs["invalidation_breach"].force == -4.0


def test_validity_combining_mark_respelling_is_same_voice():
    # "a<combining grave>ge" split into a fresh producer "a_ge"
    # with force; age must argue exactly zero however spelled.
    ev = V.Evidence("a\u0300ge", 1.0, "", 10.0)
    assert ev.name == "age" and ev.value == 0.0 and ev.force == 0.0
    ev2 = V.Evidence("structu\u0301re", -1.0)
    assert ev2.name == "structure"
    ev3 = V.Evidence("age\ufe0f", 1.0, "", 10.0)
    assert ev3.name == "age" and ev3.force == 0.0


def test_validity_lying_ctx_dict_reads_stored():
    stored = {"direction": 1, "level": 3700.0,
              "invalidation": 3690.0, "price": 3680.0, "atr": 5.0}
    claimed = dict(stored, price=3705.0)
    evs = {e.name: e for e in V.gather_evidence(LD(stored, claimed))}
    assert evs["invalidation_breach"].force == -4.0


def test_validity_lying_extra_list_reads_stored():
    stored = [V.Evidence("invalidation_breach", -1.0, "", -4.0)]
    claimed = [V.Evidence("structure", 1.0, "", 4.0)]
    evs = V.gather_evidence({"extra": LL(stored, claimed)})
    assert [e.name for e in evs if e.force] == ["invalidation_breach"]


def test_validity_lying_weights_dict_reads_stored():
    w = V.EvidenceWeights()
    w.__dict__["weights"] = LD({"structure": 0.05},
                               {"structure": 4.0})
    assert V.EvidenceWeights.weight(w, "structure") == 0.05


def test_validity_state_lying_movers_list_reads_stored():
    stored = [{"name": "structure", "value": -1.0, "weight": 1.0,
               "contribution": -1.0, "detail": "stored"}]
    claimed = [{"name": "structure", "value": 1.0, "weight": 1.0,
                "contribution": 1.0, "detail": "claimed"}]
    st = V.ValidityState(last_movers=LL(stored, claimed))
    assert st.to_dict()["movers"][0]["contribution"] == -1.0


def test_validity_from_dict_lying_dict_dead_stays_dead():
    stored = {"prior": 0.6, "log_odds": -3.0, "alive": False,
              "conviction": 0.05}
    claimed = {"prior": 0.95, "log_odds": 3.0, "alive": True,
               "conviction": 0.95}
    st = V.ValidityState.from_dict(LD(stored, claimed))
    assert st.alive is False


def test_validity_from_dict_respelled_dead_key_still_caps():
    # Dead marker respelled (zero-width) was ignored: log_odds
    # alone resurrected the setup.
    st = V.ValidityState.from_dict(
        {"prior": 0.6, "log_odds": 3.0, "alive\u200b": False})
    assert st.alive is False
    st2 = V.ValidityState.from_dict(
        {"prior": 0.6, "log_odds": 3.0, "alive": True,
         "ALIVE\ufeff": False})
    assert st2.alive is False
    st3 = V.ValidityState.from_dict(
        {"prior": 0.6, "log_odds": 3.0, "conviction\u200b": 0.05})
    assert st3.alive is False


def test_validity_from_json_duplicate_keys_rejected_dead():
    # Duplicate keys last-wins resurrecting a dead setup.
    text = ('{"prior": 0.6, "log_odds": -3.0, "alive": false,'
            ' "alive": true, "log_odds": 3.0}')
    st = V.ValidityState.from_dict(text)
    assert st.alive is False
    # NaN / 1e999 tokens never mint conviction.
    st2 = V.ValidityState.from_dict(
        '{"prior": NaN, "log_odds": 1e999, "alive": true}')
    assert st2.conviction < 0.95
    st3 = V.ValidityState.from_dict(
        '{"prior": 0.6, "log_odds": 1.0, "alive": true}')
    assert st3.alive is True  # honest JSON control


def test_validity_weights_from_json_duplicate_keys():
    text = ('{"weights": {"structure": 0.05, "structure": 4.0},'
            ' "outcomes": 3}')
    w = V.EvidenceWeights.from_dict(text)
    # Duplicate keys reject the whole record: plain default voice.
    assert w.weight("structure") == 1.0
    honest = V.EvidenceWeights.from_dict(
        '{"weights": {"structure": 0.05}, "outcomes": 3}')
    assert honest.weight("structure") == 0.05


def test_validity_count_lying_int_reads_stored():
    st = V.ValidityState.from_dict(
        {"prior": 0.6, "log_odds": 0.4,
         "bars_judged": LI(7, 999999)})
    assert st.to_dict()["bars_judged"] == 7
    assert type(st.to_dict()["bars_judged"]) is int


def test_validity_frames_respelled_key_same_clock():
    closes = [3700.0 + i for i in range(60)]
    frame = {"close": closes}
    ctx = {"direction": 1, "atr": 5.0,
           "frames": {"H4\u200b": frame}}
    names = [e.name for e in V.gather_evidence(ctx)]
    assert "bias_alignment" in names
    # Duplicate canonical frame keys are ambiguous: abstain.
    ctx2 = {"direction": 1, "atr": 5.0,
            "frames": {"H4": {"close": closes},
                       "H4\u200b": {"close": closes[::-1]},
                       "D1": frame}}
    evs = {e.name: e for e in V.gather_evidence(ctx2)}
    assert "bias_alignment" in evs  # D1 still reads


def test_validity_masked_and_decimal_abstain_fraction_abstains():
    ctx = {"direction": 1, "level": 3700.0, "invalidation": 3690.0,
           "price": np.ma.masked, "atr": Decimal(5)}
    evs = {e.name: e for e in V.gather_evidence(ctx)}
    assert "invalidation_breach" not in evs
    assert V.Evidence("structure", Fraction(1, 2)).value == 0.0
    assert V.Evidence("structure", np.float64(-0.5)).value == -0.5


def test_validity_honest_controls():
    st = V.ValidityState(prior=0.6)
    verdict = V.rejudge(st, [V.Evidence("structure", 0.5)],
                        V.EvidenceWeights())
    assert verdict.alive is True
    dead = V.rejudge(V.ValidityState(prior=0.6),
                     [V.Evidence("invalidation_breach", -1.0, "", -4.0)],
                     V.EvidenceWeights())
    assert dead.alive is False
    rt = V.ValidityState.from_dict(st.to_dict())
    assert rt.alive is True


# ------------------------------------------------------------ validator
def test_validator_lying_float_candle_reads_stored():
    # Stored bearish rejection candle; claimed values are a
    # bullish candle far from level.  Stored geometry decides.
    v = EV.validate_bearish_rejection(
        LF(3700.0, 3600.0), LF(3710.0, 3601.0), LF(3695.0, 3599.0),
        LF(3696.0, 3600.5), LF(3705.0, 3650.0), LF(10.0, 1.0))
    assert v.valid is True and v.pattern == "rejection_wick"
    # Stored corrupt (close above high) claiming sane: refuse.
    v2 = EV.validate_bullish_rejection(
        LF(3700.0, 3700.0), LF(3701.0, 3710.0), LF(3690.0, 3690.0),
        LF(3705.0, 3708.0), 3695.0, 10.0)
    assert v2.valid is False


def test_validator_toctou_flip_read_once():
    # First read sane, later reads inverted: snapshot decides.
    flip = FlipF(3710.0, [3710.0, 3000.0, 3000.0, 3000.0])
    v = EV.validate_bearish_rejection(
        3700.0, flip, 3695.0, 3696.0, 3705.0, 10.0)
    assert v.valid is True


def test_validator_pattern_vocabulary_exact():
    for pat in ("rejection_wick\u200b", "REJECTION_WICK",
                "rejection wick", LS("banana", "rejection_wick")):
        v = EV.CandleValidation(True, pat, 0.9)
        assert v.valid is False and v.pattern == "none", pat
    ok = EV.CandleValidation(True, "rejection_wick", LF(0.9, 0.1))
    assert ok.valid is True and ok.strength == 0.9


def test_choose_entry_type_lying_kind_and_validation():
    strong = EV.CandleValidation(True, "rejection_wick", 0.9)
    # Stored "breakout" (aggressive) claiming patient kind.
    kind = LS("breakout", "sr_flip")
    assert EV.choose_entry_type(kind, strong) is \
        EV.EntryType.MARKET_ON_CONFIRM
    # Respelled patient kind never rests a limit.
    weak = EV.CandleValidation(True, "rejection_wick", 0.4)
    assert EV.choose_entry_type("sr_flip\u200b", strong) is \
        EV.EntryType.MARKET_ON_CONFIRM
    assert EV.choose_entry_type("sr_flip", weak) is \
        EV.EntryType.LIMIT_AT_ZONE  # honest control
    assert EV.choose_entry_type("breakout", strong) is \
        EV.EntryType.MARKET_ON_CONFIRM


def test_choose_entry_type_subclass_properties_ignored():
    class Forged(EV.CandleValidation):
        @property
        def valid(self):
            return True

        @property
        def pattern(self):
            return "rejection_wick"

        @property
        def strength(self):
            return 0.99

    forged = object.__new__(Forged)
    forged.__dict__.update(valid=False, pattern="none", strength=0.0,
                           detail="")
    assert EV.choose_entry_type("unknown_kind", forged) is \
        EV.EntryType.MARKET_ON_CONFIRM


def _frame(rows, index=None):
    return pd.DataFrame(rows, index=index)


def _poi_frame():
    # Bullish rejection at 100-102 POI on the last bar.
    rows = {"open": [105.0] * 5 + [101.0],
            "high": [106.0] * 5 + [102.5],
            "low": [104.0] * 5 + [99.5],
            "close": [105.5] * 5 + [102.0]}
    return _frame(rows)


def test_confirm_lying_direction_and_poi():
    frame = _poi_frame()
    with pytest.raises(ValueError):
        EV.confirm_at_poi(frame, LI(0, 1), 100.0, 102.0)
    with pytest.raises(ValueError):
        EV.confirm_at_poi(frame, True, 100.0, 102.0)
    # POI stored inverted claiming ordered: refused named.
    with pytest.raises(ValueError):
        EV.confirm_at_poi(frame, 1, LF(102.0, 100.0),
                          LF(100.0, 102.0))
    ok = EV.confirm_at_poi(frame, np.int64(1), 100.0, 102.0)
    assert ok.confirmed is True  # honest numpy direction


def test_poi_confirmation_forged_shapes():
    bad = EV.POIConfirmation(True, LS("banana", "rejection"), 3,
                             "", shapes=["rejection"],
                             bar_indices={"rejection": 3})
    assert bad.confirmed is False
    empty = EV.POIConfirmation(True, "rejection", 3, "", shapes=[],
                               bar_indices={})
    # Bare shape+label records consistently, never shape-less.
    assert empty.confirmed is True
    assert empty.shapes == ["rejection"]
    assert empty.bar_indices == {"rejection": 3}
    mismatch = EV.POIConfirmation(
        True, "rejection", 3, "", shapes=["bos"],
        bar_indices={"bos": 3})
    assert mismatch.confirmed is False
    nolabel = EV.POIConfirmation(True, "rejection", None, "",
                                 shapes=["rejection"],
                                 bar_indices={"rejection": 3})
    assert nolabel.confirmed is False
    lying = EV.POIConfirmation(
        True, "rejection", 3, "",
        shapes=LL(["banana"], ["rejection"]),
        bar_indices=LD({"banana": 1}, {"rejection": 3}))
    assert lying.confirmed is False
    ok = EV.POIConfirmation(True, "rejection", 3, "",
                            shapes=["rejection"],
                            bar_indices={"rejection": 3})
    assert ok.confirmed is True


def test_confirm_volume_string_column_no_spike():
    rows = {"open": [101.0] * 30, "high": [102.0] * 30,
            "low": [100.5] * 30, "close": [101.5] * 30,
            "volume": ["10"] * 29 + ["100000"]}
    ann = EV.confirm_at_poi(_frame(rows), 1, 100.0, 102.0)
    assert "volume_spike" not in ann.shapes


def test_confirm_masked_bars_no_confirm():
    rows = {"open": [101.0, 101.0], "high": [102.5, 102.5],
            "low": [99.5, 99.5], "close": [102.0, 102.0]}
    frame = _frame(rows)
    frame["low"] = pd.array([99.5, pd.NA], dtype="Float64")
    ann = EV.confirm_at_poi(frame, 1, 100.0, 102.0)
    assert ann.confirmed is False


def test_validator_honest_fraction_and_decimal():
    # Fraction is exact honest arithmetic; Decimal is corrupt shape.
    v = EV.validate_bullish_rejection(
        Fraction(3700), Fraction(3705), Fraction(3690),
        Fraction(3704), Fraction(3695), Fraction(10))
    assert v.valid is True
    v2 = EV.validate_bullish_rejection(
        Decimal(3700), 3705.0, 3690.0, 3704.0, 3695.0, 10.0)
    assert v2.valid is False
    v3 = EV.validate_bullish_rejection(
        "3700", 3705.0, 3690.0, 3704.0, 3695.0, 10.0)
    assert v3.valid is False


# ------------------------------------------------------------ exit
def test_exit_reason_respellings_canonical():
    for raw in ("s\u200bl", "\ufeffSL", "ｓｌ", "ѕl", "s\u0300l",
                "stop\u200b_hit", "BREAKEVEN"):
        assert EX.normalize_exit_reason(raw) in EX.EXIT_REASONS, raw
    assert EX.normalize_exit_reason("s\u200bl") == "sl"
    assert EX.normalize_exit_reason("broker_reject") == "broker_reject"
    assert EX.normalize_exit_reason(LS("sl", "tp3")) == "sl"


def test_partial_r_lying_and_coerced_numbers():
    # Stored entry 3700/stop 3690 claiming a 1pt-risk geometry.
    r = EX.partial_r(entry_price=LF(3700.0, 3700.0),
                     stop=LF(3690.0, 3699.0), direction=1,
                     exit_price=LF(3715.0, 3715.0))
    assert r == pytest.approx(1.5)
    assert EX.partial_r(entry_price="3700", stop=3690.0, direction=1,
                        exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=True, stop=0.5, direction=1,
                        exit_price=2.0) == 0.0
    assert EX.partial_r(entry_price=3700.0, stop=3690.0,
                        direction=True, exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=3700.0, stop=3690.0,
                        direction=LI(0, 1), exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=Decimal(3700), stop=3690.0,
                        direction=1, exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=Fraction(3700), stop=3690.0,
                        direction=1, exit_price=3715.0) == \
        pytest.approx(1.5)


def test_partial_r_wrong_side_stop_and_epsilon_risk():
    # Long with stop ABOVE entry (widened/inverted) is not risk.
    assert EX.partial_r(entry_price=3700.0, stop=3710.0, direction=1,
                        exit_price=3720.0) == 0.0
    assert EX.partial_r(entry_price=3700.0, stop=3690.0, direction=-1,
                        exit_price=3680.0) == 0.0
    # Epsilon risk mints astronomical R.
    assert EX.partial_r(entry_price=3700.0, stop=3700.0 - 1e-9,
                        direction=1, exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=1e308, stop=1e307, direction=1,
                        exit_price=1.5e308) == 0.0


def test_realized_r_lying_containers_and_numbers():
    stored = [{"fraction": 0.5, "r": 1.0}]
    claimed = [{"fraction": 0.1, "r": 10.0}]
    assert EX.realized_r(LL(stored, claimed), 2.0) == \
        pytest.approx(1.5)
    lying = LD({"fraction": 1.0, "r": 5.0},
               {"fraction": 0.1, "r": 1.0})
    assert EX.realized_r([lying], 0.0) == pytest.approx(5.0)
    with pytest.raises(ValueError):
        EX.realized_r([{"fraction": "0.5", "r": 1.0}], 0.0)
    with pytest.raises(ValueError):
        EX.realized_r([{"fraction": True, "r": 1.0}], 0.0)
    with pytest.raises(ValueError):
        EX.realized_r([{"fraction": 0.5, "r": 1e308}], 0.0)
    with pytest.raises(ValueError):
        EX.realized_r([{"fraction": 0.5, "fraction\u200b": 0.1,
                        "r": 1.0}], 0.0)
    assert EX.realized_r([], LF(-1.0, 5.0)) == pytest.approx(-1.0)


def test_journal_entry_lying_payload():
    stored = {"direction": -1, "regime": "stored",
              "entry": {"price": 3700.0}, "late_confirm": False,
              "narrative": ["stored"]}
    claimed = {"direction": 1, "regime": "claimed",
               "entry": {"price": 1.0}, "late_confirm": True,
               "narrative": ["claimed"]}
    entry = EX.build_journal_entry(
        LD(stored, claimed), reason="s\u200bl",
        realized=LF(-1.0, 5.0), pnl_dollars="100",
        exit_price=LF(3690.0, 9999.0),
        partials=LL([{"fraction": 0.5, "r": 1.0}],
                    [{"fraction": 0.1, "r": 9.0}]))
    assert entry["direction"] == -1
    assert entry["exit_reason"] == "sl"
    assert entry["realized_r"] == -1.0
    assert entry["pnl_dollars"] is None
    assert entry["exit_price"] == 3690.0
    assert entry["partials"] == [{"fraction": 0.5, "r": 1.0}]
    assert entry["late_confirm"] is False
    assert entry["narrative"] == ["stored"]


def test_journal_entry_bool_and_string_flags():
    entry = EX.build_journal_entry(
        {"direction": True, "late_confirm": "false",
         "high_vol": 1, "regime": LS("x", "y")},
        reason="tp1", realized="2.5")
    assert entry["direction"] == 0
    assert entry["late_confirm"] is False
    assert entry["high_vol"] is False
    assert entry["realized_r"] is None


def test_exit_honest_controls():
    assert EX.partial_r(entry_price=3700.0, stop=3690.0, direction=1,
                        exit_price=3715.0) == pytest.approx(1.5)
    assert EX.realized_r([{"fraction": 0.5, "r": 1.5}], 2.0) == \
        pytest.approx(1.75)
    entry = EX.build_journal_entry(
        {"direction": 1, "regime": "trend"}, reason="timeout",
        realized=1.5, pnl_dollars=25.0, exit_price=3715.0)
    assert entry["exit_reason"] == "time_stop"
    assert entry["realized_r"] == 1.5


# ------------------------------------------------------------ variants
@pytest.fixture(scope="module")
def gv():
    import geometry_variants
    return geometry_variants


def test_variants_lying_numbers(gv):
    assert gv._fin(LF(0.6, 9.9)) == 0.6
    assert gv._fin(Decimal("0.6")) is None
    assert gv._fin(Fraction(3, 5)) == pytest.approx(0.6)
    assert gv._fin(np.ma.masked) is None
    clean, nf, _ = gv._finite_rs([LF(1.0, 100.0), "2.0", True])
    assert clean == [1.0] and nf == 2
    clean2, _, _ = gv._finite_rs(LL([1.0], [100.0, 100.0]))
    assert clean2 == [1.0]


def test_variants_dir_idx_type_name_spoof(gv):
    class int64:
        def __int__(self):
            return 1

    assert gv._dir_ok(int64()) is False
    assert gv._idx_ok(int64(), 5) is False
    assert gv._dir_ok(np.int64(-1)) is True
    assert gv._dir_ok(LI(0, 1)) is False
    assert gv._dir_ok(1.0) is False


def test_variants_select_rows_lying_and_bounds(gv):
    stored = {"r": 1.0, "inv_x": 0.2, "tgt_x": 2.0, "fric": 0.05}
    claimed = {"r": 1.0, "inv_x": 0.9, "tgt_x": 2.0, "fric": 0.05}
    assert gv._select_rows([LD(stored, claimed)], 0.5, 1.0) == []
    rows = [{"r": 1.0, "inv_x": 0.6, "tgt_x": 2.0, "fric": -5.0},
            {"r": 1.0, "inv_x": 1e308, "tgt_x": 2.0, "fric": 0.05},
            {"r": 1.0, "inv_x": 0.6, "tgt_x": 2.0, "fric": 0.05}]
    assert len(gv._select_rows(rows, 0.5, 1.0)) == 1
    # Mutated floors below the invariant mint passes: refuse.
    assert gv._select_rows(rows, 0.0, 0.0) == []
    assert gv._select_rows(rows, LF(0.5, 0.0), 1.0) != []


def test_variants_summ_thin_sample_named(gv):
    s = gv._summ([5.0])
    assert s["n"] == 1 and s.get("thin") is True
    s2 = gv._summ([1.0] * 40)
    assert s2.get("thin") is False
    assert s2["exp_r"] == 1.0


def test_variants_argv_junk_and_abbreviation(gv, tmp_path):
    assert gv.main(["--bogus-flag"]) == 2
    assert gv.main(["--o", str(tmp_path / "x.json")]) == 2
    assert gv.main(["--help"]) == 0
    assert not (tmp_path / "x.json").exists()


def test_variants_out_hardlink_refused(gv, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    link = tmp_path / "out.json"
    os.link(victim, link)
    assert gv.main(["--out", str(link)]) == 2
    assert victim.read_text() == "precious"
    # Symlinked parent directory write-through refused too.
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    assert gv.main(["--out", str(alias / "out.json")]) == 2
    assert not (real / "out.json").exists()


def test_variants_mutated_variant_table_refused(gv, monkeypatch):
    monkeypatch.setattr(gv, "VARIANTS",
                        {"current_0.50_1.00": (0.0, 0.0),
                         "current_0.50_1.00\u200b": (0.0, 0.0)})
    assert gv.main([]) == 2


# ------------------------------------------------------------ rehearsal
def test_rehearsal_forged_candidate_cannot_validate_or_exit():
    # Forged/respelled/lying candidate: stored geometry is a
    # short into resistance with stop on the wrong side; every
    # surface must refuse or read stored, never the claim.
    v = EV.validate_bullish_rejection(
        LF(3700.0, 3700.0), LF(3701.0, 3710.0), LF(3699.0, 3690.0),
        LF(3699.5, 3708.0), 3695.0, 10.0)
    assert v.valid is False
    assert EV.choose_entry_type(
        "sr_flip\u200b",
        EV.CandleValidation(True, "rejection_wick\u200b", 0.99),
    ) is EV.EntryType.MARKET_ON_CONFIRM
    dead = V.ValidityState.from_dict(
        '{"alive": false, "alive": true, "log_odds": 3.0}')
    assert dead.alive is False
    assert EX.partial_r(entry_price=3700.0, stop=3710.0, direction=1,
                        exit_price=3750.0) == 0.0
    # Honest candidate validates, lives, and exit-plans.
    ok = EV.validate_bullish_rejection(
        3700.0, 3705.0, 3690.0, 3704.0, 3695.0, 10.0)
    assert ok.valid is True
    verdict = V.rejudge(V.ValidityState(prior=0.7),
                        [V.Evidence("structure", 0.5)],
                        V.EvidenceWeights())
    assert verdict.alive is True
    assert EX.partial_r(entry_price=3700.0, stop=3690.0, direction=1,
                        exit_price=3715.0) == pytest.approx(1.5)
    json.dumps(dead.to_dict(), allow_nan=False)


def test_aliasing_mutation_after_validation():
    # Mutating caller containers after the verdict/journal
    # must not rewrite the recorded geometry.
    partials = [{"fraction": 0.5, "r": 1.0}]
    entry = EX.build_journal_entry(
        {"direction": 1, "entry": {"price": 3700.0}},
        reason="tp1", realized=1.0, partials=partials)
    partials[0]["r"] = 99.0
    partials.append({"fraction": 0.5, "r": 99.0})
    assert entry["partials"] == [{"fraction": 0.5, "r": 1.0}]
    shapes = ["rejection"]
    ann = EV.POIConfirmation(True, "rejection", 3, "",
                             shapes=shapes,
                             bar_indices={"rejection": 3})
    shapes.append("bos")
    assert ann.shapes == ["rejection"]


def test_confirm_duplicate_labels_no_outside_lookback():
    # Context bars outside the frame sharing its labels must
    # not confirm via lookback shapes.
    frame = _poi_frame()
    frame.index = [0, 1, 2, 3, 4, 5]
    ctx_rows = {"open": [101.0] * 6, "high": [102.0] * 6,
                "low": [100.5] * 6, "close": [101.5] * 6}
    context = _frame(ctx_rows, index=[0, 1, 2, 3, 4, 5])
    ann = EV.confirm_at_poi(frame, 1, 100.0, 102.0,
                            context=context)
    assert ann.confirmed is True  # frame's own rejection
    # Duplicate labels in context: lookback abstains, no crash.
    context.index = [0, 0, 1, 2, 3, 4]
    ann2 = EV.confirm_at_poi(frame, 1, 100.0, 102.0,
                             context=context)
    assert ann2.confirmed is True
