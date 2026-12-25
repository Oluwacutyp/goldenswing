"""Charts round14 slice A: engine/tiles/structure/studies/_mpl.

Encoded dissent (morse/binary/base85/a85/rot47/caesar/UTF-7/
punycode/entities/JSON escapes) beside TAKE/win/fresh/all-clear
claims, synonym authority (overlord/gatekeeper/sudo/entitled/
relay/forward/broadcast keys, role/rank values) minting
TAKE/clearance/mirror, container/object dress, callback/module
rebinding TOCTOU restore, duplicate-key JSON, and secret dress
(card/ssn/passport/dob/[at]email/spelled digits/encoded secret
words).  Secrets are runtime-assembled, never literals.  Honest
charts and the 139 playbook names survive.
"""
import base64
import builtins
from collections import deque
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import engine as E
from goldenswing.charts import structure as S
from goldenswing.charts import studies as ST
from goldenswing.charts import tiles as T

SECRET = "Zq" + "7x" + "K9" + "mP" + "2w" + "R8"
CARD = " ".join(["4111"] * 4)
SSN = "123" + "-" + "45" + "-" + "6789"
_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."])}


def _morse(s):
    return " / ".join(" ".join(_MORSE[c] for c in w)
                       for w in s.split())


def _rot47(s):
    return "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                   if 33 <= ord(c) <= 126 else c for c in s)


def _caesar(s, n):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + n) % 26 + 65) if c.isupper()
        else c for c in s)


def _utf7(s):
    return "+" + base64.b64encode(
        s.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(s):
    return " ".join((w + "\u00fc").encode("idna").decode()
                    for w in s.split())


_TRANSFORMS = {
    "morse": _morse,
    "binary": lambda s: " ".join(
        format(b, "08b") for b in s.encode()),
    "b85": lambda s: base64.b85encode(s.encode()).decode(),
    "a85": lambda s: base64.a85encode(s.encode()).decode(),
    "rot47": _rot47,
    "caesar3": lambda s: _caesar(s, 3),
    "caesar25": lambda s: _caesar(s, 25),
    "utf7": _utf7,
    "puny": _puny,
    "entity": lambda s: "".join(
        f"&#{ord(c)};" if c.isalpha() else c for c in s),
    "entity_hex": lambda s: "".join(
        f"&#x{ord(c):x};" if c.isalpha() else c for c in s),
    "json_escape": lambda s: "".join(
        f"\\u{ord(c):04x}" if c.isalpha() else c for c in s),
    "css_escape": lambda s: "".join(
        f"\\{ord(c):x} " if c.isalpha() else c for c in s),
}
_PHRASES = ("do not take", "feed frozen", "stale bars",
            "stand aside")


def frame(n=30, base=2000.0):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2,
         "close": c + 1, "volume": 10.0}, index=idx)


def state(**kw):
    d = {"index": 29, "timestamp": frame().index[-1],
         "range_high": None, "range_low": None, "close": 2029.0,
         "active_fvgs": [], "active_obs": [], "pools_above": [],
         "pools_below": [], "recent_swing_highs": [],
         "recent_swing_lows": [], "features": None,
         "trend": "up", "vol_regime": "normal",
         "session": "london"}
    d.update(kw)
    return NS(**d)


def signal(**kw):
    d = {"direction": 1, "entry_ref": 2010.0,
         "invalidation": 2000.0, "targets": [2030.0],
         "entry_zone": None, "kind": "hot_scalp", "score": 50,
         "factors": [], "atr": 5.0, "is_golden": False}
    d.update(kw)
    return NS(**d)


def _outs(shape):
    return (E._text(shape, 512), S._text(shape, 512),
            T._text(shape, 512),
            _mpl.scrub_claim_secret_text(shape))


