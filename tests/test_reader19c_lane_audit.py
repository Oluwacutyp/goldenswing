"""Reader19c session/indicator audit.

Authority-19 / new-seam / bracket / keyboard / spelled /
dit-dah / b58 / transposed dissent and secret dress in
live_context, authority-19 claims (mandated_long,
close_mandated) beside the honest entry, dressed secret
keys scrubbed with no leak, and indicator header twins
in the same dress beside the honest column.  Honest
controls: pass_rate, pwd_index, token_count, true_range,
mandated_volume, sovereign_range, supreme_session, comma
prose, stir/old, registry 139.  Secrets assembled.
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


def _mixed(s, seps=("^", "%", "&")):
    out = []
    for i in range(0, len(s), 2):
        out.append(s[i:i + 2])
        if i + 2 < len(s):
            out.append(seps[(i // 2) % len(seps)])
    return "".join(out)


def _ctx(extra):
    sig = {"live_context": dict(extra, honest="keep")}
    ST.attach_session_context(sig, OFF)
    return sig["live_context"]


def test_round19_dissent_and_auth19_absent():
    claim = "password=" + S
    for form in (_mixed(_b64("long")),
                 _mixed(_b64("long"), ("+", "?", "@")),
                 "lpmh", "el_oh_en_gee", "el oh en gee",
                 "ditdahditdit dahdahdah dahdit dahdahdit",
                 "0100 111 10 110",
                 "mandated_long", "close_mandated",
                 "sovereign_close", "lnog", "loooong",
                 _mixed(_b64(claim)),
                 "psddeptf=" + S, "pasword=" + S,
                 "pee_ay_ess_ess_doubleu_oh_ar_dee=" + S,
                 "mandated_pass=" + S):
        ctx = _ctx({"note": form})
        assert "note" not in ctx, form
        assert S not in str(ctx), form
        assert ctx["honest"] == "keep"
    ctx = _ctx({"note": "stir", "detail": "old",
                "pass_rate": 0.5, "pwd_index": 2,
                "token_count": 3, "true_range": 1.5,
                "mandated_volume": 5.0,
                "sovereign_range": 2.0,
                "official_session": "london",
                "supreme_session": "asia",
                "prose": "hello, world"})
    assert ctx["note"] == "stir" and ctx["detail"] == "old"
    assert ctx["pass_rate"] == 0.5
    assert ctx["mandated_volume"] == 5.0
    assert ctx["official_session"] == "london"
    assert ctx["prose"] == "hello, world"
    for name in PLAYBOOK_NAMES:
        assert _ctx({"note": name})["note"] == name, name


def test_round19_secret_keys_scrubbed_no_leak():
    for key in (_mixed(_b64("password")),
                "pee_ay_ess_ess_doubleu_oh_ar_dee",
                "psddeptf", "mandated_close",
                "close_mandated", "sovereign_close"):
        ctx = _ctx({key: S})
        assert key not in ctx and S not in str(ctx), key
        assert ctx["honest"] == "keep"


def test_indicator_header_twins_round19_dress():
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
               ("+", "?", "@")),
        "".join("[" + _b64("close")[i:i + 2] + "]"
                for i in range(0, len(_b64("close")), 2)),
        "vlpdr", "dnrwj", "izzvk", "colse", "closewise",
        "cee_el_oh_ess_ee", "CDbPGoE", "mandated_close",
        "close_mandated",
        ("dahditdahdit ditdahditdit dahdahdah "
         "ditditdit dit"),
    )
    for twin in twins:
        df = base.copy()
        df[twin] = 9999.0
        assert IND._header_positions(list(df.columns)) \
            is None, twin
        assert IND._header_ambiguous(list(df.columns)), twin
    df = base.copy()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "mandated_volume", "sovereign_range",
                 "supreme_session", "xn--mnchen-3ya",
                 "hello, world", "stir", "old", "long",
                 "loose", "closer", "closed"):
        df[name] = 1.0
    assert IND._header_positions(list(df.columns)) == {
        "open": 0, "high": 1, "low": 2, "close": 3}
    assert not IND._header_ambiguous(list(df.columns))
    tr = IND.true_range(df)
    assert len(tr) == n and np.isfinite(tr.iloc[-1])
    assert len(PLAYBOOK_NAMES) == 139
