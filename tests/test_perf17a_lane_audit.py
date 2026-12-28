"""perf17 slice A parity pins: cold-start import deferral and
reader snapshot scalar fast paths, identical verdicts.

- _snapshot scalar canon ceremony: exact-plain fields take the
  inline path, every non-exact field (lying subclass, bool,
  huge int, inf/NaN, np scalar) falls through to the full
  canonicalization — plain and junk verdicts are the perf16
  verdicts, including -0.0 momentum reading plain 0.0 and an
  inf ratio reading 0 (absent), never clamped to the cap.
- MarketState is built positionally in _snapshot; the field
  order that construction relies on is pinned here so a field
  insertion fails loudly instead of shifting values.
- Pools/zones: nearest-six order, tie stability, duplicate
  dedup, cross-kind zone absence.
- run_mt5 entry import defers supervisor-only inspect/uuid;
  the supervisor fate still imports and refuses junk argv.
"""
import datetime
import math
import sys
from dataclasses import fields
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))

import run_mt5

from goldenswing.reader.reader import MarketReader, ReaderConfig, _latest_active
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SwingPoint,
)

R = MarketReader()


class EvilStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class EvilFloat(float):
    pass


def _snap(**over):
    kw = {
        "t": 100, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
        "close": 3705.0, "atr": 5.0, "trend": "up",
        "swing_highs": [SwingPoint(3710.0, 90, 92, "high")],
        "swing_lows": [SwingPoint(3690.0, 88, 90, "low")],
        "pools": [], "fvgs": [FairValueGap(3710.0, 3700.0, 1, 90)],
        "obs": [OrderBlock(3710.0, 3700.0, 1, 90, 89)],
        "last_event": StructureEvent(95, "BOS", 1, 3700.0),
        "last_sweep": None, "atr_pct": 50.0, "momentum": 0.5,
        "body": -0.25, "bull_disp": 1.5, "bear_disp": 0.5,
        "session": "london", "killzone": True,
        "sess_hi": 3712.0, "sess_lo": 3688.0,
        "high": np.full(120, 3710.0), "low": np.full(120, 3690.0),
        "trend_since": 80, "bull_disp_age": 3,
        "daily_trend": "up", "daily_bias": 1,
        "daily_swing_high": 3720.0, "daily_swing_low": 3680.0,
        "ema_stack": 1,
        "flips": [FlipLevel(3700.0, 95, 1, 90, True)],
        "cfg": ReaderConfig(), "_range": (3715.0, 3685.0)}
    kw.update(over)
    return R._snapshot(**kw)


def test_snapshot_scalar_plain_verdicts():
    s = _snap()
    assert (s.index, s.close, s.atr, s.trend, s.bias) == \
        (100, 3705.0, 5.0, "up", 1)
    assert (s.momentum, s.body_ratio, s.bull_disp_3,
            s.bear_disp_3) == (0.5, -0.25, 1.5, 0.5)
    assert (s.session, s.killzone, s.session_high,
            s.session_low) == ("london", True, 3712.0, 3688.0)
    assert (s.trend_since, s.bull_disp_age) == (80, 3)
    assert (s.daily_trend, s.daily_bias, s.ema_stack) == \
        ("up", 1, 1)
    assert (s.range_high, s.range_low) == (3715.0, 3685.0)
    assert s.atr_percentile == 50.0 and s.vol_regime == "normal"
    assert [x.price for x in s.recent_swing_highs] == [3710.0]
    assert len(s.active_fvgs) == len(s.active_obs) == 1
    assert len(s.active_flips) == 1


def test_snapshot_scalar_junk_verdicts():
    # Lying subclasses canonicalize to their stored value.
    assert _snap(trend=EvilStr("down")).trend == "down"
    assert _snap(session=EvilStr("asia")).session == "asia"
    assert _snap(daily_bias=EvilInt(999)).daily_bias == 0
    assert _snap(ema_stack=EvilInt(999)).ema_stack == 0
    assert _snap(bull_disp_age=EvilInt(999)).bull_disp_age is None
    assert _snap(t=EvilInt(999)).index == 999
    s = _snap(close=EvilFloat(3705.0))
    assert s.close == 3705.0 and type(s.close) is float
    # Bool/huge/non-finite are absent/neutral, never fabricated.
    assert math.isnan(_snap(close=True).close)
    assert math.isnan(_snap(close=10 ** 400).close)
    assert math.isnan(_snap(close=float("inf")).close)
    assert _snap(atr=float("inf")).atr == 0.0
    assert _snap(atr=-1.0).atr == 0.0
    assert _snap(momentum=float("inf")).momentum == 0.0
    assert _snap(momentum=2e6).momentum == 1e6
    assert _snap(bear_disp=float("inf")).bear_disp_3 == 0.0
    neg_zero = _snap(momentum=-0.0).momentum
    assert neg_zero == 0.0 and math.copysign(1, neg_zero) == 1
    assert _snap(atr_pct=float("inf")).atr_percentile == 50.0
    assert _snap(atr_pct=150.0).atr_percentile == 100.0
    assert _snap(killzone=1).killzone is False
    assert _snap(killzone=np.bool_(True)).killzone is True
    assert _snap(trend="sideways").trend == "range"
    assert _snap(trend="range", trend_since=80).trend_since is None
    assert _snap(bull_disp_age=101).bull_disp_age is None
    # Daily trend/bias mismatch is absent, never direction.
    s = _snap(daily_trend="up", daily_bias=-1)
    assert (s.daily_trend, s.daily_bias) == ("range", 0)


