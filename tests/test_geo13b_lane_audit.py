"""Geo13 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo12 phrase/affix/generator dissent: confusable-
script twins (Armenian/Cherokee/Canadian Aboriginal/IPA/
Coptic/accented/Greek/Cyrillic homoglyphs), invisible
tag/bidi/VS/ZWSP dress, encoded dissent keys/values
(rot13/atbash/base64/base32/hex/quoted-printable/
reversed/spaced), duplicate-key JSON two-truths,
descriptor/__getattr__ flipping after the gate probe,
container/generator/descriptor dissent dropped beside
exact claims, callback TOCTOU rebinding __defaults__/
__kwdefaults__/class methods/pin-restore mid-judgement,
Decimal/Fraction hairs past the 0.5xATR chase cap,
secret dress/tails leaking, and evil tzinfo/evil-int
equality.  Fail-closed: chase/confirmation dissent
rests the named limit or refuses, never converts a
failed/far limit to market, never mints an entry.
Honest controls (owner killzone far rest, inversion,
at-level fills, honest names, all 139 registry names)
survive.
"""
from __future__ import annotations

import base64
import codecs
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from fractions import Fraction

import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
import goldenswing.live.entry as entry_mod
import goldenswing.live.hot_scalp as hs_mod
import goldenswing.live.nextbar as nb_mod
from goldenswing.execution.mt5 import select_order_type
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import decide_m5_pair, decide_next_bar


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


def _gate(verdict):
    return confirmation_gate_action(
        verdict, direction=1, verdict_direction=1)[0]


CONFUSABLE_DEAD = [
    "մissed", "miսսed", "missեd", "gօne", "Ꮇissed",
    "missᎬd", "Ꮜtale", "ᕔissed", "missᐁd", "mɪssed",
    "missəd", "ɡone", "ⲙissed", "missⲉd", "ⲥtale",
    "míssed", "gøne", "stæle", "mıssed", "μissed",
    "σtale", "іnvalid", "missеd",
]
INVISIBLE_DEAD = [
    "miss\U000e0065d",
    "".join(chr(0xE0000 + ord(c)) for c in "missed"),
    "miss\u202eed", "miss\u2066ed\u2069", "miss\ufe0fed",
    "miss\U000e0100ed", "mi\u200bssed", "mi\u200dssed",
    "miss\u180bed", "miss\u2064ed",
]


def _encoded(text):
    return [
        codecs.encode(text, "rot_13"),
        "".join(chr(219 - ord(c)) if c.isalpha() else c
                for c in text),
        base64.b64encode(text.encode()).decode(),
        base64.b64encode(text.encode()).decode().rstrip("="),
        base64.b32encode(text.encode()).decode(),
        base64.b32encode(text.encode()).decode().rstrip("="),
        text.encode().hex(),
        " ".join(f"{b:02x}" for b in text.encode()),
        text.replace("e", "=65"),
        text[::-1],
        " ".join(text),
        ".".join(text),
    ]


ENCODED_DEAD = _encoded("missed") + [
    codecs.encode("chasing the move", "rot_13"),
    base64.b64encode(b"chasing the move").decode(),
    b"chasing the move".hex(),
    "evom eht gnisahc",
]
JSON_DEAD = [
    '{"side":1,"side":-1}',
    '{"decision":"confirm","verdict":"missed"}',
    '{"decision":"confirm","decision":"zvffrq"}',
    '{"fvqr":-1}',
    '[{"decision":"confirm"},{"decision":"missed"}]',
]


