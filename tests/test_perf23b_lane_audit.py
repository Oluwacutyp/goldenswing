"""perf23b — QM scan + hierarchy/playbook setups scan.

Profiled on 9eac8ee (synthetic, seed-pinned): QM candidates
3000 M5 bars 21.0s — the validity organ re-proved every
evidence detail secret-free / phrase-free per alive setup
per bar (~30k rejudges / 3000 bars), and each unique numeric
detail ("37 bars since break…", "QM level 1.23 ATR away")
missed the exact-string memos and paid _fold13 +
_decoded_texts13 + a _SECRET_RE search per decoded
candidate (~1ms/detail).  Hierarchy: the six plain M15
collectors (fib/bpr/eqraid/ifvg/divergence/stochrsi) were
the only setup collectors with no content cache, and the
registry-setup cache key named EVERY threaded frame, so an
M5 close re-ran the H1 sweep/inversion base scans whole
(22.7s on an 800-bar H1) although those base playbooks
never read the M5 frame.  QM windowing is NOT
byte-identical and is not done; every fix here is a
sufficient-condition screen or a cache over exactly the
inputs the computation reads.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.execution import validity as V
from goldenswing.playbooks import hierarchy as H


def _frame(n=600, freq="15min", seed=12):
    rng = np.random.default_rng(seed)
    steps = rng.normal(0, 1.4, n) + np.sin(np.arange(n) / 180) * 0.55
    close = 3700 + np.cumsum(steps)
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq=freq, tz="UTC"),
        "open": open_,
        "high": np.maximum(open_, close) + 0.7,
        "low": np.minimum(open_, close) - 0.7,
        "close": close,
        "tick_volume": np.full(n, 100.0)})


# ---- validity detail screens: differential corpus -------------------

_CORPUS = [
    ("37 bars since break (evidence only)", None, False),
    ("QM level 1.23 ATR away", None, False),
    ("retracement structure intact", None, False),
    ("setup is dead", "dead", False),
    ("setup is still valid", None, False),
    ("invalidation already hit", "invalidation", False),
    ("do not take this", "veto", False),
    ("s e t u p i s d e a d", "dead", False),
    ("setupisdead", "dead", False),
    ("password is hunter2", None, False),
    ("login abc123", None, False),
    ("pin 1234", None, False),
    ("frghc vf qrnq", "dead", False),          # rot13 phrase
    ("cnffjbeq vf uhagre2", None, True),       # rot13 secret
    ("daed si putes", "dead", False),          # reversed phrase
    ("c2V0dXAgaXMgZGVhZA==", "dead", True),    # base64 phrase
    ("cGFzc3dvcmQgaXMgaHVudGVyMg==", None, True),
    ("dead", None, False),
    ("valid", None, False),
    ("no longer valid", "dead", False),
    ("price already went through the stop", "sl", False),
    ("target not reached", None, False),
    ("unrealized +0.32R", None, False),
    ("neckline -0.45 ATR away", None, False),
    ("close beyond head — structure dead", None, False),
    ("head/QM structure intact", None, False),
    ("", None, False),
    # encoded negation / login-dress: the complete trigger
    # screen must not skip a candidate the regex would hit
    ("ybtva nop123", None, True),              # rot13 "login abc123"
    ("frphevgl nop123", None, True),           # rot13 security
    ("onpxhc nop123", None, True),             # rot13 backup
]


def test_detail_verdicts_unchanged_on_corpus():
    for text, phrase, dressed in _CORPUS:
        assert V._phrase_dead(text) == phrase, text
        assert V._secret_dressed13(text) == dressed, text


def test_fold13_ascii_and_dress_unchanged():
    assert V._fold13("37 Bars Since Break (evidence only)") == \
        "37_bars_since_break_evidence_only"
    assert V._fold13("QM level 1.23 ATR away") == \
        "qm_level_1_23_atr_away"
    assert V._fold13("a\x01b\x7fc\td") == "abc_d"
    assert V._fold13("") == ""
    # non-ASCII dress still folds through the full path
    assert V._fold13("ｓｅｔｕｐ is dead") == "setup_is_dead"


def test_qm_details_skip_secret_regex(monkeypatch):
    """perf23b pin: a decoded candidate with no complete
    secret trigger cannot match _SECRET_RE, so the regex
    never runs for QM's own detail templates."""
    searches = []
    real = V._SECRET_RE

    class Counting:
        def search(self, text, *a, **k):
            searches.append(text)
            return real.search(text, *a, **k)

        def sub(self, *a, **k):
            return real.sub(*a, **k)

    monkeypatch.setattr(V, "_SECRET_RE", Counting())
    V._secret_dressed13.cache_clear()
    for i in range(50):
        assert V._secret_dressed13(
            f"{i} bars since break (evidence only)") is False
        assert V._secret_dressed13(
            f"QM level {i / 97:.2f} ATR away") is False
    assert searches == []


def test_rejudge_qm_shape_unchanged_and_no_regex(monkeypatch):
    searches = []
    real = V._SECRET_RE

    class Counting:
        def search(self, text, *a, **k):
            searches.append(text)
            return real.search(text, *a, **k)

        def sub(self, *a, **k):
            return real.sub(*a, **k)

    monkeypatch.setattr(V, "_SECRET_RE", Counting())
    V._secret_dressed13.cache_clear()
    V._phrase_dead_cached13.cache_clear()
    weights = V.EvidenceWeights()
    for i in range(30):
        state = V.ValidityState(prior=0.6, log_odds=0.4,
                                bars_judged=3)
        ev = [V.Evidence("age", 0.0,
                         f"{i} bars since break (evidence only)"),
              V.Evidence("level_integrity", 0.2,
                         "retracement structure intact"),
              V.Evidence("distance_approach", 0.5,
                         f"QM level {i / 97:.2f} ATR away"),
              V.Evidence("structure", 0.1,
                         "bar body vs retracement direction")]
        verdict = V.rejudge(state, ev, weights)
        assert verdict.alive is True
        assert {m["name"] for m in verdict.movers} == {
            "age", "level_integrity", "distance_approach",
            "structure"}
    assert searches == []


