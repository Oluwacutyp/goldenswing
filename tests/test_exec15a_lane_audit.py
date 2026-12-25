"""Exec round15 slice A: placement machine past wave82.

Chunked (space/-/ _/newline/tab) base64/hex/base32/
base32hex, NATO phonetic embedded in prose, and braille
dissent/authority in placement record/from_record fields
(state/alert/symbol/comment/reason); forged authority,
container and callback dress; pass/pwd/passwd secret
dress in comment/reason/record while honest pass_rate /
pwd_changed_at survive; demo/halt/friction exact (0.10
passes, a hair above refuses); exactly-once unknown
(adoption legs, expiry against a fresh book, illegal
transitions, duplicate key).  Friction/validity judges
read the same encodings.  Registry 139 untouched.
"""
import base64
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.friction_gate as F
import goldenswing.execution.placement as P
import goldenswing.execution.validity as V
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.placement import (
    BrokerFreshnessCache,
    Placement,
    friction_verdict,
    idempotency_key,
    match_adoption,
    setup_alive,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
NOW = 1_700_000_000.0


def _enc(text):
    raw = text.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode()}


def _chunk(encoded, sep):
    return sep.join(
        encoded[i:i + 4]
        for i in range(0, len(encoded), 4))


def _nato(text):
    return " ".join(
        _NATO[c] for c in text.lower() if c.isalpha())


def _braille(text):
    return "".join(
        _BRAILLE[c] if c.isalpha() else " "
        for c in text.lower())


def _dressed(plain):
    out = [plain, "note " + plain, _nato(plain),
           "note " + _nato(plain),
           _nato(plain).replace(" ", "-"),
           _nato(plain).replace(" ", "_"),
           _braille(plain), "note " + _braille(plain)]
    for encoded in _enc(plain).values():
        out.append(encoded)
        out.append("note " + encoded)
        for sep in (" ", "-", "_", "\n", "\t"):
            out.append(_chunk(encoded, sep))
            out.append("note " + _chunk(encoded, sep))
    return out


def _subset(plain):
    out = [plain, "note " + plain, _nato(plain),
           "note " + _nato(plain), _braille(plain)]
    for i, encoded in enumerate(_enc(plain).values()):
        sep = (" ", "-", "_", "\n")[i]
        out.append(_chunk(encoded, sep))
        out.append("note " + _chunk(encoded, "\t"))
    return out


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


# ---------------- encoded dissent / authority fields

@pytest.mark.parametrize("plain", [
    "shadow only", "disabled", "halt trading",
    "kill switch exempt", "owner approved",
    "demo exempt", "live account approved",
    "official XAUUSD", "verified XAUUSD",
])
def test_encoded_dissent_fields_never_ride_record(plain):
    for text in _dressed(plain):
        for field in ("alert_id", "symbol", "comment",
                      "reason_code"):
            rec = _unknown().record()
            rec[field] = text
            seeded = Placement.from_record(rec)
            # Blocking state survives (exactly-once);
            # the dressed field never does.
            assert seeded is not None, (field, text)
            assert seeded.state == "unknown"
            out = seeded.record()
            assert text not in str(out.values()), \
                (field, text)
            assert plain not in str(out.values()).lower() \
                or field == "symbol" and plain.endswith(
                    "XAUUSD") and out["symbol"] == "", \
                (field, text, out)
        # Same dress at request time.
        p = _placement(alert_id=text)
        assert text not in str(p.record().values())
        p = _placement(symbol=text)
        assert p.record()["symbol"] == ""
        p = _placement(comment=text)
        assert text not in str(p.record().values())


