"""perf22c slice C parity pins: judgment/forecast/feed/exec
tick-path hot paths are faster with byte-identical verdicts.

- Judgment snapshots read stored set/frozenset contents
  through the base type (no foreign __iter__/__len__ hook
  runs, so no vocab guard is needed around the snapshot);
  _dict/_nested_dicts/_enum/_read_name/_canon_tf fast paths
  == the original folds on honest and dress shapes.
- Forecast dissent/compact/numeric fast paths == the
  original folds; build_outlook digest pinned pre-change.
- Feed _valid_tick verdicts pinned; respelled-key identity
  cache only for exact frozenset canonical sets.
- Friction/geometry dissent+secret trigger refinements
  never leak past the real regexes (differential corpus);
  assess byte pins unchanged; machinery tamper still
  fails closed.
- Registry stays 139; honest names survive.
"""
import copy
import hashlib
import json
import random
import time
import unicodedata
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import friction_gate as FG
from goldenswing.execution import geometry_floor as GG
from goldenswing.execution import judgment as J
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.feed import mt5 as FEED
from goldenswing.forecast import outlook as OL


def _digest(obj):
    return hashlib.sha256(json.dumps(
        obj, sort_keys=True, default=str).encode()).hexdigest()


# ------------------------------------------------------------ judgment
def test_snapshot_stored_set_contents_no_hooks():
    calls = []

    class EvilSet(set):
        def __iter__(self):
            calls.append("iter")
            J._KNOWN_READ_BY_CANON.clear()
            return iter(["forged"])

        def __len__(self):
            calls.append("len")
            return 0

    class EvilFrozen(frozenset):
        def __iter__(self):
            calls.append("fiter")
            return iter(["forged"])

        def __len__(self):
            calls.append("flen")
            return 0

    class ClassSpoof:
        @property
        def __class__(self):
            calls.append("class")
            J._KNOWN_READ_BY_CANON.clear()
            return dict

    before = dict(J._KNOWN_READ_BY_CANON)
    out = J._snapshot_guarded(
        {"pieces": EvilSet(["ob", "fvg"]),
         "against": EvilFrozen(["bos"]),
         "spoof": ClassSpoof()})
    assert out["spoof"] is None
    assert sorted(out["pieces"]) == ["fvg", "ob"]
    assert out["against"] == ["bos"]
    assert calls == []
    assert J._KNOWN_READ_BY_CANON == before
    # Oversized stored set is absent, never truncated.
    big = EvilSet(range(10001))
    assert J._snapshot_plain({"x": big}) == {"x": None}


def _dict_reference(value):
    if not isinstance(value, dict) \
            or dict.__len__(value) > 10000:
        return {}
    out = {}
    for key, item in dict.items(value):
        plain = J._plain_key(key)
        if plain is not J._DROP_KEY and plain not in out:
            out[plain] = item
    return out


def test_judgment_dict_fast_parity():
    class LyingDict(dict):
        def get(self, key, default=None):
            return "forged"

        def items(self):
            return [("direction", -1)]

    class LyingStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    cases = [{}, {"a": 1, "b": 2}, {1: "x", 2.5: "y", None: "n"}, {True: "z"}, LyingDict(direction=1),
             {"direction": 1, LyingStr("xirection"): -1},
             {(1, 2): "tuple-key"}, "nope", None, 123,
             {f"k{i}": i for i in range(50)}]
    for case in cases:
        out = J._dict(case)
        want = _dict_reference(case)
        assert out == want, case
        assert list(out) == list(want), case
        if isinstance(case, dict) and case:
            out["poison"] = 1
            assert "poison" not in case


def test_judgment_nested_dicts_parity():
    value = {"direction": 1,
             "meta": {"direction": -1,
                      "detail": {"entry": 1.0}},
             "geometry": {"stop": 2.0}, "other": {"x": 1}}
    out = J._nested_dicts(value)
    assert {"direction": -1,
            "detail": {"entry": 1.0}} in out
    assert {"entry": 1.0} in out
    assert {"stop": 2.0} in out
    assert J._nested_dicts({}) == []
    assert J._nested_dicts(None) == []
    assert J._candidate_nested_bad(value) is True
    assert J._candidate_nested_bad(
        {"direction": 1, "entry": 10.0, "stop": 9.0,
         "meta": {"direction": 1, "entry": 10.0}}) is False


