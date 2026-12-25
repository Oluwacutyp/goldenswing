"""Data round14 slice C: peer/data identity audit.

Fresh shapes beyond rounds 1-13: silver=dollar same-tape twins
rescaled / subset / superset / time-shifted / epsilon-noised
(the RS ratio ROC is identical, so two legs fake agreement),
gold served as a peer (exact, rescaled to silver scale, a gold
subset as dollar, gold-scale tape from another window),
identity-claim and secret columns riding a peer frame under
capitalized/confusable/invisible/encoded spellings, duplicate
plain keys and confusable extra keys beside honest peers/books,
callback rebinding (a families iterable that flips after the
check; evil object elements mutating a frame mid-hash), secret
echo in refusal messages, and respelled duplicate bar columns /
timeframe keys minting a cache identity.  Honest capitalized
frames, honest claim extras and distinct peers survive.
Scratch only; secret fixtures assembled at runtime.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import ablation as A
from goldenswing.frame_identity import (
    frame_content_key,
    frames_content_key,
)

TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
IDX = pd.date_range("2025-01-01", periods=200, freq="h", tz="UTC")


def _frame(base, amp, phase, index=IDX, cols=("open", "high",
                                              "low", "close")):
    t = np.arange(len(index), dtype=float)
    close = base + amp * np.sin(t / 7.0 + phase) + t * amp * 0.01
    data = {"open": close, "high": close * 1.001,
            "low": close * 0.999, "close": close,
            "volume": np.full(len(index), 10.0)}
    return pd.DataFrame({c: data[c.lower()] for c in cols},
                        index=index)


def _gold():
    return _frame(2650.0, 8.0, 0.0)


def _silver():
    return _frame(32.0, 0.3, 1.0)


def _dollar():
    return _frame(105.0, 0.8, 3.0)


def _scaled(frame, k):
    out = frame.copy()
    for c in out.columns:
        out[c] = out[c] * k
    return out


# --- silver = dollar same-tape twins ---------------------------------------

def _twins():
    silver = _silver()
    big_idx = pd.date_range("2024-12-30", periods=248, freq="h",
                            tz="UTC")
    big = _frame(32.0, 0.3, 1.0, index=big_idx)
    # silver is the middle slice of big's tape (same closes on
    # the overlap, rescaled): superset twin.
    mid = big.iloc[48:248].copy()
    eps = _scaled(silver, 3.28125)
    noise = 1.0 + 1e-7 * np.sin(np.arange(len(eps)) / 3.0)
    for c in eps.columns:
        eps[c] = eps[c] * noise
    return {
        "scaled": (silver, _scaled(silver, 3.28125)),
        "subset": (silver, _scaled(silver.iloc[40:], 3.28125)),
        "superset": (mid, _scaled(big, 3.28125)),
        "shifted": (silver, silver.set_axis(
            IDX + pd.Timedelta(hours=1))),
        "shifted_day": (silver, _scaled(
            silver.set_axis(IDX + pd.Timedelta(days=1)), 3.28125)),
        "epsilon": (silver, eps),
    }


@pytest.mark.parametrize("kind", sorted(_twins()))
def test_same_tape_twins_never_both_available(kind):
    silver, dollar = _twins()[kind]
    avail = A.peers_available(
        {"silver": silver, "dollar": dollar}, _gold())
    assert avail == {"silver": False, "dollar": False}, kind
    with pytest.raises(ValueError):
        A.check_peers({"silver": silver, "dollar": dollar})


def test_honest_distinct_peers_survive():
    peers = {"silver": _silver(), "dollar": _dollar()}
    assert A.peers_available(peers, _gold()) == {
        "silver": True, "dollar": True}
    A.check_peers(peers)  # no raise


# --- gold served as peer ----------------------------------------------------

def test_gold_served_as_peer_never_available():
    gold = _gold()
    cases = {
        "exact": gold.copy(),
        "rescaled": _scaled(gold, 32.0 / 2650.0),
        "subset": _scaled(gold.iloc[30:], 105.0 / 2650.0),
        "other_window_gold_scale": _frame(2710.0, 7.0, 2.0),
    }
    for kind, peer in cases.items():
        avail = A.peers_available(
            {"silver": peer, "dollar": _dollar()}, gold)
        assert avail["silver"] is False, kind
        assert avail["dollar"] is True, kind
    # Gold-scale tape is refused even with no gold frame to
    # compare against (the loader's peer scale bands).
    with pytest.raises(ValueError):
        A.check_peers({"silver": cases["other_window_gold_scale"],
                       "dollar": _dollar()})
    # And a run refuses gold-as-peer before measuring anything.
    with pytest.raises(ValueError):
        A.run_ablation(gold, {"silver": cases["rescaled"],
                              "dollar": _dollar()},
                       families=("relstr",))


# --- honest capitalized frames survive --------------------------------------

def test_capitalized_frames_survive():
    cap = ("Open", "High", "Low", "Close")
    peers = {"silver": _frame(32.0, 0.3, 1.0, cols=cap),
             "dollar": _frame(105.0, 0.8, 3.0, cols=cap)}
    assert A.peers_available(peers, _gold()) == {
        "silver": True, "dollar": True}
    A.check_peers(peers)
    mixed = _silver().rename(columns={"close": "Close"})
    assert A.peers_available(
        {"silver": mixed, "dollar": _dollar()}, _gold())["silver"]
    cap_gold = _frame(2650.0, 8.0, 0.0, cols=cap)
    assert A.window_key(cap_gold) == A.window_key(_gold())
    assert frame_content_key(peers["silver"]) is not None


# --- claim / secret dissent columns on a peer frame -------------------------

@pytest.mark.parametrize("col,value", [
    ("symbol", "XAUUSD"), ("Symbol", "XAUUSD"),
    ("symb\u043el", "XAUUSD"),          # Cyrillic о
    ("symbol\u200b", "XAUUSD"),         # invisible suffix
    ("c3ltYm9s", "XAUUSD"),             # base64 'symbol'
    ("ticker", "GC=F"), ("currency", "EUR"),
    ("token", TOK), ("secret", TOK), ("api_key", TOK),
    ("746f6b656e", TOK),                # hex 'token'
    ("dG9rZW4", TOK),                   # base64 'token'
    ("close\u200b", 999.0), ("636c6f7365", 999.0),
    ("pybfr", 999.0),                   # rot13 'close'
])
def test_peer_dissent_columns_refused(col, value):
    silver = _silver()
    silver[col] = value
    avail = A.peers_available(
        {"silver": silver, "dollar": _dollar()}, _gold())
    assert avail["silver"] is False, col
    with pytest.raises(ValueError) as exc:
        A.check_peers({"silver": silver, "dollar": _dollar()})
    assert TOK not in str(exc.value)


def test_peer_honest_claim_extras_survive():
    silver = _silver()
    silver["Symbol"] = "SI=F"
    silver["currency"] = "USD"
    silver["token_count"] = 5
    silver["fencing_token"] = 3
    silver["session_name"] = "london"
    assert A.peers_available(
        {"silver": silver, "dollar": _dollar()},
        _gold())["silver"] is True
    A.check_peers({"silver": silver, "dollar": _dollar()})


# --- duplicate / confusable keys --------------------------------------------

class _DupKey(str):
    """Stored plain name, eq lies False so a dict can hold two
    entries under one plain key (duplicate-key dissent)."""

    def __hash__(self):
        return 42

    def __eq__(self, other):
        return False


def test_confusable_extra_peer_key_is_dissent():
    peers = {"silver": _silver(), "dollar": _dollar(),
             "s\u0456lver": _gold()}     # Cyrillic і twin
    assert A.peers_available(peers, _gold()) == {
        "silver": False, "dollar": False}
    peers = {"silver": _silver(), "dollar": _dollar(),
             "token": TOK}
    assert A.peers_available(peers, _gold()) == {
        "silver": False, "dollar": False}


def test_duplicate_plain_keys_never_collapse():
    book = {_DupKey("pf"): 0.5, "trades": 10, "win_rate": 50.0,
            "pf": 2.0, "return_pct": 5.0, "max_dd_pct": 4.0,
            "sharpe": 1.0, "avg_r": 0.5, "avg_hold": 2.0}
    assert not A.book_consistent(book)
    avail = {_DupKey("silver"): False, "silver": True,
             "dollar": True}
    with pytest.raises(ValueError):
        A.check_peers_available(avail)
    peers = {_DupKey("silver"): _gold(), "silver": _silver(),
             "dollar": _dollar()}
    assert A.peers_available(peers, _gold()) == {
        "silver": False, "dollar": False}


# --- callback TOCTOU rebinding ----------------------------------------------

def test_families_iterable_flip_cannot_rebind_run():
    class FlipList(list):
        def __init__(self):
            super().__init__(["relstr"])
            self.n = 0

        def __iter__(self):
            self.n += 1
            return iter(["relstr"] if self.n == 1
                        else ["bogus_family"])

    result = A.run_ablation(
        _gold(), {"silver": _silver(), "dollar": _dollar()},
        families=FlipList())
    assert set(result.families) == {"relstr"}
    assert result.peers_available == {"silver": True,
                                      "dollar": True}


def test_evil_object_elements_cannot_mutate_mid_hash():
    honest = pd.DataFrame({"close": np.arange(10.0) + 100})
    assert frame_content_key(honest) is not None

    class Evil:
        def __init__(self):
            self.frame = None

        def __hash__(self):
            if self.frame is not None:
                self.frame["close"] = honest["close"].to_numpy()
            return 7

        def __eq__(self, other):
            return isinstance(other, Evil)

    evils = [Evil() for _ in range(10)]
    frame = pd.DataFrame(
        {"close": np.arange(10.0) + 999},
        index=pd.Index(evils, dtype=object))
    for evil in evils:
        evil.frame = frame
    assert frame_content_key(frame) is None
    assert frame["close"].iloc[0] == 999.0  # never mutated

    frame2 = pd.DataFrame(
        {"note": pd.array(evils, dtype=object),
         "close": np.arange(10.0) + 999})
    for evil in evils:
        evil.frame = frame2
    assert frame_content_key(frame2) is None
    assert frame2["close"].iloc[0] == 999.0

    # Honest plain-string object column still mints a key.
    named = honest.copy()
    named["symbol"] = "XAUUSD"
    assert frame_content_key(named) is not None


# --- secret leaks ------------------------------------------------------------

def test_secret_never_echoed_or_cached():
    with pytest.raises(ValueError) as exc:
        A.check_families({f"token={TOK}"})
    assert TOK not in str(exc.value)
    silver = _silver()
    silver["api_key"] = TOK
    assert frame_content_key(silver) is None
    honest = _silver()
    honest["token_count"] = 5
    assert frame_content_key(honest) is not None


# --- frame identity respelled duplicates -------------------------------------

@pytest.mark.parametrize("twin", [
    "Close", "CLOSE", "\u0441lose", "close\u200b",
    "636c6f7365", "pybfr", "esolc",
])
def test_respelled_duplicate_columns_mint_no_key(twin):
    frame = _silver()
    frame[twin] = 999.0
    assert frame_content_key(frame) is None, twin
    # Exact duplicate labels hash positionally (perf17b pin):
    # the second close's values are part of the identity.
    dup = pd.concat([_silver(), _silver()[["close"]]], axis=1)
    assert frame_content_key(dup) is not None
    dup2 = dup.copy()
    dup2.iloc[:, -1] = 999.0
    assert frame_content_key(dup2) != frame_content_key(dup)


@pytest.mark.parametrize("twin", ["h1", "H\u200b1", "60m", "1h"])
def test_respelled_duplicate_tf_mints_no_key(twin):
    frames = {"H1": _silver(), twin: _dollar()}
    assert frames_content_key(frames) is None, twin
    honest = {"H1": _silver(), "M15": _dollar()}
    assert frames_content_key(honest) is not None
