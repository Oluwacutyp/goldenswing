"""Reader17b state audit: sealed/checksummed caches.

The feature-hints and field-names caches are plain mutable
dicts: planting () for a family class made every inner
field check vacuous, so secret dress inside an honest
FeatureSet rode along.  _FEATURE_FAMILY_TYPES planted ()
skipped the family gate whole.  Rebinding _session_clock
poisoned the exact-hour lru cache for a fresh hour and the
poison survived restore.  Sealed entries (key-bound
checksum, perf16 shape) recompute; captured originals
judge.  Double/comma/caesar secret dress in claims stays
absent; honest state/FeatureSet/registry 139 survive.
Secrets runtime-assembled.
"""
from __future__ import annotations

import base64

import goldenswing.reader.state as ST
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.features.state import FeatureSet
from goldenswing.reader.state import LiquidityPool, MarketState

S = "".join(["Zx9", "Qw8", "Er7", "Ty6"])  # noqa: FLY002


def _ms(**kw):
    base = {"index": 100, "timestamp": None, "close": 3700.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _secret_features():
    fs = FeatureSet(index=100)
    object.__setattr__(fs.bollinger, "mid", "password=" + S)
    return fs


def test_feature_hints_cache_poison_recomputes():
    assert _ms(features=FeatureSet(index=100)).features \
        is not None
    fam = type(FeatureSet(index=100).bollinger)
    saved = dict(ST._FEATURE_HINTS)
    try:
        ST._FEATURE_HINTS[fam] = ()
        assert _ms(features=_secret_features()).features \
            is None
        # A real entry copied under another family key
        # carries no valid key-bound seal either.
        other = type(FeatureSet(index=100).fib)
        ST._FEATURE_HINTS[other] = saved.get(fam, ())
        fs = FeatureSet(index=100)
        object.__setattr__(fs.fib, "range_high", "password=" + S)
        assert _ms(features=fs).features is None
    finally:
        ST._FEATURE_HINTS.clear()
        ST._FEATURE_HINTS.update(saved)
    assert _ms(features=FeatureSet(index=100)).features \
        is not None


def test_family_types_plant_recomputes():
    saved = ST._FEATURE_FAMILY_TYPES
    try:
        ST._FEATURE_FAMILY_TYPES = ()
        assert _ms(features=_secret_features()).features \
            is None
    finally:
        ST._FEATURE_FAMILY_TYPES = saved
    assert _ms(features=FeatureSet(index=100)).features \
        is not None


def test_field_names_cache_poison_recomputes():
    class SubPool(LiquidityPool):
        pass

    sub = SubPool(3710.0, "bsl", 2, 90)
    object.__setattr__(sub, "price", "junk")
    saved = dict(ST._FIELD_NAMES)
    try:
        ST._FIELD_NAMES[LiquidityPool] = ()
        got = ST._plain_evidence(sub, LiquidityPool)
        assert got is None or got.side == ""
        ms = _ms(pools_above=[sub])
        assert ms.pools_above == []
    finally:
        ST._FIELD_NAMES.clear()
        ST._FIELD_NAMES.update(saved)
    honest = _ms(pools_above=[LiquidityPool(3710.0, "bsl",
                                            2, 90)])
    assert len(honest.pools_above) == 1


def test_session_clock_rebinding_does_not_poison_cache():
    orig = ST._session_clock
    try:
        ST._session_clock = lambda ts: ("london", True)
        # 03 UTC is asia, never london killzone.
        assert ST._exact_session_clock(2027, 3, 3, 3) \
            != ("london", True)
    finally:
        ST._session_clock = orig
    assert ST._exact_session_clock(2027, 3, 3, 3) \
        != ("london", True)
    assert ST._exact_session_clock(2026, 1, 5, 12) \
        == ("overlap", True)


def test_double_comma_caesar_secret_claims_absent():
    claim = "password=" + S
    encoded = (
        base64.b64encode(
            base64.b64encode(claim.encode())).decode(),
        ",".join(base64.b64encode(claim.encode()).decode()
                 [i:i + 4] for i in range(0, 24, 4)),
        "qbttxpse=" + S,          # caesar password
        "kzhhdliw=" + S,          # atbash password
        ".-..|---|-.|--.",        # morse-pipe long
        "bG9u,Zw==",              # comma-chunked long
    )
    for text in encoded:
        ms = _ms(timestamp=text, trend=text, session=text)
        assert ms.timestamp is None, text
        assert (ms.trend, ms.session) == ("range", "off"), text
        assert S not in repr(ms), text
    assert len(PLAYBOOK_NAMES) == 139
    honest = _ms(trend="up", bias=1, session="london",
                 killzone=True)
    assert (honest.trend, honest.session) == ("up", "london")
