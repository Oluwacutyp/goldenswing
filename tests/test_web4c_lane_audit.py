"""web4c audit: divergence_api + webterminal_adapter fail closed
on degenerate input (auth ambiguity, junk/NaN/inf payloads,
foreign symbol, stale-as-fresh, fabricated fills/prices,
resolve actions on junk, unbounded reflection, injection).
"""
import json
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
    tick_to_dict,
)
from goldenswing.live.divergence_api import (
    BrokerUnavailable,
    IdempotencyKeyReused,
    ValidationError,
    _claim_paths,
    handle_resolve_request,
    list_active_divergences,
    resolve_divergence_provenance,
)
from goldenswing.live.journal_lock import append_journal_record

UTC = timezone.utc


def _seed(jp, trade="t-1", **kw):
    rec = {"v": 2, "type": "reconciliation", "event": "divergence",
           "trade_id": trade, "needs_review": True, "note": "n"}
    rec.update(kw)
    return append_journal_record(jp, rec)


def _resolve(jp, claims, **kw):
    base = {"trade_id": "t-1", "divergence_seq": 1,
            "reason": "r", "idempotency_key": "k1",
            "actor": "op",
            "fetch_broker_state": lambda: {"positions": []},
            "claims_dir": claims}
    base.update(kw)
    return resolve_divergence_provenance(jp, **base)


def _paths(tmp_path, name="j"):
    return (str(tmp_path / f"{name}.jsonl"),
            str(tmp_path / f"{name}-claims"))


# ------------------------------------------------------- divergence

def test_seq_junk_is_validation_not_crash(tmp_path):
    jp, claims = _paths(tmp_path)
    _seed(jp)
    # "²".isdigit() is True but int() raises; Arabic digits
    # silently meant 123; 5000 digits crashed int() outright.
    for bad in ("²", "١٢٣", "9" * 5000, 10 ** 30, 1.0, float("nan"),
                float("inf"), True, None, [1], {"seq": 1}):
        with pytest.raises(ValidationError):
            _resolve(jp, claims, divergence_seq=bad)
    assert _resolve(jp, claims, divergence_seq="1")["status"] \
        == "resolved"


def test_control_and_surrogate_fields_rejected(tmp_path):
    jp, claims = _paths(tmp_path)
    _seed(jp)
    for kw in ({"reason": "bad\x1b[31mred"},
               {"trade_id": "t-1\n{\"type\": \"review\"}"},
               {"reason": "lone\ud800surrogate"},
               {"actor": "op\x00"}, {"idempotency_key": "k\x7f"},
               {"channel": "dash\x85board"}):
        with pytest.raises(ValidationError):
            _resolve(jp, claims, **kw)
    # A reason may keep ordinary whitespace structure.
    assert _resolve(jp, claims,
                    reason="line one\n\tline two")["status"] \
        == "resolved"


def test_fingerprint_field_boundaries_unambiguous(tmp_path):
    jp, claims = _paths(tmp_path)
    _seed(jp)
    _resolve(jp, claims, reason="a", actor="b|c", channel="d")
    # Same "|"-joined payload, different fields: key reuse,
    # never a duplicate clearance.
    with pytest.raises(IdempotencyKeyReused):
        _resolve(jp, claims, reason="a|b", actor="c", channel="d")


def test_broker_junk_is_retryable_503_never_clearance(tmp_path):
    circular = {}
    circular["self"] = circular
    junks = [lambda: None, lambda: "ok", list,
             lambda: {"p": float("nan")},
             lambda: {"p": float("inf")},
             lambda: {"x": "A" * 100000},
             lambda: circular,
             lambda: {"ticket": object()},
             lambda: (_ for _ in ()).throw(RuntimeError("down"))]
    for i, fetch in enumerate(junks):
        jp, claims = _paths(tmp_path, f"j{i}")
        _seed(jp)
        with pytest.raises(BrokerUnavailable):
            _resolve(jp, claims, fetch_broker_state=fetch)
        # No clearance, claim removed, same key retryable.
        assert len(list_active_divergences(jp)) == 1
        assert not [f for f in os.listdir(claims)
                    if f.endswith(".json")]
        assert _resolve(jp, claims)["status"] == "resolved"


def test_now_junk_rejected_before_any_clearance(tmp_path):
    jp, claims = _paths(tmp_path)
    _seed(jp)
    for bad in ("2026-01-01", datetime(2026, 1, 1),
                datetime(1990, 1, 1, tzinfo=UTC),
                datetime(2200, 1, 1, tzinfo=UTC), 12345):
        with pytest.raises(ValidationError):
            _resolve(jp, claims, now=bad)
    assert len(list_active_divergences(jp)) == 1


def test_corrupt_journal_lines_never_crash_list(tmp_path):
    jp, _ = _paths(tmp_path)
    _seed(jp)
    with open(jp, "ab") as f:
        f.write(b"\xff\xfe not utf8\n")
        f.write(("[" * 5000 + "]" * 5000 + "\n").encode())
        f.write(b'{"type": "reconciliation", "trade_id": "t-2",'
                b' "needs_review": true, "seq": 1e999}\n')
    rows = list_active_divergences(jp)
    assert [r["trade_id"] for r in rows] == ["t-1"]


