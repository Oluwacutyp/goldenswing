"""Size10b lane audit (Kelly only): NEW degenerate shapes past 9a.

Headlines: bytes/tuple/int twin keys beside honest r_net counted
as clean evidence; double-encoded (percent/base64), quoted-
printable, separator-hex and combining-mark verdict twins evaded
the canon; synonym verdict FIELDS (pnl / r_multiple / outcome /
is_win) and result words (won/lost/stopped_out/be) contradicted
r_net unchecked; one alert_id in rotating encodings minted n;
junk cap defaulted to a supplied high floor; a generator of
exactly the row cap read as truncated while the same list earned;
secret-shaped field names were retained in the canon cache.
Honest PerformanceBook-shaped rows still earn the cap.
"""
from __future__ import annotations

import base64
import math
from decimal import Decimal as Dec
from fractions import Fraction

import pytest

from goldenswing.live import sizing as SZ
from goldenswing.live.sizing import kelly_fraction


def _wins(n=20, **extra):
    return [{"r_net": 2.0, "alert_id": i, **extra}
            for i in range(n)]


def _honest():
    rows = []
    for i in range(10):
        rows.append({
            "alert_id": f"w{i}", "phase": "live",
            "playbook": "hot_scalp", "mode": "live",
            "source": "mt5", "direction": 1, "score": 80.0,
            "r_net": 2.0, "pnl_money": 20.0, "reason": "tp",
            "hold_bars": 5})
        rows.append({
            "alert_id": f"l{i}", "phase": "live",
            "playbook": "hot_scalp", "mode": "live",
            "source": "mt5", "direction": -1, "score": 70.0,
            "r_net": -1.0, "pnl_money": -10.0, "reason": "sl",
            "hold_bars": 3})
    return rows