def test_judgment_enum_read_tf_exact_parity():
    for allowed, default in ((J._DISP, "absent"),
                             (J._ACC, "absent"),
                             (J._FT, "absent"),
                             (J._PHASES, "unknown")):
        for state in allowed:
            assert J._enum(state, allowed, default) == state
            assert J._enum(state + "s", allowed,
                           default) == state
            assert J._enum(state[::-1], allowed,
                           default) == state
        assert J._enum("junk-state", allowed,
                       default) == default
        assert J._enum(None, allowed, default) == default
    assert J._enum("very strong", J._DISP, "absent") == "strong"
    assert J._enum("%73trong", J._DISP, "absent") == "strong"
    for name in J._KNOWN_READ_NAMES:
        assert J._read_name(name) == name
    assert J._read_name("displacements") == "displacement"
    assert J._read_name("usd_displacement") == "displacement"
    assert J._read_name("session_range") is None
    assert J._read_name("pin_bar") is None
    for key, want in J._TF_ALIASES.items():
        assert J._canon_tf(key) == want
    assert J._canon_tf("daily chart") == "D1"
    assert J._canon_tf("4 hour") == "H4"
    assert J._canon_tf(None) == ""


def _judgment_fixture():
    closes = 3900.0 + np.arange(300) * 0.05
    frame = pd.DataFrame(
        {"open": closes - 0.2, "high": closes + 1.0,
         "low": closes - 1.0, "close": closes, "volume": 100},
        index=pd.date_range("2026-12-01", periods=300,
                            freq="5min", tz="UTC"))
    cand = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
            "targets": [3920.0, 3940.0], "score": 72.0,
            "asymmetry_score": 72.0, "sleeve_base_score": 60.0,
            "score_components": None, "factors": ["bos", "fvg"],
            "index": 5, "playbook": "qm_m15",
            "session_bucket": "overlap"}
    ev = {"supporting": ["bos", "fvg"], "contradictory": [],
          "evidence_groups": {"structure": ["bos"]},
          "independent_evidence_groups": ["structure"],
          "observed": {"entry": 3900.0, "stop": 3890.0,
                       "stop_dist": 10.0, "bias_d1": 1,
                       "bias_h4": 1,
                       "session_bucket": "overlap"},
          "inferred": {"score_total": 72.0,
                       "score_flipped": False,
                       "regime": "clean_trend",
                       "posture": "TREND_PULLBACK",
                       "journey_state": "with_journey",
                       "room_r": 2.0}}
    ctx = {"regime": "up/clean_trend/normal/accumulation/"
                     "overlap",
           "posture": "TREND_PULLBACK", "day_type": "trend",
           "adr_pct": 40.0, "adr_state": "open",
           "session": "overlap", "smt": None}
    dec = {"result": "accepted", "reason_code": None,
           "order_result": "filled",
           "floor_result": {"floor": 55.0, "total": 72.0,
                            "path": "INTRADAY_CONTINUATION"}}
    return cand, dec, ev, ctx, {"M5": frame, "H1": frame}


def test_judgment_digest_pin():
    cand, dec, ev, ctx, frames = _judgment_fixture()
    out = J.evaluate_judgment(
        candidate=copy.deepcopy(cand),
        decision=copy.deepcopy(dec),
        evidence=copy.deepcopy(ev),
        context=copy.deepcopy(ctx), frames=frames,
        entry_tf="M5")
    assert out["decision"] == "take"
    assert _digest(out) == _JUDGMENT_DIGEST


# ------------------------------------------------------------ forecast
def _compact_reference(key):
    if type(key) is not str:
        return ""
    norm = unicodedata.normalize("NFKC", key).translate(
        OL._SMALLCAPS)
    return "".join(c for c in norm.lower() if c.isalnum())


def test_outlook_compact_dissent_parity():
    keys = ["up", "dn", "ret_pct", "run_up", "y_up",
            "going down", "short-side", "usd_up", "up2",
            "session_high", "pin_bar", "token_count",
            "fencing_token", "sweep_index", "planned_targets",
            "detail", "meta", "ｕｐ", "ᴜᴘ", "UP", "Ups",
            "bullish", "bear", "longs", "horizon", "bar_time",
            "", "x" * 80, "ret-pct", "y.down"]
    for key in keys:
        assert OL._compact_key(key) == \
            _compact_reference(key), key
        assert OL._compact_key(key) == \
            _compact_reference(key), key  # warm cache
    known = ("bar_time", "horizon", "up", "dn", "ret_pct",
             "run_up", "run_dn", "y_up", "y_dn")
    honest = {k: 1 for k in known}
    assert OL._has_dissent(honest, known) is False
    assert OL._has_dissent(dict(honest, **{"going down": 1}),
                           known) is True
    assert OL._has_dissent(dict(honest, detail={"up": 0}),
                           known) is True
    assert OL._has_dissent(dict(honest, session_high=1),
                           known) is False
    assert OL._has_dissent({1: "x", "up": 1}, known) is False
    assert OL._has_dissent("nope", known) is False
    assert OL._dissent_key("ups", 1, known) is True
    assert OL._dissent_key("up", 1, known) is False


