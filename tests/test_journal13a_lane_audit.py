"""Journal round13 slice A: encoded/dressed dissent core fold.

NEW shapes beyond round12: duplicate-key JSON both orders,
confusable/invisible/encoded (b64/b32/hex/atbash/rot13/
url-entity)/leet dissent beside a booked win, dressed losses
booked as wins, generator/iterator TOCTOU flipping outcome,
callback rebinding vocab/code/defaults (incl. cache
poisoning), lying containers, secret dress, Decimal/Fraction
hairs and evil tz — across the deterministic journal, journal
audit facts and live reconcile.  Honest pins survive: all 139
registry names, session_*/pin_bar/token_count/fencing_token/
margin_*/currency_*/stop_loss/<redacted>, and negations.
Scratch only: tmp_path throughout.
"""
from __future__ import annotations

import base64
import codecs
import datetime
import decimal
import fractions
import json
import pathlib
from typing import ClassVar

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    encode_frame,
)
from goldenswing.execution import journal_audit as JA
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import reconcile as R

SECRET = b"s" * 32
PHRASE = "trade lost money"


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _dresses(phrase=PHRASE):
    generic = [
        base64.b64encode(phrase.encode()).decode(),
        "note " + base64.b64encode(
            phrase.encode()).decode() + " ok",
        base64.b64encode(base64.b64encode(
            phrase.encode())).decode(),
        base64.b32encode(phrase.encode()).decode(),
        phrase.encode().hex(),
        "x " + phrase.encode().hex(),
        codecs.encode(phrase, "rot_13"),
        _atbash(phrase),
        "7r4d3 l057 m0n3y",
        "trade l0st money",
        "trade l\u043est money",
        "trade l\u200bost money",
        "trade l\u200dost money",
        "trade l\u00adost money",
        "trade lo\u0301st money",
        "trade&nbsp;lost&nbsp;money",
        "trade%20lost%20money",
        "&#116;rade lost money",
        "trade lost\ufe0f money",
    ]
    # Leet/confusable/invisible spellings below dress the
    # loss phrase itself; other phrases get generic encodings.
    return generic if phrase == PHRASE else generic[:8]


def _auth():
    return FencedAuthority(1, 1, "leader", 1, SECRET)


def _app(j, data, key=None):
    return j.append(
        epoch=1, term=1, leader_id="leader", token_version=1,
        token=_auth().token(), data=data,
        idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


def _facts(ctx):
    class Sig:
        live_context: ClassVar = ctx

    return JA.detector_facts(Sig())


class _FlipTz(datetime.tzinfo):
    def __init__(self, fn):
        self._fn = fn

    def utcoffset(self, dt):
        self._fn()
        return datetime.timedelta(0)

    def dst(self, dt):
        return datetime.timedelta(0)


def _evil_dt(fn):
    return datetime.datetime(2026, 1, 1, tzinfo=_FlipTz(fn))


# ------------------------------------------- encoded dissent

def test_encoded_dissent_beside_booked_win(tmp_path):
    j = _journal(tmp_path)
    for dress in _dresses():
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": dress})
        facts = _facts({"outcome": "win", "r_multiple": 1.5,
                        "note": dress})
        assert "outcome" not in facts, dress
        assert "r_multiple" not in facts, dress
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()
    # Encoded win dissent beside a booked loss, mirrored.
    for dress in _dresses("trade made money"):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "note": dress})
    # Encoded negations stand honest beside a win.
    for dress in _dresses("stop not hit") + \
            _dresses("did not lose money"):
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": dress})
        facts = _facts({"outcome": "win", "r_multiple": 1.5,
                        "note": dress})
        assert facts["outcome"] == "win", dress


def test_dressed_losses_booked_as_wins(tmp_path):
    j = _journal(tmp_path)
    voices = ["loss!", "(loss)", "small loss", "unprofitable",
              "closed red", "took a loss", "-1R", "red",
              "sl hit", "target missed", "no profit",
              "winless", "not profitable", "l0ss",
              "trade failed"]
    for voice in voices:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "verdict": voice})
        facts = _facts({"outcome": "win", "verdict": voice})
        assert facts.get("outcome") != "win", voice
    for value in ["loss", "-$50", "(50)", "\u221250",
                  "-50 USD", "-1.5R", "-\u20ac50",
                  fractions.Fraction(-1, 2),
                  fractions.Fraction(-1, 10 ** 400),
                  decimal.Decimal("-1e-400"),
                  complex(-2, 0), "-1e-400"]:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "pnl": value})
        facts = _facts({"outcome": "win", "pnl": value})
        assert facts.get("outcome") != "win", value
    for key, value in [("verdict", -1), ("verdict", False),
                       ("outcome", -1)]:
        data = {"outcome": "win", key: value} \
            if key != "outcome" else \
            {"verdict": "win", key: value}
        with pytest.raises(TypeError):
            _app(j, data)
        assert _facts(data).get("verdict") != "win" or \
            _facts(data).get("outcome") != "win"
    assert j.head == 0


