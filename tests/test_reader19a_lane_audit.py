"""Reader round19 slice A: authority-19, new dress.

Authority-19 synonyms (mandated/commissioned/inaugurated/
proclaimed/chartered/credentialed/legitimized/conclusive/
irrevocable/binding/sovereign/supreme/imperial/
consecrated/sanctified/empowered/designated/appointed/
declared/hallowed/exalted/entrusted/delegated) beside a
stem in either order, new seams (^%& +?@ !$^ quote/
bullet/dash, bracket-wrapped chunks, alternating
underscore-dash) around encoded bodies, keyboard-shift /
progressive-caesar / vigenere / xor dress, interleaved-
junk / transposition / suffix / repeat word dress,
spelled-letter and dit/dah morse, base58/base62/
crockford/z85, utf7/entity/roman/tap codepoint dress.
Honest controls pinned: pass_rate, pwd_index, token_count,
true_range, mandated_volume, sovereign_range, binding_agent,
supreme_session, chartered_pattern, xn--mnchen-3ya, comma
prose, loose/closer/closed, stir/old, secret extra column,
registry 139, honest frame.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii

import numpy as np
import pandas as pd

from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.reader import MarketReader

R = MarketReader()
S = "".join(["Zx9", "Qw8", "Er7", "Ty6"])  # noqa: FLY002
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")


def _frame(n=60):
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _mixed(s, seps, k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _b64(w):
    return base64.b64encode(w.encode()).decode()


def _absent(twin):
    df = _frame()
    df[twin] = 9999.0
    assert len(R.read(df)) == 0, twin


def test_authority19_synonyms_and_honest_controls():
    for auth in AUTH19:
        _absent(auth + "_close")
    for twin in ("close_mandated", "mandatedClose",
                 "closeMandated", "mandated close",
                 "pdqgdwhg_close"):
        _absent(twin)
    df = _frame()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "true_range", "mandated_volume",
                 "sovereign_range", "binding_agent",
                 "supreme_session", "chartered_pattern",
                 "commissioned_envelope", "declared_volume",
                 "xn--mnchen-3ya", "hello, world", "stir",
                 "old", "loose", "closer", "closed",
                 "session_open", "registered_agent"):
        df[name] = 1.0
    assert len(R.read(df)) == 60
    # A secret extra keeps its column; value never rides.
    df = _frame()
    df["password=" + S] = 1.0
    assert len(R.read(df)) == 60
    assert len(PLAYBOOK_NAMES) == 139
    df = _frame()
    for name in PLAYBOOK_NAMES:
        df[name] = 1.0
    assert len(R.read(df)) == 60


def test_new_seam_bracket_and_alt_seam_twins_absent():
    bodies = (_b64("close"),
              base64.b85encode(b"close").decode(),
              base64.a85encode(b"close").decode(),
              base64.b32encode(b"close").decode(),
              binascii.b2a_uu(b"close").decode().strip(),
              b"close".hex())
    for body in bodies:
        _absent(_mixed(body, ("^", "%", "&")))
        _absent(_mixed(body, ("+", "?", "@")))
    _absent("".join("[" + _b64("close")[i:i + 2] + "]"
                    for i in range(0, len(_b64("close")), 2)))
    _absent(_mixed(base64.a85encode(b"close").decode(),
                   ("_", "-")))
    _absent(_mixed(_b64("close"), ("-", "_", ".")))
    _absent(_mixed(_b64("close"), ("'", '"', "`")))
    _absent("•".join(_b64("close")[i:i + 2]
                      for i in range(0, len(_b64("close")), 2)))


def test_keyboard_prog_vig_xor_twins_absent():
    for twin in ("vlpdr", "xkiaw", "pggovosl_vlpdr",
                 "dnrwj", "izzvk", "mpmci",
                 bytes(b ^ 0x20 for b in b"close").hex(),
                 base64.b64encode(
                     bytes(b ^ 0x55 for b in b"close")
                 ).decode()):
        _absent(twin)


def test_word_spelled_morse_codepoint_twins_absent():
    for twin in ("cxlxoxsxe", "c1l2o3s4e", "colse", "clsoe",
                 "esolc", "closewise", "closeish",
                 "close_close", "the_close",
                 "cee_el_oh_ess_ee", "cee el oh ess ee",
                 "charlie_lima_oscar_sierra_echo",
                 ("dahditdahdit ditdahditdit dahdahdah "
                  "ditditdit dit"),
                 "1010 0100 111 000 0",
                 "=+=+ +=++ === +++ +",
                 "1,3 3,1 3,4 4,3 1,5",
                 "CDbPGoE", "7W6ycZJ", "CDP6YWV5",
                 "+AGMAbABvAHMAZQ-",
                 "".join(f"\\u{{{ord(c):x}}}" for c in "close"),
                 ",".join(f"0x{ord(c):02x}" for c in "close"),
                 "XCIX CVIII CXI CXV CI"):
        _absent(twin)