def test_clearance_for_other_seq_does_not_close_active(tmp_path):
    jp, _ = _paths(tmp_path)
    _seed(jp)  # active seq 1
    append_journal_record(jp, {
        "v": 2, "type": "review", "event": "divergence_cleared",
        "trade_id": "t-1", "divergence_seq": 99})
    assert [r["divergence_seq"]
            for r in list_active_divergences(jp)] == [1]
    append_journal_record(jp, {
        "v": 2, "type": "review", "event": "divergence_cleared",
        "trade_id": "t-1", "divergence_seq": "junk"})
    assert len(list_active_divergences(jp)) == 1  # junk closes nil
    # Legacy clearance without divergence_seq still closes
    # (reconcile._unresolved_divergences parity).
    append_journal_record(jp, {
        "v": 2, "type": "review", "event": "divergence_cleared",
        "trade_id": "t-1", "note": "human reviewed"})
    assert list_active_divergences(jp) == []


def test_needs_review_strict_and_rows_sanitized(tmp_path):
    jp, _ = _paths(tmp_path)
    with open(jp, "w") as f:
        f.write(json.dumps(
            {"type": "reconciliation", "trade_id": "t-9",
             "needs_review": "false", "seq": 3}) + "\n")
        f.write(json.dumps(
            {"type": "reconciliation", "trade_id": "t-2",
             "needs_review": True, "seq": 5.0, "note": {"x": 1},
             "event": 7, "detected_at": float("nan")}) + "\n")
        f.write(json.dumps(
            {"type": "reconciliation", "trade_id": "x" * 5000,
             "needs_review": True, "seq": 6}) + "\n")
    rows = list_active_divergences(jp)
    assert len(rows) == 1
    assert rows[0]["trade_id"] == "t-2"
    assert rows[0]["divergence_seq"] == 5
    assert rows[0]["note"] == "" and rows[0]["event"] is None
    assert rows[0]["detected_at"] is None
    json.dumps(rows, allow_nan=False)  # strict-JSON safe


def test_http_bounded_reflection_and_duplicate_auth(tmp_path):
    jp, claims = _paths(tmp_path)
    _seed(jp)
    body = {"trade_id": "t-1", "divergence_seq": 1, "reason": "r",
            "idempotency_key": "k", "A" * 5000: 1}
    status, resp = handle_resolve_request(
        {"Authorization": "Bearer tok"}, body, journal_path=jp,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token="tok", claims_dir=claims)
    assert status == 400 and len(resp["error"]) < 300
    body.pop("A" * 5000)
    # Two different credentials under different header cases:
    # ambiguous, never first-wins.
    status, _ = handle_resolve_request(
        {"Authorization": "Bearer tok",
         "authorization": "Bearer wrong"}, body, journal_path=jp,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token="tok", claims_dir=claims)
    assert status == 401
    assert len(list_active_divergences(jp)) == 1
    # Junk-typed field values reflect bounded too.
    body["trade_id"] = {"x": "A" * 5000}
    status, resp = handle_resolve_request(
        {"Authorization": "Bearer tok"}, body, journal_path=jp,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token="tok", claims_dir=claims)
    assert status == 400 and len(resp["error"]) < 300


def test_claim_paths_case_and_reserved_safe():
    # Windows (the live box) folds case and reserves device
    # stems even with an extension.
    a, _ = _claim_paths("/c", "Key-1")
    b, _ = _claim_paths("/c", "key-1")
    assert a.lower() != b.lower()
    for key in ("CON", "nul", "com1", "..", ".hidden", "key."):
        claim, _ = _claim_paths("/c", key)
        assert os.path.dirname(claim) == "/c"
        assert os.path.basename(claim).split(".")[0].lower() \
            not in ("con", "nul", "com1", "", "key")


# ------------------------------------------------------ webterminal

def _candle(ts, close=4000.0, **kw):
    base = {"time": ts, "open": close - 1, "high": close + 2,
                "low": close - 2, "close": close, "tick_volume": 10,
                "spread": 25}
    base.update(kw)
    return NS(**base)


class _Client:
    def __init__(self, candles):
        self.candles = candles
        self.cb = None

    def get_candles(self, *a, **k):
        return list(self.candles)

    def on_tick(self, cb):
        self.cb = cb