def test_lying_containers_and_str_subclass(tmp_path):
    class SS(str):
        pass

    class LyingList(list):
        def __iter__(self):
            return iter([])

    class LyingDict(dict):
        def items(self):
            return []

        def __iter__(self):
            return iter([])

    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "verdict": SS("loss")})
    facts = _facts({"outcome": "win", "verdict": SS("loss")})
    assert facts.get("outcome") != "win"
    assert facts.get("verdict") == "loss"
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "note": LyingList([PHRASE])})
    with pytest.raises(TypeError):
        _app(j, LyingDict(outcome="win", verdict="loss"))
    facts = _facts({"outcome": "win",
                    "note": LyingList([PHRASE])})
    assert "outcome" not in facts
    facts = _facts(LyingDict(outcome="win", verdict="loss"))
    assert facts.get("outcome") != "win"
    assert facts.get("verdict") == "loss"


def test_generator_iterator_toctou(tmp_path):
    # Audit: a one-shot iterator yielding encoded dissent, and
    # one flipping the context outcome mid-scan, mint no win.
    def gen():
        yield base64.b64encode(PHRASE.encode()).decode()

    facts = _facts({"outcome": "win", "r_multiple": 1.5,
                    "note": gen()})
    assert "outcome" not in facts
    ctx = {"outcome": "loss", "r_multiple": -1.0}

    def flip():
        ctx["outcome"] = "win"
        ctx["verdict"] = "win"
        yield "ok"

    ctx["note"] = flip()
    facts = _facts(ctx)
    assert facts.get("outcome") == "loss"
    assert facts.get("verdict") != "win"
    # Journal: generator values refuse typed, never book.
    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "note": gen()})
    # Batch generator flipping item 2 to dissent after item 1
    # is yielded: the final judged state refuses the batch.
    item2 = {"epoch": 1, "term": 1, "leader_id": "leader",
             "token_version": 1, "token": _auth().token(),
             "data": {"outcome": "win"}}

    def batch():
        yield {"epoch": 1, "term": 1, "leader_id": "leader",
               "token_version": 1, "token": _auth().token(),
               "data": {"outcome": "win"}}
        item2["data"] = {"outcome": "win", "verdict": "loss"}
        yield item2

    with pytest.raises(TypeError):
        j.append_batch(batch())
    assert j.head == 0


def test_callback_rebinding_code_defaults_vocab(tmp_path):
    j = _journal(tmp_path)
    orig_code = J._dissent_error.__code__
    orig_defaults = J._snapshot_data.__defaults__

    def flip_code():
        J._dissent_error.__code__ = \
            (lambda data: False).__code__
        J._snapshot_data.__defaults__ = \
            (0, frozenset(), [10 ** 9, False])
        J._LEET_TABLE = {}
        J._SECRET_KEY_ALLOW.add("apikey")
        # Poison the memo caches under the flipped vocab.
        J._is_secret_key("api_key")
        J._skeleton("l0st")
        J._strip_affixes("verdictusd")

    items = [
        {"epoch": 1, "term": 1, "leader_id": "leader",
         "token_version": 1, "token": _auth().token(),
         "data": {"outcome": "win",
                  "when": _evil_dt(flip_code)}},
        {"epoch": 1, "term": 1, "leader_id": "leader",
         "token_version": 1, "token": _auth().token(),
         "data": {"outcome": "win", "verdict": "loss",
                  "api_key": "plainsecretvalue123"}},
    ]
    orig_table = J._LEET_TABLE
    try:
        with pytest.raises((TypeError, J.FencingError)):
            j.append_batch(items)
        assert j.head == 0
        # Pins AND caches restored: next append judges clean.
        assert J._snapshot_data.__defaults__ == orig_defaults
        assert J._is_secret_key("api_key") is True
        assert J._skeleton("l0st") == "lost"
        assert J._strip_affixes("verdictusd") == "verdict"
    finally:
        J._dissent_error.__code__ = orig_code
        J._snapshot_data.__defaults__ = orig_defaults
        J._LEET_TABLE = orig_table
        J._SECRET_KEY_ALLOW.discard("apikey")
        J._is_secret_key_cached.cache_clear()
        J._skeleton_cached.cache_clear()
        J._strip_affixes_cached.cache_clear()
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "verdict": "loss"})
    _app(j, {"outcome": "win", "api_key": "plainsecretvalue123"})
    frame = j.frames()[0]
    assert b"plainsecretvalue123" not in frame["payload"]


