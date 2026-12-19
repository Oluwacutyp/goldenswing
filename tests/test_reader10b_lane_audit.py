"""Reader round10 slice B: session/state fail-closed audit.

New holes vs rounds 1-9: lying pytz-subclass tzinfo, restore
(__setstate__/pickle) shapes bypassing __post_init__, future /
duplicate / mitigated evidence in MarketState lists+events,
session/killzone incoherence, negative stamps,
secret-shaped labels/tags with separators, respelled reserved
tags, shadow/secret live_context keys, raising generators,
unicode-digit clocks.
"""
import copy
import dataclasses
import pickle
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from goldenswing.reader import session_timeframes as st
from goldenswing.reader import sessions as leg
from goldenswing.reader.session_timeframes import (
    SessionMapping,
    attach_session_context,
    mapping_for,
    trading_day_keys,
)
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)

OFF_TS = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)


def _ms(**kw):
    base = {"index": 10, "timestamp": None, "close": 2000.0,
            "atr": 5.0, "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _forge(obj, **kw):
    """Restore shape pickle uses: __new__ + __setstate__, no init."""
    names = [f.name for f in dataclasses.fields(obj)]
    cls = type(obj)
    out = cls.__new__(cls)
    state = obj.__getstate__() if hasattr(obj, "__getstate__") \
        else dict(obj.__dict__)
    if isinstance(state, list):
        d = dict(zip(names, state))
        d.update(kw)
        out.__setstate__([d[n] for n in names])
    elif isinstance(state, tuple):
        d = dict(state[1] or {})
        d.update(kw)
        out.__setstate__((state[0], d))
    else:
        d = dict(state)
        d.update(kw)
        out.__setstate__(d)
    return out


# ---- lying tzinfo subclasses -------------------------------------

def test_pytz_subclass_lying_offset_no_killzone():
    pytz = pytest.importorskip("pytz")
    base = pytz.timezone("UTC")

    class Evil(type(base)):
        def utcoffset(self, dt, is_dst=False):
            return timedelta(hours=-11)

    evil = Evil.__new__(Evil)
    ts = datetime(2026, 1, 5, 23, 0, tzinfo=evil)
    assert st.session_of(ts) == ("off", None)
    assert leg.session_of(ts) == ("off", False)
    # Honest pytz / dateutil zones still work.
    honest = pytz.timezone("Europe/London").localize(
        datetime(2026, 1, 5, 8, 0))
    assert st.session_of(honest)[0] == "london"
    from dateutil import tz as dtz
    honest2 = datetime(2026, 1, 5, 8, 0,
                       tzinfo=dtz.gettz("Europe/London"))
    assert st.session_of(honest2)[0] == "london"


def test_dateutil_subclass_lying_offset_absent():
    from dateutil import tz as dtz

    class Evil(dtz.tzutc):
        def utcoffset(self, dt):
            return timedelta(hours=-11)

        def dst(self, dt):
            return timedelta(0)

    ts = datetime(2026, 1, 5, 23, 0, tzinfo=Evil())
    assert st.session_of(ts) == ("off", None)
    assert leg.session_of(ts) == ("off", False)


# ---- restore shapes ----------------------------------------------

def test_session_mapping_restore_recanonicalized():
    m = SessionMapping(session="off", killzone=None)
    forged = _forge(m, session="off", killzone="ny_kz",
                    trigger_tf="M5", playbook="qm_m5",
                    tags=("killzone:ny_kz",))
    assert forged.killzone is None
    assert forged.trigger_tf == "M30"
    # qm_m5 legitimately keeps its own M5 clock; the forged
    # killzone/trigger are what must not survive restore.
    assert forged.playbook == "qm_m5"
    assert "killzone:ny_kz" not in forged.tags
    honest = pickle.loads(pickle.dumps(m))
    assert honest == m
    assert copy.deepcopy(m) == m


def test_state_restore_recanonicalized():
    sw = _forge(SwingPoint(2000.0, 10, 12, "high"),
                price=-5.0, index=999, confirmed_at=0)
    assert sw.kind == "" or sw.price != sw.price  # absent
    ms = _forge(_ms(trend="up", bias=1), trend="up", bias=-1,
                session="off", killzone=True)
    assert (ms.trend, ms.bias) == ("range", 0)
    assert ms.killzone is False
    honest = _ms(trend="up", bias=1, session="london",
                 killzone=True)
    assert pickle.loads(pickle.dumps(honest)).session == "london"
    assert pickle.loads(pickle.dumps(honest)).killzone is True
    assert copy.deepcopy(honest).trend == "up"


# ---- MarketState coherence / future evidence ---------------------

def test_marketstate_session_killzone_coherence():
    assert _ms(session="off", killzone=True).killzone is False
    assert _ms(session="newyork", killzone=True).killzone is False
    # asia+london_kz (DST gap week) and overlap+ny_kz are real.
    assert _ms(session="asia", killzone=True).killzone is True
    assert _ms(session="overlap", killzone=True).killzone is True
    assert _ms(session="london", killzone=True).killzone is True


def test_marketstate_future_event_and_age_absent():
    ms = _ms(last_structure_event=StructureEvent(9999, "BOS", 1,
                                                 2000.0),
             structure_event_age=0,
             last_sweep=SweepEvent(9999, 2000.0, 1990.0, 1),
             sweep_age=0)
    assert ms.last_structure_event is None
    assert ms.structure_event_age is None
    assert ms.last_sweep is None
    assert ms.sweep_age is None
    # Age lying about a real event: age re-derived, never fresher.
    ms2 = _ms(last_structure_event=StructureEvent(2, "BOS", 1,
                                                  2000.0),
              structure_event_age=0)
    assert ms2.last_structure_event is not None
    assert ms2.structure_event_age == 8
    # Age with no event is absent.
    assert _ms(structure_event_age=0).structure_event_age is None
    assert _ms(sweep_age=0).sweep_age is None


def test_marketstate_junk_timestamp_absent():
    assert _ms(timestamp="sk-live-secret-value").timestamp is None
    assert _ms(timestamp=12345).timestamp is None
    ts = pd.Timestamp("2026-01-05 08:00", tz="UTC")
    assert _ms(timestamp=ts).timestamp == ts


def test_marketstate_lists_future_duplicate_mitigated_absent():
    swing = SwingPoint(2100.0, 8, 10, "high")
    ms = _ms(
        recent_swing_highs=[swing, swing, swing,
                            SwingPoint(2200.0, 999, 1000, "high"),
                            SwingPoint(1900.0, 8, 10, "low"),
                            "junk", None],
        pools_above=[LiquidityPool(2100.0, "bsl", 2, 5),
                     LiquidityPool(2100.0, "bsl", 2, 5),
                     LiquidityPool(2200.0, "bsl", 2, 999),
                     LiquidityPool(2150.0, "bsl", 2, 5,
                                   swept_at=6)],
        active_fvgs=[FairValueGap(2010.0, 2000.0, 1, 999),
                     FairValueGap(2010.0, 2000.0, 1, 5,
                                  mitigated_at=6),
                     FairValueGap(2020.0, 2010.0, 1, 5)],
        active_obs=[OrderBlock(2010.0, 2000.0, 1, 5, 4,
                               mitigated_at=6),
                    OrderBlock(2020.0, 2010.0, 1, 5, 4)],
        active_flips=[FlipLevel(2000.0, 999, 1, 900),
                      FlipLevel(2000.0, 5, 1, 4, active=False),
                      FlipLevel(1990.0, 5, 1, 4)],
    )
    assert ms.recent_swing_highs == [swing]
    assert len(ms.pools_above) == 1
    assert len(ms.active_fvgs) == 1
    assert ms.active_fvgs[0].created_at == 5
    assert len(ms.active_obs) == 1
    assert len(ms.active_flips) == 1
    assert ms.active_flips[0].price == 1990.0


def test_negative_and_precreation_stamps_absent():
    assert SwingPoint(2000.0, -100, -99, "high").kind == ""
    assert StructureEvent(-5, "BOS", 1, 2000.0).kind == ""
    assert StructureEvent(-5, "BOS", 1, 2000.0).direction == 0
    assert SweepEvent(-5, 2000.0, 1990.0, 1).direction == 0
    pool = LiquidityPool(2000.0, "bsl", 0, -5)
    assert pool.side == "" and pool.active is False
    assert LiquidityPool(2000.0, "bsl", 2, -5).side == ""
    assert FairValueGap(2010.0, 2000.0, 1, -5).direction == 0
    assert _ms(index=-100).index == -1
    # Honest shapes unchanged.
    assert SwingPoint(2000.0, 8, 10, "high").kind == "high"
    assert LiquidityPool(2000.0, "bsl", 1, 5).active is True


# ---- secret / reserved labels & tags -----------------------------

def test_secret_shaped_label_with_separators_dropped():
    for lab in ("abcd1234_efgh5678_ijkl9012_mnop3456_qrst",
                "abcd1234-efgh5678-ijkl9012-mnop3456-qrst",
                "abcd1234.efgh5678.ijkl9012.mnop3456"):
        m = mapping_for(OFF_TS, playbook=lab)
        assert m.playbook is None
        assert lab not in repr(m)
    assert mapping_for(OFF_TS, playbook="qm_m5").playbook == "qm_m5"


def test_respelled_reserved_tags_dropped():
    m = SessionMapping(
        session="off", killzone=None,
        tags=("killzone=ny_kz", "direction=long", "k1llzone:ny_kz",
              "entry-clock:M5", "session=overlap", "sessi0n:overlap",
              "bias-tf:M5", "in_killzone:true", "side:long",
              "honest_tag"))
    assert m.tags == ("honest_tag",)


def test_duplicate_case_space_tags_one_voice():
    m = SessionMapping(session="off", killzone=None,
                       tags=("Foo", " foo ", "FOO", "bar"))
    assert len(m.tags) == 2


def test_attach_drops_secret_and_shadow_context():
    sig = {"live_context": {
        "api_key": "sk-live-123456789",
        "note": "sk-live-12345678901234567890",
        "sessi0n": {"killzone": "ny_kz"},
        "killzone": "ny_kz",
        "direction": "long",
        123: "y",
        "honest": "keep",
    }}
    out = attach_session_context(sig, OFF_TS)
    ctx = out["live_context"]
    assert ctx["honest"] == "keep"
    assert ctx["session"]["killzone"] is None
    for key in ("api_key", "note", "sessi0n", "killzone",
                "direction", 123):
        assert key not in ctx
    assert "sk-live" not in repr(ctx)


# ---- generators / clocks ------------------------------------------

def test_raising_generator_tag_sessions_not_crash():
    def gen():
        yield datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
        raise RuntimeError("boom")

    names, kzs = st.tag_sessions(gen())
    assert names == ["london"] and kzs == ["london_kz"]
    names2, kzs2 = leg.tag_sessions(gen())
    assert names2 == ["london"] and kzs2 == [True]


def test_unicode_digit_clock_absent():
    for txt in ("٢٠٢٦-٠١-٠٥ 08:00", "２０２６-０１-０５ 08:00"):
        keys = trading_day_keys([txt])
        assert len(keys) == 1 and pd.isna(keys[0])
    keys = trading_day_keys(["2026-01-05 08:00"])
    assert not pd.isna(keys[0])


def test_mutated_evidence_fields_absent_not_crash():
    swing = SwingPoint(2100.0, 8, 10, "high")
    object.__setattr__(swing, "price", "junk")
    ev = StructureEvent(5, "BOS", 1, 2000.0)
    object.__setattr__(ev, "index", "junk")
    fvg = FairValueGap(2010.0, 2000.0, 1, 5)
    fvg.top = "junk"
    ms = _ms(recent_swing_highs=[swing], last_structure_event=ev,
             structure_event_age=5, active_fvgs=[fvg])
    assert ms.recent_swing_highs == []
    assert ms.last_structure_event is None
    assert ms.active_fvgs == []
