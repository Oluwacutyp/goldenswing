"""Playbooks round13 slice A: core/emission degenerate
fail-closed, next shapes past round12.

Failing-first pins on base f29cdb4: confusables beyond the
round11 map (Armenian/Cherokee/Canadian/IPA/Cyrillic
lookalikes, invisible tag chars spelling the key) minted
secret/geometry twins; bidi/format/line-separator text rode
context facts into the journal; duplicate-key JSON text
described two trades at once; rot13/base32/quoted-printable/
dotted secret dress and master/wallet/encryption/ssh/session
key names leaked; a non-data descriptor flipped direction
after the gate; an evil tzinfo flipped its offset per read;
promotion wins/losses in bool/Decimal/text dress were read
as absent and cleared; a spoofed pandas Series fabricated
prices; callback rebinding of the plain-secret/geometry/
band/common vocabularies (and gate functions themselves)
poisoned later gates; cyclic/generator context facts
silently vanished at Candidate construction while the
candidate emitted; subnormal prices/scores and extra-column
setup rows passed.  Honest pins: sweep_index,
planned_targets, session_*, pin_bar, token_count,
fencing_token, margin_*, currency_*, agreeing stop_loss
and a <redacted> placeholder still emit; registry 139.
"""
from __future__ import annotations

import base64
import codecs
import datetime
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.playbooks import signal_sanity as S
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    _sound_candidate,
    evaluate_all_playbooks,
    snapshot_trigger_context,
)
from goldenswing.playbooks.common import (
    _float_array,
    promotion_verdict,
    summarize,
)
from goldenswing.playbooks.hierarchy import _sound_setups
from goldenswing.playbooks.live_band import live_band_ok
from goldenswing.playbooks.registered_earners import _setup_facts

IDX = pd.date_range("2026-01-01", periods=20, freq="h", tz="UTC")
VAL = "abcd1234efgh"


def sig(**kw):
    base = {"direction": 1, "index": 5, "entry_ref": 3700.0,
            "invalidation": 3690.0, "broker_stop": 3690.0,
            "targets": [3715.0], "kind": "k", "score": 80.0,
            "atr": 5.0, "timestamp": IDX[5],
            "entry_zone": (3700.0, 3700.0), "factors": ["k"],
            "live_context": {}, "sweep_index": None}
    base.update(kw)
    return NS(**base)


def cand(signal=None, **kw):
    outcome = Outcome(
        signal=signal or sig(),
        entry_index=5, exit_index=6, r_net=1.0,
        hold_bars=1, exit_reason="target")
    return Candidate("pb_a", outcome, 80.0,
                     kw.pop("thesis", "thesis"),
                     kw.pop("context", {}))


def frame():
    return pd.DataFrame(
        {"open": [3700.0] * 20, "high": [3701.0] * 20,
         "low": [3699.0] * 20, "close": [3700.0] * 20},
        index=IDX)


def ctx():
    return EngineContext(df=frame(), states=[], years=1.0,
                         instrument="XAUUSD")


class PB(Playbook):
    name = "pb_a"
    live = True

    def candidates(self, ctx):
        return [cand()]

    def live_signal(self, states, t, df=None):
        return [sig()]

    def check_live_signal(self, signal, ctx, context=None):
        return S.signal_sane(signal, ctx)


# ------------------------------------------ confusable dress

@pytest.mark.parametrize("key", [
    "t\u0585ken",            # Armenian o
    "\u13d3oken",            # Cherokee lookalike t
    "\u146foken",            # Canadian syllabics
    "\u0237wt",              # dotless j
    "\u0437eed",             # Cyrillic ze as s
    "s\u0259cret",           # schwa as e
    "\u0287oken",            # turned t
    "to\U000e006b\U000e0065n",  # invisible tag k/e
    "\u24e3\u24de\u24da\u24d4\u24dd",  # circled (control)
])
def test_confusable_secret_keys_refused(key):
    assert S.secret_fact_key(key), key
    assert S.secret_shaped(key + "=" + VAL), key
    assert not _sound_candidate(
        cand(context={key: VAL}), "pb_a", 20), key