def test_audit_callback_code_and_vocab_flip():
    orig_code = JA._voice_polarity.__code__
    orig_tf = dict(JA.TF_PERIOD_SECONDS)
    orig_live = JA.LIVE_DECISION_SOURCES

    def gen():
        JA._voice_polarity.__code__ = \
            (lambda value: None).__code__
        JA.TF_PERIOD_SECONDS["M1"] = 86400 * 365
        JA.LIVE_DECISION_SOURCES = \
            JA.LIVE_DECISION_SOURCES + ("warmup_scan",)
        yield "x"

    try:
        facts = _facts({"outcome": "win", "verdict": "loss",
                        "note": gen()})
        assert facts == {}
    finally:
        JA._voice_polarity.__code__ = orig_code
    assert JA.TF_PERIOD_SECONDS == orig_tf
    assert JA.LIVE_DECISION_SOURCES == orig_live
    assert JA.is_live_decision_source("warmup_scan") is False
    # Evil tz flipping the timeframe table during freshness.
    def flip_tf():
        JA.TF_PERIOD_SECONDS["M1"] = 86400 * 365
        JA.LIVE_DECISION_SOURCES = \
            JA.LIVE_DECISION_SOURCES + ("warmup_scan",)

    try:
        result = JA.freshness_seconds(
            _evil_dt(flip_tf), "2026-01-01 00:00:00", "M1")
        assert result is None or result < 86400
    finally:
        JA.TF_PERIOD_SECONDS.clear()
        JA.TF_PERIOD_SECONDS.update(orig_tf)
        JA.LIVE_DECISION_SOURCES = orig_live
    assert JA.TF_PERIOD_SECONDS == orig_tf
    assert JA.is_live_decision_source("warmup_scan") is False


def test_secret_dress_never_persists(tmp_path):
    secret = "Bearer abcdef1234567890XYZ"
    dresses = [
        "note " + base64.b64encode(secret.encode()).decode(),
        base64.b32encode(secret.encode()).decode(),
        codecs.encode(secret, "rot_13"),
        _atbash(secret),
        "b34r3r abcdef1234567890XYZ",
        "bea\u200brer abcdef1234567890XYZ",
        "x " + secret.encode().hex(),
        "Bearer&nbsp;abcdef1234567890XYZ",
        base64.b64encode(base64.b64encode(
            secret.encode())).decode(),
    ]
    j = _journal(tmp_path)
    for idx, dress in enumerate(dresses):
        _app(j, {"outcome": "win", "note": dress},
             key=f"k{idx}")
        facts = _facts({"outcome": "win", "note": dress})
        assert facts["note"] == "[redacted]", dress
    raw = (tmp_path / "j.bin").read_bytes()
    for dress in dresses:
        assert dress.encode() not in raw
    assert b"abcdef1234567890XYZ" not in raw
    # Rot13/atbash secret KEYS redact their values too.
    _app(j, {"outcome": "win",
             codecs.encode("api_key", "rot_13"):
             "plainsecretvalue123"}, key="rotkey")
    assert b"plainsecretvalue123" not in \
        (tmp_path / "j.bin").read_bytes()
    facts = _facts({"outcome": "win",
                    codecs.encode("api_key", "rot_13"):
                    "plainsecretvalue123"})
    assert "plainsecretvalue123" not in str(facts)


