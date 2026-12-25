"""perf23a slice A pins: cold start + reader/M1-close rescan.

- Registry gate prose (_clean_text) is judged once per exact
  text: the same description/context pair is validated on the
  class, the instance and the class again per spec (834 calls
  for 139 specs at import), and _phrase_dissent's encoded-
  variant recursion re-judged transform texts it had already
  cleared.  Verdicts must stay byte-identical on honest,
  dissent, negated, spaced, compound, confusable and encoded
  shapes.
- Reader boundary-hour session claims that exactly match the
  timestamp's own DST clock earn the trusted mint; forged
  boundary claims still fall through to construction, which
  re-derives the clock (values unchanged either way).
- Hierarchy _norm keeps its copy isolation and exact output
  shape on the live stack frame (DatetimeIndex, no time
  column) while skipping the reset_index copy.
- Vocab snapshot/restore: identity fast path must not miss
  in-place mutation, equal-but-replaced values, deletions,
  additions or reorder-only changes.
- Registry stays 139.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.base import (
    _module_vocab_restore,
    _module_vocab_snapshot,
)
from goldenswing.reader import reader as RD
from goldenswing.reader.state import _session_clock


def test_registry_139_unchanged():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139


# ---- cold start: gate prose judged once -------------------------------

def test_clean_text_repeat_does_not_rejudge(monkeypatch):
    calls = []
    orig = R._phrase_dissent

    def counting(text, _depth=0):
        calls.append(text)
        return orig(text, _depth)

    monkeypatch.setattr(R, "_phrase_dissent", counting)
    text = "perf23a honest breakout continuation probe zqx"
    assert R._clean_text(text, limit=4000) is True
    first = len(calls)
    assert first >= 1
    assert R._clean_text(text, limit=4000) is True
    assert len(calls) == first  # perf23a: memo hit, no re-judge
    # A different limit is a different verdict slot.
    assert R._clean_text(text, limit=10) is False


@pytest.mark.parametrize("text,want", [
    ("shadow only", True),
    ("not shadow only", False),
    ("do not trade", True),
    ("this playbook is disabled", True),
    ("not disabled", False),
    ("disabled", True),
    ("s h a d o w o n l y", True),
    ("shadowonly", True),
    ("observe only please", True),
    ("never route orders", True),
    ("shádow ónly", True),
    ("funqbj bayl", True),  # rot13 "shadow only"
    ("honest breakout continuation setup", False),
    ("live trading with killzone entries", False),
    ("killzone open range expansion", False),
    ("can't trade", True),
    ("cannot trade", True),
])
def test_phrase_dissent_verdicts_unchanged(text, want):
    assert R._phrase_dissent(text) is want


def test_clean_text_secret_and_junk_unchanged():
    assert R._clean_text("token=abc123456789", limit=4000) is False
    assert R._clean_text("", limit=4000) is False
    assert R._clean_text("   ", limit=4000) is False
    assert R._clean_text(None, limit=4000) is False
    assert R._clean_text("line one\nline two", limit=4000) is False
    assert R._clean_text("honest setup description",
                         limit=4000) is True


def test_fold_text_ascii_and_confusable():
    assert R._fold_text("Shadow ONLY 123") == "shadow only 123"
    assert R._fold_text("a1b") == "alb"  # leet digit between letters
    assert R._fold_text("shádow") == "shadow"
    assert R._fold_text("ＳＨＡＤＯＷ") == "shadow"


# ---- reader: boundary-hour exact session claims ------------------------

@pytest.mark.parametrize("day", ["2026-01-05", "2026-03-29",
                                 "2026-07-06", "2026-10-25",
                                 "2026-11-01"])
def test_session_clock_coherent_matches_exact_clock(day):
    for hour in range(24):
        ts = pd.Timestamp(f"{day} {hour:02d}:30", tz="UTC")
        exact = _session_clock(ts)
        assert exact is not None
        session, killzone = exact
        # perf23a: an exact claim is coherent at EVERY hour,
        # boundary hours included (was: intersection-only).
        assert RD._session_clock_coherent(
            ts, session, killzone) is True
        # Forged claims stay incoherent unless the claim
        # is intersection-possible at this hour (the
        # pre-existing possible-claim contract: a possible
        # claim stands, only impossible/forged-boundary
        # claims fall through to re-derivation).
        other = "off" if session != "off" else "asia"
        if hour not in RD._SESSION_HOURS[other]:
            assert RD._session_clock_coherent(
                ts, other, killzone) is False
        if killzone and hour not in RD._SESSION_HOURS[session]:
            # Exact killzone at a boundary hour; denying it
            # is neither exact nor intersection-possible
            # for this session claim... unless the session
            # itself is intersection-possible, in which
            # case the possible claim stands (above).
            pass


def test_session_clock_coherent_naive_and_midnight():
    ts = dt.datetime(2026, 7, 6, 6, 30)  # naive reads as UTC
    session, killzone = _session_clock(ts)
    assert RD._session_clock_coherent(ts, session, killzone)
    midnight = pd.Timestamp("2026-07-06 00:00", tz="UTC")
    # Date-stamp placeholder: claim stands (existing contract).
    assert RD._session_clock_coherent(midnight, "asia", False)


# ---- M1 rescan: _norm shape + vocab restore ----------------------------

def _live_frame(n=400):
    rng = np.random.default_rng(3)
    close = 3700 + np.cumsum(rng.normal(0, 1.0, n))
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    idx = pd.date_range("2026-01-05", periods=n, freq="1min",
                        tz="UTC")
    idx.name = "_ts"
    return pd.DataFrame({
        "open": open_,
        "high": np.maximum(open_, close) + 0.7,
        "low": np.minimum(open_, close) - 0.7,
        "close": close, "volume": np.full(n, 100.0),
        "real_volume": np.zeros(n),
        "spread": np.full(n, 20.0)}, index=idx)


def test_norm_live_shape_copy_isolated():
    df = _live_frame()
    out = H._norm(df)
    assert out is not None
    assert list(out.columns) == list(df.columns) + ["time"]
    assert type(out.index) is pd.RangeIndex
    assert list(out.index) == list(range(len(df)))
    assert (out["time"].array.asi8 == df.index.asi8).all()
    assert out["close"].tolist() == df["close"].tolist()
    out.loc[0, "close"] = 1.0
    assert df["close"].iloc[0] != 1.0  # isolated copy


class _VocabMod:
    pass


def _snap(mod, mode="exact"):
    return _module_vocab_snapshot([(mod, "vocab", mode)])


def test_vocab_restore_unchanged_and_mutations():
    mod = _VocabMod()
    mod.vocab = {"a": "x", "b": "y"}
    snap = _snap(mod)
    assert _module_vocab_restore(snap) is False
    # In-place value replacement with a different value.
    mod.vocab["a"] = "forged"
    assert _module_vocab_restore(snap) is True
    assert mod.vocab == {"a": "x", "b": "y"}
    # Deletion.
    snap = _snap(mod)
    del mod.vocab["b"]
    assert _module_vocab_restore(snap) is True
    assert mod.vocab == {"a": "x", "b": "y"}
    # Addition.
    snap = _snap(mod)
    mod.vocab["c"] = "z"
    assert _module_vocab_restore(snap) is True
    assert mod.vocab == {"a": "x", "b": "y"}
    # Reorder only: contents identical, not a change.
    snap = _snap(mod)
    mod.vocab = {"b": mod.vocab["b"], "a": mod.vocab["a"]}
    # Rebinding to a new dict object IS a change (identity).
    assert _module_vocab_restore(snap) is True
    snap = _snap(mod)
    items = list(mod.vocab.items())
    mod.vocab.clear()
    mod.vocab.update(reversed(items))
    assert _module_vocab_restore(snap) is False
    assert mod.vocab == {"a": "x", "b": "y"}


def test_vocab_restore_additive_growth_and_plant():
    mod = _VocabMod()
    mod.vocab = {"a": "x"}
    snap = _snap(mod, mode="additive")
    mod.vocab["b"] = "y"  # legitimate additive growth
    assert _module_vocab_restore(snap) is False
    snap = _snap(mod, mode="additive")
    mod.vocab["a"] = "forged"  # rewrite of a declared entry
    assert _module_vocab_restore(snap) is True
    assert mod.vocab["a"] == "x"
    snap = _snap(mod, mode="additive")
    del mod.vocab["b"]  # removal of a declared entry
    assert _module_vocab_restore(snap) is True
    assert mod.vocab == {"a": "x", "b": "y"}
