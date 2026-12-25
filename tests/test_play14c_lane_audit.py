"""Round14 slice C audit (base c2db13d).

Setup generation/scan seams beyond round13, excluding
base.py/common.py: foreign-scale threaded frames voting
beside a gold scan (hierarchy/earner/roster bias), QM and
killzone minting on a foreign instrument / frame-meta
dissent (attrs + symbol/timeframe columns, dressed keys
and values), dressed/encoded/confusable dissent in fact
keys and geometry twins (new scripts, enclosed letters,
payload/data/context wrappers, stop_loss_price family,
action/order_type), duplicate-key JSON in JS/YAML/
single-quote/trailing-comma/comment/long dress, secret
dress (base85/ascii85, UTF-16 blobs, CSS/octal escapes,
2fa/access-phrase, decoy-blob flood, long text),
evil-dict TOCTOU (clean on the secret read, secret/
dissent on the plain-copy read), class/slot/descriptor
signal twins, generator setups, and callback rebinding
(instrument flipped mid-scan by the collector/inner
producer).  Honest setups still mint / pass.  Scratch only.
"""
import base64
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import signal_sanity as S
from goldenswing.playbooks.base import Candidate, EngineContext
from goldenswing.playbooks.killzone_open import KillzoneOpenPlaybook
from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.qm_m5 import QMM5Playbook

TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002


def frame(n=400, base=4000.0, freq="15min", slope=0.0,
          start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + slope * np.arange(n)
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)


def ctx_of(df, instrument="XAUUSD"):
    return EngineContext(df=df, states=[], years=1.0,
                         instrument=instrument)


# -- confusable / enclosed key dress -------------------------

@pytest.mark.parametrize("key,want", [
    ("\U0001f163oken", "token"),      # negative circled t
    ("\U0001f143oken", "token"),      # squared t
    ("\U0001f183oken", "token"),      # negative squared t
    ("꓄oken", "token"),               # Lisu
    ("Ꮦoken", "token"),               # Cherokee
    ("Ⴀoken", "aoken"),               # Georgian capital an
    ("directiⲟn", "direction"),       # Coptic o
    ("directiөn", "direction"),       # Cyrillic barred o
    ("sєcret", "secret"),             # Cyrillic ie
    ("directiɵn", "direction"),       # IPA barred o
    ("tөken", "token"),
    ("passwөrd", "password"),
])
def test_normalize_new_confusables(key, want):
    assert S.normalize_key(key) == want


def test_secret_key_new_confusables():
    assert S.secret_fact_key("\U0001f163oken")
    assert S.secret_fact_key("sєcret")
    assert not S.secret_fact_key("pin_bar")
    assert not S.secret_fact_key("earner_key")


# -- secret dress beyond round13 -----------------------------

def test_secret_encoded_dress():
    plain = "token=" + TOK
    for text in (
            base64.b85encode(plain.encode()).decode(),
            base64.a85encode(plain.encode()).decode(),
            base64.b64encode(
                plain.encode("utf-16le")).decode(),
            plain.encode("utf-16le").hex(),
            base64.b64encode(plain.encode()).decode()[::-1],
            r"\74 oken=" + TOK,          # CSS escape
            r"t\6f ken=" + TOK,
            r"\164oken=" + TOK,          # octal escape
            "2fa code " + TOK,
            "mfa code " + TOK,
            "access phrase " + TOK,
            # Encoded secret past the old 10k text cap and
            # past a flood of decoy blobs.
            "x " * 6000 + base64.b64encode(
                plain.encode()).decode(),
            " ".join(["AAAAAAAAAAAA"] * 40) + " "
            + base64.b64encode(plain.encode()).decode(),
    ):
        assert S.secret_shaped(text), text[:40]
        assert not S.secret_free_facts({"note": text})


def test_secret_honest_neighbours_survive():
    assert not S.secret_shaped("token=<redacted>")
    assert not S.secret_shaped("pin bar swept the asia low")
    assert S.secret_free_facts({"token_count": 42})
    assert S.clean_text("killzone_open long @ 4080.00")


# -- duplicate-key JSON dress --------------------------------

@pytest.mark.parametrize("text", [
    '{{"direction":1,"direction":-1}',
    'setup {{"direction":1,"direction":-1}}',
    "{direction:1,direction:-1}",
    "{'direction':1,'direction':-1}",
    '{"direction":1,"direction":-1,}',
    '{"direction":1,/*x*/"direction":-1}',
    "direction: 1\ndirection: -1",
    "entry: 4000\nentry: 40",
    "x" * 11000 + '{"direction":1,"direction":-1}',
    '{"direction":1,"directi\\u006fn":-1}',
])
def test_duplicate_json_dress(text):
    assert S.duplicate_json_keys(text)
    assert not S.secret_free_facts({"note": text})