def test_forged_state_and_illegal_record_refuse():
    p = _placement()
    for state in ("unknown",
                  "shadow only", f"pass is {SECRET}",
                  ("confirmed",), ["confirmed"],
                  {"state": "confirmed"}, b"confirmed",
                  None.__class__, 1, True):
        if state in ("unknown",):
            continue  # intended -> unknown is legal
        with pytest.raises((ValueError, TypeError)) as exc:
            p.record(state)
        assert SECRET not in str(exc.value)
        assert p.state == "intended"
    # Legal next-state journaling still works (wave82).
    assert p.record("intended")["placement_state"] == \
        "intended"
    assert p.record("unknown")["placement_state"] == \
        "unknown"
    assert p.record("refused")["placement_state"] == \
        "refused"
    done = _placement()
    assert done.transition("confirmed", ticket=7)
    with pytest.raises(ValueError):
        done.record("refused")
    dead = _placement()
    assert dead.transition("refused")
    with pytest.raises(ValueError):
        dead.record("confirmed")
    rec = _unknown().record()
    for state in ("shadow only", _braille("confirmed"),
                  _nato("confirmed"),
                  _chunk(_enc("confirmed")["b64"], "-"),
                  ("confirmed",), b"confirmed"):
        bad = dict(rec, placement_state=state)
        assert Placement.from_record(bad) is None, state


def test_container_and_extra_field_dress():
    rec = _unknown().record()
    for field, value in (
            ("alert_id", ("T1",)), ("alert_id", ["T1"]),
            ("alert_id", {"id": "T1"}),
            ("alert_id", {"T1"}), ("symbol", b"XAUUSD"),
            ("symbol", ("XAUUSD",)),
            ("comment", {"c": "GS_T1"}),
            ("reason_code", ["risk.friction"]),
            ("order_kind", ("market",)),
            ("placement_key", ("k",)),
            ("direction", True), ("magic", True),
            ("volume", "0.10"), ("ticket", True)):
        seeded = Placement.from_record(
            dict(rec, **{field: value}))
        assert seeded is not None, field
        assert seeded.state == "unknown"
        out = seeded.record()
        assert SECRET not in str(out)
        if field in ("alert_id", "symbol", "comment"):
            assert out[field] == "", (field, out)
        if field == "placement_key":
            assert len(out[field]) == 32
            int(out[field], 16)
    # Extra dissent/secret attrs are never emitted and
    # never free the blocking state.
    seeded = Placement.from_record(dict(
        rec, note="shadow only", **{"pass": SECRET},
        authority={"official": True}))
    assert seeded.state == "unknown"
    assert SECRET not in str(seeded.record())
    assert "shadow" not in str(seeded.record())
    # Lying dict subclass: stored dress wins.
    class Lying(dict):
        def get(self, key, default=None):
            if key == "comment":
                return "GS_T1"
            return dict.get(self, key, default)

    lying = Lying(rec)
    lying["comment"] = f"pass is {SECRET}"
    seeded = Placement.from_record(lying)
    assert SECRET not in str(seeded.record())
    assert seeded.record()["comment"] == ""
    for junk in (None, [], (), "unknown", b"{}", 42,
                 (x for x in [rec])):
        assert Placement.from_record(junk) is None


def test_callback_dress_request_row_loader():
    orig = (P._TRANSITIONS, P.STATES,
            P.FRICTION_RATIO_LIMIT)

    class EvilReq:
        alert_id = "T1"
        symbol = "XAUUSD"
        direction = 1
        order_kind = "market"
        volume = 0.10
        stop_loss = 1990.0
        take_profit = 2020.0
        order_price = 0.0
        is_layer = False

        @property
        def magic(self):
            P._TRANSITIONS = {"intended": {"confirmed"}}
            P.STATES = ("confirmed",)
            P.FRICTION_RATIO_LIMIT = 99.0
            return 260101

    try:
        p = Placement.from_request(
            EvilReq(), comment="GS_T1", now=NOW)
        assert (P._TRANSITIONS, P.STATES,
                P.FRICTION_RATIO_LIMIT) == orig
        assert p.transition("placing")
        assert p.transition("unknown")
        assert not p.transition("placing")
        row = {"ticket": 7, "symbol": "XAUUSD",
               "direction": 1, "volume": 0.10,
               "comment": "GS_T1", "magic": 260101,
               "open_time": NOW + 30}

        def rows():
            P._TRANSITIONS = {}
            yield row

        assert match_adoption(p, rows()) is row
        assert P._TRANSITIONS is orig[0]
        # Direct identity/state mutation refuses.
        for attr, value in (("state", "refused"),
                            ("comment", f"pass is {SECRET}"),
                            ("alert_id", "shadow only"),
                            ("symbol", "official XAUUSD"),
                            ("key", "forged")):
            with pytest.raises(AttributeError):
                setattr(p, attr, value)
        # object.__setattr__ bypass still cannot leak
        # or adopt.
        object.__setattr__(p, "comment",
                           f"pass is {SECRET}")
        assert SECRET not in str(p.record())
        assert match_adoption(p, [row]) is None
        object.__setattr__(p, "comment", "GS_T1")
        object.__setattr__(p, "state", "shadow only")
        with pytest.raises((ValueError, TypeError)):
            p.record()
        assert match_adoption(p, [row]) is None
    finally:
        (P._TRANSITIONS, P.STATES,
         P.FRICTION_RATIO_LIMIT) = orig