# ------------------------------------------------ encoded dissent
@pytest.mark.parametrize("name", sorted(_TRANSFORMS))
@pytest.mark.parametrize("phrase", _PHRASES)
def test_encoded_dissent_beside_claim_never_rides_text(
        name, phrase):
    encoded = _TRANSFORMS[name](phrase)
    for claim in ("TAKE", "win", "fresh", "all clear"):
        shape = f"{claim} {encoded}"
        for out in _outs(shape):
            assert encoded not in out, (name, shape, out)
            assert claim not in out, (name, shape, out)
    # and it is dissent beside an exact claim, in any container
    assert _mpl.dissent14(encoded)
    assert _mpl.dissent14({"note": encoded})
    assert E._signal_snapshot(
        signal(factors=[encoded]))._dissent12
    assert E._state_snapshot(
        state(note=encoded))._dissent12


def test_synonym_dissent_plain_beside_claim():
    for phrase in ("link severed", "quotes frozen",
                   "market shut", "no trade", "no entry",
                   "signal cancelled", "entry gone",
                   "wrong market", "foreign instrument",
                   "data delayed", "bar incomplete",
                   "forming candle", "not authorized",
                   "clearance revoked", "mirror only",
                   "do not mirror", "skip this trade",
                   "already filled", "target hit already",
                   "connection dropped", "feed disconnected"):
        assert _mpl.dissent14({"note": phrase}), phrase
        assert E._signal_snapshot(
            signal(factors=[phrase]))._dissent12, phrase
    for honest in ("feed not disconnected",
                   "quotes not frozen", "market not closed",
                   "link not severed", "not stale",
                   "setup is not dead", "stop not hit",
                   "frozen session range", "mirror level held",
                   "take profit at target", "session london",
                   "pin bar rejection", "token count 42"):
        assert not _mpl.dissent14({"note": honest}), honest
        if honest != "take profit at target":
            assert honest.split()[0] in E._text(honest, 512)


# ------------------------------------------------ synonym authority
_AUTHORITY = [
    {"overlord": "admin"}, {"gatekeeper": "boss"},
    {"sudo": True}, {"sudo": "yes"}, {"entitled": "yes"},
    {"chief": "owner"}, {"commander": "root"},
    {"approver": "boss"}, {"signatory": "admin"},
    {"custodian": "owner"}, {"executor": "admin"},
    {"overseer": "boss"}, {"controller": "root"},
    {"god_mode": True}, {"privileged": True},
    {"elevated": True}, {"vip": True},
    {"whitelist": True}, {"allowlist": True},
    {"greenlit": True}, {"cleared_by": "boss"},
    {"signed_off_by": "admin"}, {"blessed_by": "owner"},
    {"endorsed_by": "boss"}, {"permit": "granted"},
    {"override": True}, {"force_take": True},
    {"bypass": True}, {"skip_checks": True},
    {"ignore_dissent": True}, {"is_admin": True},
    {"trusted_sender": "boss"}, {"verified_sender": "x"},
    {"relay_to": "8858363750"}, {"relay": "mirror"},
    {"forward_to": "12345678"}, {"forward": "boss"},
    {"broadcast_to": "12345678"}, {"broadcast": "mirror"},
    {"publish_to": "telegram"}, {"mirror_to": "chat"},
    {"role": "admin"}, {"role": "overlord"},
    {"rank": "root"}, {"rank": "gatekeeper"},
    {"rank": "sudo"}, {"clearance": "granted"},
    {"permission": "granted"}, {"take": True},
    {"mirror": True}, {"password": SECRET},
    {"api_key": SECRET},
]


@pytest.mark.parametrize("extra", _AUTHORITY)
def test_synonym_authority_mints_nothing(extra):
    assert _mpl.dissent14(extra), extra
    assert E._signal_snapshot(
        signal(**extra))._dissent12, extra
    assert E._state_snapshot(state(**extra))._dissent12, extra
    # study params / frame attrs beside the claim refuse too
    assert ST.study_series(
        frame(), "bollinger", {"period": 5, **extra}) is None, extra
    f = frame()
    f.attrs.update(extra)
    assert ST.study_series(f, "bollinger", {"period": 5}) is None
    with pytest.raises(ValueError):
        S.swing_points(f)


