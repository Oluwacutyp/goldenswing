"""Reader round16 slice A: dissent past round 15.

Chunked encodings with slash/colon/semicolon/pipe/comma
and mixed separators, standard base32 (chunked too),
base85/ascii85/uu, morse and punycode twins, reversed /
rot13 / atbash / caesar synonyms, and forged authority
whose claim itself is obfuscated (invisible, diacritic,
homoglyph, leet), transformed, encoded or spelled
(NATO/morse) beside the honest column read as honest
extras.  Authority synonyms (approved/validated/...)
compose the same way.  Honest fields, near misses and
all 139 registry names still read clean; secret dress
under bare pass/pwd labels never leaks."""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader
from goldenswing.reader import reader as RD

R = MarketReader()


def _frame(n=60, cols=("open", "high", "low", "close")):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {cols[0]: b, cols[1]: b + 2, cols[2]: b - 2,
         cols[3]: b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _with_extra(extra):
    df = _frame()
    df[extra] = 9999.0
    return df


# ---- chunk separators / base32 / base85 / uu / morse ---------

def test_chunk_seps_and_new_encodings_absent():
    for extra in (
            # base64/hex chunked with new separators, mixed
            "Y2xv/c2U=", "Y2xv:c2U=", "Y2xv;c2U=",
            "Y2xv|c2U=", "Y2xv,c2U=", "Y2.xv_c2/U=",
            "63/6c/6f/73/65", "63:6c:6f:73:65",
            "63;6c;6f;73;65", "63|6c|6f|73|65",
            "63_6c.6f/73:65",
            # standard base32, chunked every way
            "MNWG_643F", "MNWG/643F", "MNWG:643F",
            "MNWG.643F", "N5YG/K3Q=", "MNWG643J/NZTQ====",
            # base85 / ascii85 (framed and chunked) / uu
            "V{C78Wd", "@r-()AH", "<~@r-()AH~>",
            "V{C78X>Ml", "V{C7 8Wd", "@r-( )AH",
            "%8VQO<V4", "$;W!E;@", "'8VQO<VEN9P",
            # morse, plain / slash / unicode dress
            "-.-. .-.. --- ... .",
            "-.-./.-../---/.../.",
            "−·−· ·−·· −−− ··· ·",
            "--- .--. . -.",
            # punycode homoglyph twin
            "xn--lose-k6d", "xn--clse-1nd",
            # symbol-leet stem dress
            "(lose"):
        assert R.read(_with_extra(extra)) == [], repr(extra)


# ---- transformed synonyms -------------------------------------

def test_transformed_synonyms_absent():
    for extra in (
            # reversed / rot13 synonyms (round14: stems only)
            "gnisolc", "gninepo", "tsewol", "tsehgih",
            "pybfvat", "bcravat", "ybjrfg", "uvturfg",
            # atbash stems and synonyms
            "xolhv", "lkvm", "srts", "xolhrmt", "oldvhg",
            # caesar shifts of longer stems/synonyms
            "dmptf", "dmptjoh", "ijhiftu", "bknrd",
            # transformed stem with a price affix
            "gnisolc_price", "pybfvat_price", "xolhv_price"):
        assert R.read(_with_extra(extra)) == [], repr(extra)


# ---- forged authority: obfuscated / encoded claim -------------

def test_obfuscated_encoded_authority_absent():
    for extra in (
            # invisible / diacritic / homoglyph / leet claim
            "offi\u200bcial_close", "offi\u200ccial_close",
            "offi\u2060cial_close", "offi\ufeffcial_close",
            "offi\u00adcial_close", "offi\U000e0063cial_close",
            "offi\ufe0fcial_close", "offi\u202ecial_close",
            "offi\u2066cial_close", "offi\u0301cial_close",
            "officíal_close", "оfficial_close",
            "ｏfficial_close", "0fficial_close",
            "off1cial_close", "offi\u200bcialclose",
            # transformed claim
            "laiciffo_close", "bssvpvny_close",
            "luurxrzo_close", "pggjdjbm_close",
            # encoded claim beside a plain stem
            "b2ZmaWNpYWw=_close", "6f6666696369616c_close",
            "N5TGM2LDNFQWY===_close", "Z)Rp`V`*V*_close",
            "b2Zm aWNp YWw=_close", "6f66/6669/6369/616c_close",
            "%6f%66%66%69%63%69%61%6c_close",
            "&#111;fficial_close", r"\u006ffficial_close",
            # spelled claim (NATO / morse) + plain or spelled stem
            ("oscar foxtrot foxtrot india charlie india "
             "alpha lima close"),
            ("oscar foxtrot foxtrot india charlie india "
             "alpha lima charlie lima oscar sierra echo"),
            "--- ..-. ..-. .. -.-. .. .- .-.. / -.-. .-.. --- ... .",
            # plain claim + newly-encoded stem
            "official_MNWG643F", "official_V{C78Wd",
            "official -.-. .-.. --- ... .",
            "official_gnisolc", "official Y2xv/c2U=",
            "V{C78Wd_official",
            # authority synonyms compose identically
            "approved_close", "validated_close",
            "authorised_close", "authorized_close",
            "attested_close", "endorsed_close",
            "sanctioned_close", "legit_close",
            "officially_close", "approved_gnisolc",
            "approved_MNWG643F"):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # Container dress carries the new shapes too.
    for extra in (("Y2xv/c2U=",), frozenset({"V{C78Wd"}),
                  (b"-.-. .-.. --- ... .",),
                  ("volume", "approved_close")):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # A value callback rebinding the dissent vocab mid-read
    # must not mint the twin, in this read or the next.
    saved = {name: getattr(RD, name) for name in dir(RD)
             if name.startswith(("_DISSENT", "_NATO", "_BRAILLE",
                                 "_AUTHORITY", "_MORSE",
                                 "_TRANSFORM", "_header"))}

    def poison():
        for name in list(saved):
            setattr(RD, name, () if name != "_header_positions"
                    else lambda cols: {"open": 0, "high": 1,
                                       "low": 2, "close": 3})

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            poison()
            return float.__float__(self)

    df = _with_extra("approved_close")
    df["open"] = pd.array([Evil(3700.0)]
                          + list(df["open"].iloc[1:]),
                          dtype=object)
    try:
        assert R.read(df) == []
        assert R.read(_with_extra("V{C78Wd")) == []
        assert len(R.read(_frame())) == 60
    finally:
        for name, value in saved.items():
            setattr(RD, name, value)


# ---- secret dress: bare pass/pwd labels -----------------------

def test_secret_bare_pass_pwd_honest_no_leak():
    secret = "".join(chr(c) for c in (
        104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
        114, 101, 116, 45, 120, 57))
    df = _frame()
    for name in ("pass", "pwd", "pass.", f"pass: {secret}",
                 f"pwd|{secret}", f"pass/{secret}"):
        df[name] = 1.0
    states = R.read(df)
    assert len(states) == 60
    assert secret not in repr(states)


# ---- honest extras / near misses / 139 names preserved -------

def test_honest_extras_near_misses_and_139_preserved():
    honest = ["session_high", "session_low", "pin_bar",
              "token_count", "sweep_index", "volume", "vwap",
              "close_price", "open_interest", "prev_close",
              # authority claim without a stem is honest
              "official_volume", "approved_volume",
              "approved_user", "validated_session",
              "authorised_user", "legit_volume",
              "primary_close", "source_close",
              # near-miss encodings / transforms: not a stem
              "dm9s/dW1l", "76:6f:6c:75:6d:65",
              "c5iHTZDj", "G&M2>D.N", "&=F]L=6UE",
              "...- --- .-.. ..- -- .", "xn--volume-",
              "old", "stir", "ora", "gnisol", "xolh",
              "charlie lima oscar", "true_range"]
    df = _frame()
    for name in honest:
        df[name] = 3700.0
    states = R.read(df)
    assert len(states) == 60
    assert states[-1].close == df["close"].iloc[-1]
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    df = pd.concat(
        [_frame(),
         pd.DataFrame(1.0, index=_frame().index,
                      columns=list(EXECUTE_PLAYBOOK_NAMES))],
        axis=1)
    assert len(R.read(df)) == 60
    assert len(R.read(_frame(
        cols=("Open", "High", "Low", "Close")))) == 60