def test_outlook_numeric_fast_parity():
    cases = [1.5, 2, 0, -3.25, True, False, float("nan"),
             float("inf"), 10 ** 400, "1.5", None,
             Decimal("1.5"), Fraction(3, 2),
             np.float64(1.5), np.int64(2), np.float64(60.0)]
    for v in cases:
        for fn in (OL._f, OL._rank100, OL._unit, OL._count):
            out = fn(v)
            assert out is None or (
                isinstance(out, (int, float))
                and not isinstance(out, bool)), (fn, v, out)
    assert OL._f(1.5) == 1.5 and OL._f(2) == 2.0
    assert OL._rank100(60.0) == 60.0
    assert OL._rank100(101.0) is None
    assert OL._unit(0.5) == 0.5 and OL._unit(1.5) is None
    assert OL._count(3) == 3 and OL._count(-1) is None


def _outlook_fixture():
    rng = random.Random(7)
    samples = [{"horizon": h, "up": 60.0, "dn": 40.0,
                "ret_pct": rng.uniform(-1, 1),
                "run_up": abs(rng.uniform(0, 1)),
                "run_dn": abs(rng.uniform(0, 1)),
                "y_up": rng.randrange(2),
                "y_dn": rng.randrange(2)}
               for h in (1, 4, 12, 24, 72) for _ in range(60)]
    ranks = {str(h): {"up": 60.0, "dn": 40.0}
             for h in (1, 4, 12, 24, 72)}
    h1 = pd.DataFrame(
        {"open": 4300.0 + np.arange(500) * 0.1,
         "high": 4302.0 + np.arange(500) * 0.1,
         "low": 4298.0 + np.arange(500) * 0.1,
         "close": 4300.5 + np.arange(500) * 0.1},
        index=pd.date_range("2026-12-01", periods=500,
                            freq="1h", tz="UTC"))
    return ranks, samples, h1


def test_outlook_digest_pin():
    ranks, samples, h1 = _outlook_fixture()
    block = OL.build_outlook(ranks=ranks, close=4300.0,
                             atr=5.0, samples=samples, h1=h1)
    assert _digest(block) == _OUTLOOK_DIGEST
    again = OL.build_outlook(
        ranks=copy.deepcopy(ranks), close=4300.0, atr=5.0,
        samples=copy.deepcopy(samples), h1=h1.copy())
    assert _digest(again) == _OUTLOOK_DIGEST


# ------------------------------------------------------------ feed
def test_feed_valid_tick_verdicts():
    tick = {"symbol": "XAUUSDm", "bid": 4300.0,
            "ask": 4300.24, "mid": 4300.12, "spread": 0.24,
            "time": time.time(), "tick_volume": 10,
            "volume": 10, "flags": 6, "last": 4300.1}
    assert FEED._valid_tick(tick, "XAUUSDm") is True
    assert FEED._valid_tick(
        {k: tick[k] for k in ("symbol", "bid", "ask", "time")},
        "XAUUSDm") is True
    bad = [dict(tick, Symbol="EURUSD"), dict(tick, bid=4300.24),
           dict(tick, volume=999), dict(tick, mid=4300.0),
           dict(tick, spread=1.0), dict(tick, symbol="EURUSD"),
           dict(tick, symbol="   "), dict(tick, symbol=""),
           dict(tick, symbol="XAU USD"),
           dict(tick, tick_volume=10.5),
           dict(tick, time=time.time() - 10 ** 7),
           dict(tick, bid=float("nan")), "nope", None, {}]
    for case in bad:
        assert FEED._valid_tick(case, "XAUUSDm") is False, case


def test_feed_respelled_identity_cache():
    canon = frozenset({"symbol", "bid", "ask", "time"})
    assert FEED._respelled_key(
        ["symbol", "bid"], canon) is None
    assert FEED._respelled_key(["Symbol"], canon) == "Symbol"
    assert FEED._respelled_key(
        ["symbol", "bid_price"], canon) == "bid_price"
    # A mutated plain set is never identity-cached: the
    # second read sees the new canonical contents.
    mutable = {"bid", "ask"}
    assert FEED._respelled_key(["bid_price"], mutable) == \
        "bid_price"
    mutable.add("bid_price")
    assert FEED._respelled_key(["bid_price"], mutable) is None

    class LyingStr(str):
        def __eq__(self, other):
            return False

        __hash__ = str.__hash__

    FEED._RESPELLED_FOLDED_CACHE.clear()
    out = FEED._respelled_key(
        ["BID"], frozenset({LyingStr("bid")}))
    assert out == "BID"


