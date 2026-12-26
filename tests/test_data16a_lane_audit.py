"""Data round16 slice A: loader/ablation/mtf dissent.

Base85/ascii85/uu/morse/punycode twins, reversed/rot13/
atbash/caesar synonyms, chunk separators past round15,
standard base32, and forged authority whose claim is a
new synonym (real/actual/approved/.../accredited/
confirmed/recognized/vetted/proven), obfuscated,
transformed, encoded or spelled beside the honest column
read as honest extras on the loader surfaces.  Honest
fields (pass_rate, official_volume, real_volume,
true_range, canonical_form), near misses and all 139
registry names still read clean; a permissive injected
judge/canon capability cannot mint the twin, and a value
callback rebinding the vocab mid-clean cannot widen the
next clean."""
from __future__ import annotations

import base64

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import ablation as A
from goldenswing.backtest import data as D
from goldenswing.backtest import mtf_data as M


def _frame(extra=None, value=9999.0, n=60):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    df = pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1, "volume": 1.0},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))
    if extra is not None:
        df[extra] = value
    return df


_TWINS = (
    # base85 / ascii85 (framed, chunked) / uu / base32
    "V{C78Wd", "@r-()AH", "<~@r-()AH~>", "V{C7 8Wd",
    "@r-( )AH", "%8VQO<V4", "$;W!E;@", "MNWG643F",
    "MNWG_643F", "MNWG/643F",
    # chunk separators past round15
    "Y2xv/c2U=", "Y2xv:c2U=", "63:6c:6f:73:65",
    "63/6c/6f/73/65", "63|6c|6f|73|65",
    # morse, plain / slash / unicode dress
    "-.-. .-.. --- ... .", "-.-./.-../---/.../.",
    "−·−· ·−·· −−− ··· ·", "--- .--. . -.",
    # punycode homoglyph twins
    "xn--lose-k6d", "xn--clse-1nd",
    # transformed synonyms / stems / price affix
    "gnisolc", "pybfvat", "xolhv", "lkvm", "dmptf",
    "gnisolc_price", "xolhv_price", "dmptf_price",
    "(lose",
    # authority synonyms, plain / glued / composed
    "real_close", "actual_close", "approved_close",
    "validated_close", "authorised_close",
    "authorized_close", "attested_close", "endorsed_close",
    "sanctioned_close", "legitimate_close", "legit_close",
    "officially_close", "accredited_close",
    "confirmed_close", "recognized_close",
    "recognised_close", "vetted_close", "proven_close",
    "approvedclose", "closeapproved", "approved_gnisolc",
    "approved_MNWG643F", "official_V{C78Wd",
    "official -.-. .-.. --- ... .", "official_gnisolc",
    "V{C78Wd_official",
    # obfuscated / transformed / encoded / spelled claim
    "offi\u200bcial_close", "officíal_close",
    "оfficial_close", "0fficial_close", "off1cial_close",
    "laiciffo_close", "bssvpvny_close",
    "b2ZmaWNpYWw=_close", "6f6666696369616c_close",
    ("oscar foxtrot foxtrot india charlie india "
     "alpha lima close"),
)


def test_loader_round16_twins_absent():
    for extra in _TWINS:
        assert len(D.clean_bars(_frame(extra))) == 0, repr(extra)
        with pytest.raises(ValueError):
            D._clean_ohlcv(_frame(extra))
    # Container dress carries the new shapes too.
    for extra in (("V{C78Wd",), frozenset({"approved_close"}),
                  (b"-.-. .-.. --- ... .",)):
        assert len(D.clean_bars(_frame(extra))) == 0, repr(extra)


def test_claim_round16_symbol_twins_refused():
    for extra in ("approved_symbol", "real_symbol",
                  base64.b85encode(b"symbol").decode(),
                  "xn--ymbol-g2e", "official_symbol",
                  "... -.-- -- -... --- .-.."):
        df = _frame(extra, "EURUSD")
        df["symbol"] = "GC=F"
        assert D._claim_columns_ok(df, "GC=F") is False, \
            repr(extra)


def test_ablation_peer_round16_twins_refused():
    for extra in _TWINS:
        assert A._canonical_peer(
            _frame(extra), "silver") is None, repr(extra)
    # Capability mint: a permissive injected canon cannot
    # wave the twin through the merged judge.
    assert A._canonical_peer(
        _frame("approved_close"), "silver",
        _canon=lambda col, vocab: None) is None


def test_mtf_cache_round16_twin_refused(monkeypatch, tmp_path):
    # Cache carrying a round16 twin beside honest bars:
    # clean_bars would drop it unread, so the cache judge
    # must refuse and refetch, never serve over dissent.
    start, end = "2026-11-01", "2026-11-10"
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    cp = M._cache_path("H1", start, end)
    _frame("approved_close", n=216).to_csv(cp)
    fetched = _frame(n=216)
    monkeypatch.setattr(
        M, "fetch_oanda_range", lambda *a, **k: fetched)
    out = M.load_oanda("H1", start, end)
    assert out is fetched
    # Capability mint: permissive injected judge still
    # cannot mint the round16 twin cache.
    _frame("approved_close", n=216).to_csv(cp)
    out = M.load_oanda("H1", start, end,
                       _judge=lambda cols: False)
    assert out is fetched


def test_callback_rebind_does_not_widen_next_clean():
    saved = {name: getattr(D, name) for name in
             ("_AUTHORITY_WORDS", "_round15_identity",
              "_decoded_stem")}

    class Evil(float):
        def __float__(self):
            D._AUTHORITY_WORDS = frozenset()
            D._round15_identity = lambda text: None
            return float.__float__(self)

    df = _frame("approved_close")
    df["open"] = pd.array(
        [Evil(3700.0)] + list(df["open"].iloc[1:]),
        dtype=object)
    try:
        assert len(D.clean_bars(df)) == 0
        assert len(D.clean_bars(_frame("approved_close"))) == 0
        assert len(D.clean_bars(_frame())) == 60
    finally:
        for name, value in saved.items():
            setattr(D, name, value)


def test_honest_extras_near_misses_and_139_preserved():
    honest = ["pass_rate", "pwd_changed_at", "official_volume",
              "approved_volume", "real_volume", "legit_volume",
              "confirmed_volume", "true_range", "canonical_form",
              "validated_session", "primary_close",
              "source_close", "session_high", "open_interest",
              "old", "stir", "gnisol", "xolh"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    assert len(D.clean_bars(df)) == 60
    # Peer honest subset (frame_identity already refuses
    # "stir" upstream; that overreach is not this slice).
    peer = _frame()
    for name in honest:
        if name != "stir":
            peer[name] = 3700.0
    assert A._canonical_peer(peer, "silver") is not None
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    df = pd.concat(
        [_frame(),
         pd.DataFrame(1.0, index=_frame().index,
                      columns=list(EXECUTE_PLAYBOOK_NAMES))],
        axis=1)
    assert len(D.clean_bars(df)) == 60
    # Exact-hair band edge stays honest, a hair below is
    # foreign tape.
    edge = _frame()
    edge[["open", "high", "low", "close"]] = 50.0
    assert D._scale_ok(edge, "GC=F") is True
    edge[["open", "high", "low", "close"]] = 49.999999
    assert D._scale_ok(edge, "GC=F") is False
