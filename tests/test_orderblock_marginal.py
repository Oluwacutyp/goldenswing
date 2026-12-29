import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.orderblock_marginal import (
    FILTERS, measure_orderblock_marginal)


def row(r, half, **on):
    return {"r": r, "half": half,
            "filters": {k: k in on for k in FILTERS}}


def sample():
    rows = []
    for half in (0, 1):
        for _ in range(20):
            rows.append(row(1.5, half, fvg_after=True,
                            structure_break=True))
            rows.append(row(-1.0, half))
    return rows


def test_measured_marginal_positive_both_halves():
    out = measure_orderblock_marginal(sample())
    assert out["status"] == "measured" and out["n"] == 80
    assert out["forecast"] == "BLOCKED" and out["live_allowed"] is False
    assert out["audited"] is False and out["claim"] == "none"
    fvg = out["filters"][0]
    assert fvg["filter"] == "fvg_after"
    assert fvg["kept"]["mean_r"] == 1.5 and fvg["delta_r"] > 0
    assert fvg["verdict"] == "marginal_positive_both_halves"


def test_filter_never_on_is_insufficient_not_edge():
    out = measure_orderblock_marginal(sample())
    ote = [f for f in out["filters"] if f["filter"] == "ote_zone"][0]
    assert ote["kept"]["n"] == 0
    assert ote["verdict"] == "insufficient_sample"


def test_combined_all_filters():
    rows = [row(2.0, h, **{k: True for k in FILTERS})
            for h in (0, 1) for _ in range(15)]
    rows += [row(-1.0, h) for h in (0, 1) for _ in range(15)]
    out = measure_orderblock_marginal(rows)
    assert out["combined_all_filters"]["kept"]["n"] == 30
    assert out["combined_all_filters"]["verdict"] == \
        "marginal_positive_both_halves"


def test_junk_refused_counted_not_echoed():
    bad = [row(True, 0), row(math.nan, 0), row(1.0, 2),
           {"r": 1.0, "half": 0, "filters": {"fvg_after": True}},
           {"r":1.0,"half":0,"filters":{k:1 for k in FILTERS}}, "secret-token-value", None]
    out = measure_orderblock_marginal(bad)
    assert out["status"] == "refused" and out["junk"] == len(bad)
    assert "secret-token-value" not in repr(out)


def test_empty_and_shape_refused():
    assert measure_orderblock_marginal([])["reason"] == "empty"
    assert measure_orderblock_marginal("x")["reason"] == "rows_shape"
    assert measure_orderblock_marginal(None)["forecast"] == "BLOCKED"


def test_extra_keys_and_bool_half_refused():
    r = row(1.0, 0)
    r["note"] = "x"
    assert measure_orderblock_marginal([r])["junk"] == 1
    assert measure_orderblock_marginal([row(1.0, True)])["junk"] == 1


def test_pf_none_without_losses():
    out = measure_orderblock_marginal(
        [row(1.0, h) for h in (0, 1) for _ in range(20)])
    assert out["base"]["pf"] is None and out["base"]["win_rate"] == 1.0


def test_one_half_fluke_not_positive_verdict():
    rows = [row(3.0, 0, fvg_after=True) for _ in range(20)]
    rows += [row(-1.0, 0) for _ in range(20)]
    rows += [row(-1.0, 1, fvg_after=True) for _ in range(20)]
    rows += [row(1.0, 1) for _ in range(20)]
    out = measure_orderblock_marginal(rows)
    assert out["filters"][0]["verdict"] == "marginal_mixed_or_flat"


def test_huge_int_refused_not_crash():
    out = measure_orderblock_marginal([row(10**400, 0), row(-(10**400), 1)])
    assert out["status"] == "refused" and out["junk"] == 2


def test_evil_str_subclass_key_refused():
    class Evil(str):
        def __eq__(self, other):
            raise RuntimeError("marker")
        __hash__ = str.__hash__
    r = row(1.0, 0)
    r[Evil("note")] = 1
    out = measure_orderblock_marginal([r])
    assert out["status"] == "refused" and "marker" not in repr(out)


def test_pf_never_inf():
    rows = [row(100.0, h) for h in (0, 1) for _ in range(20)]
    rows.append(row(-5e-324, 0))
    out = measure_orderblock_marginal(rows)
    assert out["base"]["pf"] is None
