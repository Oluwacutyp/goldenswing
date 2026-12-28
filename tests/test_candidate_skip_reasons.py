"""Per-reason candidate skip counts.

The adapter counted skips as one aggregate: a population
wiped because a producer is unstamped read identically
to one wiped by open marks or junk.  The detailed API
counts each skip under exactly one closed-vocab reason
(first failed check); the aggregate wrapper is unchanged.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from goldenswing.research.harness import (  # noqa: E402
    CANDIDATE_SKIP_REASONS,
    samples_from_candidates,
    samples_from_candidates_detailed,
)


def _bars(spread=0.24, n=6, symbol="XAUUSD"):
    idx = pd.date_range("2026-01-05", periods=n, freq="15min",
                        tz="UTC")
    df = pd.DataFrame({
        "open": [4000.0] * n, "high": [4001.0] * n,
        "low": [3999.0] * n, "close": [4000.0] * n,
    }, index=idx)
    if spread is not None:
        df["spread_usd"] = [spread] * n
    df.attrs["symbol"] = symbol
    return df


def _cand(**kw):
    sig = SimpleNamespace(
        direction=kw.pop("direction", 1),
        entry_ref=kw.pop("entry_ref", 4000.0),
        invalidation=kw.pop("invalidation", 3990.0),
        index=kw.pop("sig_index", 0))
    outcome = SimpleNamespace(
        signal=sig, entry_index=1, exit_index=3,
        exit_reason=kw.pop("exit_reason", "target"),
        r_net=kw.pop("r_net", 2.0 - 0.24 / 10.0), **kw)
    return SimpleNamespace(outcome=outcome, playbook="v2fam")


def _stamped(**kw):
    kw.setdefault("r_gross", 2.0)
    kw.setdefault("r_risk_usd", 10.0)
    kw.setdefault("precharged_spread_usd", 0.24)
    return _cand(**kw)


def _only(reasons, name, count=1):
    assert set(reasons) == set(CANDIDATE_SKIP_REASONS)
    assert reasons[name] == count, reasons
    assert sum(reasons.values()) == count, reasons


def test_clean_population_all_reasons_zero():
    samples, reasons = samples_from_candidates_detailed(
        [_stamped()], _bars())
    assert len(samples) == 1
    assert set(reasons) == set(CANDIDATE_SKIP_REASONS)
    assert sum(reasons.values()) == 0


def test_stamp_reasons_distinguished():
    # Unstamped producer vs partial stamp vs complete
    # but incoherent stamp: three different repairs.
    _, r = samples_from_candidates_detailed([_cand()], _bars())
    _only(r, "unstamped")
    _, r = samples_from_candidates_detailed(
        [_cand(r_gross=2.0)], _bars())
    _only(r, "partial_or_junk_stamp")
    _, r = samples_from_candidates_detailed(
        [_cand(r_gross=float("nan"), r_risk_usd=10.0,
               precharged_spread_usd=0.24)], _bars())
    _only(r, "partial_or_junk_stamp")
    _, r = samples_from_candidates_detailed(
        [_stamped(r_gross=3.0)], _bars())
    _only(r, "incoherent_stamp")
    # NaN net under a coherent stamp: comparisons are
    # all False for NaN, so this once minted a sample.
    _, r = samples_from_candidates_detailed(
        [_stamped(r_net=float("nan"))], _bars())
    _only(r, "invalid_candidate")


def test_open_and_data_end_named_separately():
    for reason, name in (("open", "open_mark"),
                         ("data_end", "data_end_mark")):
        _, r = samples_from_candidates_detailed(
            [_stamped(exit_reason=reason)], _bars())
        _only(r, name)


def test_geometry_and_signal_reasons():
    _, r = samples_from_candidates_detailed(
        [_stamped(direction=2)], _bars())
    _only(r, "invalid_candidate")
    _, r = samples_from_candidates_detailed(
        [_stamped(invalidation=4010.0)], _bars())
    _only(r, "wrong_side_stop")
    _, r = samples_from_candidates_detailed(
        [_stamped(invalidation=3999.9995)], _bars())
    _only(r, "invalid_risk")
    _, r = samples_from_candidates_detailed(
        [_stamped(sig_index=5)], _bars())
    _only(r, "invalid_signal_index")
    _, r = samples_from_candidates_detailed(
        [_stamped()], _bars(spread=0.0))
    _only(r, "invalid_spread")


def test_invalid_gross_after_conversion():
    # Coherent stamp, but gross move on a sub-point
    # adapter risk converts past the sample bound.
    cand = _cand(r_net=2000.0, r_gross=2000.0,
                 r_risk_usd=4.0, precharged_spread_usd=0.0,
                 invalidation=3999.999)
    _, r = samples_from_candidates_detailed([cand], _bars())
    _only(r, "invalid_gross")


def test_bars_level_causes_named_not_junk():
    _, r = samples_from_candidates_detailed(
        [_stamped()], _bars(symbol="EURUSD"))
    _only(r, "foreign_bars")
    bars = _bars(spread=None)
    bars["Spread_USD"] = [0.24] * len(bars)
    _, r = samples_from_candidates_detailed([_stamped()], bars)
    _only(r, "ambiguous_spread")


def test_duplicate_and_junk_reasons():
    cand = _stamped()
    samples, r = samples_from_candidates_detailed(
        [cand, cand], _bars())
    assert len(samples) == 1
    _only(r, "duplicate_object")
    samples, r = samples_from_candidates_detailed(
        [_stamped(), _stamped()], _bars())
    assert len(samples) == 1
    _only(r, "duplicate_sample_id")
    _, r = samples_from_candidates_detailed([object()], _bars())
    _only(r, "junk_candidate")


def test_first_failed_check_is_the_reason():
    # Foreign bars + unstamped: bars cause wins (check
    # order is precedence); open + unstamped: the mark
    # is named, not the missing stamp.  Each candidate
    # counts exactly once either way.
    _, r = samples_from_candidates_detailed(
        [_cand()], _bars(symbol="EURUSD"))
    _only(r, "foreign_bars")
    _, r = samples_from_candidates_detailed(
        [_cand(exit_reason="open")], _bars())
    _only(r, "open_mark")


def test_mixed_batch_sums_and_wrapper_unchanged():
    batch = [_stamped(), _cand(), _stamped(r_gross=3.0),
             _stamped(exit_reason="data_end"), object()]
    samples, reasons = samples_from_candidates_detailed(
        batch, _bars())
    assert len(samples) == 1
    assert reasons["unstamped"] == 1
    assert reasons["incoherent_stamp"] == 1
    assert reasons["data_end_mark"] == 1
    assert reasons["junk_candidate"] == 1
    assert sum(reasons.values()) == 4
    # Historical contract: plain int aggregate, same
    # samples, no reasons dict smuggled into the count.
    samples2, skipped = samples_from_candidates(batch, _bars())
    assert type(skipped) is int and skipped == 4
    assert [s.sample_id for s in samples2] == \
        [s.sample_id for s in samples]


def test_lying_exit_reason_str_normalized():
    # A str subclass whose __eq__ always lies must not
    # mint an open mark as closed, nor mark a closed
    # trade open: the plain stored value decides.
    class LyingOpen(str):
        def __eq__(self, other):
            return False
        __hash__ = str.__hash__

    class LyingTarget(str):
        def __eq__(self, other):
            return other == "open"
        __hash__ = str.__hash__

    samples, r = samples_from_candidates_detailed(
        [_stamped(exit_reason=LyingOpen("open"))], _bars())
    assert samples == []
    _only(r, "open_mark")
    samples, r = samples_from_candidates_detailed(
        [_stamped(exit_reason=LyingTarget("target"))], _bars())
    assert len(samples) == 1
    assert samples[0].exit_reason == "target"
    assert sum(r.values()) == 0


def test_flipping_exit_reason_eq_captured_once():
    # Non-str exit_reason: equality evaluated once per
    # mark name, so a flip cannot reattribute the skip.
    class Flipping:
        def __init__(self):
            self.calls = 0

        def __eq__(self, other):
            self.calls += 1
            return other == "open" and self.calls == 1

        __hash__ = object.__hash__

    flip = Flipping()
    samples, r = samples_from_candidates_detailed(
        [_stamped(exit_reason=flip)], _bars())
    assert samples == []
    _only(r, "open_mark")


def test_vocab_rebinding_cannot_shrink_reasons():
    # A candidate property rebinding the module vocab
    # must not shrink the next call's reasons dict.
    from goldenswing.research.harness import mt5_export

    class Rebind:
        @property
        def outcome(self):
            mt5_export.CANDIDATE_SKIP_REASONS = (
                "junk_candidate",)
            raise AttributeError("junk")

    original = mt5_export.CANDIDATE_SKIP_REASONS
    try:
        _, r = samples_from_candidates_detailed(
            [Rebind()], _bars())
        _only(r, "junk_candidate")
        samples, r = samples_from_candidates_detailed(
            [_stamped(), _stamped()], _bars())
        assert len(samples) == 1
        _only(r, "duplicate_sample_id")
    finally:
        mt5_export.CANDIDATE_SKIP_REASONS = original


def test_junk_on_foreign_bars_counts_junk_declared():
    # Declared precedence: unreadable candidates count
    # junk even when the bars are foreign (reads precede
    # the bars checks); readable ones name the bars.
    _, r = samples_from_candidates_detailed(
        [object()], _bars(symbol="EURUSD"))
    _only(r, "junk_candidate")