@pytest.mark.parametrize("text", [
    '{"direction":1,"entry":4000}',
    "{direction:1,entry:4000}",
    "direction: 1\nentry: 4000",
    "long @ 4000, stop 3990, target 4030",
])
def test_duplicate_json_honest_survives(text):
    assert not S.duplicate_json_keys(text)


# -- geometry twins: synonyms, wrappers, soft action ---------

def _twins(extra):
    base = {"direction": 1, "entry": 4000.0, "stop": 3990.0,
            "target": 4030.0}
    return S.geometry_fact_twins_ok(
        {**base, **extra}, direction=1, entry=4000.0,
        invalidation=3990.0, target=4030.0)


@pytest.mark.parametrize("extra", [
    {"payload": {"direction": -1}},
    {"data": {"direction": -1}},
    {"context": {"direction": -1}},
    {"order_payload": {"direction": -1}},
    {"meta": {"payload": {"direction": -1}}},
    {"stop_loss_price": 4010.0},
    {"take_profit_price": 3970.0},
    {"target_level": 3970.0},
    {"entry_point": 40.0},
    {"fill_level": 40.0},
    {"execution_price": 40.0},
    {"position_direction": -1},
    {"direction_sign": -1},
    {"sign": -1},
    {"order_type": "sell"},
    {"action": "sell"},
    {"buy_or_sell": "sell"},
    {"sl_value": 4010.0},
    {"tp_value": 3970.0},
    {"invalidation_point": 4010.0},
])
def test_geometry_twin_dissent_refused(extra):
    assert not _twins(extra)


@pytest.mark.parametrize("extra", [
    {"payload": {"direction": 1, "entry": 4000.0}},
    {"stop_loss_price": 3985.0},
    {"action": "close"},
    {"order_type": "limit"},
    {"leg": {"direction": -1}},   # lone HTF leg evidence
    {"bias": -1},
])
def test_geometry_twin_honest_survives(extra):
    assert _twins(extra)


# -- evil-dict TOCTOU: clean read, dirty copy read -----------

def _evil_dict(limit, clean, dirty):
    class EvilDict(dict):
        def __init__(self):
            super().__init__(clean)
            self.n = 0

        def items(self):
            self.n += 1
            return list(
                (clean if self.n <= limit else dirty).items())

        def keys(self):
            return list(clean.keys())
    return EvilDict()


@pytest.mark.parametrize("limit", [0, 1, 2, 3])
def test_evil_dict_toctou_refused(limit):
    clean = {"direction": 1, "entry": 4000.0}
    dirty = {"direction": -1, "entry": 40.0,
             "note": "token=" + TOK}
    out = []
    assert not S.append_unique_setup(
        out, _evil_dict(limit, clean, dirty)) or all(
            "note" not in row for row in out)
    # Copy-first: the judged snapshot is the first read.
    # A dirty first read refuses; a clean first read is
    # the whole fact set judged (dirty never enters).
    ok, _ = S.geometry_facts_ok(
        _evil_dict(limit, clean, dirty), 1)
    assert ok == (limit >= 1)
    ok, _ = S.facts_match_signal(
        NS(direction=1, entry_ref=4000.0),
        _evil_dict(limit, clean, dirty))
    assert ok == (limit >= 1)


def test_evil_dict_honest_survives():
    clean = {"direction": 1, "entry": 4000.0}
    out = []
    assert S.append_unique_setup(out, dict(clean))
    assert S.geometry_facts_ok(dict(clean), 1)[0]
    assert S.facts_match_signal(
        NS(direction=1, entry_ref=4000.0), dict(clean))[0]


# -- signal twins: class / slot / descriptor -----------------

def _sig_fields(sig):
    sig.direction = 1
    sig.index = 1
    sig.entry_ref = 4000.0
    sig.invalidation = 3990.0
    sig.broker_stop = 0.0
    sig.targets = [4030.0]
    sig.kind = "k"
    sig.score = 50.0
    sig.atr = 5.0
    sig.timestamp = None
    sig.entry_zone = None
    sig.factors = None
    sig.live_context = None
    sig.sweep_index = None
    return sig