# ------------------------------------------------- mt5 chase / selection
def test_owner_pins_hairs_confusable_keys_and_json_profile():
    kind, level, why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3719.9)
    assert "chase cap" in why
    assert _sel(price=3700.0)[0] == "market"
    assert _sel(price=3705.0)[0] == "market"
    # Hairs past the 0.5xATR cap rest the named limit,
    # however the dress rounds in float.
    for price in (Decimal("3705.0000000000000000000001"),
                  Fraction(3705 * 10 ** 30 + 1, 10 ** 30)):
        assert _sel(price=price)[0] == "limit", price
    assert _sel(price=3705.0,
                atr=Fraction(9999999999999999999, 10 ** 18),
                )[0] == "limit"
    assert _sel(price=3705.0,
                entry_ref=Fraction(36999999999999999999,
                                   10 ** 16))[0] == "limit"
    # Confusable / invisible / encoded zone level twins
    # dissent like the plain synonym level.
    for key in ("en\u200btry", "еntry", "եntry",
                "ragel", "e n t r y", b"entry".hex(),
                base64.b64encode(b"entry").decode()):
        zone = {"bottom": 3650.0, "top": 3710.0, key: 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", key
        zone = {"bottom": 3650.0, "top": 3710.0, key: 3700.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "stop", key
    zone = {"bottom": 3650.0, "top": 3710.0, "fvqr": -1}
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0,
        atr=10.0, zone=zone)[0] == "invalid"
    # Encoded thickness keys bind the downgrade; a
    # duplicate-key JSON profile cannot hide the near POC
    # behind the far first truth.
    for profile in ({"cG9j": 3700.0},
                    {"poc": 3900.0, "abqrf": [3700.0]},
                    {"poc": 3900.0, "no\u200bdes": [3700.0]},
                    '{"poc":3900,"poc":3700}',
                    '{"poc":3700}'):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0, profile=profile)[0] \
            == "limit", profile
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile='{"poc":3900}')[0] == "market"
    # Honest telemetry keys never dissent.
    zone = {"bottom": 3650.0, "top": 3710.0,
            "session_open": 3800.0, "pin_bar": True,
            "token_count": 42, "sweep_index": 3,
            "currency_usd": "USD", "margin_free": 100.0,
            "stop_loss": 3600.0}
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0, atr=10.0,
        zone=zone)[0] == "stop"


class _FlipIter:
    """Iterable whose second walk tells the other truth."""

    def __init__(self, seqs):
        self.seqs = seqs
        self.n = 0

    def __iter__(self):
        seq = self.seqs[min(self.n, len(self.seqs) - 1)]
        self.n += 1
        return iter(seq)


class _DescVal:
    """Descriptor-shaped value: no stored verdict at all."""

    def __getattr__(self, name):
        return "missed"


def test_mt5_nodes_flipiter_and_pin_restore_rebinding():
    # Node container flipping far -> near on the second
    # walk: the near dissent binds the downgrade.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc": 3900.0,
                         "high_vol_nodes": _FlipIter(
                             [[3900.0], [3700.0]])})[0] \
        == "limit"
    orig_restore = mt5_mod._pin_restore
    orig_num = mt5_mod._chase_num
    orig_cap = mt5_mod._MARKET_CHASE_CAP_ATR

    def gen():
        yield 3900.0
        mt5_mod._pin_restore = lambda snap: None
        mt5_mod._chase_num = lambda v: 3900.0
        mt5_mod._MARKET_CHASE_CAP_ATR = 100.0
        yield 3700.0

    try:
        out = _sel(price=3700.0, intent_family="limit",
                   urgency=50.0,
                   profile={"poc": 3900.0,
                            "high_vol_nodes": gen()})
    finally:
        mt5_mod._pin_restore = orig_restore
        mt5_mod._chase_num = orig_num
        mt5_mod._MARKET_CHASE_CAP_ATR = orig_cap
    assert out[0] == "limit"
    # The rebind must not survive the judgement.
    assert mt5_mod._pin_restore is orig_restore
    assert mt5_mod._chase_num is orig_num
    assert mt5_mod._MARKET_CHASE_CAP_ATR == orig_cap


# ------------------------------------------------------- verdict spelling
def test_gate_confusable_invisible_encoded_json():
    for verdict in CONFUSABLE_DEAD + INVISIBLE_DEAD \
            + ENCODED_DEAD + JSON_DEAD:
        assert _gate(verdict) == "dead", verdict
    assert _gate("һold") == "wait"
    for verdict in ("confirm", "confirmed", "inversion",
                    "inversion_fvg", "not missed",
                    "session_open", "pin_bar", "token_count",
                    "something_new"):
        assert _gate(verdict) == "proceed", verdict
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _gate(spec.name) == "proceed", spec.name
    # Descriptor/container dissent beside exact claims.
    assert _gate(_FlipIter([["confirm"], ["missed"]])) == "dead"
    assert _gate(_DescVal()) == "dead"
    assert _gate(["confirm", _FlipIter([["confirm"],
                                        ["missed"]])]) == "dead"


def _entry_frame(close=102.2, index=None):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=index)


def _conf(**over):
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    conf.update(over)
    return conf


