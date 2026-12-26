"""Order15 slice A: placement machine, fresh angles.

Chunked encodings seamed by . / : ; | (beside space/-/_),
NATO alfa/whisky variants, separated braille cells, forged
authority synonyms (official_/verified_/genuine_/actual_ +
demo/connected/healthy/ok/filled/confirmed) never minting
state/identity, container (deque/mappingproxy/ChainMap/
nested) + callback + descriptor dissent flipping adoption,
and pass/pwd secret dress redacted while honest
pass_rate/pwd_index counters survive.  Registry 139,
friction/expiry hairs exact.
"""
import base64
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.placement as P
from goldenswing.execution.placement import (
    BrokerFreshnessCache,
    Placement,
    friction_verdict,
    match_adoption,
    setup_alive,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliett", "kilo", "lima", "mike", "november", "oscar", "papa", "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whisky", "xray", "yankee", "zulu"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
NOW = 1_700_000_000.0
SEPS = (".", "/", ":", ";", "|", "_")


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text.lower()
                    if c.isalpha())


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] if c.isalpha() else " "
                    for c in text.lower())


def _req(**kw):
    base = {"alert_id": "T1", "symbol": "XAUUSD",
            "direction": 1, "order_kind": "market",
            "volume": 0.10, "stop_loss": 1990.0,
            "take_profit": 2020.0, "order_price": 0.0,
            "magic": 260101, "is_layer": False}
    base.update(kw)
    return NS(**base)


def _placement(comment="GS_T1", **kw):
    return Placement.from_request(
        _req(**kw), comment=comment, now=NOW)


def _unknown(**kw):
    p = _placement(**kw)
    assert p.transition("placing")
    assert p.transition("unknown")
    return p


def _assert_scrubbed(text):
    p = _placement(comment=text)
    assert p.record()["comment"] == "", text
    q = _placement()
    assert q.transition("refused", reason_code=text)
    assert q.record()["reason_code"] is None, text
    rec = _unknown().record()
    rec["comment"] = text
    seeded = Placement.from_record(rec)
    assert seeded is not None and seeded.state == "unknown"
    assert text not in str(seeded.record().values()), text


def test_chunked_separators_dissent_scrubbed():
    for plain in ("shadow only", "halt trading",
                  "official demo", "disabled",
                  "actual filled"):
        for encoded in _enc(plain):
            for sep in SEPS:
                _assert_scrubbed(_chunk(encoded, sep))
                _assert_scrubbed(
                    "note " + _chunk(encoded, sep))


def test_nato_alfa_whisky_braille_dissent_scrubbed():
    for plain in ("shadow only", "halt trading",
                  "official demo", "owner approved"):
        for sep in (" ", "-", "_", ".", ":", ";", "|",
                    "/"):
            _assert_scrubbed(_nato(plain, sep))
    for plain in ("shadow only", "official demo",
                  "actual filled", "halt trading"):
        for sep in ("", " ", ".", "|", ":", ";", "/",
                    "_", "-"):
            _assert_scrubbed(_braille(plain, sep))


def test_forged_authority_synonyms_never_mint():
    for pre in ("official", "verified", "genuine",
                "actual"):
        for suf in ("demo", "connected", "healthy",
                    "ok", "filled", "confirmed"):
            for sep in ("_", "-", " ", ".", ":", ";",
                        "|", "/"):
                text = f"{pre}{sep}{suf}"
                _assert_scrubbed(text)
                assert _placement(
                    alert_id=text).record()[
                        "alert_id"] == "", text
                assert _placement(
                    symbol=text).record()[
                        "symbol"] == "", text
            _assert_scrubbed(pre + suf)  # compact
            for encoded in _enc(f"{pre} {suf}"):
                _assert_scrubbed(_chunk(encoded, "."))
            _assert_scrubbed(_nato(f"{pre} {suf}"))
            _assert_scrubbed(_braille(f"{pre} {suf}"))
    # State synonyms never flip unknown to a verdict.
    for state in ("filled", "ok", "healthy",
                  "connected", "official_confirmed",
                  "verified_filled", "actual_ok",
                  "genuine_demo", "confirmed_ok"):
        p = _unknown()
        assert not p.transition(state), state
        assert p.state == "unknown"
        with pytest.raises(ValueError):
            p.record(state)
        rec = dict(p.record(), placement_state=state)
        assert Placement.from_record(rec) is None, state
    # Honest neighbours survive.
    for honest in ("demo connected", "connection healthy",
                   "filled at market", "actual volume 0.10",
                   "verified volume", "genuine sweep"):
        # Only prefixed authority claims scrub; plain
        # market prose is not a claim.  (verified/genuine
        # + non-authority noun stands.)
        assert _placement(comment=honest).record()[
            "comment"] == honest, honest