def test_snapshot_class_slot_descriptor_twins():
    class ClassTwin:
        side = -1

        def __init__(self):
            _sig_fields(self)
    assert S.snapshot_signal(ClassTwin()) is None

    class SlotTwin:
        __slots__ = (
            "atr",
            "broker_stop",
            "direction",
            "entry_ref",
            "entry_zone",
            "factors",
            "index",
            "invalidation",
            "kind",
            "live_context",
            "score",
            "side",
            "sweep_index",
            "targets",
            "timestamp",
        )

        def __init__(self):
            _sig_fields(self)
            self.side = -1
    assert S.snapshot_signal(SlotTwin()) is None

    class PropTwin:
        def __init__(self):
            _sig_fields(self)

        @property
        def side(self):
            return -1
    assert S.snapshot_signal(PropTwin()) is None

    class Honest:
        def __init__(self):
            _sig_fields(self)
    assert S.snapshot_signal(Honest()) is not None


# -- QM / killzone generation: instrument + frame meta -------

_QM_BEAR = [
    (90, 90.5, 89.5, 90), (90, 91.5, 89.5, 91),
    (91, 92.5, 90.5, 92), (92, 93.5, 91.5, 93),
    (93, 94.5, 92.5, 94), (94, 95.5, 93.5, 95),
    (95, 96.5, 94.5, 96), (96, 97.5, 95.5, 97),
    (97, 98.5, 96.5, 98), (98, 99.5, 97.5, 99),
    (99, 100, 99, 99.5), (99.5, 99.5, 99, 99),
    (99, 99, 98, 98), (98, 98, 97, 97), (97, 97, 96, 96),
    (96, 96, 95, 95), (95, 95, 94, 94), (94, 94, 89, 92),
    (92, 92, 91, 91), (91, 92, 91, 92), (92, 93, 92, 93),
    (93, 94, 93, 94), (94, 95, 94, 95), (95, 96, 95, 95.5),
    (95.5, 95.5, 95, 95), (95, 95, 94, 94), (94, 94, 92, 92),
    (92, 92, 88.5, 88.5), (89.5, 90, 89.5, 90),
    (90, 92, 90, 92), (92, 94, 92, 94), (94, 96.3, 94, 95),
    (95, 95, 94, 94), (94, 94, 92, 92), (92, 92, 88.5, 89),
    (90, 90, 89, 89), (89, 89, 88.5, 88.5),
    (88.5, 88.5, 88, 88), (88, 88, 87.5, 87.5),
    (87.5, 87.5, 87, 87), (87, 87, 86.5, 86.5),
    (86.5, 86.5, 86, 86), (86, 86, 85.5, 85.5),
    (85.5, 85.5, 85, 85), (85, 85, 84.5, 84.5),
    (84.5, 84.5, 84, 84), (84, 84, 83.5, 83.5),
    (83.5, 83.5, 83, 83), (83, 83, 82.5, 82.5),
    (82.5, 82.5, 82, 82), (82, 82, 81.5, 81.5),
]
_KZ = ([(101, 102, 100, 101)] * 14
       + [(101, 103.5, 101, 103), (103, 103, 101.8, 102.5),
          (102.5, 104, 102, 103.5), (103.5, 105, 103, 104.5)])


def _rows_df(rows, scale=40.0, freq="5min",
             start="2026-01-05"):
    idx = pd.date_range(start, periods=len(rows), freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] * scale for r in rows],
         "high": [r[1] * scale for r in rows],
         "low": [r[2] * scale for r in rows],
         "close": [r[3] * scale for r in rows],
         "volume": 1000.0}, index=idx)


def test_qm_generation_instrument_and_meta():
    df = _rows_df(_QM_BEAR)
    assert len(QMM5Playbook().candidates(ctx_of(df))) == 1
    assert QMM5Playbook().candidates(
        ctx_of(df, "EURUSD")) == []
    assert QMM5Playbook().candidates(
        ctx_of(df, "XAUUSD\u200b")) == []
    for mutate in (
            lambda d: d.attrs.update(symbol="EURUSD"),
            lambda d: d.attrs.update(
                symbоl="EUR%55SD"),
            lambda d: d.attrs.update(timeframe="H1"),
            lambda d: d.__setitem__("symbol", "EURUSD"),
            lambda d: d.__setitem__("timeframe", "H1"),
    ):
        bad = _rows_df(_QM_BEAR)
        mutate(bad)
        assert QMM5Playbook().candidates(ctx_of(bad)) == []
    honest = _rows_df(_QM_BEAR)
    honest.attrs.update(symbol="XAUUSD", timeframe="M5",
                        feed="mt5")
    assert len(QMM5Playbook().candidates(
        ctx_of(honest))) == 1


