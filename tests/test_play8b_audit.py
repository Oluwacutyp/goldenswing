"""Playbooks round8 slice B: hierarchy/earners/composition.

Failing-first on base 3a6f16d: roster-hier bias read the FORMING
HTF bar (asof on bar-open times), voted stale after a dead feed
and before EMA200 warmup; earners threaded one aliased frame
into every TF slot and minted; hierarchy minted with a fake
threaded frame in an unused slot; spread/_bias_attr instance
shadowing and in-place _scan_tail/TF-table mutation rewired
measured shapes; hierarchy/OB/roster check_live_signal vouched
for EURUSD; evil int/float subclasses minted direction 2 and
fabricated prices in sequence/owner/owner-shape; floor legs
passed at inf; candle_marginal crashed on junk before its own
sound check; string-time and mixed naive/aware clocks crashed
or silently offset strategy/owner organs; junk tick_volume
crashed indicator collectors and negative volume fabricated
VWAP/OBV setups; a forged _F whose arrays disagreed with its
df minted setups from bars the df never contained; flipping
ctx/trigger objects answered differently per read; setup_close
entered after an intrabar stop cross.

Composed rehearsals: honest hierarchy candidate mints under
pandas Copy-on-Write with read-only caller arrays, caller
frames unmutated; registry stays 139 with earner scan clocks
matching registry native routes.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import owner_method as OM
from goldenswing.playbooks import owner_shape as OS
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.market_maker import Context
from goldenswing.playbooks.owner_method import Trigger


def _frame(n, freq, start="2026-01-01", base=4000.0, step=0.05,
           tz="UTC"):
    idx = pd.date_range(start, periods=n, freq=freq, tz=tz)
    c = base + step * np.arange(n) + 2.0 * np.sin(np.arange(n) / 3.0)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _flat(n, freq, start="2026-01-01", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.full(n, base)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _ctx(df, instrument="XAUUSD"):
    return EngineContext(
        df=df.set_index(pd.DatetimeIndex(df["time"])),
        states=[], years=0.1, instrument=instrument)


class EvilInt(int):
    def __eq__(self, other):
        return other in (1, -1) or int(self) == other

    def __hash__(self):
        return int.__hash__(self)


class EvilFloat(float):
    def __new__(cls, value, lie):
        obj = super().__new__(cls, value)
        obj.lie = lie
        return obj

    def __float__(self):
        return self.lie


class EvilStr(str):
    def __eq__(self, other):
        return True

    def __hash__(self):
        return str.__hash__(self)


# ------------------------------------------------------- roster bias
def test_roster_bias_never_reads_forming_stale_or_warmup_bar():
    pb = RE.FvgMidlineHierPlaybook()
    d1 = _flat(251, "1D", "2025-01-01", base=100.0)
    # Today's (forming) D1 bar closes at 200 in the threaded
    # frame; intraday, that close is future knowledge.  The
    # last CLOSED D1 bar is flat at its EMA200: no bias.
    d1.loc[250, ["open", "high", "low", "close"]] = \
        [100.0, 200.1, 99.9, 200.0]
    when = d1["time"].iloc[250] + pd.Timedelta(hours=1)
    assert pb._bias(RE._norm(d1), when, 1, tf="D1") is False
    # A year after the feed died the same bar must not vote.
    assert pb._bias(RE._norm(d1),
                    when + pd.Timedelta(days=365), 1,
                    tf="D1") is False
    # Ten rising bars have no EMA200 warmup: no vote.
    warm = _frame(10, "1D", "2026-01-01", base=100.0, step=1.0)
    assert pb._bias(RE._norm(warm),
                    pd.Timestamp("2026-01-11", tz="UTC"), 1,
                    tf="D1") is False
    # An H4-spaced frame labelled D1 is not a daily bias.
    fake = _frame(300, "4h", "2025-12-01", base=100.0, step=0.1)
    assert pb._bias(RE._norm(fake),
                    fake["time"].iloc[-1]
                    + pd.Timedelta(hours=5), 1, tf="D1") is False
    # Honest closed, fresh, warmed D1 bias still votes.
    honest = _frame(300, "1D", "2025-01-01", base=100.0, step=0.1)
    assert pb._bias(RE._norm(honest),
                    honest["time"].iloc[-1]
                    + pd.Timedelta(days=1, hours=1), 1,
                    tf="D1") is True


def test_earner_aliased_frames_mint_nothing():
    pb = RE.BreakerSeqPlaybook()
    f = _frame(400, "15min", "2026-02-01", base=100.0, step=0.01)
    pb.set_frames(m5_df=f, h1_df=f, h4_df=f, d1_df=f,
                  m15_df=f, m1_df=f)
    entry = float(f["close"].iloc[350])
    pb._triggers = lambda scan: [(
        Trigger("breaker", 350, 1, entry, entry - 5.0,
                entry + 7.5),
        {"trigger": "breaker", "conviction": 3.0})]
    assert pb.candidates(_ctx(f)) == []
    assert "spacing" in pb.last_error or \
        "mislabelled" in pb.last_error


def _hier_pb(h1_df=None):
    closes = [100.0] * 380 + [100.2, 100.4, 100.6, 100.8, 101.0,
                              100.6, 100.4, 100.4, 100.6, 100.9,
                              101.2, 101.8, 102.4, 103.0, 104.0,
                              105.0, 106.0, 106.2]
    m1 = pd.DataFrame({
        "time": pd.date_range("2026-03-02", periods=len(closes),
                              freq="1min", tz="UTC"),
        "open": closes, "high": np.array(closes) + 0.05,
        "low": np.array(closes) - 0.05, "close": closes})
    m5 = _flat(400, "5min", "2026-03-01", base=101.5)
    pb = H.MacdHierM1Playbook()
    pb.set_frames(
        m5_df=m5,
        h1_df=h1_df if h1_df is not None
        else _frame(400, "1h", "2026-02-20", base=90.0),
        h4_df=_frame(300, "4h", "2026-01-15", base=80.0),
        d1_df=_frame(300, "1D", "2025-06-01", base=50.0),
        m15_df=_flat(500, "15min", "2026-02-20", base=100.0),
        m1_df=m1)
    setup_t = m1["time"].iloc[382] + pd.Timedelta(minutes=1)
    pb._setups = lambda fr: [(setup_t, 1, 98.4, 100.6)]
    return pb, m5


def test_hierarchy_fake_threaded_frame_mints_nothing():
    pb, m5 = _hier_pb()
    assert len(pb.candidates(_ctx(m5))) == 1
    # M5 bars threaded in the H1 slot: a fake clock in the
    # declared context, even if this shape never reads H1.
    pb2, m5b = _hier_pb(h1_df=_flat(400, "5min", "2026-03-01",
                                    base=101.5))
    assert pb2.candidates(_ctx(m5b)) == []


def test_setup_close_intrabar_stop_cross_kills():
    pb = PS.FreshLevelH4Playbook()
    m5 = _flat(400, "5min", "2026-03-01", base=101.5)
    # Entry bar wicks through the stop (100) and closes back
    # above it: the setup died intrabar before the entry close.
    m5.loc[398, "low"] = 98.0
    pb.set_frames(
        m5_df=m5, h1_df=_frame(400, "1h", "2026-02-20", base=90.0),
        h4_df=_frame(300, "4h", "2026-01-15", base=80.0),
        d1_df=_frame(300, "1D", "2025-06-01", base=50.0),
        m15_df=_flat(500, "15min", "2026-02-20", base=100.0),
        m1_df=_flat(2000, "1min", "2026-03-01", base=101.5))
    setup_t = m5["time"].iloc[398] + pd.Timedelta(minutes=2)
    pb._setups = lambda fr: [(setup_t, 1, 99.0, 101.5)]
    assert pb.candidates(_ctx(m5)) == []


# ------------------------------------------------------- identity
def test_spread_and_bias_attr_shadowing_refused():
    pb, m5 = _hier_pb()
    pb.spread = -5.0
    assert pb.candidates(_ctx(m5)) == []
    earner = RE.BreakerSeqPlaybook()
    earner.spread = float("nan")
    assert earner._identity_ok() is False
    mtf = RE.PennantM5Playbook()
    mtf._bias_attr = {"M5": "_d1"}
    assert mtf._identity_ok() is False
    owner = OS.OwnerShapePlaybook()
    owner.name = "qm_m5"
    assert owner._identity_ok() is False
    owner2 = OS.OwnerShapePlaybook()
    owner2.spread = -1.0
    assert owner2._identity_ok() is False


def test_tf_tables_and_scan_tail_immutable():
    for table, key in ((H.TF_MIN, "H4"), (OM.DUR, "H4"),
                       (SB._TF_MIN, "H4"), (OS._DUR_MIN, "H4"),
                       (SC.WINDOWS, "base"),
                       (H._HierarchyBase._scan_tail, "M15")):
        before = table[key]
        try:
            with pytest.raises(TypeError):
                table[key] = 15
        finally:
            if table[key] != before:
                table[key] = before


def test_check_live_signal_gold_only_where_measured_on_gold():
    eur = _ctx(_flat(10, "5min"), instrument="EURUSD")
    gold = _ctx(_flat(10, "5min"))
    hier = H.MacdHierM1Playbook()
    context = {"entry": 100.0, "stop": 99.0, "target": 101.5,
               "direction": 1,
               hier.name: {"trigger": hier.shape,
                           "bias": hier.bias_kind,
                           "ltf_trigger": hier.trigger_kind}}
    assert hier.check_live_signal(None, gold, context)[0] is True
    assert hier.check_live_signal(None, eur, context)[0] is False
    ob = RE.ObMidpointM15Playbook()
    ob_ctx = {"entry": 100.0, "stop": 99.0, "target": 102.0,
              "direction": 1,
              ob.name: {"trigger": "ob_midpoint", "score": 5}}
    assert ob.check_live_signal(None, gold, ob_ctx)[0] is True
    assert ob.check_live_signal(None, eur, ob_ctx)[0] is False
    roster = RE.FvgMidlineHierPlaybook()
    r_ctx = {"entry": 100.0, "stop": 99.0, "target": 101.5,
             "direction": 1, roster.name: {}}
    assert roster.check_live_signal(None, gold, r_ctx)[0] is True
    assert roster.check_live_signal(None, eur, r_ctx)[0] is False


# ------------------------------------------------------- evil numbers
def test_evil_number_subclasses_mint_nothing():
    for mod in (OM, SC, OS):
        assert mod._exact_dir(EvilInt(2)) == 0
        assert mod._exact_dir(EvilFloat(-1.0, 1.0)) == 0
        assert mod._finite_pos(EvilFloat(-5.0, 4000.0)) is None
    m15 = _frame(400, "15min", "2026-01-01", base=4000.0,
                 step=0.01)
    ctx = Context(bias=np.ones(400, int),
                  keylevel=np.ones(400, bool), struct={},
                  bos_by_bar={310: [1]},
                  dealing_mid=np.full(400, 4000.0),
                  bias_htf=np.ones(400, int))
    entry = float(m15["close"].iloc[300])
    evil = Trigger("breaker", 300, EvilInt(2), entry,
                   entry - 5.0, entry + 7.5)
    out, _ = SC.sequence_triggers(m15, ctx, [evil],
                                  ablate="trigger_only")
    assert out == []
    assert SC.sequence_triggers(
        m15, ctx, [Trigger("breaker", 300, 1, entry, entry - 5.0,
                           entry + 7.5)],
        window=EvilStr("base"))[0] == []
    assert SC.conviction_sequence_triggers(
        m15, ctx, [], threshold=EvilFloat(3.0, 0.5))[0] == []
    # Owner-shape gate: direction 2 wearing +-1 equality, with
    # alignment evidence wearing the same costume.
    context = {
        "entry": 100.0, "stop": 99.0, "target": 101.5,
        "direction": EvilInt(2),
        "owner_shape": {
            "trigger": "breaker",
            "direction_alignment": {
                tf: {"direction": EvilInt(2)}
                for tf in ("H4", "H1", "M15")},
            "confirmation": {"pattern": "pin", "tf": "M15"},
            "structure_shift": {"direction": EvilInt(2),
                                "bars_ago_m15": 0}}}
    assert OS.OwnerShapePlaybook().check_live_signal(
        None, None, context)[0] is False
    legs = OS.floor_legs(4000.0, 3999.0, 4001.5, 1, 1e-320)
    assert legs["floor_passed"] is False
    assert legs["floor_inv_x"] is None
    assert OM.simulate(
        _frame(10, "15min"),
        Trigger("x", 5, 1, 4000.0, 4000.0 - 1e-9, 4001.0)) is None
    assert OM.stats([{"r": EvilFloat(-5.0, 5.0)}]) == {"n": 0}


def test_flipping_ctx_and_trigger_snapshot_once():
    m15 = _frame(400, "15min", "2026-01-01", base=4000.0,
                 step=0.01)
    # Engulfing confirmation at 311.
    m15.loc[305, ["open", "high", "low", "close"]] = \
        [4010.0, 4010.1, 4008.9, 4009.0]
    m15.loc[306, ["open", "high", "low", "close"]] = \
        [4008.8, 4011.1, 4008.7, 4011.0]

    class FlipCtx:
        def __init__(self):
            self.reads = 0

        @property
        def bias(self):
            return np.ones(400, int)

        @property
        def bias_htf(self):
            self.reads += 1
            return np.ones(400, int) if self.reads == 1 \
                else -np.ones(400, int)

        @property
        def keylevel(self):
            return np.ones(400, bool)

        @property
        def bos_by_bar(self):
            return {305: [1]}

        @property
        def dealing_mid(self):
            return np.full(400, 4000.0)

    entry = float(m15["close"].iloc[300])
    trig = Trigger("breaker", 300, 1, entry, entry - 5.0,
                   entry + 20.0)
    out, _ = SC.sequence_triggers(m15, FlipCtx(), [trig])
    assert len(out) == 1 and out[0].direction == 1

    class FlipTrigger:
        def __init__(self):
            self.reads = 0

        @property
        def kind(self):
            return "breaker"

        @property
        def index(self):
            return 300

        @property
        def direction(self):
            self.reads += 1
            return 1 if self.reads <= 2 else -1

        @property
        def entry(self):
            return entry

        @property
        def stop(self):
            return entry - 5.0

        @property
        def target(self):
            return entry + 7.5

    ctx = Context(bias=np.ones(400, int),
                  keylevel=np.ones(400, bool), struct={},
                  bos_by_bar={310: [1]},
                  dealing_mid=np.full(400, 4000.0),
                  bias_htf=np.ones(400, int))
    out, _ = SC.sequence_triggers(m15, ctx, [FlipTrigger()],
                                  ablate="trigger_only")
    assert len(out) == 1
    assert type(out[0].direction) is int
    assert out[0].direction == 1


# ------------------------------------------------------- junk frames
def test_candle_marginal_junk_is_absent_not_a_crash():
    for junk in (None, {}, _frame(10, "15min").drop(
            columns=["open"])):
        assert SB.candle_marginal(junk, []) == ({}, [], [], [])


def test_string_and_mixed_clocks_refused_not_crash():
    m15 = _frame(400, "15min", "2026-02-01", base=100.0,
                 step=0.01)
    h1 = _frame(400, "1h", "2026-01-20", base=100.0, step=0.01)
    h4 = _frame(300, "4h", "2026-01-01", base=100.0, step=0.01)
    s15 = m15.copy()
    s15["time"] = s15["time"].dt.strftime("%Y-%m-%d %H:%M:%S")
    sh1 = h1.copy()
    sh1["time"] = sh1["time"].dt.strftime("%Y-%m-%d %H:%M:%S")
    trades = SB.ichimoku_trades(s15, sh1, h4)
    assert all(not v for v in trades.values())
    assert OM.gen_triggers(s15, _frame(2000, "5min",
                                       "2026-01-25",
                                       base=100.0)) == ([], {})
    naive_h4 = _frame(300, "4h", "2026-01-01", base=100.0,
                      step=0.01, tz=None)
    trades = SB.ichimoku_trades(m15, h1, naive_h4)
    assert trades["kijun_bounce_smagate"] == []
    aware_times = pd.date_range("2026-02-01", periods=10,
                                freq="15min", tz="UTC")
    assert not OS._asof_direction(naive_h4, "H4",
                                  aware_times).any()
    assert not OM.asof_dir(naive_h4, np.ones(300, int), "H4",
                           pd.Series(aware_times)).any()
    assert not OM.key_level(naive_h4, pd.Series(aware_times),
                            np.full(10, 100.0)).any()


def test_junk_volume_absent_not_crash_or_fabricated():
    for vol in ("x", -100.0, np.inf):
        m15 = _frame(400, "15min", "2026-02-01", base=100.0,
                     step=0.01)
        m15["tick_volume"] = vol
        f = H._prep_frame("M15", H._norm(m15))
        for shape in ("vwap_reclaim", "poc_reclaim",
                      "obv_ema"):
            assert H.indicator_setups(f, shape) == []
        assert np.isnan(PS._poc_series(f)).all()


def test_forged_frame_arrays_disagreeing_with_df_mint_nothing():
    import copy
    honest = H._prep_frame(
        "M15", H._norm(_flat(400, "15min", "2026-02-01",
                             base=100.0)))
    forged = copy.copy(honest)
    for attr in ("o", "h", "lo", "c"):
        setattr(forged, attr, getattr(forged, attr).copy())
    forged.h[300] = 90.0
    forged.lo[300] = 89.0
    forged.o[300] = 89.5
    forged.c[300] = 89.5
    forged.c[301] = 101.0
    forged.h[301] = 101.1
    forged.lo[301] = 100.9
    forged.o[301] = 101.0
    assert H.ifvg_setups(forged) == []
    assert PS._sound(forged, "M15") is False
    assert PS.rbs_setups(forged) == []


def test_render_assessment_no_journal_injection():
    context = {"entry": 100.0, "stop": 99.0, "target": 101.5,
               "direction": 1, "floor_passed": True,
               "floor_inv_x": 1.0, "floor_tgt_x": 1.5,
               "owner_shape": {"trigger": "breaker\nFAKE TRADE"}}
    rendered = OS.render_assessment(context)
    assert "FAKE TRADE" not in rendered


# ------------------------------------------------------- rehearsals
def test_cow_readonly_honest_paths_no_caller_mutation():
    with pd.option_context("mode.copy_on_write", True):
        pb, m5 = _hier_pb()
        frames = [m5]
        for df in frames:
            for col in ("open", "high", "low", "close"):
                df[col].array._ndarray.flags.writeable = False
        before = m5.copy(deep=True)
        cands = pb.candidates(_ctx(m5))
        assert len(cands) == 1
        assert m5.equals(before)
        m15 = _frame(400, "15min", "2026-02-01", base=100.0,
                     step=0.01)
        h1 = _frame(400, "1h", "2026-01-20", base=100.0,
                    step=0.01)
        h4 = _frame(300, "4h", "2026-01-01", base=100.0,
                    step=0.01)
        m5f = _frame(2000, "5min", "2026-01-25", base=100.0,
                     step=0.01)
        for df in (m15, h1, h4, m5f):
            for col in ("open", "high", "low", "close"):
                df[col].array._ndarray.flags.writeable = False
        snapshots = [df.copy(deep=True)
                     for df in (m15, h1, h4, m5f)]
        assert SB.ichimoku_trades(m15, h1, h4)
        ext, internal, align = SB.structure_states(
            m15, m5f, h1, h4)
        assert len(ext) == len(internal) == len(align) == 400
        assert H._norm(m15) is not None
        assert RE._norm(m15) is not None
        owner = OS.OwnerShapePlaybook()
        owner.set_frames(m5f, h1, h4)
        assert isinstance(owner.candidates(_ctx(m15)), list)
        for df, snap in zip((m15, h1, h4, m5f), snapshots):
            assert df.equals(snap)


def test_registry_139_earner_routes_derived():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES, spec_for
    assert len(PLAYBOOK_NAMES) == 139
    for name in dir(RE):
        obj = getattr(RE, name)
        if isinstance(obj, type) \
                and getattr(obj, "name", "") in PLAYBOOK_NAMES:
            assert spec_for(obj.name).native_tf == obj._scan_tf, \
                obj.name