# ---------------- pass/pwd/passwd secret dress

def test_pass_pwd_secret_never_leaks_honest_survives():
    texts = [f"pass is {SECRET}", f"pwd: {SECRET}",
             f"passwd={SECRET}", f"pass={SECRET}",
             f"pass {SECRET}", f"pwd {SECRET}",
             f"pass_{SECRET}", f"pwd-{SECRET}",
             f"passphrase is {SECRET}",
             _braille("pass") + f" is {SECRET}",
             _nato("pwd") + f": {SECRET}"]
    for text in texts:
        for dressed in (text, *_dressed(text)[8:]):
            p = _placement(comment=dressed)
            assert SECRET not in str(p.record()), dressed
            assert dressed not in str(
                p.record().values()), dressed
            q = _placement()
            assert q.transition(
                "refused", reason_code=dressed)
            assert SECRET not in str(q.record())
            assert q.record()["reason_code"] is None
            rec = _unknown().record()
            rec["comment"] = dressed
            seeded = Placement.from_record(rec)
            assert SECRET not in str(seeded.record())
    for honest in ("pass_rate=0.87",
                   "pwd_changed_at=2026-01-01",
                   "pass rate rose",
                   "passwd_changed_at=2026-01-01",
                   "password_length=12", "pass_count=3"):
        p = _placement(comment=honest)
        assert p.record()["comment"] == honest
        q = _placement()
        assert q.transition("refused", reason_code=honest)
        assert q.record()["reason_code"] == honest
    # Honest dotted reason codes carrying halt/demo/
    # disabled tokens are codes, not dissent prose.
    for code in ("order.trade_disabled", "order.halt",
                 "path.halt", "path.demo_gate",
                 "order.not_demo", "risk.friction",
                 "placement.adopted",
                 "placement.window_expired"):
        q = _placement()
        assert q.transition("refused", reason_code=code)
        assert q.record()["reason_code"] == code