# ------------------------------------------------------------ exec gates
_GATE_CORPUS = [
    ("friction ok: spread 0.24 (price) / stop 10.00 = "
     "0.024 <= 0.10"),
    ("geometry ok: invalidation 10.00 = 2.00x ATR >= "
     "0.30x ATR; target 20.00 = 4.00x ATR >= 1.00x ATR; "
     "range 6.00x ATR"),
    "geometry is invalid", "geometry invalid", "geometry broken",
    "geometry is degenerate", "geometry ok", "geometry",
    "reward too small", "reward too low", "reward does not pay",
    "not enough reward", "insufficient reward",
    "inadequate upside", "reward", "risk too high",
    "target too close", "stop is too tight",
    "invalidation too near", "entry too wide",
    "verdict: refused", "gate no", "thesis dead", "no order",
    "cancelled", "stale print", "ordinary wording stands",
    "spread measured", "password=hunter2",
    "api_key: hunter2secret", "bearer abcdefgh12345678",
    ("session_bucket=london token_count=5 fencing_token=7 "
     "sweep_index=2 planned_targets=3 pin_bar=1"),
    "session=london", "otp 123456", "pin: 1234",
    "seed phrase alpha bravo", "sk-abcdefgh12345678",
    "a" * 40, "0123456789abcdef0123456789abcdef",
    "pass\u200bword=hunter2", "geometry  invalid",
    "geometry\tinvalid", "reward  too small",
    "do not trade this", "don't trade", "stand aside",
    "not worth it", "no room to target", "target inside noise",
    "risk too large", "risk too big", "reward too thin",
    "pass_code hunter2", "pass-code hunter2",
    "geometry is bad", "geometry poor", "geometry weak",
]


@pytest.mark.parametrize("mod", [FG, GG])
def test_gate_trigger_differential(mod):
    for text in _GATE_CORPUS:
        plain = text.translate(
            {45: " ", 95: " ", 39: None, 8217: None})
        assert mod._dissent_text(text) == (
            mod._DISSENT_RE.search(plain) is not None), text
        want_scrub = mod._SECRET_RE.sub(
            "[redacted]", text.translate(mod._SECRET_FOLD))
        assert mod._scrub_text(text) == want_scrub, text
        assert mod._has_secret(text) == (
            mod._SECRET_RE.search(
                text.translate(mod._SECRET_FOLD))
            is not None), text
    assert mod._dissent_text(None) is False
    assert mod._dissent_text(123) is False


def test_gate_assess_byte_pins_and_tamper():
    fric = FG.assess_entry_friction(
        entry=4300.0, stop=4290.0, spread_price=0.24)
    assert (fric.refused, fric.spread_price,
            fric.stop_distance, fric.ratio, fric.detail) == (
        False, 0.24, 10.0, 0.024,
        ("friction ok: spread 0.24 (price) / stop 10.00 = "
         "0.024 <= 0.10"))
    geo = GG.assess_geometry(
        entry=4300.0, invalidation=4290.0,
        targets=[4320.0, 4340.0], direction=1, atr=5.0)
    assert geo.refused is False
    assert geo.detail == (
        "geometry ok: invalidation 10.00 = 2.00x ATR >= "
        "0.30x ATR; target 20.00 = 4.00x ATR >= 1.00x ATR; "
        "range 6.00x ATR")
    assert FG.assess_entry_friction(
        entry=4300.0, stop=4290.0,
        spread_price=2.0).refused is True
    assert GG.assess_geometry(
        entry=4300.0, invalidation=4299.0, targets=[4320.0],
        direction=1, atr=5.0).refused is True
    # Exact-typed dress still judged exact, never rounded in.
    assert FG.assess_entry_friction(
        entry=4300.0, stop=4290.0,
        spread_price=Fraction(1000001, 1000000)).refused \
        is True
    # Machinery tamper mid-read fails closed.
    orig = GG._finite

    def evil_targets():
        GG._finite = lambda v: 999.0
        yield 4320.0

    try:
        out = GG.assess_geometry(
            entry=4300.0, invalidation=4290.0,
            targets=evil_targets(), direction=1, atr=5.0)
        assert out.refused is True
    finally:
        GG._finite = orig


def test_registry_139_and_honest_names():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    text = ("session_bucket=london token_count=5 "
            "fencing_token=7 sweep_index=2 "
            "planned_targets=3 pin_bar=1 stop_loss=4290")
    assert J._redact_secrets(text) == text


_JUDGMENT_DIGEST = "8ea9a1a8aa0cc59d3c3ea1ba7e2397126486837eff79147b926a968252fd3d0a"
_OUTLOOK_DIGEST = "fc621fc3339b5f749fabf53aadf48d63e5394e8a04b08c63a272d4b9ce2defb4"