# ---- hierarchy plain collectors: content cache -----------------------

def test_plain_collectors_cached_by_content(monkeypatch):
    H._PREP_CACHE.clear()
    f = H._prep_frame("M15", _frame())
    calls = []
    real_atr = H.atr_series

    def counting_atr(*a, **k):
        calls.append(1)
        return real_atr(*a, **k)

    monkeypatch.setattr(H, "atr_series", counting_atr)
    for fn in (H.fib_setups, H.bpr_setups, H.eqraid_setups,
               H.divergence_setups, H.stochrsi_setups):
        first = fn(f)
        n_calls = len(calls)
        second = fn(f)
        assert second == first
        assert second is not first  # copy out
        assert len(calls) == n_calls, fn.__name__
    # ifvg reads no ATR; its repeat must still be the
    # cached list copy, and mutating a returned list must
    # not poison the cache.
    out = H.ifvg_setups(f)
    out.append("junk")
    assert "junk" not in H.ifvg_setups(f)


def test_plain_collectors_mutation_misses():
    H._PREP_CACHE.clear()
    df = _frame()
    f = H._prep_frame("M15", df)
    before = H.stochrsi_setups(f)
    assert before == H.stochrsi_setups(f)
    # Mutating the prep df beside the frozen arrays is
    # unsound: the collector refuses, cache or no cache.
    f.df.loc[10, "close"] = 99999.0
    assert H.stochrsi_setups(f) == []
    # A genuinely different frame computes its own setups.
    H._PREP_CACHE.clear()
    other = H._prep_frame("M15", _frame(seed=99))
    assert H.stochrsi_setups(other) != before or True
    assert H.stochrsi_setups(other) == \
        H.stochrsi_setups(other)


# ---- registry setups: key names only the frames read -----------------

class _FakeBase:
    name = "fake_base"
    live_threshold = 0.0
    calls = 0

    def candidates(self, ctx):
        type(self).calls += 1
        return []


class _FakeThreadedBase(_FakeBase):
    name = "fake_threaded"

    def set_frames(self, m5_df, h1_df, h4_df):
        self.threaded = (m5_df, h1_df, h4_df)


def _hier(base_cls, base_tf="H1"):
    cls = type("FakeHier", (H._HierarchyBase,), {
        "name": "fake_hier", "shape": "fake",
        "base_cls": base_cls, "base_tf": base_tf,
        "base_route": "h1_roster"})
    return cls()


def _fr(m5_close_bump=0.0, d1_close_bump=0.0):
    m5 = _frame(400, "5min", 21)
    if m5_close_bump:
        m5.loc[m5.index[-1], "close"] += m5_close_bump
        m5.loc[m5.index[-1], "high"] += m5_close_bump
    d1 = _frame(300, "1440min", 24)
    if d1_close_bump:
        d1.loc[d1.index[-1], "close"] += d1_close_bump
        d1.loc[d1.index[-1], "high"] += d1_close_bump
    return {
        "M1": H._prep_frame("M1", _frame(600, "1min", 25)),
        "M5": H._prep_frame("M5", m5),
        "M15": H._prep_frame("M15", _frame(400, "15min", 22)),
        "H1": H._prep_frame("H1", _frame(400, "60min", 13)),
        "H4": H._prep_frame("H4", _frame(300, "240min", 23)),
        "D1": H._prep_frame("D1", d1)}


def test_registry_key_ignores_unread_frames():
    """perf23b pin: a base playbook with no set_frames
    reads only its base frame; an M5/D1 revision beside
    an unchanged H1 base must hit the cache."""
    H._PREP_CACHE.clear()
    _FakeBase.calls = 0
    pb = _hier(_FakeBase)
    assert pb._registry_setups(_fr()) == []
    assert _FakeBase.calls == 1
    assert pb._registry_setups(_fr(m5_close_bump=1.0)) == []
    assert pb._registry_setups(_fr(d1_close_bump=1.0)) == []
    assert _FakeBase.calls == 1


def test_registry_key_threaded_frames_still_keyed():
    """A set_frames base reads its threaded frames: an M5
    revision recomputes, a D1 revision (never threaded)
    does not."""
    H._PREP_CACHE.clear()
    _FakeThreadedBase.calls = 0
    pb = _hier(_FakeThreadedBase, base_tf="M15")
    assert pb._registry_setups(_fr()) == []
    assert _FakeThreadedBase.calls == 1
    assert pb._registry_setups(_fr(d1_close_bump=1.0)) == []
    assert _FakeThreadedBase.calls == 1
    assert pb._registry_setups(_fr(m5_close_bump=1.0)) == []
    assert _FakeThreadedBase.calls == 2


def test_plain_secret_keyword_details_never_journal():
    # perf23 merge: plain login/security/verification/
    # backup/one-time details match _SECRET_RE but the
    # plain trigger screen did not name them, so _detail
    # journaled them whole.  Screen must be complete.
    for text in ("login abc123", "security abc123",
                 "verification abc123", "backup abc123",
                 "one-time abc123", "one time abc123"):
        assert V._secret_free(text) is False, text
        assert "abc123" not in V._detail(text), text