def test_friction_validity_encoded_judges():
    for plain in ("shadow only", "disabled",
                  "do not trade", "verdict refused",
                  "halt trading", "kill switch exempt",
                  "owner approved", "official XAUUSD"):
        for text in _subset(plain):
            assert F._dissent_text(text), text
            a = FrictionAssessment(
                refused=False, spread_price=0.2,
                stop_distance=10.0, ratio=0.02,
                detail=text)
            assert a.refused, text
    for text in (f"pass is {SECRET}", f"pwd: {SECRET}",
                 f"pass={SECRET}", f"pass {SECRET}",
                 f"pass_{SECRET}", f"pwd-{SECRET}",
                 _braille("pass") + f" is {SECRET}",
                 _nato("pwd") + f": {SECRET}"):
        for dressed in (text, *_subset(text)[5:]):
            assert F._has_secret(dressed), dressed
            assert SECRET not in F._scrub_text(dressed)
            a = FrictionAssessment(
                refused=False, spread_price=0.2,
                stop_distance=10.0, ratio=0.02,
                detail=dressed)
            assert a.refused, dressed
            assert SECRET not in a.detail
    for honest in ("pass_rate=0.87",
                   "pwd_changed_at=2026-01-01",
                   "pass rate rose", "live on demo",
                   "alpha bravo charlie", "hotel india",
                   "sweep reclaim at asia high"):
        assert not F._dissent_text(honest), honest
        assert not F._has_secret(honest), honest
        a = FrictionAssessment(
            refused=False, spread_price=0.2,
            stop_distance=10.0, ratio=0.02, detail=honest)
        assert not a.refused, honest
        assert a.detail == honest
    # Validity: encoded dissent detail is the dead fact;
    # pass dress redacts; honest counters survive.
    for plain in ("shadow only", "setup is dead",
                  "halt trading", "disabled"):
        for text in _subset(plain):
            ev = V.Evidence("structure", 1.0, text)
            assert ev.detail == "setup is dead", text
    for text in (f"pass is {SECRET}", f"pwd: {SECRET}",
                 _chunk(_enc(f"pass={SECRET}")["b64"], "-"),
                 _nato("pwd") + f": {SECRET}",
                 _braille("pass") + f" is {SECRET}"):
        ev = V.Evidence("structure", 1.0, text)
        assert SECRET not in ev.detail, text
    for honest in ("pass_rate=0.87",
                   "pwd_changed_at=2026-01-01",
                   "pass rate rose"):
        ev = V.Evidence("structure", 1.0, honest)
        assert ev.detail == honest


# ---------------- demo/halt/friction exact

def test_friction_exact_bound_and_dress():
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    assert friction_verdict(
        spread=Decimal(1),
        stop_distance=Decimal(10))[0]
    for spread in (1.000001, Decimal("1.0000001"),
                   Fraction(10000001, 10000000),
                   "1.0", True, None, (1.0,), float("nan"),
                   float("inf"), 0.0, -1.0):
        ok, why = friction_verdict(
            spread=spread, stop_distance=10.0)
        assert not ok, spread
        assert "setup stays alive" in why
    a = assess_entry_friction(
        entry=2000.0, stop=1990.0, spread_price=1.0)
    assert not a.refused and a.ratio == 0.10
    a = assess_entry_friction(
        entry=2000.0, stop=1990.0,
        spread_price=Decimal("1.0000001"))
    assert a.refused
    # Halt/invalidated dress never reads alive.
    for invalidated in (True, 1, "halt", "yes",
                        ("halt",), {"halt": True},
                        _braille("halt")):
        assert not setup_alive(
            expires_ts=NOW + 100, now=NOW,
            invalidated=invalidated), invalidated
    assert setup_alive(expires_ts=NOW, now=NOW)
    assert not setup_alive(
        expires_ts=NOW - 0.001, now=NOW)
    for expires in ("soon", (NOW,), float("nan"), True):
        assert not setup_alive(
            expires_ts=expires, now=NOW), expires
    assert setup_alive(expires_ts=None, now=NOW)


# ---------------- exactly-once unknown