def test_snapshot_ts_and_range_junk():
    # NaT is a datetime subclass: it canonicalizes to the
    # plain stored clock (datetime.min), the perf16 verdict.
    assert _snap(ts=pd.NaT).timestamp == datetime.datetime.min
    assert _snap(ts=None).timestamp is None
    assert _snap(ts="2026-01-01").timestamp is None
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    assert _snap(ts=ts).timestamp == ts
    plain_dt = _snap(ts=datetime.datetime(2026, 1, 1)).timestamp
    assert type(plain_dt) is datetime.datetime
    # "unset" (plain or lying) and junk pairs take the window
    # fallback over high/low; a sound pair is used as-is.
    for rng in ("unset", EvilStr("unset"), None, "junk",
                (3600.0, 3700.0)):
        s = _snap(_range=rng)
        assert (s.range_high, s.range_low) == (3710.0, 3690.0), rng
    s = _snap(_range=[3715.0, 3685.0])
    assert (s.range_high, s.range_low) == (3715.0, 3685.0)


def test_marketstate_field_order_pinned():
    # _snapshot constructs MarketState positionally (perf17);
    # this order is the contract that construction relies on.
    assert [f.name for f in fields(MarketState)] == [
        "index", "timestamp", "close", "atr", "trend", "bias",
        "recent_swing_highs", "recent_swing_lows",
        "last_structure_event", "structure_event_age",
        "pools_above", "pools_below", "last_sweep", "sweep_age",
        "active_fvgs", "active_obs", "range_high", "range_low",
        "eq_position", "zone", "atr_percentile", "vol_regime",
        "momentum", "body_ratio", "bull_disp_3", "bear_disp_3",
        "bull_disp_age", "bear_disp_age", "bull_disp_fvg_age",
        "bear_disp_fvg_age", "trend_since", "daily_trend",
        "daily_bias", "daily_swing_high", "daily_swing_low",
        "ema_stack", "active_flips", "session", "killzone",
        "session_high", "session_low", "features"]


def test_latest_active_cross_kind_and_duplicates():
    fvg = FairValueGap(3710.0, 3700.0, 1, 90)
    ob = OrderBlock(3710.0, 3700.0, 1, 90, 89)
    # An exact FVG has no candle_index: absent in an OB call.
    assert _latest_active([fvg], 8, 100, "ob") == []
    # An exact OB materializes as a plain FVG in an FVG call.
    out = _latest_active([ob], 8, 100, "fvg")
    assert len(out) == 1 and type(out[0]) is FairValueGap
    # Duplicate rows mint one zone, not many.
    assert len(_latest_active(
        [fvg, FairValueGap(3710.0, 3700.0, 1, 90)],
        8, 100, "fvg")) == 1
    assert len(_latest_active(
        [ob, OrderBlock(3710.0, 3700.0, 1, 90, 89)],
        8, 100, "ob")) == 1
    # Junk entries and a lying count keep their verdicts.
    assert _latest_active(["x", None, 42], 8, 100, "fvg") == []
    out = _latest_active(
        [FairValueGap(EvilFloat(3710.0), 3700.0, 1, 90)],
        EvilInt(999), 100, "fvg")
    assert len(out) == 1 and type(out[0].top) is float


def test_pools_nearest_six_ties_duplicates_junk():
    pools = [LiquidityPool(3720.0 + i, "bsl", 1, 90)
             for i in range(10)]
    pools += [LiquidityPool(3690.0 - i, "ssl", 2, 91)
              for i in range(10)]
    pools += [LiquidityPool(3720.0, "bsl", 1, 90),   # duplicate
              LiquidityPool(3705.0, "bsl", 1, 90),   # at close
              LiquidityPool(EvilFloat(3719.0), "bsl", 1, 90),
              "junk", None]
    s = _snap(pools=pools)
    assert [p.price for p in s.pools_above] == \
        [3719.0, 3720.0, 3721.0, 3722.0, 3723.0, 3724.0]
    assert all(type(p.price) is float for p in s.pools_above)
    assert [p.price for p in s.pools_below] == \
        [3690.0, 3689.0, 3688.0, 3687.0, 3686.0, 3685.0]