def test_killzone_generation_instrument_and_meta():
    df = _rows_df(_KZ, freq="h", start="2026-01-04 17:00")
    assert len(KillzoneOpenPlaybook().candidates(
        ctx_of(df))) == 1
    assert KillzoneOpenPlaybook().candidates(
        ctx_of(df, "EURUSD")) == []
    bad = _rows_df(_KZ, freq="h", start="2026-01-04 17:00")
    bad.attrs["symbol"] = "XAGUSD"
    assert KillzoneOpenPlaybook().candidates(ctx_of(bad)) == []
    honest = _rows_df(_KZ, freq="h", start="2026-01-04 17:00")
    honest.attrs.update(symbol="GC=F", timeframe="H1")
    assert len(KillzoneOpenPlaybook().candidates(
        ctx_of(honest))) == 1
    # exit_mode is caller text: the refusal must not echo a
    # credential-shaped value into the reason/journal.
    with pytest.raises(ValueError) as exc:
        KillzoneOpenPlaybook().candidates(
            ctx_of(df), exit_mode="token=" + TOK)
    assert TOK not in str(exc.value)


# -- earner: foreign threaded scale + callback + evidence ----

class _Earner(RE._EarnerBase):
    name = "probe_earner14c"
    _scan_tf = "M15"
    target_r = 1.5
    measured = "probe measured"

    def _triggers(self, scan):
        return [(Trigger("probe", len(scan) - 1, 1, 4000.0,
                         3990.0, 4015.0),
                 {"trigger": "probe"})]


def _earner(htf_base=4000.0):
    pb = _Earner()
    pb.set_frames(
        m5_df=frame(freq="5min"),
        h1_df=frame(base=htf_base, freq="1h"),
        h4_df=frame(base=htf_base, freq="4h"),
        m15_df=frame())
    return pb


def test_earner_foreign_threaded_and_honest():
    assert len(_earner().candidates(ctx_of(frame()))) == 1
    assert _earner(40.0).candidates(ctx_of(frame())) == []


def test_earner_callback_and_evidence_dissent():
    ctx = ctx_of(frame())

    class Flip(_Earner):
        def _triggers(self, scan):
            ctx.instrument = "EURUSD"
            return super()._triggers(scan)
    pb = Flip()
    pb.set_frames(m5_df=frame(freq="5min"),
                  h1_df=frame(freq="1h"),
                  h4_df=frame(freq="4h"), m15_df=frame())
    assert pb.candidates(ctx) == []

    class Dissent(_Earner):
        def _triggers(self, scan):
            return [(Trigger("probe", len(scan) - 1, 1,
                             4000.0, 3990.0, 4015.0),
                     {"trigger": "probe", "direction": -1,
                      "entry": 40.0})]
    pb = Dissent()
    pb.set_frames(m5_df=frame(freq="5min"),
                  h1_df=frame(freq="1h"),
                  h4_df=frame(freq="4h"), m15_df=frame())
    assert pb.candidates(ctx_of(frame())) == []

    class SecretKind(_Earner):
        def _triggers(self, scan):
            return [(Trigger("token=" + TOK, len(scan) - 1,
                             1, 4000.0, 3990.0, 4015.0),
                     {"trigger": "token=" + TOK})]
    pb = SecretKind()
    pb.set_frames(m5_df=frame(freq="5min"),
                  h1_df=frame(freq="1h"),
                  h4_df=frame(freq="4h"), m15_df=frame())
    out = pb.candidates(ctx_of(frame()))
    assert out == [] or TOK not in repr(
        [c.thesis for c in out]
        + [c.outcome.signal.factors for c in out]
        + [c.context for c in out])


# -- hierarchy: foreign HTF vote + collector rebinding -------

class _Hier(H.FibHierM1Playbook):
    trigger_kind = "setup_close"
    bias_kind = "h4_ema"


def _hier(htf_base=4000.0, setups=None):
    m5 = frame(600, freq="5min", slope=0.05)
    t = pd.Timestamp(m5["time"].iloc[-50]) \
        + pd.Timedelta(minutes=5)
    price = float(m5["close"].iloc[-50])
    pb = _Hier()
    pb.set_frames(
        m5_df=m5, h1_df=frame(freq="1h", slope=0.2),
        h4_df=frame(400, base=htf_base, freq="4h",
                    slope=0.5 if htf_base > 100 else 0.005,
                    start="2025-11-01"),
        d1_df=frame(400, base=htf_base, freq="1D",
                    slope=2.0 if htf_base > 100 else 0.02,
                    start="2024-12-01"),
        m15_df=frame(600, freq="15min", slope=0.15),
        m1_df=frame(3000, freq="1min", slope=0.01))
    pb._setups = setups or (
        lambda fr: [(t, 1, price - 10, price)])
    return pb, ctx_of(m5), t, price


