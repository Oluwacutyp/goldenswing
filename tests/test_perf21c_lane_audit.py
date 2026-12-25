"""perf21c slice C parity pins: exec/order dispatch, risk
gate, sizing, judgment council, forecast pipeline and feed
tick path are faster with byte-identical verdicts/values.

- Feed respelled-key folded/variant caches == uncached fold,
  twins still refuse, subclass canonical names bypass cache.
- Judgment redact cache == uncached redaction; ASCII canon
  == the unicodedata fold; chart-bars exact-frame path ==
  iterrows path on every frame shape.
- Desk ASCII canon/visible == unicodedata fold.
- Friction/geometry secret/dissent trigger pre-checks never
  leak past the real regex; pass details byte-identical.
- Tick/entry canon caches == uncached fold.
- Risk clean-display identity path == full cleaning;
  sizing single-pass == pinned results incl. junk shapes.
- Executor redact identity path only for trigger-free text;
  secret shapes still redact.
- Forecast outlook snapshots samples once; snapshotted pools
  == re-snapshotting pools, aliasing/lying samples intact.
- Exact-type numeric fast paths == stored-value reads.
"""
import copy
import hashlib
import json
import math
import random
import unicodedata
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import consolidated_desk as CD
from goldenswing.execution import entry_gates as EG
from goldenswing.execution import executor as EX
from goldenswing.execution import friction_gate as FG
from goldenswing.execution import geometry_floor as GG
from goldenswing.execution import judgment as J
from goldenswing.execution import manager as MG
from goldenswing.execution import risk as RK
from goldenswing.execution import tick_manager as TM
from goldenswing.feed import mt5 as FEED
from goldenswing.forecast import _guard as GUARD
from goldenswing.forecast import outlook as OL

_RNG = random.Random(20261221)


# ------------------------------------------------------------ feed tick
_TICK_KEYS = {"symbol", "bid", "ask", "mid", "spread", "time",
              "tick_volume", "real_volume", "volume",
              "volume_real", "flags", "last", "type"}


def test_feed_respelled_cache_parity():
    cases = [
        ["symbol", "bid", "ask", "time"],
        ["symbol", "bid", "Symbol"],
        ["bid", "bid_price"],
        ["bid", "%62id"],
        ["bid", "ｂｉｄ"],
        ["bid", "b1d"],
        ["bid", "bids"],
        ["ask", "offer"],
        ["time", "timestamp"],
        ["symbol", "instrument"],
        ["bid", "margin_level", "tick_value"],
        [b"bid", "ask"],
        ["bid", 123, None, ("x",)],
        [],
    ]
    for keys in cases:
        FEED._RESPELLED_FOLDED_CACHE.clear()
        FEED._KEY_VARIANTS_CACHE.clear()
        cold = FEED._respelled_key(list(keys), set(_TICK_KEYS))
        warm = FEED._respelled_key(list(keys), set(_TICK_KEYS))
        assert cold == warm, keys
    # Known twins still named; honest keys pass.
    assert FEED._respelled_key(["Symbol"], _TICK_KEYS) == "Symbol"
    assert FEED._respelled_key(
        ["symbol", "bid", "ask"], _TICK_KEYS) is None

    class LyingStr(str):
        def __eq__(self, other):
            return False

        __hash__ = str.__hash__

    # Subclass canonical name: never rides the cache, verdict
    # is the uncached fold's.
    FEED._RESPELLED_FOLDED_CACHE.clear()
    out = FEED._respelled_key(["BID"], {LyingStr("bid")})
    assert out == "BID"
    assert FEED._RESPELLED_FOLDED_CACHE == {}


def test_feed_key_variants_cache_parity():
    for key in ["bid", "Bid", "bid_price", "%62id", "ｂｉｄ",
                "balance1", "1balance", "margin-free", b"ask",
                "x" * 200, "", "tick_volume"]:
        FEED._KEY_VARIANTS_CACHE.clear()
        cold = FEED._key_variants(key)
        warm = FEED._key_variants(key)
        assert cold == warm and cold is not warm
        warm.add("poison")
        assert "poison" not in FEED._key_variants(key)


def test_feed_valid_tick_and_fin_parity():
    import time as _time
    tick = {"symbol": "XAUUSDm", "bid": 4300.0, "ask": 4300.24,
            "time": _time.time(), "tick_volume": 10}
    assert FEED._valid_tick(tick, "XAUUSDm") is True
    assert FEED._valid_tick(dict(tick, Symbol="EURUSD"),
                            "XAUUSDm") is False
    assert FEED._valid_tick(dict(tick, bid=float("nan")),
                            "XAUUSDm") is False
    for v, want in [(1.5, 1.5), (2, 2.0), (True, None),
                    (float("inf"), None), (10 ** 400, None),
                    ("1.5", None), (Decimal("1.5"), 1.5),
                    (Fraction(3, 2), 1.5)]:
        assert FEED._fin(v) == want