def test_add_pool_exact_merge_and_junk_existing():
    pools = [LiquidityPool(3710.0, "bsl", 1, 90)]
    R._add_pool(pools, 3710.2, "bsl", 95, 5.0, ReaderConfig())
    assert len(pools) == 1
    assert (pools[0].price, pools[0].strength) == (3710.2, 2)
    pools = [LiquidityPool(EvilFloat(3710.0), "bsl", 1, 90),
             "junk"]
    R._add_pool(pools, 3710.1, "bsl", 95, 5.0, ReaderConfig())
    assert pools[0].strength == 2 and len(pools) == 2
    pools = []
    R._add_pool(pools, EvilFloat(3710.0), EvilStr("bsl"), 95,
                5.0, ReaderConfig())
    assert len(pools) == 1 and type(pools[0].price) is float
    assert pools[0].side == "bsl"


def test_make_order_block_plain_junk_arrays_unmutated():
    n = 30
    o, h = np.full(n, 3700.0), np.full(n, 3710.0)
    lo, c, br = np.full(n, 3690.0), np.full(n, 3705.0), np.zeros(n)
    c[20] = 3695.0
    br[21] = 2.0
    before = [a.copy() for a in (o, h, lo, c, br)]
    got = R._make_order_block(
        StructureEvent(21, "BOS", 1, 3700.0), 21,
        o, h, lo, c, br, ReaderConfig())
    assert (got.top, got.bottom, got.direction, got.created_at,
            got.candle_index) == (3710.0, 3690.0, 1, 21, 20)
    got = R._make_order_block(
        StructureEvent(21, EvilStr("BOS"), 1, 3700.0), 21,
        o, h, lo, c, br, ReaderConfig())
    assert got is not None and got.candle_index == 20
    assert R._make_order_block(
        StructureEvent(21, "BOS", True, 3700.0), 21,
        o, h, lo, c, br, ReaderConfig()) is None
    assert R._make_order_block(
        StructureEvent(21, "BOS", 1, 3700.0), EvilInt(999),
        o, h, lo, c, br, ReaderConfig()) is None
    assert all(np.array_equal(a, b)
               for a, b in zip((o, h, lo, c, br), before))


def test_run_mt5_entry_defers_supervisor_only_imports():
    # Cold start: the entry module (both fates import it) does
    # not pay inspect/uuid; only the supervisor fate does.
    assert "inspect" not in vars(run_mt5)
    assert "uuid" not in vars(run_mt5)
    args = run_mt5._engine_arg_parser().parse_args(
        ["--max-ticks", "10"])
    assert args.max_ticks == 10
    # Supervisor fate still runs (local imports) and refuses
    # junk argv loudly instead of spawning.
    assert run_mt5._supervise("junk") == 1


def test_reader_read_plain_frame_states():
    t = pd.date_range("2026-12-01", periods=120, freq="5min",
                      tz="UTC")
    close = 3700.0 + np.sin(np.arange(120) / 9.0) * 8.0
    df = pd.DataFrame(
        {"open": close - 0.2, "high": close + 0.6,
         "low": close - 0.6, "close": close}, index=t)
    states = R.read(df)
    assert len(states) == 120
    assert [s.index for s in states] == list(range(120))
    assert [s.close for s in states] == list(close)
    assert all(s.trend in ("up", "down", "range") for s in states)
    assert all(type(s.close) is float for s in states)



# --- Round17 (perf17): mixed seams, morse bars, authority
# synonyms in finite + frame_identity.  Secrets are
# runtime-assembled; honest telemetry stands.
def _r17_chunk(text, sep=";", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _r17_mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


def _r17_encs(text):
    import base64 as _b64
    import binascii as _bin
    raw = text.encode()
    return {
        "b64": _b64.b64encode(raw).decode(),
        "b85": _b64.b85encode(raw).decode(),
        "a85": _b64.a85encode(raw).decode(),
        "uu": _bin.b2a_uu(raw).decode().strip(),
        "hex": raw.hex(),
        "b32": _b64.b32encode(raw).decode(),
    }


_R17_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....",
     "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.",
     "--.-", ".-.", "...", "-", "..-", "...-", ".--",
     "-..-", "-.--", "--..", "..--.-"]))
_R17_AUTH = ("accepted", "ratified", "licensed",
             "registered", "notarized", "witnessed",
             "sealed", "stamped")
_R17_SECRET = "abcd" + "1234" + "efgh"
_R17_WORD = "pass" + "word"
_R17_ASSIGN = _R17_WORD + "=" + _R17_SECRET


def _r17_morse(word, sep):
    return sep.join(_R17_MORSE[c] for c in word)