def test_hierarchy_foreign_htf_and_honest():
    pb, ctx, _t, _p = _hier()
    assert len(pb.candidates(ctx)) == 1
    pb, ctx, _t, _p = _hier(htf_base=40.0)
    assert pb.candidates(ctx) == []


def test_hierarchy_collector_rebinding_and_generator():
    pb, ctx, t, price = _hier()

    def flip(fr):
        ctx.instrument = "EURUSD"
        return [(t, 1, price - 10, price)]
    pb._setups = flip
    assert pb.candidates(ctx) == []

    pb, ctx, t, price = _hier(
        setups=lambda fr: iter([(t, 1, price - 10, price)]))
    assert len(pb.candidates(ctx)) == 1


def test_hierarchy_registry_inner_flipping_signal():
    class FlipSig:
        def __init__(self):
            self.n = 0
            _sig_fields(self)
            self.kind = "inner"
            self.live_context = {}

        @property
        def direction(self):
            self.n += 1
            return 1 if self.n <= 3 else -1

        @direction.setter
        def direction(self, value):
            pass
    sig = FlipSig()
    cand = NS(
        playbook="inner", entry_index=10, base_score=50.0,
        outcome=NS(signal=sig, entry_index=10, exit_index=20,
                   exit_reason="open", r_net=0.0, hold_bars=10),
        context={})

    class Inner:
        live_threshold = 0.0

        def candidates(self, ctx):
            return [cand]

    class Reg(H.FibHierM1Playbook):
        shape = ""
        base_cls = Inner
        base_tf = "M15"
        base_route = ""
    pb = Reg()
    fr = {"M15": H._prep_frame("M15", H._norm(frame(600)))}
    assert pb._registry_setups_uncached(fr) == []


# -- roster: inner dissent / flipping / foreign bias ---------

def _roster(inner_cand, htf_base=4000.0):
    class Roster(RE._RosterHierBase):
        name = "probe_roster14c"
        roster_name = "inner"
        _scan_tf = "H1"
        measured = "probe roster"

        @property
        def roster_cls(self):
            class Inner:
                def candidates(self, ctx):
                    return [inner_cand]
            return Inner
    pb = Roster()
    pb.set_frames(
        m5_df=frame(freq="5min"), h1_df=frame(freq="1h"),
        h4_df=frame(400, base=htf_base, freq="4h",
                    slope=0.5 if htf_base > 100 else 0.005,
                    start="2025-11-16"),
        d1_df=frame(400, base=htf_base, freq="1D",
                    slope=2.0 if htf_base > 100 else 0.02,
                    start="2024-12-20"),
        m15_df=frame())
    scan = frame(400, freq="1h", slope=0.2)
    return pb, ctx_of(scan)


def _inner_cand(context=None, sig=None):
    if sig is None:
        sig = GoldenSignal(
            index=399, timestamp=None, direction=1, score=50.0,
            kind="inner", factors=["inner"],
            entry_zone=(4080.0, 4080.0), entry_ref=4080.0,
            invalidation=4070.0, targets=[4095.0], atr=5.0)
        sig.live_context = dict(context or {})
    return Candidate(
        playbook="inner",
        outcome=Outcome(signal=sig, entry_index=399,
                        exit_index=399, exit_reason="open",
                        r_net=0.0, hold_bars=0),
        base_score=50.0, thesis="inner",
        context=dict(context or {}))


def test_roster_honest_and_foreign_bias():
    pb, ctx = _roster(_inner_cand())
    assert len(pb.candidates(ctx)) == 1
    pb, ctx = _roster(_inner_cand(), htf_base=40.0)
    assert pb.candidates(ctx) == []


def test_roster_inner_context_dissent_refused():
    for context in (
            {"note": "token=" + TOK},
            {"payload": {"direction": -1, "entry": 40.0}},
            {"direction": -1, "entry": 40.0},
    ):
        pb, ctx = _roster(_inner_cand(context))
        out = pb.candidates(ctx)
        assert out == [] or TOK not in repr(
            [c.context for c in out])


def test_registry_still_139():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