def test_honest_rows_still_earn_cap():
    ev = kelly_fraction(_honest(), cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    assert ev["fraction"] == pytest.approx(0.02)
    assert ev["source"] == "journal"


def test_non_str_twin_keys_skip_row():
    for twin in (b"r_net", b"win", b"pnl_money", ("r_net",), 7):
        rows = [{"r_net": 2.0, twin: -1.0, "alert_id": i}
                for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, twin
        assert ev["source"] == "cold_start"
    # A str-subclass key whose __eq__ claims to BE "r_net" must
    # not bypass the twin check on its stored respelling.
    class EvilKey(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    rows = [{"r_net": 2.0, EvilKey("r_n3t"): -1.0,
             "alert_id": i} for i in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 0 and ev["skipped"] == 20


def test_double_encoded_and_combining_twins_skip():
    double_b64 = base64.b64encode(
        base64.b64encode(b"r_net")).decode()
    twins = ("r%255fnet", double_b64, "r=5Fnet",
             "72:5f:6e:65:74", "0x725f6e6574",
             "r\u0301_net", "\u0155_net", "resul\u0442",
             "\u0448in", "r%2525255fnet")
    for twin in twins:
        rows = [{"r_net": 2.0, twin: -1.0, "alert_id": i}
                for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, twin


def test_synonym_verdict_fields_skip():
    for field in ("pnl", "net_pnl", "pnl_usd", "realized_pnl",
                  "r_multiple", "outcome", "verdict", "is_win",
                  "win_loss", "profit"):
        rows = [{"r_net": 2.0, field: -5.0, "alert_id": i}
                for i in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, field


def test_result_synonym_words_contradiction_skips():
    for res in ("won", "wins", "positive", "tp_hit",
                "target_hit", "W"):
        rows = [{"r_net": -1.0, "result": res, "alert_id": i}
                for i in range(20)]
        assert kelly_fraction(rows, cap=0.02)["skipped"] == 20, res
    for res in ("lost", "lose", "losses", "negative", "sl_hit",
                "stopped_out", "L", "be", "flat", "scratch"):
        rows = [{"r_net": 2.0, "result": res, "alert_id": i}
                for i in range(20)]
        assert kelly_fraction(rows, cap=0.02)["skipped"] == 20, res
    # Agreeing words are honest evidence.
    rows = ([{"r_net": 2.0, "result": "won", "alert_id": i}
             for i in range(10)]
            + [{"r_net": -1.0, "result": "lost",
                "alert_id": 100 + i} for i in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0


def test_encoded_alert_identity_is_one_trade():
    aids = ("alert-7", "alert%2d7",
            base64.b64encode(b"alert-7").decode(),
            "&#97;lert-7", "alert\\u002d7", "alert%252d7")
    rows = [{"r_net": 2.0, "alert_id": aids[i % len(aids)]}
            for i in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 1 and ev["source"] == "cold_start"
    assert ev["fraction"] <= 0.01


def test_junk_cap_never_defaults_to_supplied_floor():
    rows = _honest()
    for cap in ("junk", True, None, float("nan"), 0, -1):
        ev = kelly_fraction(rows, cap=cap, floor=0.019)
        assert ev["fraction"] <= 0.005, cap
    # Decimal/Fraction dress binds at its stored value.
    assert kelly_fraction(rows, cap=Dec("0.006"))["fraction"] \
        == pytest.approx(0.006)
    assert kelly_fraction(rows, cap=Fraction(3, 500))["fraction"] \
        == pytest.approx(0.006)
    # Non-int min_n dress is degenerate: documented 20 stands.
    for min_n in (Dec(1), Fraction(1), True, "1", 1.0):
        ev = kelly_fraction([{"r_net": 2.0}], cap=0.02,
                            min_n=min_n)
        assert ev["source"] == "cold_start", min_n


def test_generator_exactly_at_row_cap_not_truncated(monkeypatch):
    monkeypatch.setattr(SZ, "_KELLY_ROW_CAP", 25)
    rows = [{"r_net": 2.0 if i % 2 else -1.0, "alert_id": i}
            for i in range(25)]
    ev = kelly_fraction(iter(rows), cap=0.02)
    assert ev["source"] == "journal" and ev["n"] == 25
    # One past the cap: late dissent may hide beyond it — cold.
    late = rows + [{"r_net": -1.0, "alert_id": 999}]
    ev = kelly_fraction(iter(late), cap=0.02)
    assert ev["source"] == "cold_start"
    ev = kelly_fraction(late, cap=0.02)
    assert ev["source"] == "cold_start" and ev["n"] == 0


def test_generator_mutation_and_baseexception():
    def mutating():
        rows = [{"r_net": -1.0, "alert_id": i} for i in range(20)]
        for i, row in enumerate(rows):
            if i == 19:
                for r in rows:
                    r["r_net"] = 2.0
            yield row

    ev = kelly_fraction(mutating(), cap=0.02)
    # Values are extracted as read: 19 losses, 1 mutated win.
    assert ev["win_rate"] == pytest.approx(0.05)
    assert ev["fraction"] == pytest.approx(0.005)

    def dying(exc):
        yield {"r_net": 2.0, "alert_id": 0}
        raise exc

    with pytest.raises(KeyboardInterrupt):
        kelly_fraction(dying(KeyboardInterrupt()), cap=0.02)
    with pytest.raises(SystemExit):
        kelly_fraction(dying(SystemExit(3)), cap=0.02)


def test_secret_shaped_key_not_retained_in_canon_cache():
    SZ._canon_variants_exact.cache_clear()
    SZ._canon_variants("token=sk-live-1234567890")
    SZ._canon_variants("sk-live-1234567890")
    assert SZ._canon_variants_exact.cache_info().currsize == 0
    SZ._canon_variants("r_net")
    assert SZ._canon_variants_exact.cache_info().currsize == 1
    # Evidence never carries row labels back out.
    ev = kelly_fraction(
        [{"r_net": 2.0, "alert_id": "sk-live-1234567890",
          "playbook": "token=sk-live-1234567890"}],
        cap=0.02)
    assert "sk-live" not in repr(ev)


def test_boundary_fraction_never_past_cap_or_below_floor():
    rows = _honest()
    for cap in (0.02, math.nextafter(0.02, 0.0),
                math.nextafter(0.02, 1.0), 0.006):
        ev = kelly_fraction(rows, cap=cap)
        assert ev["fraction"] <= cap
        assert math.isfinite(ev["fraction"])
    losses = [{"r_net": -1.0, "alert_id": i} for i in range(20)]
    ev = kelly_fraction(losses, cap=0.02, floor=0.007)
    assert ev["fraction"] == pytest.approx(0.007)


def test_aliased_and_duplicate_identity_still_one_trade():
    row = {"r_net": 2.0, "alert_id": "same"}
    ev = kelly_fraction([row] * 20, cap=0.02)
    assert ev["n"] == 1 and ev["source"] == "cold_start"
    ev = kelly_fraction(_wins(20), cap=0.02)
    # Distinct identities, identical values: distinct trades.
    assert ev["n"] == 20 and ev["fraction"] == pytest.approx(0.02)
