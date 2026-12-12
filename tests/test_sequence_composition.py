"""Sequenced/conviction composition: stage order, no bar expiry,
evidence journal."""
import numpy as np
import pandas as pd

from goldenswing.playbooks.market_maker import Context
from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.sequence_composition import (
    confirm_event,
    conviction_sequence_triggers,
)


def _df(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def _ctx(n, bias=1):
    return Context(bias=np.full(n, bias), bias_htf=np.full(n, bias),
                   keylevel=np.ones(n, bool), struct={},
                   bos_by_bar={40: [1]},
                   dealing_mid=np.full(n, 100.0))


def test_morning_star_and_doji_confirm():
    df = _df([(10, 10.1, 9.0, 9.2), (9.2, 10.3, 9.0, 9.25),
              (9.25, 10.2, 9.2, 10.0)] + [(10, 10.1, 9.9, 10.0)] * 5)
    assert confirm_event(df, 2, 1) == "morning_star"
    df2 = _df([(10, 10.1, 9.9, 10.0)] * 3 +
              [(10.02, 10.05, 9.4, 10.0)] + [(10, 10.1, 9.9, 10.0)] * 3)
    assert confirm_event(df2, 3, 1) == "doji"


def test_conviction_waits_beyond_any_window_and_journals():
    # trigger at bar 10; structure only at bar 40 (30 bars later —
    # no bar-count expiry), confirmation engulfing at bar 41
    rows = [(100.0, 100.4, 99.6, 100.0)] * 41
    rows[40] = (100.0, 100.6, 99.8, 100.5)   # displacement for
    rows.append((100.4, 101.2, 100.3, 101.1))  # engulfing-ish up
    rows += [(101.1, 101.4, 100.9, 101.2)] * 10
    df = _df(rows)
    tr = Trigger("breaker", 10, 1, 100.0, 99.0, 101.5)
    out, funnel, journal = conviction_sequence_triggers(
        df, _ctx(len(df)), [tr])
    assert funnel["entered"] == 1
    assert out[0].index >= 40  # waited, validity held
    assert journal[0]["outcome"] == "entered"
    kinds = [e[1] for e in journal[0]["evidence"]]
    assert "structure_bos" in kinds
    assert any(k.startswith("confirm:") for k in kinds)


def test_conviction_kills_on_opposing_evidence_not_clock():
    rows = [(100.0, 100.4, 99.6, 100.0)] * 15
    # opposing displacement + opposite BOS: conviction collapses
    rows.append((100.0, 100.1, 98.9, 99.1))
    rows.append((99.1, 99.2, 98.2, 98.3))
    rows += [(98.3, 98.5, 98.2, 98.3)] * 10
    df = _df(rows)
    ctx = _ctx(len(df))
    ctx.bos_by_bar = {15: [-1]}
    tr = Trigger("ob_retest", 10, 1, 100.0, 98.0, 103.0)
    out, _funnel, journal = conviction_sequence_triggers(df, ctx, [tr])
    assert out == []
    assert journal[0]["outcome"] in (
        "killed_conviction", "killed_invalidated")
    assert journal[0]["evidence"]  # kill is journalled with reasons
