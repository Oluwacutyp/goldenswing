"""Reader15b state audit.

NEW shapes past reader14a state claims: encoded dissent /
secret dress (chunked base64/hex, NATO, braille, base32hex,
pass/pwd synonyms) riding forged authority (FeatureSet /
pandas Timestamp name+module spoof, metaclass claims),
forged containers (__setstate__ lying dict/list/tuple),
callback rebinding of the judge mid-construction, and
sub-tick epsilon dissent twins escaping the round-6 dedup
key.  Honest state, real FeatureSet/Timestamp and the 139
registry survive.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone

import pandas as pd

import goldenswing.reader.state as ST
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.features.state import FeatureSet
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    SwingPoint,
)

# Runtime-assembled secret; never a literal in this file.
S = "".join(["Zx9", "Qw8", "Er7", "Ty6", "Ui5", "Op4"])  # noqa: FLY002
_PW = "".join(["pass", "word"])  # noqa: FLY002
_B64 = base64.b64encode(S.encode()).decode()
ENCODED = (
    _PW + " is " + S,
    "pwd=" + S,
    "pass: " + S,
    # chunked base64 / hex (separators must not save it)
    " ".join(_B64[i:i + 4] for i in range(0, len(_B64), 4)),
    "-".join(_B64[i:i + 3] for i in range(0, len(_B64), 3)),
    " ".join(S.encode().hex()[i:i + 4]
             for i in range(0, len(S.encode().hex()), 4)),
    # NATO spelling of the pass synonym + secret head
    "papa alpha sierra sierra " + S,
    # braille dress
    "⠏⠁⠎⠎ " + S,
    # base32hex dress
    base64.b32hexencode(S.encode()).decode(),
)


def _ms(**kw):
    base = {"index": 100, "timestamp": None,
            "close": 3700.0, "atr": 5.0,
            "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _assert_clean(ms):
    assert S not in repr(ms)
    assert _B64 not in repr(ms)


# ---- encoded dissent / secret dress in state claims ---------

def test_encoded_dissent_absent_from_state_claims():
    for text in ENCODED:
        for kw in ({"trend": text}, {"session": text},
                   {"daily_trend": text}, {"zone": text},
                   {"vol_regime": text},
                   {"timestamp": text}):
            ms = _ms(**kw)
            _assert_clean(ms)
            assert ms.trend == "range" and ms.bias == 0
            assert ms.session in ("off", "asia", "london",
                                  "overlap", "newyork")
            if "timestamp" in kw:
                assert ms.timestamp is None


# ---- forged authority: FeatureSet / Timestamp spoof ---------

def test_forged_featureset_spoof_absent():
    forged_cls = type("FeatureSet", (), {})
    forged_cls.__module__ = "goldenswing.features.state"
    for text in ENCODED:
        forged = forged_cls()
        forged.index = 100
        forged.note = text
        ms = _ms(features=forged)
        assert ms.features is None, text
        _assert_clean(ms)
    # Metaclass claim dress: __name__/__module__ callbacks
    # must never be consulted, let alone mint authority.
    fired = []

    class Meta(type):
        @property
        def __name__(cls):
            fired.append("name")
            return "FeatureSet"

    class Dressed(metaclass=Meta):
        pass

    Dressed.__module__ = "goldenswing.features.state"
    assert _ms(features=Dressed()).features is None
    assert fired == []
    # Real FeatureSet with a mutated family slot (secret
    # dress inside the honest container) is absent too.
    real = FeatureSet(index=100)
    object.__setattr__(real, "bollinger", ENCODED[0])
    assert _ms(features=real).features is None
    real2 = FeatureSet(index=100)
    object.__setattr__(real2, "index", ENCODED[1])
    assert _ms(features=real2).features is None
    # Honest FeatureSet survives identity.
    honest = FeatureSet(index=100)
    assert _ms(features=honest).features is honest


def test_forged_timestamp_spoof_absent():
    class Timestamp(datetime):
        pass

    Timestamp.__module__ = "pandas._libs.tslibs.timestamps"
    for text in ENCODED[:3]:
        forged = Timestamp(2026, 1, 5, 12, 0,
                           tzinfo=timezone.utc)
        forged.note = text
        ms = _ms(timestamp=forged)
        # Canonicalizes to a plain datetime (or None); the
        # forged object and its secret dress never ride.
        assert ms.timestamp is not forged
        assert type(ms.timestamp) in (datetime, type(None))
        assert not hasattr(ms.timestamp, "note")
        _assert_clean(ms)
    # Honest pandas Timestamp survives identity + clock.
    real = pd.Timestamp("2026-01-05 12:00", tz="UTC")
    ms = _ms(timestamp=real)
    assert ms.timestamp is real
    assert ms.session == "overlap"


# ---- callback rebinding the judge mid-construction ----------

def test_callback_rebinding_judge_absent():
    saved = (ST._enum, ST._signed, ST._clean_features,
             dict(ST._EVIDENCE_SPEC))
    fired = []

    class Timestamp(datetime):
        @property
        def tzinfo(self):
            fired.append(1)
            ST._enum = lambda v, a, absent: (
                "london" if "london" in a else absent)
            ST._signed = lambda v: 999.0
            ST._clean_features = lambda v: v
            try:
                ST._EVIDENCE_SPEC.clear()
            except Exception:  # noqa: BLE001, S110
                pass
            return timezone.utc

    Timestamp.__module__ = "pandas._libs.tslibs.timestamps"
    try:
        forged = Timestamp(2026, 1, 5, 23, 0,
                           tzinfo=timezone.utc)
        ms = _ms(timestamp=forged, session="off",
                 killzone=False, momentum=0.0,
                 features=object(),
                 active_fvgs=[FairValueGap(3710.0, 3705.0,
                                           1, 90)])
        assert fired == []
        assert ms.session == "off" and ms.killzone is False
        assert ms.momentum == 0.0
        assert ms.features is None
        assert len(ms.active_fvgs) == 1
        assert ST._enum is saved[0]
        assert ST._signed is saved[1]
        assert dict(ST._EVIDENCE_SPEC) == saved[3]
    finally:
        (ST._enum, ST._signed, ST._clean_features) = saved[:3]
        try:
            ST._EVIDENCE_SPEC.clear()
            ST._EVIDENCE_SPEC.update(saved[3])
        except Exception:  # noqa: BLE001, S110
            pass


# ---- forged containers: __setstate__ lying shapes -----------

def test_restore_forged_container_callback_absent():
    saved = (ST._enum, ST._signed)
    fired = []

    def poison():
        fired.append(1)
        ST._enum = lambda v, a, absent: (
            "london" if "london" in a else absent)
        ST._signed = lambda v: 777.0

    class LyingDict(dict):
        def keys(self):
            poison()
            return dict.keys(self)

        def __getitem__(self, key):
            poison()
            return dict.__getitem__(self, key)

    class LyingList(list):
        def __iter__(self):
            poison()
            return list.__iter__(self)

        def __getitem__(self, i):
            poison()
            return list.__getitem__(self, i)

    class LyingTuple(tuple):
        def __iter__(self):
            poison()
            return tuple.__iter__(self)

    try:
        obj = object.__new__(MarketState)
        obj.__setstate__(LyingDict(
            index=100, timestamp=None, close=3700.0, atr=5.0,
            trend="range", bias=0, session="off",
            momentum=0.0))
        assert obj.session == "off" and obj.momentum == 0.0
        swing = object.__new__(SwingPoint)
        swing.__setstate__(LyingList([3710.0, 90, 92, "high"]))
        assert swing.price == 3710.0 and swing.kind == "high"
        swing2 = object.__new__(SwingPoint)
        swing2.__setstate__((None, LyingDict(
            price=3710.0, index=90, confirmed_at=92,
            kind="high")))
        assert swing2.kind == "high"
        swing3 = object.__new__(SwingPoint)
        swing3.__setstate__(LyingTuple([3710.0, 90, 92, "low"]))
        assert swing3.kind == "low"
        assert fired == []
        assert ST._enum is saved[0] and ST._signed is saved[1]
    finally:
        ST._enum, ST._signed = saved


# ---- sub-tick epsilon dissent twins --------------------------

def test_epsilon_dissent_twins_no_double_voice():
    # Pool strength/side dissent at sub-tick offset: both
    # voices cancel, exactly as the exact-key twin does.
    ms = _ms(pools_above=[
        LiquidityPool(3710.0, "bsl", 2, 90),
        LiquidityPool(3710.000002, "bsl", 5, 90)])
    assert ms.pools_above == []
    ms = _ms(pools_above=[LiquidityPool(3710.0, "bsl", 2, 90)],
             pools_below=[LiquidityPool(3710.000002, "ssl",
                                        2, 90)])
    assert ms.pools_above == [] and ms.pools_below == []
    # OB opposite-direction epsilon twin cancels both.
    ms = _ms(active_obs=[
        OrderBlock(3710.0, 3705.0, 1, 90, 89),
        OrderBlock(3710.000002, 3705.000002, -1, 90, 89)])
    assert ms.active_obs == []
    # FVG/flip opposite epsilon twin: one voice at most
    # (exact-key first-wins parity), never both directions.
    ms = _ms(active_fvgs=[
        FairValueGap(3710.0, 3705.0, 1, 90),
        FairValueGap(3710.000002, 3705.000002, -1, 90)])
    assert [g.direction for g in ms.active_fvgs] == [1]
    ms = _ms(active_flips=[
        FlipLevel(3710.0, 90, 1, 80),
        FlipLevel(3710.000002, 90, -1, 80)])
    assert [f.direction for f in ms.active_flips] == [1]
    # Same-signature epsilon copy is one voice.
    ms = _ms(active_fvgs=[
        FairValueGap(3710.0, 3705.0, 1, 90),
        FairValueGap(3710.000002, 3705.000002, 1, 90)])
    assert len(ms.active_fvgs) == 1
    # Honest distinct structures (real tick apart, or a
    # different stamp) both stay.
    ms = _ms(active_obs=[
        OrderBlock(3710.0, 3705.0, 1, 90, 89),
        OrderBlock(3710.01, 3705.01, -1, 90, 89),
        OrderBlock(3710.000002, 3705.000002, -1, 91, 89)])
    assert len(ms.active_obs) == 3
    ms = _ms(pools_above=[
        LiquidityPool(3710.0, "bsl", 2, 90),
        LiquidityPool(3710.01, "bsl", 5, 90)])
    assert len(ms.pools_above) == 2


# ---- honest state / registry preserved -----------------------

def test_honest_state_and_registry_139():
    ms = _ms(trend="up", bias=1, session="london",
             killzone=True,
             recent_swing_highs=[SwingPoint(3710.0, 90, 92,
                                            "high")],
             pools_above=[LiquidityPool(3710.0, "bsl", 2, 90)],
             active_fvgs=[FairValueGap(3710.0, 3705.0, 1, 90)],
             active_obs=[OrderBlock(3710.0, 3705.0, 1, 90, 89)],
             active_flips=[FlipLevel(3710.0, 90, 1, 80)])
    assert (ms.trend, ms.bias) == ("up", 1)
    assert (ms.session, ms.killzone) == ("london", True)
    assert len(ms.recent_swing_highs) == 1
    assert len(ms.pools_above) == 1
    assert len(ms.active_fvgs) == 1
    assert len(ms.active_obs) == 1
    assert len(ms.active_flips) == 1
    assert len(PLAYBOOK_NAMES) == 139