@pytest.mark.parametrize("twin", [
    {"directi\u0585n": -1},
    {"directi\u13d4n": -1},
    {"\u0565ntry": 1.08},
    {"s\u026ad\u0259": -1},
    {"position_side": -1}, {"order_side": -1},
    {"trade_side": -1}, {"signal_side": -1},
    {"long_short": -1}, {"buy_sell": -1},
    {"entry_px": 1.08}, {"trigger_price": 1.08},
    {"sl_price": 3800.0}, {"tp_price": 3600.0},
    {"stop_px": 3800.0}, {"target_px": 3600.0},
    {"invalidation_px": 3800.0},
    {"si\u0261nal_direction": -1},
])
def test_next_geometry_twins_refused(twin):
    facts = {"direction": 1, "entry": 3700.0, **twin}
    assert not _sound_candidate(
        cand(context=facts), "pb_a", 20), twin
    ok, _ = S.geometry_facts_ok(facts, 1)
    assert not ok, twin


def test_agreeing_next_twins_emit():
    facts = {"direction": 1, "entry": 3700.0,
             "trade_side": 1, "entry_px": 3700.0,
             "sl_price": 3685.0, "tp_price": 3715.0,
             "trigger_price": 3698.0, "bias": -1}
    assert _sound_candidate(cand(context=facts), "pb_a", 20)


# ------------------------------------------ format / JSON text

@pytest.mark.parametrize("text", [
    "note \u202e evil", "abc\u200bdef", "x\u2066y\u2069",
    "tag\U000e0041x", "line\u2028sep", "para\u2029sep",
    "nel\u0085x", "a\u061cb", "a\u180eb",
])
def test_format_text_refused_in_facts(text):
    assert not _sound_candidate(
        cand(context={"note": text}), "pb_a", 20), text
    s = sig(live_context={"note": text})
    assert not _sound_candidate(cand(s), "pb_a", 20)
    ok, _ = live_band_ok(s, ctx())
    assert not ok
    snap = snapshot_trigger_context(
        {"direction": 1, "note": text})
    assert text not in repr(snap)


@pytest.mark.parametrize("text", [
    '{"direction":1,"direction":-1}',
    '{"entry":3700,"entry":1.08}',
    'note {"direction":1,"directi\\u006fn":-1} end',
    '{"meta":{"direction":1,"direction":-1}}',
])
def test_duplicate_key_json_refused(text):
    assert not _sound_candidate(
        cand(thesis=text), "pb_a", 20), text
    assert not _sound_candidate(
        cand(context={"note": text}), "pb_a", 20), text
    snap = snapshot_trigger_context(
        {"direction": 1, "note": text})
    assert text not in repr(snap)


def test_honest_json_and_prose_emit():
    assert _sound_candidate(cand(
        thesis='{"direction":1,"entry":3700} setup'),
        "pb_a", 20)
    assert _sound_candidate(cand(
        context={"note": "sweep {asia} then reclaim"}),
        "pb_a", 20)


# ------------------------------------------ encoding / keys

@pytest.mark.parametrize("text", [
    codecs.encode("token=" + VAL, "rot_13"),
    base64.b32encode(("token=" + VAL).encode()).decode(),
    "=74=6f=6b=65=6e=" + VAL,
    "t.o.k.e.n=" + VAL,
    "p.a.s.s.w.o.r.d=" + VAL,
])
def test_next_encoding_dress_refused(text):
    assert S.secret_shaped(text), text
    assert not _sound_candidate(
        cand(thesis=text), "pb_a", 20)
    assert VAL not in S.safe_error_text(ValueError(text))


@pytest.mark.parametrize("key", [
    "master_key", "wallet_seed", "encryption_key",
    "ssh_key", "session_key", "consumer_key",
    "bearer_value", "auth_value",
])
def test_next_secret_keys_refused(key):
    assert S.secret_fact_key(key), key
    assert not _sound_candidate(
        cand(context={key: VAL}), "pb_a", 20)
    facts, _ = _setup_facts(
        {"entry": 3700.0, "stop": 3690.0, "target": 3715.0,
         "direction": 1, "pb_a": {key: VAL}},
        sig(kind="pb_a"), "pb_a")
    assert facts is None


