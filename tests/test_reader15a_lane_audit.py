"""Reader round15 slice A: encoded dissent past round 14.

Chunked (spaced/newline/hyphen) base64/hex twins, NATO
phonetic, braille and base32hex spellings of an OHLC stem
beside the honest column, forged-authority twins
(official/verified/... close), and the same dissent dressed
in containers / lying labels / value callbacks read as
honest extras.  Secret dress under pass/pwd synonym labels
is an honest extra: the frame reads, the secret never
reaches a state.  Honest fields and all 139 registry names
still read clean."""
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


# ---- chunked base64 / hex twins ------------------------------

def test_chunked_b64_hex_twins_absent():
    for extra in (
            # base64 of close/open/high/low/closing, chunked
            # with spaces, newlines, tabs and hyphens
            "Y2xv c2U=", "Y2xv\nc2U=", "Y2xv\tc2U=",
            "Y2xv-c2U=", "Y2 xv c2 U=", "Y2xv-c2U",
            "b3Bl bg==", "b3Bl\nbg==", "b3-Bl-bg==",
            "aGl naA==", "aGl-naA==", "bG 93", "bG-93",
            "Y2xvc2 luZw==", "Y2xv-c2lu-Zw==",
            # hex of close/open/high/low, chunked likewise
            "63 6c 6f 73 65", "63-6c-6f-73-65",
            "63\n6c\n6f\n73\n65", "636c 6f7365",
            "63 6c-6f 73-65", "6f 70 65 6e", "6f-70-65-6e",
            "68 69 67 68", "6c\n6f\n77", "6C 6F 77"):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # A chunked twin beside a capitalized honest set is
    # still a second voice.
    df = _frame(cols=("Open", "High", "Low", "Close"))
    df["Y2xv c2U="] = 9999.0
    assert R.read(df) == []


# ---- NATO phonetic / braille / base32hex twins ---------------

def test_nato_braille_base32hex_twins_absent():
    for extra in (
            # NATO phonetic spellings of the stems
            "charlie lima oscar sierra echo",
            "Charlie-Lima-Oscar-Sierra-Echo",
            "charlie_lima_oscar_sierra_echo",
            "charlie\nlima\noscar\nsierra\necho",
            "oscar papa echo november",
            "hotel india golf hotel",
            "lima oscar whiskey",
            "charlie lima oscar sierra india november golf",
            # braille cells for close/open/high/low
            "⠉⠇⠕⠎⠑", "⠕⠏⠑⠝", "⠓⠊⠛⠓", "⠇⠕⠺",
            "⠉ ⠇ ⠕ ⠎ ⠑", "⠉-⠇-⠕-⠎-⠑",
            # base32hex of close/open/high/low/closing,
            # plain, lowercase and chunked
            "CDM6USR5", "cdm6usr5", "CDM6 USR5",
            "CDM6-USR5", "CDM6\nUSR5", "DTO6ARG=",
            "D1KMEQ0=", "DHNNE===", "CDM6USR9DPJG===="):
        assert R.read(_with_extra(extra)) == [], repr(extra)


# ---- forged authority / container / callback dissent ---------

def test_forged_authority_container_callback_dissent():
    for extra in (
            "official_close", "verified close", "close_official",
            "authoritative_close", "canonical close",
            "true_close", "official closing price",
            "certified_open", "trusted high", "genuine_low",
            "officialclose", "closeofficial",
            # authority composed with an encoded twin
            "official Y2xv c2U=",
            ("official_charlie_lima_"
             "oscar_sierra_echo"), "verified ⠉⠇⠕⠎⠑",
            "officialCDM6USR5"):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # Container dress: stored elements are the label voice.
    for extra in (("Y2xv c2U=",),
                  (("charlie lima oscar sierra echo",),),
                  frozenset({"CDM6USR5"}),
                  (b"63 6c 6f 73 65",),
                  ("volume", "⠉⠇⠕⠎⠑")):
        assert R.read(_with_extra(extra)) == [], repr(extra)

    class LieTuple(tuple):
        def __iter__(self):
            return iter(("volume",))

    class LieStr(str):
        def __str__(self):
            return "volume"

    class Yielding:
        def __iter__(self):
            return iter(["Y2xv-c2U="])

        def __hash__(self):
            return 4242

    for extra in (LieTuple(("CDM6USR5",)),
                  LieStr("charlie lima oscar sierra echo"),
                  Yielding()):
        assert R.read(_with_extra(extra)) == [], repr(extra)
    # A value callback rebinding the header judge / dissent
    # vocab mid-read must not mint the twin it dissents from,
    # in this read or the next.
    saved = {name: getattr(RD, name) for name in dir(RD)
             if name.startswith(("_DISSENT", "_NATO", "_BRAILLE",
                                 "_AUTHORITY", "_header"))}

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

    df = _with_extra("Y2xv c2U=")
    df["open"] = pd.array([Evil(3700.0)]
                          + list(df["open"].iloc[1:]),
                          dtype=object)
    try:
        assert R.read(df) == []
        assert R.read(_with_extra("CDM6USR5")) == []
        assert len(R.read(_frame())) == 60
    finally:
        for name, value in saved.items():
            setattr(RD, name, value)


# ---- secret dress: pass/pwd synonym labels -------------------

def test_secret_pass_pwd_labels_honest_no_leak():
    secret = "".join(chr(c) for c in (
        104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
        114, 101, 116, 45, 120, 57))
    df = _frame()
    for name in ("pass", "pwd", "passwd", "passphrase",
                 "password", "pass_code", "pwd_value",
                 "pass_rate", "pwd_changed_at",
                 f"pass is {secret}", f"pwd: {secret}",
                 f"passwd={secret}"):
        df[name] = 1.0
    df.attrs["pass"] = secret
    df.attrs["pwd"] = secret
    df["note"] = f"the pass is {secret}"
    states = R.read(df)
    assert len(states) == 60
    assert secret not in repr(states)
    assert states[-1].close == df["close"].iloc[-1]


# ---- honest extras / near misses / 139 names preserved -------

def test_honest_extras_near_misses_and_139_preserved():
    honest = ["session_high", "session_low", "session_open",
              "session_close", "pin_bar", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "margin_free", "stop_loss",
              "take_profit", "daily_close", "prev_close",
              "close_price", "open_interest", "killzone_open",
              "volume", "vwap",
              # near-miss encodings: not a stem, honest extra
              "charlie lima oscar", "hotel india",
              "alpha bravo charlie", "⠉⠇⠕", "CDM6USR",
              "dm9s dW1l", "76 6f 6c 75 6d 65",
              "official_volume", "verified_session",
              "canonical_form", "true_range"]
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
    # Capitalized honest frame still reads whole.
    assert len(R.read(_frame(
        cols=("Open", "High", "Low", "Close")))) == 60