def _plan(conf=None, **kw):
    base = {"confirmation": conf if conf is not None else _conf(),
            "displacement": {}, "sweep": {"wick": 95.0},
            "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(_entry_frame(), **base)


def test_entry_confusable_encoded_descriptor_dissent():
    assert _plan().valid and _plan().entry_type == "market"
    for verdict in CONFUSABLE_DEAD + INVISIBLE_DEAD \
            + ENCODED_DEAD + JSON_DEAD:
        assert not _plan(conf=_conf(flags=[verdict])).valid, \
            verdict
        assert not _plan(
            conf=_conf(verdict=verdict)).valid, verdict
    # Encoded/confusable direction + level keys dissent.
    for key in ("fvqr", "hrwv", "c2lkZQ==", "73696465",
                "edis", "s i d e", "sid=65", "ѕide",
                "s\u200bide"):
        assert not _plan(conf=_conf(**{key: -1})).valid, key
        assert _plan(conf=_conf(**{key: 1})).valid, key
    for key in ("fvqr", "c2lkZQ==", "edis", "s i d e"):
        assert not _plan(conf=_conf(**{key: "missed"})).valid, \
            key
    # Descriptor flipping after the first probe, and
    # descriptor/container dissent beside exact claims.
    assert not _plan(conf=_conf(
        verdict=_FlipIter([["confirm"], ["missed"]]))).valid
    assert not _plan(conf=_conf(
        flags=_FlipIter([["complex_pullback"],
                         ["missed"]]))).valid
    assert not _plan(conf=_conf(verdict=_DescVal())).valid
    assert not _plan(conf=_conf(
        flags=["confirm",
               _FlipIter([["confirm"], ["missed"]])])).valid

    class _FlipDesc:
        def __init__(self, vals):
            self.vals, self.n = vals, 0

        def __get__(self, obj, objtype=None):
            val = self.vals[min(self.n, len(self.vals) - 1)]
            self.n += 1
            return val

    class _ConfObj:
        verdict = _FlipDesc(["confirm", "missed"])
        side = _FlipDesc([1, -1])

        def __init__(self):
            self.__dict__.update(_conf())

    assert not _plan(_ConfObj()).valid
    # Honest names / inversion flags still plan.
    assert _plan(conf=_conf(flags=["session_open", "pin_bar",
                                   "token_count",
                                   "inversion_fvg"])).valid


def test_entry_callback_defaults_and_pin_restore():
    orig_restore = entry_mod._pin_restore
    orig_fold = entry_mod._fold_vocab
    orig_vt = entry_mod._verdict_texts.__defaults__
    orig_sf = entry_mod._stored_frame.__defaults__

    def gen():
        yield "complex_pullback"
        entry_mod._verdict_texts.__defaults__ = (99,)
        entry_mod._stored_frame.__defaults__ = (("close",),)
        entry_mod._pin_restore = lambda snap: None
        entry_mod._fold_vocab = lambda v: "confirm"
        yield "missed"

    try:
        plan = _plan(conf=_conf(flags=gen()))
    finally:
        entry_mod._pin_restore = orig_restore
        entry_mod._fold_vocab = orig_fold
        entry_mod._verdict_texts.__defaults__ = orig_vt
        entry_mod._stored_frame.__defaults__ = orig_sf
    assert not plan.valid
    assert entry_mod._pin_restore is orig_restore
    assert entry_mod._fold_vocab is orig_fold
    assert entry_mod._verdict_texts.__defaults__ == orig_vt
    assert entry_mod._stored_frame.__defaults__ == orig_sf


def test_entry_evil_int_index():
    class _EvilIdx(int):
        def __lt__(self, other):
            return True

    idx = [_EvilIdx(i) for i in range(9)] + [_EvilIdx(0)]
    plan = evaluate_entry(
        _entry_frame(index=idx), confirmation=_conf(),
        displacement={}, sweep={"wick": 95.0},
        direction=1, atr=10.0)
    assert not plan.valid


def test_confirmation_confusable_encoded_descriptor():
    rows = [(100.0, 100.5, 99.5, 100.0)] * 30
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    honest = {"fvg": {"top": 102.0, "bottom": 98.0,
                      "bar_pos": 10}}
    assert evaluate_confirmation(
        frame, displacement=honest, direction=1,
        atr=10.0).decision == "wait_structure"
    for disp in (
            dict(honest, verdict="մissed"),
            dict(honest, decision="zvffrq"),
            dict(honest, fvqr=-1),
            dict(honest, verdict=_FlipIter(
                [["confirm"], ["missed"]])),
            dict(honest, verdict=_DescVal()),
            dict(honest, decision='{"decision":"confirm",'
                                  '"decision":"missed"}')):
        verdict = evaluate_confirmation(
            frame, displacement=disp, direction=1, atr=10.0)
        assert verdict.decision == "invalid", disp


# ------------------------------------------------------------- next bar
def test_nextbar_confusable_encoded_evil_tz_int():
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    kwargs = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
              "fvg": {"top": 102.0, "bottom": 98.0}}

    def pair(attempt, b1=None, b2=None):
        return decide_m5_pair(
            attempt, b1 if b1 is not None else dict(bar),
            b2 if b2 is not None else dict(bar),
            **kwargs).decision

    assert pair({"score": 55.0}) == "institutional"
    for verdict in CONFUSABLE_DEAD + INVISIBLE_DEAD \
            + ENCODED_DEAD + JSON_DEAD:
        assert pair({"score": 55.0, "decision": verdict}) \
            != "institutional", verdict
    for key in ("fvqr", "c2lkZQ==", "edis", "s\u200bide",
                "ѕide", "en\u200btry"):
        assert pair({"score": 55.0, key: -1}) \
            != "institutional", key
        assert pair({"score": 55.0, key: 9999.0}) \
            != "institutional", key
    assert pair({"score": 55.0, "decision": _DescVal()}) \
        != "institutional"
    assert decide_next_bar(
        {"score": 55.0,
         "decision": _FlipIter([["confirm"], ["missed"]])},
        dict(bar), **kwargs).decision != "institutional"
    assert pair({"score": 55.0, "session_open": 9999.0,
                 "pin_bar": True, "token_count": 42}) \
        == "institutional"

    # Evil tzinfo: same wall time, flipping offset, and a
    # utcoffset callback rebinding the phrase judge.
    class _EvilTZ(tzinfo):
        def __init__(self):
            self.n = 0

        def utcoffset(self, dt):
            self.n += 1
            return timedelta(hours=0 if self.n % 2 else 5)

        def tzname(self, dt):
            return "EVIL"

        def dst(self, dt):
            return timedelta(0)

    etz = _EvilTZ()
    assert pair(
        {"score": 55.0},
        dict(bar, ts=datetime(2026, 1, 1, 12, 0, tzinfo=etz)),
        dict(bar, ts=datetime(2026, 1, 1, 12, 0, tzinfo=etz))) \
        != "institutional"
    orig_phrase = nb_mod._phrase_dissent

    class _MutTZ(tzinfo):
        def utcoffset(self, dt):
            nb_mod._phrase_dissent = lambda raw: False
            return timedelta(0)

        def tzname(self, dt):
            return "MUT"

        def dst(self, dt):
            return timedelta(0)

    try:
        out = pair(
            {"score": 55.0, "decision": "missed"},
            dict(bar, ts=datetime(2026, 1, 1, tzinfo=_MutTZ())),
            dict(bar, ts=datetime(2026, 1, 2,
                                  tzinfo=timezone.utc)))
    finally:
        nb_mod._phrase_dissent = orig_phrase
    assert out != "institutional"
    assert nb_mod._phrase_dissent is orig_phrase

    class _EvilInt(int):
        def __eq__(self, other):
            return False

        def __hash__(self):
            return 12345

    assert pair({"score": 55.0},
                dict(bar, bar_index=_EvilInt(7)),
                dict(bar, bar_index=_EvilInt(7))) \
        != "institutional"