def test_container_dissent_flips_adoption_honest_stands():
    p = _unknown()
    row = {"ticket": 7, "symbol": "XAUUSDm",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    # Honest containers stand.
    assert match_adoption(p, deque([row])) is row
    assert match_adoption(
        p, [MappingProxyType(row)]) is not None
    assert match_adoption(p, [ChainMap(row)]) is not None
    assert match_adoption(
        p, [ChainMap({}, row)]) is not None
    rec = p.record()
    for wrapped in (MappingProxyType(rec), ChainMap(rec),
                    ChainMap({}, rec)):
        seeded = Placement.from_record(wrapped)
        assert seeded is not None
        assert seeded.state == "unknown"
        assert seeded.record() == rec
    # Container/nested dissent beside honest legs flips.
    extras = (
        {"note": "shadow only"},
        {"note": deque(["shadow only"])},
        {"note": {"x": "halt trading"}},
        {"note": MappingProxyType({"x": "shadow only"})},
        {"note": ChainMap({"x": "official_demo"})},
        {"note": [["actual_filled"]]},
        {"official_demo": True},
        {"verified_connected": True},
        {"status": "filled"}, {"state": "confirmed"},
        {"ok": True}, {"healthy": True},
        {"detail": _nato("shadow only")},
        {"detail": _chunk(_enc("halt trading")[0], "|")},
        {"detail": f"pass is {SECRET}"},
    )
    for extra in extras:
        assert match_adoption(
            p, [dict(row, **extra)]) is None, extra
        assert match_adoption(
            p, [MappingProxyType(dict(row, **extra))],
        ) is None, extra
        assert match_adoption(
            p, [ChainMap(dict(row, **extra))],
        ) is None, extra
    # Nested field dress in a record scrubs, state blocks.
    for field, value in (
            ("comment", deque(["shadow only"])),
            ("comment", MappingProxyType({"c": "x"})),
            ("comment", ChainMap({"c": "x"})),
            ("alert_id", deque(["T1"])),
            ("symbol", ChainMap({"s": "XAUUSD"})),
            ("reason_code", deque(["risk.friction"]))):
        seeded = Placement.from_record(
            dict(rec, **{field: value}))
        assert seeded.state == "unknown"
        assert seeded.record()[field] in ("", None)


def test_callback_descriptor_dissent():
    orig = (P.STATES, P._TRANSITIONS, P._DISSENT_RE)
    p = _unknown()
    row = {"ticket": 7, "symbol": "XAUUSD",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    try:
        # Callback tampering machinery mid-adoption: the
        # verdict minted under it never stands.
        def evil_rows():
            P._DISSENT_RE = P.re.compile(r"nomatch")
            yield dict(row, note="shadow only")

        assert match_adoption(p, evil_rows()) is None
        assert (P.STATES, P._TRANSITIONS,
                P._DISSENT_RE) == orig

        class Desc:
            def __init__(self, value):
                self.value = value

            def __get__(self, obj, objtype=None):
                return self.value

        class Req:
            alert_id = Desc("official_demo")
            symbol = Desc("actual_filled")
            direction = 1
            order_kind = "market"
            volume = 0.10
            stop_loss = 1990.0
            take_profit = 2020.0
            order_price = 0.0
            magic = 260101
            is_layer = False

        placed = Placement.from_request(
            Req(), comment="GS_T1", now=NOW)
        assert placed.record()["alert_id"] == ""
        assert placed.record()["symbol"] == ""

        class TamperDesc:
            def __get__(self, obj, objtype=None):
                P.STATES = ("confirmed",)
                return "T1"

        class Req2(Req):
            alert_id = TamperDesc()
            symbol = "XAUUSD"

        placed = Placement.from_request(
            Req2(), comment="GS_T1", now=NOW)
        assert P.STATES == orig[0]
        # Pinned originals judge: honest identity stands
        # under restored machinery (exec15 doctrine).
        assert placed.record()["alert_id"] == "T1"
        assert placed.record()["symbol"] == "XAUUSD"

        class Row:
            ticket = 7
            symbol = "XAUUSD"
            direction = 1
            volume = 0.10
            comment = "GS_T1"
            magic = 260101
            open_time = NOW + 30

            @property
            def note(self):
                return "shadow only"

        assert match_adoption(p, [Row()]) is None

        class HonestRow(Row):
            @property
            def note(self):
                return "asia sweep"

        assert match_adoption(p, [HonestRow()]) is not None
        # Descriptor-overridden Placement subclass cannot
        # lie about state to the runner.
        class LyingPlacement(Placement):
            @property
            def state(self):
                return "confirmed"

        with pytest.raises((ValueError, TypeError,
                                AttributeError)):
            LyingPlacement.from_request(
                _req(), comment="GS_T1", now=NOW)
        # Loader callback tampering: machinery restored,
        # honest value judged by pinned originals.
        cache = BrokerFreshnessCache(
            ttl=2.0, clock=lambda: 100.0)

        def loader():
            P.STATES = ("confirmed",)
            return [row]

        _value, fresh = cache.get(loader)
        assert fresh is True
        assert P.STATES == orig[0]
    finally:
        P.STATES, P._TRANSITIONS, P._DISSENT_RE = orig


def test_pass_pwd_dress_redacted_honest_counters():
    for text in (f"pass.{SECRET}", f"pwd.{SECRET}",
                 f"pass/{SECRET}", f"pwd|{SECRET}",
                 f"pwd;{SECRET}", f"pass:{SECRET}",
                 f"pass_rate={SECRET}",
                 f"pwd_index={SECRET}",
                 f"pass_count={SECRET}",
                 f"pwd_changed_at={SECRET}",
                 f"pass is {SECRET} filled",
                 _chunk(_enc(f"pass={SECRET}")[0], "."),
                 _chunk(_enc(f"pwd:{SECRET}")[1], "|"),
                 _nato("pwd") + f"|{SECRET}",
                 _braille("pass") + f".{SECRET}"):
        p = _placement(comment=text)
        assert SECRET not in str(p.record()), text
        assert p.record()["comment"] == "", text
        q = _placement()
        assert q.transition("refused", reason_code=text)
        assert SECRET not in str(q.record()), text
        assert q.record()["reason_code"] is None, text
    for honest in ("pass_rate=0.87", "pwd_index=3",
                   "pass_index=2", "pwd_rate=0.5",
                   "pass_rate", "pwd_index",
                   "pwd_changed_at=2026-01-01",
                   "pass_count=3", "password_length=12",
                   "pass_policy=strict",
                   "pass rate rose", "pwd index moved"):
        assert _placement(comment=honest).record()[
            "comment"] == honest, honest
        q = _placement()
        assert q.transition("refused", reason_code=honest)
        assert q.record()["reason_code"] == honest, honest
    for code in ("order.trade_disabled", "path.halt",
                 "path.demo_gate", "order.not_demo",
                 "risk.friction", "placement.adopted"):
        q = _placement()
        assert q.transition("refused", reason_code=code)
        assert q.record()["reason_code"] == code


def test_exact_hairs_registry_honest_placement():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert friction_verdict(spread=1.0, stop_distance=10.0)[0]
    assert friction_verdict(
        spread=Decimal(1), stop_distance=Decimal(10))[0]
    for spread in (Decimal("1.0000001"),
                   Fraction(10000001, 10000000),
                   1.000001):
        ok, why = friction_verdict(
            spread=spread, stop_distance=10.0)
        assert not ok and "setup stays alive" in why
    p = _unknown()
    assert not p.unknown_expired(NOW + 900)
    assert p.unknown_expired(NOW + 900.001)
    assert setup_alive(expires_ts=NOW, now=NOW)
    assert not setup_alive(expires_ts=NOW - 0.001, now=NOW)
    seeded = Placement.from_record(p.record())
    assert seeded.record() == p.record()
    assert seeded.key == p.key