def test_bars_stale_latest_and_wrong_tf_refused():
    now = int(time.time())
    stale = WebTerminalFeed(
        _Client([_candle(now - 30 * 86400 + i * 3600)
                 for i in range(5)]), "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        stale.bars("H1", 5)  # dead feed is not fresh history
    hourly = WebTerminalFeed(
        _Client([_candle(now - (5 - i) * 3600) for i in range(5)]),
        "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        hourly.bars("M1", 5)  # hourly bars wearing M1
    daily = WebTerminalFeed(
        _Client([_candle(now - (5 - i) * 86400) for i in range(5)]),
        "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        daily.bars("W1", 5)  # daily bars wearing W1


def test_candle_jump_and_absurd_range_dropped():
    now = int(time.time())
    frame = candles_to_frame([
        _candle(now - 7200), _candle(now - 3600),
        _candle(now, close=40000.0)])  # lone 10x forming bar
    assert frame["close"].tolist() == [4000.0, 4000.0]
    # Sustained new level re-anchors after 3 consistent bars.
    frame = candles_to_frame([
        _candle(now - 5 * 3600), _candle(now - 4 * 3600),
        _candle(now - 3 * 3600, close=7000.0),
        _candle(now - 2 * 3600, close=7001.0),
        _candle(now - 3600, close=7002.0)])
    assert frame["close"].tolist()[-1] == 7002.0
    # 50x intrabar range is corrupt, not a measurement.
    assert len(candles_to_frame([
        _candle(now - 3600, open=4000.0, high=200000.0,
                low=4000.0, close=4000.0)])) == 0


def test_tick_symbol_required_and_volumes_truthful():
    now = int(time.time())
    with pytest.raises(ValueError):
        tick_to_dict(NS(bid=4000.0, ask=4000.3, timestamp=now))
    out = tick_to_dict(NS(symbol="XAUUSDm", bid=4000.0, ask=4000.3,
                          timestamp=now, spread=30,
                          tick_volume=77, real_volume=3))
    assert out["tick_volume"] == 77.0
    assert out["real_volume"] == 3.0
    # Spread points contradicting the quote: corrupt print.
    with pytest.raises(ValueError):
        tick_to_dict(NS(symbol="XAUUSDm", bid=4000.0, ask=4000.3,
                        timestamp=now, spread=0))
    # Candle real_volume: corrupt drops, valid is carried,
    # absent stays an honest 0.
    assert len(candles_to_frame(
        [_candle(now - 3600, real_volume=-1)])) == 0
    frame = candles_to_frame([_candle(now - 3600, real_volume=9)])
    assert frame["real_volume"].iloc[0] == 9
    frame = candles_to_frame([_candle(now - 3600)])
    assert frame["real_volume"].iloc[0] == 0


def test_candles_to_frame_junk_args_value_error():
    now = int(time.time())
    for kw in ({"timeframe": ["H1"]}, {"timeframe": 60},
               {"expected_symbol": 123},
               {"expected_symbol": "XAU USD"},
               {"expected_symbol": ""}):
        with pytest.raises(ValueError):
            candles_to_frame([_candle(now - 3600)], **kw)
    # Junk-symbol record is corrupt even without an expectation.
    assert len(candles_to_frame(
        [_candle(now - 3600, symbol="XAU/USD")])) == 0
    assert len(candles_to_frame(
        [_candle(now - 3600, symbol=b"XAUUSD")])) == 0


def test_bars_range_outside_window_reply_refused():
    now = int(time.time())
    feed = WebTerminalFeed(
        _Client([_candle(now - 3600), _candle(now)]), "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        feed.bars_range(
            "H1",
            datetime.fromtimestamp(now - 10 * 86400, tz=UTC),
            datetime.fromtimestamp(now - 9 * 86400, tz=UTC))
    # Genuinely empty reply is still an empty frame.
    empty = WebTerminalFeed(_Client([]), "XAUUSDm")
    frame = empty.bars_range(
        "H1", datetime.fromtimestamp(now - 86400, tz=UTC),
        datetime.fromtimestamp(now, tz=UTC))
    assert len(frame) == 0


def test_expired_tick_cache_does_not_anchor_revived_stream():
    now = int(time.time())
    client = _Client([])
    feed = WebTerminalFeed(client, "XAUUSDm")
    client.cb(NS(symbol="XAUUSDm", bid=4000.0, ask=4000.3,
                 timestamp=now, spread=30))
    assert feed.tick()["bid"] == 4000.0
    feed._last_tick_received -= 3600  # stream died an hour ago
    # First print of the revived stream at a new level, same
    # stamp second: the expired anchor must not reject it.
    client.cb(NS(symbol="XAUUSDm", bid=4600.0, ask=4600.3,
                 timestamp=now, spread=30))
    assert feed.tick()["bid"] == 4600.0


def test_bars_fresh_aligned_still_served():
    now = int(time.time())
    base = now // 3600 * 3600
    feed = WebTerminalFeed(
        _Client([_candle(base - (4 - i) * 3600, 4000.0 + i)
                 for i in range(5)]), "XAUUSDm")
    frame = feed.bars("H1", 5)
    assert len(frame) == 5
    assert frame["close"].iloc[-1] == 4004.0
    # Range fetch of the same bars stays served.
    frame = feed.bars_range(
        "H1",
        datetime.fromtimestamp(base - 4 * 3600, tz=UTC),
        datetime.fromtimestamp(base + 3600, tz=UTC))
    assert len(frame) == 5