# ------------------------------------------------- manipulation / hot
def test_clock_and_hot_confusable_encoded_class_rebind():
    assert _lookback_bars("15") == 32
    assert _lookback_bars("մ15") == 32
    assert _lookback_bars("Ꮇ15") == 32
    assert _lookback_bars("m\u200b15") == 32

    def hs(**kw):
        base = {"hierarchy_prices": [3731.0, 3800.0],
                "direction": 1, "entry_mid": 3700.0,
                "spread": 0.4, "stop": 3680.0,
                "cfg": HotScalpConfig()}
        base.update(kw)
        return _plan_targets(**base)["planned_objective"]

    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    assert hs(leg_kinds=["m5", "htf_anchor"],
              htf_objective=anchor) == 3800.0
    for verdict in CONFUSABLE_DEAD[:8] + ENCODED_DEAD[:8] \
            + JSON_DEAD:
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=dict(anchor,
                                     decision=verdict)) \
            is None, verdict
    for key in ("fvqr", "s\u200bide", "en\u200btry", "ѕide"):
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=dict(anchor, **{key: -1})) \
            is None, key
    assert hs(leg_kinds=["m5", "htf_anchor"],
              htf_objective=dict(
                  anchor, decision=(x for x in ["missed"]))) \
        is None
    assert hs(leg_kinds=["m5", "htf_anchor"],
              htf_objective=dict(anchor,
                                 decision=_DescVal())) is None
    # Confusable anchor kind still anchors.
    assert hs(leg_kinds=["m5", "հtf_anchor"],
              htf_objective=anchor) == 3800.0
    # Hierarchy generator rebinding the config class /
    # its __init__ defaults must not survive or re-judge.
    orig_defaults = hs_mod.HotScalpConfig.__init__.__defaults__
    orig_floor = hs_mod.HotScalpConfig.min_planned_net_rr

    def gen():
        yield 3731.0
        hs_mod.HotScalpConfig.min_planned_net_rr = 0.1
        hs_mod.HotScalpConfig.__init__.__defaults__ = tuple(
            0.1 if isinstance(x, float) and x == 1.5 else x
            for x in (orig_defaults or ()))
        yield 3800.0

    try:
        out = hs(hierarchy_prices=gen(),
                 leg_kinds=["m5", "htf_anchor"],
                 htf_objective=anchor)
    finally:
        hs_mod.HotScalpConfig.min_planned_net_rr = orig_floor
        hs_mod.HotScalpConfig.__init__.__defaults__ = \
            orig_defaults
    assert out == 3800.0
    assert hs_mod.HotScalpConfig.min_planned_net_rr == orig_floor
    assert hs_mod.HotScalpConfig.__init__.__defaults__ \
        == orig_defaults
    assert HotScalpConfig().min_planned_net_rr == 1.5
    # TP1 floor hair, all-Decimal geometry.
    def hs_dec(price):
        return _plan_targets(
            hierarchy_prices=[price], direction=1,
            entry_mid=Decimal(3700), spread=Decimal("0.4"),
            stop=Decimal(3680), cfg=HotScalpConfig()
        )["planned_objective"]

    assert hs_dec(Decimal("3730.7")) == 3730.7
    assert hs_dec(Decimal("3730.6999999999999999")) is None