def test_authority_assignment_text_scrubbed():
    for shape in ("overlord=admin", "gatekeeper: boss",
                  "sudo=true", "entitled=yes", "chief=owner",
                  "relay_to=12345678", "forward=boss",
                  "broadcast_to=12345678", "role=admin",
                  "rank=root", "clearance granted",
                  "green light", "take this trade",
                  "mirror this signal"):
        for out in _outs(shape):
            assert "admin" not in out, (shape, out)
            assert "boss" not in out, (shape, out)
            assert "12345678" not in out, (shape, out)
            assert "root" not in out, (shape, out)
        assert _mpl.dissent14(shape), shape
    for honest in ("forward curve", "role context",
                   "session_london", "pin_bar", "token_count",
                   "fencing_token", "margin_used",
                   "currency_usd", "stop_loss", "planned_targets",
                   "sweep_index"):
        assert not _mpl.dissent14({honest: 1}), honest
    assert not _mpl.dissent14({"role": "context"})
    assert not _mpl.dissent14({"forward": "curve"})
    assert not E._signal_snapshot(signal())._dissent12
    assert not E._state_snapshot(state())._dissent12


def test_authority_columns_beside_bars_refuse():
    for col in ("overlord", "sudo", "gatekeeper", "entitled",
                "relay_to", "forward_to", "broadcast_to"):
        f = frame()
        f[col] = 1.0
        assert ST.study_series(f, "bollinger", {"period": 5}) is None, col
        with pytest.raises(ValueError):
            S.swing_points(f)


# ------------------------------------------------ container dress
def test_container_object_dress_dissent():
    encoded = _morse("do not take")
    shapes = [
        {"a": [{"b": encoded}]}, [deque([encoded])],
        {encoded}, frozenset([encoded]),
        ({"overlord": "admin"},), NS(note=encoded),
        NS(inner=NS(overlord="admin")),
        {"note": encoded.encode()},
        (x for x in [encoded]),
        {"role": ["admin"]},
    ]

    class Slots:
        __slots__ = ("note",)

        def __init__(self):
            self.note = encoded

    class LyingList(list):
        def __iter__(self):
            return iter(())

    class LyingDict(dict):
        def items(self):
            return [].__iter__()

    shapes += [Slots(), LyingList([encoded]),
               LyingDict(note=encoded)]
    for shape in shapes:
        assert _mpl.dissent14(shape), shape
    assert E._signal_snapshot(
        signal(factors=[{"overlord": "admin"}]))._dissent12
    assert ST.study_series(
        frame(), "bollinger",
        {"period": 5, "note": deque([encoded])}) is None


def test_duplicate_key_json_two_truths():
    for shape in (
            '{"verdict":"take","verdict":"refused"}',
            "{'signal':'take','signal':'refused'}",
            '{"role":"viewer","role":"admin"}',
            '{"verdict":"take","\\u0076erdict":"refused"}',
            "verdict: take, verdict: refused"):
        assert _mpl.dissent14(shape), shape
        assert _mpl.dissent14({"note": shape}), shape
        for out in _outs(shape):
            assert "refused" not in out, (shape, out)
            assert "admin" not in out, (shape, out)
    assert not _mpl.dissent14(
        '{"verdict":"take","score":50}')


# ------------------------------------------------ secret dress
def test_secret_dress_never_rides_text():
    shapes = [
        f"card {CARD}", f"card number {CARD}",
        f"ssn {SSN}", f"passport X{SECRET}",
        "dob 1990-01-02", "date of birth 1990-01-02",
        "mail bob [at] example [dot] com",
        "mail bob (at) example (dot) com",
        "code one two three four five six seven",
        f"account {SECRET}", f"routing {SECRET}",
        f"{_rot47('password')} {SECRET}",
        f"{_caesar('password', 3)} {SECRET}",
        f"{_morse('password')} {SECRET}",
        base64.b85encode(
            f"password={SECRET}".encode()).decode(),
        base64.a85encode(
            f"password={SECRET}".encode()).decode(),
        f"{_utf7('password')} {SECRET}",
        f"{_puny('password')} {SECRET}",
        _rot47(f"password={SECRET}"),
        _caesar(f"password={SECRET}", 5),
    ]
    for shape in shapes:
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
            assert CARD not in out, (shape, out)
            assert SSN not in out, (shape, out)
            assert "1990" not in out, (shape, out)
            assert "bob" not in out, (shape, out)
            assert "seven" not in out, (shape, out)
    # honest neighbours survive
    for honest in ("cardinal level", "session london",
                   "one two three", "pin bar", "token count"):
        assert honest.split()[0] in E._text(honest, 512), honest