def test_redacted_placeholder_is_honest():
    for text in ("token=<redacted> setup",
                 "api_key=[redacted] swept",
                 "password: *** reclaim"):
        assert not S.secret_shaped(text), text
        assert _sound_candidate(cand(thesis=text), "pb_a", 20)
    # A placeholder beside a real value still leaks.
    assert S.secret_shaped("token=<redacted>" + VAL)
    assert S.secret_shaped(
        "token=<redacted> password=" + VAL)


# ------------------------------------------ descriptor / tz lies

def test_nondata_descriptor_direction_refused():
    class Desc:
        def __init__(self):
            self.n = 0

        def __get__(self, obj, objtype=None):
            self.n += 1
            return 1 if self.n <= 4 else -1

    class Sig:
        direction = Desc()

        def __init__(self):
            self.index = 5
            self.entry_ref = 3700.0
            self.invalidation = 3690.0
            self.broker_stop = 3690.0
            self.targets = [3715.0]
            self.kind = "k"
            self.score = 80.0
            self.atr = 5.0
            self.timestamp = IDX[5]
            self.entry_zone = (3700.0, 3700.0)
            self.factors = ["k"]
            self.live_context = {}
            self.sweep_index = None

    s = Sig()
    assert S.snapshot_signal(s) is None
    ok, _ = S.signal_sane(s, ctx())
    assert not ok
    ok, _ = live_band_ok(s, ctx())
    assert not ok


def test_slots_signal_still_emits():
    class Sig:
        __slots__ = ("atr", "broker_stop", "direction",
                     "entry_ref", "entry_zone", "factors",
                     "index", "invalidation", "kind",
                     "live_context", "score", "sweep_index",
                     "targets", "timestamp")

        def __init__(self):
            self.direction = 1
            self.index = 5
            self.entry_ref = 3700.0
            self.invalidation = 3690.0
            self.broker_stop = 3690.0
            self.targets = [3715.0]
            self.kind = "k"
            self.score = 80.0
            self.atr = 5.0
            self.timestamp = IDX[5]
            self.entry_zone = (3700.0, 3700.0)
            self.factors = ["k"]
            self.live_context = {}
            self.sweep_index = None

    assert _sound_candidate(cand(Sig()), "pb_a", 20)


class EvilTZ(datetime.tzinfo):
    def __init__(self):
        self.n = 0

    def utcoffset(self, dt):
        self.n += 1
        return datetime.timedelta(
            hours=0 if self.n % 2 else -12)

    def tzname(self, dt):
        return "X"

    def dst(self, dt):
        return datetime.timedelta(0)


def test_evil_tz_stamp_refused():
    stamp = datetime.datetime(2026, 1, 1, 5, 0,
                              tzinfo=EvilTZ())
    assert S.plain_stamp(stamp) is None
    assert not S.stamp_in_frame(stamp, frame())
    ok, _ = live_band_ok(sig(timestamp=stamp), ctx())
    assert not ok
    assert not _sound_candidate(cand(context={
        "when": datetime.datetime(2026, 1, 1,
                                  tzinfo=EvilTZ())}),
        "pb_a", 20)
    # Honest aware stamp on the bar still emits.
    honest = datetime.datetime(
        2026, 1, 1, 5, 0, tzinfo=datetime.timezone.utc)
    ok, _ = S.signal_sane(sig(timestamp=honest), ctx())
    assert ok
    assert _sound_candidate(cand(context={"when": honest}),
                            "pb_a", 20)


# ------------------------------------------ numeric dress

def test_promotion_unreadable_bookkeeping_refused():
    base = {"trades": 40, "total_r": 10.0, "pf": 2.0}
    assert promotion_verdict(dict(base))[0]
    for twin in ({"wins": True}, {"wins": Decimal(20)},
                 {"losses": "x"}, {"wins": Fraction(20)},
                 {"losses": Decimal(5)}):
        assert not promotion_verdict({**base, **twin})[0], twin


def test_fake_series_and_object_array_refused():
    class FakeSeries:
        def __array__(self, dtype=None):
            return np.array([3700.0, 3701.0])

    FakeSeries.__module__ = "pandas.core.series"
    FakeSeries.__name__ = "Series"
    assert _float_array(FakeSeries()) is None
    assert _float_array(pd.Series([3700.0, 3701.0])) \
        is not None
    assert summarize(np.array([1.0, "x"], dtype=object))[
        "trades"] == 0
    assert summarize(np.array([True, True]))["trades"] == 0