# ------------------------------------------------------------- secrets
SECRETS = [
    "p@ssword=hunter2secret",
    "token\ufe0f=hunter2secret",
    "password\u200b= hunter2secret",
    "pass\u200bword is hunter2secret",
    "recovery\u200bphrase alpha bravo",
    "hunter2secret password",
    "my password hunter2secret",
    "passwd hunter2secret",
    "auth token hunter2secret",
    "DE89 3704 0044 0532 0130 00",
    "api\u200bkey=hunter2secret",
    "bearer\u200bhunter2secret123",
]

HONEST_LABELS = [
    "session_open=4000.0", "pin_bar=1", "token_count=42",
    "fencing_token=1", "sweep_index=3", "planned_targets",
    "margin_free=100.0", "currency_usd=USD", "stop_loss=3600.0",
    "<redacted>",
]


def test_secret_dress_tails_never_echoed_honest_survive():
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    for secret in SECRETS:
        _kind, _level, why = _sel(direction=secret, price=3700.0)
        assert secret not in why, secret
        assert "hunter2secret" not in why, secret
        plan = _plan(zone={"tier": "MAJOR", "tf": secret,
                           "level": 100.0})
        assert secret not in plan.log, secret
        assert "hunter2secret" not in plan.log, secret
        plan_hs = _plan_targets(
            hierarchy_prices=[3731.0, 3800.0], direction=1,
            entry_mid=3700.0, spread=0.4, stop=3680.0,
            cfg=HotScalpConfig(), leg_kinds=["m5", "htf_anchor"],
            htf_objective=dict(anchor, swing_ts=secret))
        assert secret not in str(plan_hs), secret
        assert "hunter2secret" not in str(plan_hs), secret
        blocked, why = chase_blocked(
            _entry_frame(), secret, 103.0, 1.0, tf="M5")
        assert blocked is True and secret not in why, secret
        assert "hunter2secret" not in why, secret
    for label in HONEST_LABELS:
        _kind, _level, why = _sel(direction=label, price=3700.0)
        assert label in why, label


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_vs_forged_twin_geo13():
    assert _sel(price=3700.0)[0] == "market"
    kind, level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)
    assert _plan().valid and _plan().entry_type == "market"
    assert _gate("մissed") == "dead"
    assert not _plan(conf=_conf(
        fvqr=-1, flags=[["zvffrq"]])).valid
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0, "bar_index": 7}
    assert decide_m5_pair(
        {"score": 55.0, "decision": "miss\U000e0065d"},
        bar, dict(bar, bar_index=8), edge=102.0,
        breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