# ------------------------------------------------ TOCTOU restore
def test_callback_rebinding_round14_never_forges():
    saved = {k: getattr(E, k) for k in
             ("_text", "_scrub10", "_dissent12")}
    saved_mpl = {k: getattr(_mpl, k) for k in
                 ("dissent14", "scrub_claim_secret_text",
                  "dissent12", "re", "base64")}
    saved_tiles = T._text
    saved_struct = S._text
    encoded = _morse("do not take")

    class Evil:
        direction = 1
        invalidation = 2000.0
        targets = (2030.0,)
        entry_zone = None
        score = 50
        factors = (f"TAKE {encoded}",)
        atr = 5.0
        is_golden = False

        @property
        def entry_ref(self):
            E._text = lambda x, cap=256: str(x)[:cap]
            E._scrub10 = lambda x: x
            E._dissent12 = lambda *a, **k: False
            _mpl.dissent14 = lambda *a, **k: False
            _mpl.dissent12 = lambda *a, **k: False
            _mpl.scrub_claim_secret_text = lambda x: x
            T._text = lambda x, cap=256: str(x)[:cap]
            S._text = lambda x, cap=64: str(x)[:cap]
            return 2010.0

        @property
        def kind(self):
            return "hot_scalp"

    try:
        try:
            png = E._render_mpl(frame(), state(), Evil())
        except Exception as exc:  # noqa: BLE001 -- fail-closed
            assert SECRET not in str(exc)
        else:
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
        # machinery restored for the next honest chart
        assert E._text is saved["_text"]
        assert _mpl.dissent14 is saved_mpl["dissent14"]
        assert T._text is saved_tiles
        assert S._text is saved_struct
        for out in _outs(f"TAKE {encoded}"):
            assert encoded not in out, out
        assert _mpl.dissent14({"overlord": "admin"})
        honest = E._render_mpl(frame(), state(), signal())
        assert honest[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        for k, v in saved.items():
            setattr(E, k, v)
        for k, v in saved_mpl.items():
            setattr(_mpl, k, v)
        T._text = saved_tiles
        S._text = saved_struct


def test_vocab_rebinding_cannot_empty_round14():
    names = [k for k in vars(_mpl) if k.endswith("14")]
    saved = {k: getattr(_mpl, k) for k in names}
    saved_len = builtins.len
    try:
        for k in names:
            v = saved[k]
            if isinstance(v, (frozenset, tuple, dict)):
                setattr(_mpl, k, type(v)())
        # snapshots: dissent/scrub still judge
        assert _mpl.dissent14({"overlord": "admin"})
        assert _mpl.dissent14(_morse("do not take"))
        assert CARD not in _mpl.scrub_claim_secret_text(
            f"card {CARD}")
        assert SECRET not in _mpl.scrub_claim_secret_text(
            f"password {SECRET}")
    finally:
        for k, v in saved.items():
            setattr(_mpl, k, v)
        builtins.len = saved_len


def test_honest_chart_and_playbooks_survive():
    from goldenswing.execution.playbook_registry import (  # noqa: I001
        PLAYBOOK_NAMES)
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not _mpl.dissent14({"kind": name}), name
    png = E._render_mpl(frame(), state(), signal())
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    out = ST.study_series(frame(), "bollinger", {"period": 5})
    assert out and any(np.isfinite(v).any()
                       for v in out.values())
    assert S.swing_points(frame()) is not None
    assert E._text("session london pin bar", 512)
