"""Reader18c session/indicator audit.

Mixed-seam / transform-of-encoded / codepoint /
letter-spaced / pig-latin dissent and secret dress in
live_context, authority-18 claims (decreed_long,
close_decreed) beside the honest entry, dressed secret
keys scrubbed with no leak, and indicator header twins
in the same dress beside the honest column.  Honest
controls: pass_rate, pwd_index, token_count, true_range,
real_volume, official_session, decreed_volume, comma
prose, registry 139.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import goldenswing.reader.indicators as IND
import goldenswing.reader.session_timeframes as ST
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

S = "".join(["hunt", "er2x"])  # noqa: FLY002
OFF = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)


def _b64(w):
    return base64.b64encode(w.encode()).decode()


def _mixed(s, seps=(",", ";", "|")):
    out = []
    for i in range(0, len(s), 2):
        out.append(s[i:i + 2])
        if i + 2 < len(s):
            out.append(seps[(i // 2) % len(seps)])
    return "".join(out)


def _caesar(s, sh=3):
    out = ""
    for c in s:
        if c.islower():
            out += chr((ord(c) - 97 + sh) % 26 + 97)
        elif c.isupper():
            out += chr((ord(c) - 65 + sh) % 26 + 65)
        else:
            out += c
    return out


def _ctx(extra):
    sig = {"live_context": dict(extra, honest="keep")}
    ST.attach_session_context(sig, OFF)
    return sig["live_context"]


def test_mixed_transform_dissent_and_auth18_absent():
    claim = "password=" + S
    for form in (_mixed(_b64("long")),
                 _mixed(_b64("long"), ("~", "*", "#")),
                 _caesar(_b64("long")), _b64("long")[::-1],
                 "108 111 110 103", "l_o_n_g", "l.o.n.g",
                 "onglay", "lng", ".-..~---~-.~--.",
                 "decreed_long", "close_decreed",
                 "sworn_close", _mixed(_b64(claim)),
                 _caesar(_b64(claim)),
                 " ".join(str(ord(c)) for c in claim),
                 "p_a_s_s_w_o_r_d=" + S):
        ctx = _ctx({"note": form})
        assert "note" not in ctx, form
        assert S not in str(ctx), form
        assert ctx["honest"] == "keep"
    # Honest neighbours stand.
    ctx = _ctx({"note": "stir", "detail": "old",
                "pass_rate": 0.5, "pwd_index": 2,
                "token_count": 3, "true_range": 1.5,
                "real_volume": 10.0,
                "official_session": "london",
                "decreed_volume": 5.0,
                "prose": "hello, world"})
    assert ctx["note"] == "stir" and ctx["detail"] == "old"
    assert ctx["pass_rate"] == 0.5
    assert ctx["official_session"] == "london"
    assert ctx["decreed_volume"] == 5.0
    assert ctx["prose"] == "hello, world"
    # Registry names ride as themselves.
    for name in PLAYBOOK_NAMES:
        assert _ctx({"note": name})["note"] == name, name


def test_dressed_secret_keys_scrubbed_no_leak():
    for key in (_mixed(_b64("password")),
                _caesar(_b64("password")),
                "112 97 115 115 119 111 114 100",
                "p_a_s_s_w_o_r_d", "decreed_close",
                "close_decreed"):
        ctx = _ctx({key: S})
        assert key not in ctx and S not in str(ctx), key
        assert ctx["honest"] == "keep"


def test_indicator_header_twins_new_dress():
    n = 60
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    base = pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n,
                            freq="h", tz="UTC"))
    twins = (
        _mixed(_b64("close")),
        _mixed(base64.b85encode(b"close").decode(),
               ("~", "*", "#")),
        _caesar(_b64("close")), _b64("close")[::-1],
        "=63=6c=6f=73=65", "63:6c:6f:73:65",
        "99 108 111 115 101", "cclloosse", "cls",
        "oseclay", "decreed_close", "close_decreed",
        "-.-.~.-..~---~...~.", "_._.~._..~___~...~.",
    )
    for twin in twins:
        df = base.copy()
        df[twin] = 9999.0
        assert IND._header_positions(list(df.columns)) \
            is None, twin
        assert IND._header_ambiguous(list(df.columns)), twin
    df = base.copy()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "real_volume", "official_session",
                 "decreed_volume", "xn--mnchen-3ya",
                 "hello, world", "stir", "old", "long"):
        df[name] = 1.0
    assert IND._header_positions(list(df.columns)) == {
        "open": 0, "high": 1, "low": 2, "close": 3}
    assert not IND._header_ambiguous(list(df.columns))
    tr = IND.true_range(df)
    assert len(tr) == n and np.isfinite(tr.iloc[-1])
    assert len(PLAYBOOK_NAMES) == 139