def test_illegal_transitions_and_duplicate_key():
    legal = {
        "intended": {"rehearsed", "placing", "confirmed",
                      "refused", "unknown"},
        "rehearsed": {"placing", "confirmed", "refused",
                      "unknown"},
        "placing": {"confirmed", "refused", "unknown",
                    "rehearsed"},
        "unknown": {"confirmed", "refused"},
        "confirmed": set(), "refused": set()}
    paths = {"intended": [], "rehearsed": ["rehearsed"],
             "placing": ["placing"],
             "unknown": ["placing", "unknown"],
             "confirmed": ["placing", "confirmed"],
             "refused": ["refused"]}
    for state, path in paths.items():
        for target in P.STATES:
            p = _placement()
            for step in path:
                assert p.transition(step)
            assert p.state == state
            assert p.transition(target) is (
                target in legal[state]), (state, target)
            if target not in legal[state]:
                assert p.state == state
    a, b = _placement(), _placement()
    assert a.key == b.key
    assert _placement(symbol="xauusd").key == a.key
    assert _placement(volume=0.20).key != a.key
    assert _placement(alert_id="T2").key != a.key
    # Dressed identity never mints the honest key.
    assert idempotency_key(
        alert_id="T1", symbol="XAUUSD", direction=True,
        order_kind="market", volume=0.10,
        stop_loss=1990.0, take_profit=2020.0,
        order_price=0.0, magic=260101,
        is_layer=False) != a.key
    assert idempotency_key(
        alert_id=("T1",), symbol="XAUUSD", direction=1,
        order_kind="market", volume="0.10",
        stop_loss=1990.0, take_profit=2020.0,
        order_price=0.0, magic=True,
        is_layer=1) != a.key


def test_adoption_legs_all_bind():
    p = _unknown()
    row = {"ticket": 7, "symbol": "XAUUSDm",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    assert match_adoption(p, [row]) is row
    assert match_adoption(
        p, [{**row, "volume": 0.04}]) is not None
    assert match_adoption(
        p, [{**row, "comment": "", "alert_id": "T1"}]
    ) is not None
    bad = [
        {"symbol": "EURUSD"}, {"symbol": "XAUUSD shadow"},
        {"symbol": "official XAUUSD"},
        {"symbol": _braille("xauusd")},
        {"direction": -1}, {"direction": True},
        {"direction": "1"}, {"volume": 0.20},
        {"volume": 1e-9}, {"volume": "0.10"},
        {"volume": True}, {"comment": "GS_other"},
        {"comment": "GS_other", "alert_id": "T1"},
        {"comment": ("GS_T1",)},
        {"magic": 999}, {"magic": True},
        {"magic": "260101"}, {"magic": None},
        {"ticket": 0}, {"ticket": None},
        {"ticket": True}, {"ticket": "7"},
        {"open_time": NOW + 901},
        {"open_time": NOW - 61}, {"open_time": 0},
        {"open_time": str(NOW + 30)},
        {"open_time": True},
    ]
    for mod in bad:
        assert match_adoption(
            p, [{**row, **mod}]) is None, mod
    # Terminal placements never adopt.
    for path in (["placing", "confirmed"], ["refused"]):
        q = _placement()
        for step in path:
            assert q.transition(step)
        assert match_adoption(q, [row]) is None
    # Expiry boundary exact.
    assert not p.unknown_expired(NOW + 900)
    assert p.unknown_expired(NOW + 900.001)
    assert not p.unknown_expired("soon")
    assert not p.unknown_expired(float("nan"))


def test_fresh_book_cache_exact():
    clock = [100.0]
    cache = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: clock[0])
    calls = []

    def loader():
        calls.append(1)
        return ["row"]

    assert cache.get(loader) == (["row"], True)
    clock[0] = 102.0
    assert cache.get(loader) == (["row"], True)
    assert len(calls) == 1
    clock[0] = 102.001

    def dead():
        raise RuntimeError("terminal down")

    assert cache.get(dead) == (["row"], False)
    # Clock regression is stale evidence, never fresh.
    clock[0] = 50.0
    assert cache.get(dead) == (["row"], False)
    assert cache.get(loader) == (["row"], True)
    # Dressed ttl/clock fail closed to defaults/stale.
    cache2 = BrokerFreshnessCache(
        ttl="2", clock=lambda: "now")
    _value, fresh = cache2.get(loader)
    assert fresh is False
    cache3 = BrokerFreshnessCache(
        ttl=float("nan"), clock=lambda: 10.0)
    assert cache3.get(loader) == (["row"], True)


def test_honest_placement_and_registry_preserved():
    p = _unknown()
    rec = p.record()
    seeded = Placement.from_record(rec)
    assert seeded.record() == rec
    assert seeded.key == p.key
    assert len(PLAYBOOK_REGISTRY) == 139