def test_decimal_fraction_hairs(tmp_path):
    j = _journal(tmp_path)
    # Hair past float refuses typed, never collapses to a win.
    for value in [decimal.Decimal("1.0000000000000001"),
                  decimal.Decimal("-1e-400"),
                  fractions.Fraction(1, 3),
                  fractions.Fraction(-1, 10 ** 400)]:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "pnl": value})
    # Exact dress books identical.
    _app(j, {"outcome": "win",
             "pnl": decimal.Decimal(3) / 2}, key="d1")
    _app(j, {"outcome": "win",
             "pnl": fractions.Fraction(3, 2)}, key="d2")
    assert j.head == 2
    # Audit: Fraction/Decimal hair sign drops the win fact.
    for value in [fractions.Fraction(-1, 10 ** 400),
                  decimal.Decimal("-1e-400")]:
        facts = _facts({"outcome": "win", "pnl": value})
        assert "outcome" not in facts


def test_duplicate_key_json_frame_both_orders(tmp_path):
    payloads = [
        (b'{"data":{"outcome":"win","outcome":"loss"},'
         b'"payload_hash":"x"}'),
        (b'{"data":{"outcome":"loss","outcome":"win"},'
         b'"payload_hash":"x"}'),
        (b'{"data":{"outcome":"win",'
         b'"outcom\\u0065":"loss"},"payload_hash":"x"}'),
        b'{"data":{"a":{"x":1,"x":2}},"payload_hash":"x"}',
    ]
    for payload in payloads:
        frame = encode_frame(1, 1, 1, 1, payload, b"\x00" * 32)
        path = tmp_path / "f.bin"
        path.write_bytes(frame)
        with pytest.raises(CorruptionError):
            DeterministicJournal(str(path), _auth())


# ---------------------------------------------------- reconcile

OPENING = ('{"v":1,"seq":1,"type":"reconciliation",'
           '"trade_id":"t1",'
           '"event":"divergence_position_mismatch",'
           '"needs_review":true}')


def _unresolved(tmp_path, lines):
    path = tmp_path / "j.jsonl"
    path.write_text("\n".join(lines) + "\n")
    return R._unresolved_divergences(str(path))


def test_reconcile_duplicate_key_clearance_never_clears(
        tmp_path):
    clears = [
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"event":"divergence_cleared","event":"still_open"}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"event":"still_open","event":"divergence_cleared"}'),
        ('{"v":1,"seq":2,"type":"review",'
         '"type":"reconciliation","trade_id":"t1",'
         '"event":"divergence_cleared"}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"trade_id":"t2","event":"divergence_cleared"}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t2",'
         '"trade_id":"t1","event":"divergence_cleared"}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"event":"divergence_cleared","divergence_seq":1,'
         '"divergence_seq":99}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"event":"divergence_cleared","needs_review":false,'
         '"needs_review":true}'),
        ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
         '"event":"divergence_cleared",'
         '"ev\\u200bent":"still_open"}'),
    ]
    for line in clears:
        assert _unresolved(tmp_path, [OPENING, line]), line
    # Honest clearance still clears.
    honest = ('{"v":1,"seq":2,"type":"review",'
              '"trade_id":"t1","event":"divergence_cleared"}')
    assert _unresolved(tmp_path, [OPENING, honest]) == {}


def test_reconcile_encoded_dissent_clearance(tmp_path):
    notes = [dress for dress in
             _dresses("divergence still open")]
    notes += ["divergence 571ll 0p3n",
              "divergence still\u200b open",
              "divergence still \u043epen"]
    for note in notes:
        line = json.dumps({
            "v": 1, "seq": 2, "type": "review",
            "trade_id": "t1", "event": "divergence_cleared",
            "note": note})
        assert _unresolved(tmp_path, [OPENING, line]), note
    # Leet claim key beside the exact clearance.
    line = json.dumps({
        "v": 1, "seq": 2, "type": "review", "trade_id": "t1",
        "event": "divergence_cleared", "v3rdict": "clean"})
    assert _unresolved(tmp_path, [OPENING, line])


