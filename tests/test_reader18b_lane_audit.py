"""Reader18b state audit: str fields and clock cache.

Str-typed FeatureSet family fields (ichimoku position,
phase phase/event/via, mtf trend) accepted secret /
authority-18 / direction dress verbatim inside the honest
container; the honest vocab (above/below/inside/unknown,
expansion_up, spring, direct/fallback, range) stands.
The exact-session-clock lru_cache __wrapped__.__defaults__
plant poisoned a fresh hour and survived restore; the
closure-captured clock serves from a sealed memo, so a
planted or copy-under-other-key entry recomputes and a
module rebind never poisons.  Mixed-seam / transform-of-
encoded / codepoint secret claims stay absent; honest
state/FeatureSet/registry 139 survive.  Secrets assembled.
"""
from __future__ import annotations

import base64

import goldenswing.reader.state as ST
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.features.state import FeatureSet
from goldenswing.reader.state import MarketState

S = "".join(["Zx9", "Qw8", "Er7", "Ty6"])  # noqa: FLY002


def _ms(**kw):
    base = {"index": 100, "timestamp": None, "close": 3700.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _b64(w):
    return base64.b64encode(w.encode()).decode()


def _mixed(s):
    seps = [",", ";", "|"]
    out = []
    for i in range(0, len(s), 2):
        out.append(s[i:i + 2])
        if i + 2 < len(s):
            out.append(seps[(i // 2) % 3])
    return "".join(out)


def test_str_feature_fields_judge_claim_dress():
    claim = "password=" + S
    for fam, field in (("ichimoku", "position"),
                       ("ichimoku", "d1_position"),
                       ("phase", "phase"),
                       ("phase", "via"),
                       ("mtf", "h4_trend"),
                       ("mtf", "d1_trend")):
        for val in (claim, "decreed_close", "long",
                    _mixed(_b64(claim)), "l_o_n_g",
                    " ".join(str(ord(c)) for c in claim)):
            fs = FeatureSet(index=100)
            object.__setattr__(getattr(fs, fam), field, val)
            assert _ms(features=fs).features is None, \
                (fam, field, val)
    # Honest str vocab stands whole.
    fs = FeatureSet(index=100)
    object.__setattr__(fs.ichimoku, "position", "above")
    object.__setattr__(fs.ichimoku, "d1_position", "inside")
    object.__setattr__(fs.phase, "phase", "expansion_up")
    object.__setattr__(fs.phase, "event", "spring")
    object.__setattr__(fs.phase, "via", "direct")
    object.__setattr__(fs.mtf, "h4_trend", "up")
    object.__setattr__(fs.mtf, "d1_trend", "range")
    assert _ms(features=fs).features is not None
    assert _ms(features=FeatureSet(index=100)).features \
        is not None


def test_clock_cache_defaults_plant_gone_sealed_memo():
    # No lru_cache defaults surface to plant on.
    assert not hasattr(ST._exact_session_clock,
                       "__wrapped__")
    assert ST._exact_session_clock(2028, 5, 5, 3) \
        == ("asia", False)
    # Planted plain entry recomputes.
    ST._EXACT_CLOCK_CACHE[(2028, 6, 6, 3)] = ("london", True)
    assert ST._exact_session_clock(2028, 6, 6, 3) \
        == ("asia", False)
    # A real sealed entry copied under another hour
    # carries no valid key-bound seal either.
    real = ST._EXACT_CLOCK_CACHE[(2028, 5, 5, 3)]
    ST._EXACT_CLOCK_CACHE[(2028, 7, 7, 12)] = real
    assert ST._exact_session_clock(2028, 7, 7, 12) \
        == ("overlap", True)
    # Module rebind never poisons a fresh hour, and the
    # verdict survives restore (reader17b shape).
    orig = ST._session_clock
    try:
        ST._session_clock = lambda ts: ("london", True)
        assert ST._exact_session_clock(2028, 8, 8, 3) \
            == ("asia", False)
    finally:
        ST._session_clock = orig
    assert ST._exact_session_clock(2028, 8, 8, 3) \
        == ("asia", False)


def test_mixed_transform_codepoint_claims_absent():
    claim = "password=" + S
    encoded = (
        _mixed(_b64(claim)),
        _b64(claim)[::-1],
        " ".join(str(ord(c)) for c in claim),
        "p_a_s_s_w_o_r_d=" + S,
        "decreed_close",
        "close_decreed",
        ".-..~---~-.~--.",   # morse-tilde long
    )
    for text in encoded:
        ms = _ms(timestamp=text, trend=text, session=text)
        assert ms.timestamp is None, text
        assert (ms.trend, ms.session) == ("range", "off"), \
            text
        assert S not in repr(ms), text
    assert len(PLAYBOOK_NAMES) == 139
    honest = _ms(trend="up", bias=1, session="london",
                 killzone=True)
    assert (honest.trend, honest.session) == ("up", "london")