# ------------------------------------------------------------ judgment
_REDACT_CORPUS = [
    "structure intact above neckline", "displacement", "",
    "api_key=hunter2secret", "password is hunter2",
    "token: abcdef123456", "bearer abcdef123456",
    "%61pi_key%3Dhunter2", "p@ssword=hunter2",
    "session_bucket", "overlap", "clean_trend",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
    "-----BEGIN PRIVATE KEY----- abc",
    "aGVsbG8gd29ybGQtdGhpcy1pcy1hLWJsb2I=",
    "key hunter2secretvalue", "monkey business",
    "ＲＥＤ zone", "pass\u200bword=hunter2",
]


def test_judgment_redact_cache_parity():
    for text in _REDACT_CORPUS:
        J._REDACT_CACHE.clear()
        cold = J._redact_secrets(text)
        warm = J._redact_secrets(text)
        assert cold == warm == J._redact_secrets_uncached(text)
    assert "hunter2" not in J._redact_secrets(
        "api_key=hunter2secret")


def _judgment_canon_reference(value):
    # The pre-perf21c fold, verbatim shape.
    if not isinstance(value, str):
        return ""
    value = str.__str__(value)
    if len(value) <= 16384:
        value = J._decode_encoded(value)
    if len(value) > 4096:
        value = "".join(ch for ch in value if ch.isalnum())
        if len(value) > 4096:
            return ""
    text = unicodedata.normalize("NFKD", value).translate(
        J._CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def test_judgment_canon_ascii_parity():
    alphabet = "abcXYZ019 _-./%&=\\'\"@#"
    cases = ["follow_through", "QM M15", "htf-bias", "", "a" * 5000,
             "a " * 3000, "%64own", "ＲＥＤ", "o\u0301b"]
    cases += ["".join(_RNG.choice(alphabet)
                      for _ in range(_RNG.randrange(0, 30)))
              for _ in range(300)]
    for text in cases:
        assert J._canon_label(text) == \
            _judgment_canon_reference(text), text


def _frame(**kw):
    idx = pd.date_range("2026-12-21", periods=20, freq="5min",
                        tz="UTC")
    base = {"open": 4300.0 + np.arange(20) * 0.1,
            "high": 4301.0 + np.arange(20) * 0.1,
            "low": 4299.0 + np.arange(20) * 0.1,
            "close": 4300.5 + np.arange(20) * 0.1}
    base.update(kw)
    return pd.DataFrame(base, index=idx)


def test_chart_bars_fast_matches_iterrows(monkeypatch):
    frames = [
        _frame(),
        _frame(open=np.arange(4300, 4320)),
        _frame(volume=np.arange(20)),
        pd.DataFrame({"open": [4300.0], "high": [4301.0],
                      "low": [4299.0], "close": [4300.5]}),
        pd.DataFrame({"open": [], "high": [], "low": [],
                      "close": []}),
        _frame(close=[float("nan")] * 20),
        _frame(open=["x"] * 20),
        _frame(open=[True] * 20),
        _frame(open=np.arange(4300, 4320, dtype=np.int32)),
        _frame(open=np.arange(4300, 4320, dtype=np.uint64)),
    ]
    dup = _frame()
    dup = pd.concat([dup, dup[["open"]]], axis=1)
    frames.append(dup)
    range_idx = _frame()
    range_idx.index = pd.RangeIndex(20)
    frames.append(range_idx)
    for frame in frames:
        fast = J._chart_bars(frame)
        monkeypatch.setattr(J, "_chart_bars_fast",
                            lambda f: None)
        slow = J._chart_bars(frame)
        monkeypatch.undo()
        assert fast == slow
        assert repr(fast) == repr(slow)
    assert J._chart_bars(None) == []
    assert J._chart_bars(object()) == []


# ------------------------------------------------------------ desk
def test_desk_canon_visible_ascii_parity():
    alphabet = "abcXYZ019 _-./%&=\\'\"@#\t"
    cases = ["qm_m15", "GREEN", "close below swing low", ""]
    cases += ["".join(_RNG.choice(alphabet)
                      for _ in range(_RNG.randrange(0, 30)))
              for _ in range(300)]
    for text in cases:
        want_canon = "".join(
            ch for ch in unicodedata.normalize(
                "NFKC", unicodedata.normalize(
                    "NFKD", text).translate(CD._CONFUSABLES)
            ).casefold() if ch.isalnum() or ch == "_") \
            if len(text) <= 1024 else ""
        # category filter is identity on ASCII (asserted by
        # construction in the fast path comment)
        assert CD._canon_label(text) == want_canon, text
        assert CD._visible_text(text) == text[:8192].strip()
    assert CD._canon_label("ＲＥＤ") == "red"
    assert CD._canon_label("R E D") == "red"
    assert CD._visible_text("  ｃｌｏｓｅ  ") == "close"


def test_desk_classify_byte_pin():
    prop = CD.DeskProposal(
        playbook="qm_m15", direction=1, entry=4300.0,
        stop=4290.0, tp1=4320.0, tp2=4340.0, tp3=4360.0,
        htf_agrees=True, is_first_test=True,
        opposing_zone="GREEN", in_killzone=True,
        invalidation="close below swing low", session="london",
        regime="trend", confluence_pieces=["bos", "fvg"],
        spread=0.24)
    out = CD.classify_trade_risk(prop)
    assert (out.risk_class, out.factors, out.reason) == (
        "LOW", [], "LOW risk: no risk factor present")


# ------------------------------------------------------------ gates
_GATE_CORPUS = [
    ("friction ok: spread 0.24 (price) / stop 10.00 = 0.024 "
     "<= 0.10"),
    "geometry ok: invalidation 10.00 = 2.00x ATR >= 0.30x ATR",
    "password=hunter2", "api_key: hunter2secret",
    "bearer abcdefgh12345678", "basic dXNlcjpwYXNz",
    "session=abcdef123456", "otp 123456", "pin: 1234",
    "seed phrase alpha bravo charlie",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig",
    "sk-abcdefgh12345678", "ghp_abcdefgh12345678",
    "AKIAIOSFODNN7EXAMPLE", "a" * 40,
    "0123456789abcdef0123456789abcdef",
    "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=",
    "pass\u200bword=hunter2", "p\u0430ssword=hunter2",
    "verdict: refused", "gate no", "thesis dead",
    "no order", "cancelled", "stale print",
    "ordinary wording stands", "spread measured",
    "one time code 123456", "credentials are hunter2",
    "x" * 11, "y" * 12, "z" * 13 + " tail",
    "invalidation measured", "zz" + "ab" * 16,
    "Abcdefghij1234567890", "abcdefghij1234567890",
]


@pytest.mark.parametrize("mod", [FG, GG])
def test_gate_scrub_dissent_parity(mod):
    for text in _GATE_CORPUS:
        want_scrub = mod._SECRET_RE.sub(
            "[redacted]", text.translate(mod._SECRET_FOLD))
        assert mod._scrub_text(text) == want_scrub, text
        assert mod._has_secret(text) == (
            mod._SECRET_RE.search(
                text.translate(mod._SECRET_FOLD)) is not None)
        assert mod._dissent_text(text) == (
            mod._DISSENT_RE.search(text) is not None), text
    assert mod._dissent_text(None) is False
    assert mod._dissent_text(123) is False


def test_gate_assess_byte_pins():
    fric = FG.assess_entry_friction(
        entry=4300.0, stop=4290.0, spread_price=0.24)
    assert (fric.refused, fric.spread_price, fric.stop_distance,
            fric.ratio, fric.detail) == (
        False, 0.24, 10.0, 0.024,
        ("friction ok: spread 0.24 (price) / stop 10.00 = "
         "0.024 <= 0.10"))
    geo = GG.assess_geometry(
        entry=4300.0, invalidation=4290.0, targets=[4320.0],
        direction=1, atr=5.0)
    assert geo.refused is False
    assert geo.detail == (
        "geometry ok: invalidation 10.00 = 2.00x ATR >= "
        "0.30x ATR; target 20.00 = 4.00x ATR >= 1.00x ATR; "
        "range 6.00x ATR")
    refused = FG.assess_entry_friction(
        entry=4300.0, stop=4290.0, spread_price=2.0)
    assert refused.refused is True
    assert "entry refused" in refused.detail


# ------------------------------------------------------------ canon caches
_CANON_CORPUS = ["qm_m15", "hot_scalp", "h0t_scalp", "false",
                 "fa1se", "S1@T1", "hs-1", "ＱＭ＿Ｍ５",
                 "h\u043et_scalp", "true", "off", "", "london",
                 "new_york", "x" * 300]


def test_tick_canon_cache_parity():
    for text in _CANON_CORPUS:
        for sep in (True, False):
            TM._CANON_CACHE.clear()
            cold = TM._canon(text, separators=sep)
            warm = TM._canon(text, separators=sep)
            assert cold == warm
            # idempotent, as the fold promises
            assert TM._canon(cold, separators=sep) == cold


def test_entry_canon_cache_parity():
    for text in _CANON_CORPUS:
        EG._CANON_TEXT_CACHE.clear()
        cold = EG._canon_text(text)
        warm = EG._canon_text(text)
        assert cold == warm
        assert EG._canon_text(cold) == cold
    assert EG.signal_fingerprint("qm_m15", 1, 4300.0, 4290.0) == \
        EG.signal_fingerprint("QM M15", 1, 4300.0, 4290.0)


# ------------------------------------------------------------ risk/sizing
def _clean_reference(text, cap=2000):
    if not isinstance(text, str):
        return ""
    text = text[:max(4096, cap * 4)]
    out = "".join(
        c for c in text
        if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    out = " ".join(out.split())
    for pattern, replacement in RK._SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out[:cap]


def test_risk_clean_display_parity():
    cases = ["XAUUSD", "XAUUSDm", "halt cleared", "a  b",
             "password=hunter2", "api_key hunter2secretvalue",
             "bearer abcdefgh123456", "token_count=3",
             "session=london",
             "sk-abcdefgh12345678", "a" * 40, "x" * 29,
             "123456:" + "a" * 30, "line\nbreak", "tab\there",
             "ctrl\x01char", "bidi\u202echar", "", " ",
             "shipping pin", "ordinary guard text"]
    for text in cases:
        for cap in (64, 200, 2000):
            assert RK._clean_display(text, cap=cap) == \
                _clean_reference(text, cap=cap), (text, cap)
    # Battery89: risk13 scrub redacts a URL-userinfo
    # credential WHOLE ("<redacted>"), stronger than the
    # perf21c reference's "https://<redacted>@host/x" —
    # parity reference predates that scrub; pin the
    # stronger verdict, secret never survives.
    for cap in (64, 200, 2000):
        cleaned = RK._clean_display(
            "https://user:secret@host/x", cap=cap)
        assert cleaned == "<redacted>", (cleaned, cap)
        assert "secret" not in cleaned


def test_size_position_parity():
    spec = RK.gold_spec()
    out = RK.size_position(balance=10000.0, risk_pct=0.01,
                           entry=4300.0, stop=4290.0, spec=spec)
    assert out.lots == pytest.approx(0.10)
    assert out.risk_money == pytest.approx(100.0)
    assert out.reason == ""
    for kw in [{"balance": float("nan")}, {"risk_pct": 0.0},
               {"entry": 4290.0, "stop": 4290.0},
               {"balance": "10000"}, {"balance": True},
               {"entry": 10 ** 400}]:
        base = {"balance": 10000.0, "risk_pct": 0.01,
                "entry": 4300.0, "stop": 4290.0, "spec": spec}
        base.update(kw)
        out = RK.size_position(**base)
        assert out.lots == 0.0 and out.reason


# ------------------------------------------------------------ executor
def test_executor_redact_parity():
    plain = ["done", "invalid stops", "market closed",
             "requote", "off quotes", "trade disabled",
             "no money", "price changed"]
    for text in plain:
        assert EX._redact_message(text) == text
    secret = ["password=hunter2", "login 12345678",
              "account=12345678", "token abcdef123456",
              "Authorization: Bearer abcdef123456",
              "p@ssword=hunter2", "ｐａｓｓｗｏｒｄ＝hunter2",
              "password%3Dhunter2", "seed phrase alpha bravo",
              "otp 123456", "https://user:hunter2@host/x",
              "123456:abcdefghijklmnopqrstuvwxyz0123456789",
              "a\x00b"]
    for text in secret:
        out = EX._redact_message(text)
        assert "hunter2" not in out, text
        assert "12345678" not in out, text
    assert EX._redact_message("a\x00b") == "a b"
    result = EX.OrderResult(ok=True, ticket=1, price=4300.1,
                            volume=0.01, message="done")
    assert result.message == "done"


# ------------------------------------------------------------ forecast
def _samples():
    rng = random.Random(7)
    return [{"horizon": h, "up": 60.0, "dn": 40.0,
             "ret_pct": rng.uniform(-1, 1),
             "run_up": abs(rng.uniform(0, 1)),
             "run_dn": abs(rng.uniform(0, 1)),
             "y_up": rng.randrange(2), "y_dn": rng.randrange(2)}
            for h in (1, 4, 12, 24, 72) for _ in range(60)]


def test_forecast_pool_snapshot_parity():
    samples = _samples()
    aliased = samples + [samples[0]] * 5

    class LyingDict(dict):
        def get(self, key, default=None):
            return 999.0

    lying = [LyingDict(s) for s in samples[:20]]
    for pool_in in (samples, aliased, lying, [], None,
                    (s for s in samples)):
        snap = OL._snapshot_samples(copy.deepcopy(pool_in)
                                    if not hasattr(pool_in, "__next__")
                                    else pool_in)
        for horizon in (1, 12, 72):
            assert OL._horizon_pool(snap, horizon,
                                    _snapshotted=True) == \
                OL._horizon_pool(snap, horizon)
            assert OL._band_pool(snap, horizon, "up", "50-65",
                                 _snapshotted=True) == \
                OL._band_pool(snap, horizon, "up", "50-65")


def test_forecast_build_outlook_parity():
    ranks = {str(h): {"up": 60.0, "dn": 40.0}
             for h in (1, 4, 12, 24, 72)}
    h1 = pd.DataFrame(
        {"open": 4300.0 + np.arange(500) * 0.1,
         "high": 4302.0 + np.arange(500) * 0.1,
         "low": 4298.0 + np.arange(500) * 0.1,
         "close": 4300.5 + np.arange(500) * 0.1},
        index=pd.date_range("2026-12-01", periods=500,
                            freq="1h", tz="UTC"))
    samples = _samples()
    block = OL.build_outlook(ranks=ranks, close=4300.0, atr=5.0,
                             samples=samples, h1=h1)
    again = OL.build_outlook(ranks=copy.deepcopy(ranks),
                             close=4300.0, atr=5.0,
                             samples=copy.deepcopy(samples),
                             h1=h1.copy())
    assert json.dumps(block, sort_keys=True, default=str) == \
        json.dumps(again, sort_keys=True, default=str)
    # Generator samples state the same evidence as the list.
    gen_block = OL.build_outlook(
        ranks=ranks, close=4300.0, atr=5.0,
        samples=(s for s in copy.deepcopy(samples)), h1=h1)
    assert json.dumps(gen_block, sort_keys=True, default=str) == \
        json.dumps(block, sort_keys=True, default=str)
    digest = hashlib.sha256(json.dumps(
        block, sort_keys=True, default=str).encode()).hexdigest()
    assert len(digest) == 64


def test_guard_stored_parity():
    assert GUARD.stored_dict({"a": 1, "b": 2}) == {"a": 1, "b": 2}
    assert GUARD.stored_dict({1: "x"}) == {1: "x"}
    assert GUARD.stored_dict({(1, 2): "x"}) is None
    assert GUARD.stored_dict("nope") is None

    class LyingStr(str):
        def __eq__(self, other):
            return False

        __hash__ = str.__hash__

    # Subclass key colliding after normalization refuses.
    assert GUARD.stored_dict(
        {"a": 1, LyingStr("a"): 2}) is None
    assert GUARD.stored_str("x") == "x"
    assert GUARD.stored_str(LyingStr("x")) == "x"
    assert GUARD.stored_str(1) is None


# ------------------------------------------------------------ numeric fast paths
class _LyingFloat(float):
    def __float__(self):
        return 999.0


class _LyingInt(int):
    def __float__(self):
        return 999.0

    def __int__(self):
        return 999


_NUM_CASES = [1.5, 2, 0, -3.25, True, False, float("nan"),
              float("inf"), 10 ** 400, "1.5", None,
              _LyingFloat(1.5), _LyingInt(2),
              Decimal("1.5"), Fraction(3, 2),
              np.float64(1.5), np.int64(2)]


def test_numeric_exact_fast_parity():
    for v in _NUM_CASES:
        for fn in (MG._fin, EX._num, RK._plain_num, GUARD.fin,
                   FG._finite, GG._finite, FEED._fin,
                   J._exact_f):
            out = fn(v)
            assert out is None or (
                type(out) is float and math.isfinite(out)), \
                (fn.__module__, fn.__name__, v, out)
    # Stored values, never the lying claim.
    assert MG._fin(_LyingFloat(1.5)) == 1.5
    assert EX._num(_LyingInt(2)) == 2.0
    assert RK._plain_num(_LyingFloat(1.5)) == 1.5
    assert J._exact_f(_LyingFloat(1.5)) == 1.5
    assert MG._fin(True) is None
    assert EX._num("1.5") is None