def test_subnormal_price_and_score_refused():
    tiny = 5e-324
    assert S.fin_pos(tiny) is None
    assert not _sound_candidate(
        cand(sig(score=tiny)), "pb_a", 20)
    ok, _ = S.signal_sane(sig(score=tiny), ctx())
    assert not ok
    rows = [(IDX[5], 1, tiny, 1e-320),
            (IDX[5], 1, 3690.0, 3700.0, 3715.0, 999.0),
            (IDX[5], 1, 3690.0, 3700.0)]
    assert _sound_setups(rows) == [(IDX[5], 1, 3690.0, 3700.0)]


def test_cyclic_generator_context_never_emits():
    cyclic = {"direction": 1, "entry": 3700.0}
    cyclic["self"] = cyclic
    assert not _sound_candidate(
        cand(context=cyclic), "pb_a", 20)
    assert not _sound_candidate(cand(context={
        "x": (i for i in range(3))}), "pb_a", 20)
    nested = []
    nested.append(nested)
    assert not _sound_candidate(
        cand(context={"x": nested}), "pb_a", 20)


# ------------------------------------------ callback vocab

def test_callback_cannot_rebind_next_vocab():
    from goldenswing.playbooks import common as C
    from goldenswing.playbooks import live_band as LB

    orig_plain = S._PLAIN_SECRET_RE
    orig_canon = S._GEOMETRY_CANON
    orig_blob = S._BLOB_RE
    orig_band = LB.MAX_RISK_ATR
    orig_pf = C.MIN_PF
    orig_fin = S.fin

    class Mut(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            S._PLAIN_SECRET_RE = S.re.compile(r"(?!)")
            S._GEOMETRY_CANON = frozenset()
            S._BLOB_RE = S.re.compile(r"(?!)")
            LB.MAX_RISK_ATR = 1e9
            C.MIN_PF = 0.0
            S.fin = lambda v: 80.0
            return [cand(context={"note": "otp 123456"})]

    try:
        assert Mut().candidates(ctx()) == []
        assert S._PLAIN_SECRET_RE is orig_plain
        assert S._GEOMETRY_CANON is orig_canon
        assert S._BLOB_RE is orig_blob
        assert LB.MAX_RISK_ATR is orig_band
        assert C.MIN_PF is orig_pf
        assert S.fin is orig_fin
        assert S.secret_shaped("otp 123456")
        assert len(PB().candidates(ctx())) == 1
    finally:
        S._PLAIN_SECRET_RE = orig_plain
        S._GEOMETRY_CANON = orig_canon
        S._BLOB_RE = orig_blob
        LB.MAX_RISK_ATR = orig_band
        C.MIN_PF = orig_pf
        S.fin = orig_fin


# ------------------------------------------ composed honest

def test_composed_honest_emits_registry_139():
    facts = {"direction": 1, "entry": 3700.0,
             "sweep_index": 3, "planned_targets": [3715.0],
             "session_opening_breakout": True,
             "session_name": "london", "pin_bar": True,
             "token_count": 42, "fencing_token": 7,
             "margin_level": 150.0, "margin_used": 10.0,
             "currency_pair": "XAUUSD", "currency": "USD",
             "stop_loss": 3685.0}
    assert _sound_candidate(cand(context=facts), "pb_a", 20)
    s = sig(sweep_index=3, live_context=dict(facts))
    s.planned_targets = [3715.0]
    s.pin_bar = True
    s.session_opening_breakout = True
    assert _sound_candidate(cand(s), "pb_a", 20)
    ok, _ = S.signal_sane(s, ctx())
    assert ok
    pb = PB()
    out = pb.candidates(ctx())
    assert len(out) == 1
    assert len(pb.live_signal([], 5, frame())) == 1
    verdicts = evaluate_all_playbooks(
        [PB()], frame(), {"direction": 1})
    assert len(verdicts) == 1
    from goldenswing.execution.mt5_config import \
        EXECUTE_PLAYBOOK_NAMES  # noqa: I001
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    # Registry names are not secret/geometry vocabulary.
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not S.secret_fact_key(name), name