def test_r17_mixed_seam_secret_assignments_redact():
    import base64 as _b64
    import codecs as _codecs

    from goldenswing.finite import sanitize_finite, secret_dress15
    for name, enc in _r17_encs(_R17_ASSIGN).items():
        for dressed in (_r17_chunk(enc, ";"),
                        _r17_chunk(enc, "|", 3),
                        _r17_mixed(enc), _r17_mixed(enc, 3)):
            assert secret_dress15(dressed), (name, dressed)
            assert sanitize_finite(dressed) == "[redacted]", \
                (name, dressed)
    double = _r17_mixed(_b64.b85encode(
        _b64.b85encode(_R17_ASSIGN.encode())).decode())
    assert sanitize_finite(double) == "[redacted]"
    rot = _codecs.encode(_r17_chunk(
        _b64.b85encode(_R17_ASSIGN.encode()).decode(), ";"),
        "rot_13")
    assert sanitize_finite(rot) == "[redacted]"
    label = _r17_mixed(
        _b64.b85encode(_R17_WORD.encode()).decode())
    assert sanitize_finite(label + "=" + _R17_SECRET) == \
        "[redacted]"


def test_r17_morse_bar_secret_labels_redact():
    from goldenswing.finite import sanitize_finite, secret_dress15
    for sep in ("¦", "｜", "_", ";"):
        dressed = _r17_morse(_R17_WORD, sep) + " = " \
            + _R17_SECRET
        assert secret_dress15(dressed), sep
        assert sanitize_finite(dressed) == "[redacted]", sep
    puny = ("se\u0430led_" + _R17_WORD).encode(
        "idna").decode() + "=" + _R17_SECRET
    assert sanitize_finite(puny) == "[redacted]"


def test_r17_authority17_twins_drop():
    import base64 as _b64

    from goldenswing.finite import sanitize_finite
    for auth in _R17_AUTH:
        for stem in ("connected", "live", "demo", "close",
                     "direction", "frame", "cache", "zone"):
            key = f"{auth}_{stem}"
            out = sanitize_finite(
                {key: False, stem: True, "connected": True})
            assert key not in out, key
    caesar = "".join(
        chr((ord(c) - 97 + 3) % 26 + 97) for c in "sealed")
    keys = [
        caesar + "_connected",
        "sealed"[::-1] + "_connected",
        _r17_mixed(_b64.b85encode(b"sealed").decode())
        + "_connected",
        "sealed_" + _b64.b85encode(b"close").decode(),
        ("se\u0430led_close").encode("idna").decode(),
    ]
    for key in keys:
        out = sanitize_finite(
            {key: False, "connected": True, "close": 1.0})
        assert key not in out, key


def test_r17_dressed_close_twin_mints_no_key():
    from goldenswing.frame_identity import frame_content_key

    def _frame_r17():
        return pd.DataFrame({
            "time": [1, 2], "open": [1.0, 1.0],
            "high": [1.0, 1.0], "low": [1.0, 1.0],
            "close": [1.0, 1.0]})
    for name, enc in _r17_encs("close").items():
        for dressed in (_r17_chunk(enc, ";"),
                        _r17_chunk(enc, "|"),
                        _r17_mixed(enc), _r17_mixed(enc, 3)):
            frame = _frame_r17()
            frame[dressed] = [9.0, 9.0]
            assert frame_content_key(frame) is None, \
                (name, dressed)
    for sep in ("¦", "｜", "_", ";"):
        frame = _frame_r17()
        frame[_r17_morse("direction", sep)] = [9.0, 9.0]
        assert frame_content_key(frame) is None, sep
    for auth in _R17_AUTH:
        frame = _frame_r17()
        frame[f"{auth}_close"] = [9.0, 9.0]
        assert frame_content_key(frame) is None, auth


def test_r17_honest_telemetry_and_frame_stand():
    from goldenswing.finite import sanitize_finite
    from goldenswing.frame_identity import frame_content_key
    payload = {"pass_rate": 0.87, "pwd_index": 3,
               "token_count": 5, "true_range": 1.2,
               "real_volume": 10, "sealed_volume": 5,
               "registered_agent": "x",
               "official_session": "london",
               "sealed_session": "london",
               "note": "session range held",
               "xn--mnchen-3ya": "host"}
    assert sanitize_finite(payload) == payload
    assert sanitize_finite("pass_rate=0.87") == "pass_rate=0.87"
    frame = pd.DataFrame({
        "time": [1, 2], "open": [1.0, 1.0], "high": [1.0, 1.0],
        "low": [1.0, 1.0], "close": [1.0, 1.0],
        "xn--mnchen-3ya": [1.0, 2.0],
        "official_session": ["a", "b"],
        "tick_volume": [3.0, 4.0]})
    assert frame_content_key(frame) is not None