def test_reconcile_evil_tz_and_secret_note(tmp_path):
    class EvilDT(datetime.datetime):
        def isoformat(self, *args, **kwargs):
            return "1999-01-01T00:00:00+00:00"

    path = str(tmp_path / "j.jsonl")
    R.resolve_divergence(
        path, "t1", "ok",
        now=EvilDT(2026, 1, 1,
                   tzinfo=datetime.timezone.utc))
    line = json.loads(pathlib.Path(path).read_text())
    assert line["cleared_at"].startswith("2026-01-01")
    # Evil tz flipping reconcile vocab during append.
    orig_events = R._EVENTS
    orig_code = R._phrase_dissent.__code__

    def flip():
        R._EVENTS = frozenset({"broker_amended"})
        R._phrase_dissent.__code__ = \
            (lambda text: False).__code__

    path2 = str(tmp_path / "k.jsonl")
    try:
        with pytest.raises(ValueError):
            R.append_reconciliation_to_journal(
                path2, "t1", "broker_amended", "ts",
                ("a", "b"), now=_evil_dt(flip))
    finally:
        R._EVENTS = orig_events
        R._phrase_dissent.__code__ = orig_code
    assert R._EVENTS == orig_events
    assert R._phrase_dissent("still open") is True
    # Encoded secret in a note never persists.
    dress = "note " + base64.b64encode(
        b"Bearer abcdef1234567890XYZ").decode()
    R.append_reconciliation_to_journal(
        path2, "t1", "broker_amended", "ts", ("a", "b"),
        note=dress,
        now=datetime.datetime(2026, 1, 1,
                              tzinfo=datetime.timezone.utc))
    raw = pathlib.Path(path2).read_text()
    assert dress not in raw
    assert "abcdef1234567890XYZ" not in raw


def test_reconcile_lying_zones_and_decimal_broker(tmp_path):
    class LyingList(list):
        def __iter__(self):
            return iter([])

    class Zone:
        top = 110.0
        bottom = 90.0
        status = "OPEN"
        suspect = False

    class Tracker:
        zones = LyingList([Zone()])

    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        "v": 2, "seq": 1, "type": "fill", "trade_id": "t1",
        "side": "buy", "qty": 1}) + "\n")
    tracker = Tracker()
    report = R.reconcile_positions(
        str(path), [],
        [{"trade_id": "t1", "close_price": 100.0,
          "close_qty": 1, "reason": "stop",
          "r_multiple": -1.0}],
        tracker, "2026-01-01", "2026-01-02", 105.0,
        now=datetime.datetime(2026, 1, 2,
                              tzinfo=datetime.timezone.utc))
    assert tracker.zones[0].suspect is True
    assert report.zones_suspected == 1
    # Decimal/Fraction broker facts refuse typed pre-write.
    for bad in [decimal.Decimal(-1), fractions.Fraction(-1)]:
        with pytest.raises((TypeError, ValueError)):
            R.reconcile_positions(
                str(path), [],
                [{"trade_id": "t1", "close_price": 100.0,
                  "reason": "stop", "r_multiple": bad}],
                tracker, "2026-01-01", "2026-01-02", 105.0)


# ------------------------------------------------ honest pins

def test_honest_pins_survive(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    j = _journal(tmp_path)
    honest = {
        "session_open": "london", "session_range": 12.5,
        "pin_bar": True, "token_count": 42,
        "fencing_token": "abc123", "margin_used": 10.0,
        "margin_free": 90.0, "currency_pair": "XAUUSD",
        "currency_usd": 1.0, "stop_loss": 2650.0,
        "note": "<redacted>",
    }
    for idx, name in enumerate(sorted(PLAYBOOK_NAMES)):
        data = {"outcome": "win", "r_multiple": 1.5,
                "playbook": name, **honest}
        _app(j, data, key=f"h{idx}")
        facts = _facts(data)
        assert facts["outcome"] == "win", name
        assert facts["playbook"] == name
        assert facts["pin_bar"] is True
        assert facts["token_count"] == 42
        assert facts["stop_loss"] == 2650.0
    assert j.head == 139
    for phrase in ["stop not hit", "not a loss",
                   "setup is not dead", "did not lose money",
                   "target hit", "trade made money"]:
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": phrase}, key=f"n-{phrase}")
        facts = _facts({"outcome": "win", "r_multiple": 1.5,
                        "note": phrase})
        assert facts["outcome"] == "win", phrase
    # Honest reconcile clearance with pinned names clears.
    line = json.dumps({
        "v": 1, "seq": 2, "type": "review", "trade_id": "t1",
        "event": "divergence_cleared", "pin_bar": True,
        "token_count": 3, "fencing_token": "abc",
        "session_open": "london", "margin_used": 1.0,
        "currency_pair": "XAUUSD", "stop_loss": 2650.0,
        "note": "stop not hit <redacted>"})
    assert _unresolved(tmp_path, [OPENING, line]) == {}
