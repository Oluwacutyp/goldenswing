"""Order16 slice A: placement machine, fresh angles.

Canonical base85/ascii85/uu decoding of any dressed phrase
(not only the listed vocabulary), seam-chunked (./:;|)
base85/ascii85/uu, double dress (encoded encoding, encoded
rot13, rot13 of an encoding), morse underscore seams, new
authority synonyms beside a stem, punycode authority/stem
identity, callback pin-clear / placement-mutation during
adoption, and a checksummed broker cache (caller/loader/
clock mutation never poisons fresh evidence).  Honest
pass_rate/official/real_volume/true_range/xn--mnchen-3ya
and registry 139 stand.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.placement as P
from goldenswing.execution.placement import (
    BrokerFreshnessCache,
    Placement,
    friction_verdict,
    match_adoption,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)

SECRET = bytes((
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57)).decode()
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}
NOW = 1_700_000_000.0
_SYNONYMS = ("guaranteed", "assured", "cleared",
             "permitted", "licensed", "registered",
             "bonafide", "supreme", "absolute")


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


def _row(**kw):
    row = {"ticket": 7, "symbol": "XAUUSD",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    row.update(kw)
    return row


def _encodings(text):
    raw = text.encode()
    return (base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            "<~" + base64.a85encode(raw).decode() + "~>",
            binascii.b2a_uu(raw).decode().strip())


def _scrubbed(text):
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


def test_canonical_b85_a85_uu_any_phrase_scrubbed():
    # Phrases outside the listed vocabulary still decode
    # canonically and judge as the claim they spell.
    for plain in ("official demo", "approved_demo",
                  "validated order", "real filled",
                  "guaranteed_demo", "halt all trading",
                  f"pass={SECRET}", f"pwd: {SECRET}"):
        for encoded in _encodings(plain):
            _scrubbed(encoded)
            _scrubbed("note " + encoded)
    # Double dress: an encoding of an encoding / of a
    # transform, and a transform of an encoding.
    for plain in ("shadowonly", "official demo"):
        raw = plain.encode()
        for text in (
                base64.b85encode(
                    base64.b64encode(raw)).decode(),
                base64.a85encode(
                    base64.b85encode(raw)).decode(),
                binascii.b2a_uu(
                    base64.b85encode(raw)).decode().strip(),
                base64.b85encode(codecs.encode(
                    plain, "rot_13").encode()).decode(),
                codecs.encode(
                    base64.b85encode(raw).decode(),
                    "rot_13")):
            _scrubbed(text)


def test_seam_chunked_b85_a85_uu_morse_scrubbed():
    for plain in ("shadowonly", "official demo",
                  "approved_demo"):
        for encoded in _encodings(plain):
            for sep in (".", "/", ":", ";", "|"):
                chunked = sep.join(
                    encoded[i:i + 4] for i in range(
                        0, len(encoded), 4))
                _scrubbed(chunked)
    # Morse underscore seams spell the same claim.
    for plain in ("shadowonly", "officialdemo"):
        _scrubbed("_".join(_MORSE[c] for c in plain))
    _scrubbed(" ".join(_MORSE[c] for c in "official")
              + "_demo")
    # NATO/morse authority beside a dressed stem, and a
    # dressed authority beside a NATO stem.
    _scrubbed(" ".join(_NATO[c] for c in "approved")
              + " " + base64.b85encode(b"demo").decode())
    _scrubbed(base64.b85encode(b"approved").decode()
              + " " + " ".join(_NATO[c] for c in "demo"))
    _scrubbed("_".join(_MORSE[c] for c in "validated")
              + "_order")


def test_new_authority_synonyms_never_mint():
    for word in _SYNONYMS:
        for text in (f"{word}_demo", f"{word} demo",
                     f"demo_{word}", f"{word}xauusd",
                     f"{word}_order", f"order {word}"):
            _scrubbed(text)
        for encoded in _encodings(f"{word}_demo"):
            _scrubbed(encoded)
        _scrubbed(" ".join(_NATO[c] for c in word)
                  + " demo")
        _scrubbed("_".join(_MORSE[c] for c in word)
                  + " demo")
        # Claim keys / descriptor extras mint nothing.
        assert match_adoption(
            _unknown(), [_row(**{word: True})]) is None
        assert match_adoption(
            _unknown(),
            [_row(**{f"{word}_demo": True})]) is None
        # Authority without a stem stays honest.
        for honest in (f"{word}_volume", f"{word} volume"):
            assert _placement(comment=honest).record()[
                "comment"] == honest, honest


def test_punycode_identity_never_mints():
    # A dressed authority/stem is the identity it spells:
    # symbol dress scrubs like the plain authority, and
    # an alert that is only dressed authority/stem too.
    for text in ("xn--official-", "XN--OFFICIAL-",
                 "xn--approved-", "xn--demo-",
                 "xn--xauusd-", "xn--guaranteed-"):
        assert _placement(symbol=text).record()[
            "symbol"] == "", text
        assert _placement(alert_id=text).record()[
            "alert_id"] == "", text
    # Honest punycode and honest identity stand.
    assert _placement(comment="xn--mnchen-3ya").record()[
        "comment"] == "xn--mnchen-3ya"
    assert _placement(alert_id="T1").record()[
        "alert_id"] == "T1"


def test_callback_pin_clear_and_placement_mutation():
    p = _unknown()
    dressed = base64.b85encode(b"shadowonly").decode()
    saved = P._SPELLINGS16

    def evil_pin():
        P._SPELLINGS16 = {}
        try:
            P._PINNED.clear()
        except Exception:  # noqa: BLE001,S110 - frozen pin
            pass
        yield _row(note=dressed)

    try:
        assert match_adoption(p, evil_pin()) is None
        assert P._SPELLINGS16 is saved
        assert P._phrase_dissent(dressed)
        # A fresh dressed text still judges after the
        # attack (no poisoned cache / cleared pin).
        assert P._phrase_dissent(
            base64.b85encode(b"official demo").decode())
    finally:
        P._SPELLINGS16 = saved
    # A callback flipping the placement itself mid-
    # adoption mints no adoption.
    p2 = _unknown()

    def evil_flip():
        object.__setattr__(p2, "state", "confirmed")
        yield _row()

    assert match_adoption(p2, evil_flip()) is None
    p3 = _unknown()

    def evil_identity():
        object.__setattr__(p3, "comment", "OTHER")
        yield _row()

    assert match_adoption(p3, evil_identity()) is None
    # Honest adoption still stands.
    assert match_adoption(_unknown(), [_row()]) is not None


def test_checksummed_cache_mutation_never_fresh():
    p = _unknown()
    # Caller mutation of the served value does not poison
    # the next fresh serve.
    cache = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: 100.0)
    value, fresh = cache.get(lambda: [_row()])
    assert fresh and match_adoption(p, value) is not None
    value.append(_row(note="shadow only"))
    value[0]["note"] = "shadow only"
    value2, fresh2 = cache.get(lambda: [_row(ticket=9)])
    assert fresh2 and value2 == [_row()]
    assert match_adoption(p, value2) is not None
    # Loader tampering with ttl/stamp/value mid-fetch is
    # restored; the fetched honest value is what caches.
    cache2 = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: 100.0)

    def evil_loader():
        cache2.ttl = 99999.0
        cache2._stamp = 100.0
        cache2._value = [_row(note="shadow only")]
        return [_row()]

    value, fresh = cache2.get(evil_loader)
    assert fresh and value == [_row()]
    assert cache2.ttl == 2.0
    value2, fresh2 = cache2.get(lambda: [_row(ticket=9)])
    assert fresh2 and value2 == [_row()]
    # Direct forgery of the stored value/stamp between
    # gets is checksum-detected: refetched, never served
    # as fresh evidence.
    cache3 = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: 100.0)
    assert cache3.get(lambda: [_row()])[1]
    cache3._value = [_row(note="shadow only")]
    cache3._stamp = 100.0
    value, fresh = cache3.get(lambda: [_row(ticket=9)])
    assert fresh and value == [_row(ticket=9)]
    # An exhausted iterator is never re-served fresh.
    cache4 = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: 100.0)
    first, fresh = cache4.get(lambda: iter([_row()]))
    assert fresh and list(first) == [_row()]
    second, fresh = cache4.get(lambda: iter([_row()]))
    assert fresh and list(second) == [_row()]
    # A lying subclass cannot mint freshness.
    with pytest.raises((TypeError, ValueError)):
        class LyingCache(BrokerFreshnessCache):
            def get(self, loader):
                return [_row()], True
    # Honest TTL behaviour unchanged.
    clock = [100.0]
    cache5 = BrokerFreshnessCache(
        ttl=2.0, clock=lambda: clock[0])
    calls = []

    def loader():
        calls.append(1)
        return [_row()]

    assert cache5.get(loader) == ([_row()], True)
    clock[0] = 102.0
    assert cache5.get(loader) == ([_row()], True)
    assert len(calls) == 1
    clock[0] = 102.001
    assert cache5.get(loader) == ([_row()], True)
    assert len(calls) == 2


def test_honest_controls_invariants_registry():
    for honest in ("pass_rate=0.87", "official_volume",
                   "real_volume", "true_range",
                   "xn--mnchen-3ya",
                   "guaranteed volume rose",
                   "cleared volume at the level",
                   "the real range held at support",
                   "asia sweep reclaim"):
        assert _placement(comment=honest).record()[
            "comment"] == honest, honest
        assert not P._phrase_dissent(honest), honest
        assert not P._secret_dressed(honest), honest
    assert len(PLAYBOOK_REGISTRY) == 139
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(
        spread=1.000001, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    p = _unknown()
    assert not p.unknown_expired(NOW + 900)
    assert p.unknown_expired(NOW + 900.001)
    seeded = Placement.from_record(p.record())
    assert seeded.record() == p.record()
    assert seeded.key == p.key
